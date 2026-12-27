"""One tenant per person: own database, audio, upload token, settings and Google link.

With `NOTES_USER_HEADER` set, the reverse proxy names the signed-in person in that header and each
address gets `<data>/users/<id>/`; without it there is a single tenant whose data sits in the data
directory itself. Every tenant has the same functions. The personal values in the environment
(recipients, Google token, SMTP account) describe one person: the single tenant, or the one named
by `NOTES_OWNER_EMAIL`. What a person saves on the settings page wins over them.
"""

import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import threading
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path

from .config import Config, words
from .i18n import t as text
from .store import Store
from .transcribe import Worker

log = logging.getLogger(__name__)

EMAIL = re.compile(r"[^@\s,;<>\"]{1,64}@[^@\s,;<>\"]{1,190}")
MAIL_FIELDS = ("work_mail_to", "private_mail_to")
KEYWORD_FIELDS = ("work_keywords", "private_keywords", "calendar_keywords", "task_keywords")
# Personal values of the environment that must not reach anyone but the owner.
PERSONAL = {
    "upload_token": "",
    "smtp_host": "",
    "smtp_user": "",
    "smtp_password": "",
    "work_mail_to": "",
    "private_mail_to": "",
    "google_refresh_token": "",
}


class SettingsError(ValueError):
    """A settings form the service refuses; the message goes back to the page."""


@dataclass
class Tenant:
    email: str  # "" for the single tenant
    dir: Path
    cfg: Config
    store: Store
    worker: Worker
    # Google sign-ins started from this person's settings page: state -> (PKCE verifier, expiry).
    pending: dict[str, tuple[str, float]] = field(default_factory=dict)


def _read(path: Path) -> dict:
    try:
        data = json.loads(path.read_text())
    except FileNotFoundError:
        return {}
    return data if isinstance(data, dict) else {}


def _write(path: Path, data: dict) -> None:
    tmp = path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(data, f, indent=1)
    tmp.replace(path)


