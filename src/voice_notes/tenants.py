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
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path

import httpx

from . import hooks, inbox, push, route
from .config import Config, InboxTarget, MailTarget, words
from .i18n import t as text
from .pages import label
from .store import Note, Store
from .transcribe import Worker

log = logging.getLogger(__name__)

EMAIL = re.compile(r"[^@\s,;<>\"]{1,64}@[^@\s,;<>\"]{1,190}")
MAX_MAILS = 10  # mail targets per person
BUILT_IN = (route.WORK, route.PRIVATE)  # everyone's; an empty address switches one off
MAIL_FIELDS = ("work_mail_to", "private_mail_to")
GOOGLE_KEYWORDS = ("calendar_keywords", "task_keywords")
KEYWORD_FIELDS = ("work_keywords", "private_keywords", "calendar_keywords", "task_keywords")
# Personal values of the environment that must not reach anyone but the owner.
PERSONAL = {
    "upload_token": "",
    "smtp_host": "",
    "smtp_user": "",
    "smtp_password": "",
    "work_mail_to": "",
    "private_mail_to": "",
    "mail_targets": None,
    "google_refresh_token": "",
}


class SettingsError(ValueError):
    """A settings form the service refuses; the message goes back to the page."""

    def __init__(self, message: str, draft: MailTarget | InboxTarget | None = None):
        super().__init__(message)
        self.draft = draft  # what was typed, so the page can show it again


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


def _mails(saved: list[dict], built_in: tuple[MailTarget, ...]) -> tuple[MailTarget, ...]:
    """The saved targets. A type this version does not know is left out. Work and private are
    always among them: one that is missing or was once removed comes back without an address."""
    mails = tuple(
        MailTarget(
            id=str(m["id"]),
            name=str(m.get("name", "")),
            to=str(m.get("to", "")),
            keywords=tuple(m.get("keywords", ())),
            jev=m.get("jev") is True,
            removed=m.get("removed") is True,
        )
        for m in saved
        if m.get("type") == "mail"
    )
    here = {m.id: m for m in mails if not m.removed}
    first = tuple(here.get(m.id, replace(m, to="")) for m in built_in)
    return first + tuple(m for m in mails if m.id not in BUILT_IN)


def _inboxes(saved: dict, base: Config) -> dict:
    """The person's words and switches laid over the inboxes the environment offers. A saved name
    the environment does not offer adds nothing."""
    mine = {s: saved[s] for s in base.inboxes if isinstance(saved.get(s), dict)}
    changed = {s: tuple(v["keywords"]) for s, v in mine.items() if "keywords" in v}
    return {
        "inboxes": base.inboxes | changed,
        "inboxes_off": tuple(s for s, v in mine.items() if v.get("on") is False),
    }