class Tenants:
    def __init__(self, cfg: Config, make: Callable[[Config, Store], Worker] = Worker):
        self._base = cfg
        self._make = make
        self._lock = threading.RLock()
        self._started = False
        self._all: dict[str, Tenant] = {}
        if not cfg.user_header:
            self._all[""] = self._open("", cfg.data_dir)
            return
        if cfg.owner_email:
            self._adopt(cfg.owner_email)
        for profile in sorted((cfg.data_dir / "users").glob("*/profile.json")):
            email = _read(profile).get("email", "")
            if self._id(email) == profile.parent.name:
                self._all[email] = self._open(email, profile.parent)
        if cfg.owner_email:
            self.get(cfg.owner_email)

    @classmethod
    def single(cls, cfg: Config, store: Store, worker: Worker) -> "Tenants":
        """One tenant around an existing store and worker (tests)."""
        self = cls.__new__(cls)
        self._base, self._make, self._lock = cfg, Worker, threading.RLock()
        self._started = False
        self._all = {"": Tenant("", cfg.data_dir, cfg, store, worker)}
        return self

    @staticmethod
    def _id(email: str) -> str:
        return hashlib.sha256(email.encode()).hexdigest()[:16]

    def _adopt(self, email: str) -> None:
        """Once, when a single-user install gains a second person: its notes become the owner's."""
        root = self._base.data_dir
        home = root / "users" / self._id(email)
        if not (root / "notes.db").exists() or (home / "notes.db").exists():
            return
        home.mkdir(parents=True, exist_ok=True)
        # The database moves last: a run cut short before it is simply repeated.
        names = ("audio", "parts", "profile.json", "secrets.json", "notes.db-shm", "notes.db-wal")
        for name in (*names, "notes.db"):
            if (root / name).exists():
                (root / name).rename(home / name)
        log.info("moved the existing notes to the owner's directory")

    def _open(self, email: str, home: Path) -> Tenant:
        home.mkdir(parents=True, exist_ok=True)
        cfg = self._config(email, home)
        store = Store(home)
        return Tenant(email, home, cfg, store, self._make(cfg, store))

    def _config(self, email: str, home: Path) -> Config:
        """The shared settings, the environment's personal ones for the owner, then the saved."""
        base = replace(self._base, data_dir=home)
        if self._base.user_header:
            base = replace(base, user_email=email)
            if email != self._base.owner_email:
                base = replace(base, **PERSONAL)
            if email not in self._base.inbox_users:
                base = replace(base, inbox_dir=None)
        saved = _read(home / "profile.json").get("settings", {})
        over: dict = {k: str(saved[k]) for k in MAIL_FIELDS if k in saved}
        over |= {k: tuple(saved[k]) for k in KEYWORD_FIELDS if saved.get(k)}
        secret = _read(home / "secrets.json")
        if token := secret.get("upload_token"):
            over["upload_token"] = token
        if "google" in secret:  # {} after a disconnect: the environment's token stays off too
            link = secret["google"]
            over["google_refresh_token"] = link.get("refresh_token", "")
            over["google_scopes"] = tuple(link.get("scopes", ()))
            over["google_client_id"] = base.google_web_client_id
            over["google_client_secret"] = base.google_web_client_secret
        return replace(base, **over)

    def start(self) -> None:
        with self._lock:
            self._started = True
            for t in self._all.values():
                t.worker.start()

    def get(self, email: str) -> Tenant:
        """The person's tenant, created on their first visit."""
        with self._lock:
            if email in self._all:
                return self._all[email]
            if not self._base.user_header or not EMAIL.fullmatch(email):
                raise KeyError(email)
            home = self._base.data_dir / "users" / self._id(email)
            home.mkdir(parents=True, exist_ok=True)
            if email != self._base.owner_email or not self._base.upload_token:
                if not _read(home / "secrets.json").get("upload_token"):
                    self._save_secret(home, upload_token=secrets.token_hex(24))
            _write(home / "profile.json", _read(home / "profile.json") | {"email": email})
            t = self._all[email] = self._open(email, home)
            if self._started:
                t.worker.start()
            log.info("new person %s", t.dir.name)
            return t

    def by_token(self, token: str) -> Tenant | None:
        """Whose upload token this is. Every tenant is compared, so timing tells nothing."""
        found = None
        with self._lock:
            for t in self._all.values():
                want = t.cfg.upload_token
                if want and hmac.compare_digest(token.encode(), want.encode()):
                    found = t
        return found

    def _save_secret(self, home: Path, **values) -> None:
        _write(home / "secrets.json", _read(home / "secrets.json") | values)

    def _reload(self, t: Tenant) -> None:
        t.cfg = self._config(t.email, t.dir)
        t.worker.configure(t.cfg)

    def save_settings(self, t: Tenant, form: dict[str, str]) -> None:
        values: dict = {}
        for k in MAIL_FIELDS:
            address = form.get(k, "").strip()
            if address and not EMAIL.fullmatch(address):
                raise SettingsError(text("not a mail address: {text}", text=address[:80]))
            values[k] = address
        for k in KEYWORD_FIELDS:
            values[k] = list(words(form.get(k, "")[:500]))
        with self._lock:
            profile = _read(t.dir / "profile.json")
            _write(t.dir / "profile.json", profile | {"email": t.email, "settings": values})
            self._reload(t)

    def language(self, email: str) -> str:
        """What the person chose; empty means their device decides. Creates no tenant."""
        with self._lock:
            t = self._all.get(email)
        return str(_read(t.dir / "profile.json").get("lang", "")) if t else ""

    def set_language(self, t: Tenant, lang: str) -> None:
        with self._lock:
            path = t.dir / "profile.json"
            _write(path, _read(path) | {"email": t.email, "lang": lang})

    def link_google(self, t: Tenant, refresh_token: str, scopes: tuple[str, ...]) -> None:
        with self._lock:
            link = {"refresh_token": refresh_token, "scopes": list(scopes)}
            self._save_secret(t.dir, google=link if refresh_token else {})
            self._reload(t)