def _check_words(cfg: Config, own: str, new: tuple[str, ...], old: tuple[str, ...]) -> None:
    """Refuse a new keyword that cannot address anything or that already addresses another of
    this person's targets. Words the target has already are left alone."""
    taken: dict[str, str] = {}
    others = [(m.id, m.name, m.keywords) for m in cfg.mails if not m.removed]
    others += [(route.CALENDAR, "", cfg.calendar_keywords), (route.TASK, "", cfg.task_keywords)]
    others += [(route.HOOK + n, h.label, h.keywords) for n, h in cfg.hooks.items()]
    if cfg.can_coach:
        others.append((route.COACH, "", cfg.coach_keywords))
    others += [(f"inbox:{s}", "", cfg.inboxes[s]) for s in inbox.mounted(cfg)]
    # Of these two the person picks which one a shared word means (Config.coach_inbox_first).
    coaches = {route.COACH, route.COACH_INBOX}
    for target, name, keywords in others:
        if target != own and not {target, own} <= coaches:
            for k in keywords:
                taken.setdefault(route.normal(k), name or label(target))
    known = {route.normal(k) for k in old}
    for k in new:
        n = route.normal(k)
        if n in known:
            continue
        if route.everyday(k):
            raise SettingsError(text("too common to address a note: {word}", word=k[:40]))
        if n in taken:
            raise SettingsError(
                text("“{word}” already belongs to {name}", word=k[:40], name=taken[n])
            )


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
        t = Tenant(email, home, cfg, store, self._make(cfg, store))

        def tell(note: Note, target: str, sent: bool) -> None:
            if (lang := _read(home / "profile.json").get("push")) and push.key(t.cfg):
                push.tell(t.cfg, note, target, sent, self.language(email) or str(lang))

        t.worker.tell = tell
        return t

    def _config(self, email: str, home: Path) -> Config:
        """The shared settings, the environment's personal ones for the owner, then the saved."""
        base = replace(self._base, data_dir=home)
        if self._base.user_header:
            base = replace(base, user_email=email)
            if email != self._base.owner_email:
                base = replace(base, **PERSONAL)
            if email not in self._base.inbox_users:
                base = replace(base, inbox_dir=None)
        profile = _read(home / "profile.json")
        saved = profile.get("settings", {})
        over: dict = {k: str(saved[k]) for k in MAIL_FIELDS if k in saved}
        over |= {k: tuple(saved[k]) for k in KEYWORD_FIELDS if saved.get(k)}
        if "targets" in profile:
            over["mail_targets"] = _mails(profile["targets"], base.mails)
        if base.inbox_dir is not None:
            over |= _inboxes(profile.get("inboxes", {}), base)
        coach = profile.get("coach", {})
        if "keywords" in coach:
            over["coach_keywords"] = tuple(coach["keywords"])
        over["coach_inbox_first"] = coach.get("inbox_first") is True
        secret = _read(home / "secrets.json")
        if token := secret.get("upload_token"):
            over["upload_token"] = token
        over["coach_key"] = str(secret.get("coach_key", ""))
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
        """The words for the calendar and for tasks."""
        new = {k: words(form.get(k, "")[:500]) for k in GOOGLE_KEYWORDS}
        both = {route.normal(k) for k in new["calendar_keywords"]}
        for k in new["task_keywords"]:
            if route.normal(k) in both:
                name = label(route.CALENDAR)
                raise SettingsError(
                    text("“{word}” already belongs to {name}", word=k[:40], name=name)
                )
        with self._lock:
            # Between these two the form itself decides, so a word can move from one to the other.
            free = replace(t.cfg, calendar_keywords=(), task_keywords=())
            for k in GOOGLE_KEYWORDS:
                _check_words(free, "", new[k], getattr(t.cfg, k))
            profile = _read(t.dir / "profile.json")
            # The mail fields of older versions stay: without a list of targets they still count.
            values = profile.get("settings", {}) | {k: list(v) for k, v in new.items()}
            _write(t.dir / "profile.json", profile | {"email": t.email, "settings": values})
            self._reload(t)

    def _save_mails(self, t: Tenant, mails: list[MailTarget]) -> None:
        saved = [{"type": "mail"} | asdict(m) for m in mails]
        profile = _read(t.dir / "profile.json")
        _write(t.dir / "profile.json", profile | {"email": t.email, "targets": saved})
        self._reload(t)

    def save_mail(self, t: Tenant, target: str, form: dict[str, str]) -> None:
        """Add a mail target (no `target`) or change one. KeyError: this person has no such one."""
        with self._lock:
            mails = list(t.cfg.mails)
            active = {m.id: m for m in mails if not m.removed}
            old = active[target] if target else None
            new = MailTarget(
                id=old.id if old else route.MAIL + secrets.token_hex(4),
                name=" ".join(form.get("name", "").split())[:40],
                to=form.get("to", "").strip(),
                keywords=tuple(
                    k
                    for k in dict.fromkeys(words(form.get("keywords", "")[:500]))
                    if route.normal(k)
                ),
                # Without Jev the page does not ask, so nothing changes.
                jev="jev" in form if t.cfg.jev_key else bool(old and old.jev),
            )
            built_in = new.id in BUILT_IN
            if built_in and new.name == label(new.id):
                new = replace(new, name="")
            draft = new if old else replace(new, id="")
            others = {(m.name or label(m.id)).casefold() for m in active.values() if m.id != new.id}
            if not old and len(active) >= MAX_MAILS:
                raise SettingsError(text("{n} mail targets are the limit", n=MAX_MAILS), draft)
            if not new.name and not built_in:
                raise SettingsError(text("the target needs a name"), draft)
            if (new.name or label(new.id)).casefold() in others:
                name = new.name or label(new.id)
                raise SettingsError(
                    text("there is already a target called {name}", name=name), draft
                )
            # Work and private may stay without an address: not in use.
            if not EMAIL.fullmatch(new.to) and (new.to or not built_in):
                raise SettingsError(text("not a mail address: {text}", text=new.to[:80]), draft)
            try:
                _check_words(t.cfg, new.id, new.keywords, old.keywords if old else ())
            except SettingsError as e:
                raise SettingsError(str(e), draft) from None
            self._save_mails(t, [new if m.id == new.id else m for m in mails] + [new] * (not old))

    def remove_mail(self, t: Tenant, target: str) -> None:
        """Stop using a target of one's own. Its name stays for the notes that went there."""
        with self._lock:
            mails = list(t.cfg.mails)
            if target in BUILT_IN or target not in {m.id for m in mails if not m.removed}:
                raise KeyError(target)
            self._save_mails(
                t,
                [
                    MailTarget(m.id, m.name, "", removed=True) if m.id == target else m
                    for m in mails
                ],
            )

    def save_inbox(self, t: Tenant, space: str, form: dict[str, str]) -> None:
        """Change the words of an inbox or switch it. KeyError: this person has no such one."""
        with self._lock:
            if space not in inbox.mounted(t.cfg):
                raise KeyError(space)
            typed = dict.fromkeys(words(form.get("keywords", "")[:500]))
            new = InboxTarget(space, tuple(k for k in typed if route.normal(k)), "on" in form)
            try:
                _check_words(t.cfg, f"inbox:{space}", new.keywords, t.cfg.inboxes[space])
            except SettingsError as e:
                raise SettingsError(str(e), new) from None
            profile = _read(t.dir / "profile.json")
            saved = profile.get("inboxes", {}) | {
                space: {"keywords": list(new.keywords), "on": new.on}
            }
            _write(t.dir / "profile.json", profile | {"email": t.email, "inboxes": saved})
            self._reload(t)

    def connect_coach(self, t: Tenant, key: str) -> None:
        """Keep the person's key for the coaching server, once that server accepts it. An empty
        one disconnects. KeyError: no coaching server is configured."""
        if not self._base.coach_url:
            raise KeyError("coach")
        key = key.strip()
        if key:
            # Anything else cannot stand in the header it is sent in.
            if not re.fullmatch(r"[\x21-\x7e]{1,200}", key):
                raise SettingsError(text("The coaching server does not know this key."))
            try:
                known = hooks.coach_accepts(self._base.coach_url, key)
            except httpx.HTTPError as e:
                log.warning("checking a coach key failed: %s", type(e).__name__)
                raise SettingsError(
                    text("The coaching server did not answer. Nothing was saved.")
                ) from e
            if not known:
                raise SettingsError(text("The coaching server does not know this key."))
        with self._lock:
            self._save_secret(t.dir, coach_key=key)
            self._reload(t)

    def save_coach_words(self, t: Tenant, form: dict[str, str]) -> None:
        """The words for the coaching journal and, for who has both, which coach comes first.
        KeyError: this person has connected no coaching server."""
        with self._lock:
            if not t.cfg.can_coach:
                raise KeyError("coach")
            typed = dict.fromkeys(words(form.get("keywords", "")[:500]))
            new = tuple(k for k in typed if route.normal(k))
            _check_words(t.cfg, route.COACH, new, t.cfg.coach_keywords)
            # Without the choice on the page (the inbox is off or not theirs) it stays as it was.
            first = form.get("first", "inbox" if t.cfg.coach_inbox_first else "journal")
            saved = {"keywords": list(new), "inbox_first": first == "inbox"}
            profile = _read(t.dir / "profile.json")
            _write(t.dir / "profile.json", profile | {"email": t.email, "coach": saved})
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

    def push(self, t: Tenant, form: dict[str, str], lang: str) -> None:
        """Switch notifications on or off for one device, or send it a test. KeyError: neither.
        The sender checks the subscription. The device's language is kept for the messages."""
        what = form.get("what")
        if what == "on":
            keys = {k: form.get(k, "")[:200] for k in ("p256dh", "auth")}
            endpoint = form.get("endpoint", "")[:2000]
            sub = {"endpoint": endpoint, "keys": keys}
            device = form.get("device", "")[:40]
            push.write(t.cfg, {"type": "subscribe", "subscription": sub, "device": device})
            with self._lock:
                path = t.dir / "profile.json"
                _write(path, _read(path) | {"email": t.email, "push": lang})
        elif what == "off":
            push.write(t.cfg, {"type": "unsubscribe", "endpoint": form.get("endpoint", "")[:2000]})
        elif what == "test":
            title, body = t.cfg.app_name, text("Notifications work.")
            push.write(
                t.cfg, {"type": "push", "title": title, "body": body, "url": "", "tag": "test"}
            )
        else:
            raise KeyError(what)

    def link_google(self, t: Tenant, refresh_token: str, scopes: tuple[str, ...]) -> None:
        with self._lock:
            link = {"refresh_token": refresh_token, "scopes": list(scopes)}
            self._save_secret(t.dir, google=link if refresh_token else {})
            self._reload(t)
