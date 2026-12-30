"""Notifications on the person's phones: what became of a note that came in.

This service opens no connection for them. It writes JSON files into `NOTES_PUSH_DIR`, where a push
sender on the same host picks them up (Web Push, RFC 8030 and 8291); the sender leaves its public
key there as `public-key`, and without that file the settings page offers nothing.

    {"type": "subscribe", "user", "device",
     "subscription": {"endpoint", "keys": {"p256dh", "auth"}}}
    {"type": "unsubscribe", "user", "endpoint"}
    {"type": "push", "user", "title", "body", "url", "tag"}
"""

import json
import secrets
import time

from .config import Config
from .i18n import LANG, t
from .pages import label
from .store import Note


def key(cfg: Config) -> str:
    try:
        return (cfg.push_dir / "public-key").read_text().strip() if cfg.push_dir else ""
    except OSError:
        return ""


def write(cfg: Config, event: dict) -> None:
    """Under another name first: the sender must never read half a file."""
    name = f"{time.time_ns()}-{secrets.token_hex(4)}"
    tmp = cfg.push_dir / f".{name}"
    tmp.write_text(json.dumps(event | {"user": cfg.user_email or "owner"}))
    tmp.replace(cfg.push_dir / f"{name}.json")


def tell(cfg: Config, note: Note, target: str, sent: bool, lang: str) -> None:
    """One message per note, once it is clear where it went. `target`: where it was sent, or was
    to be sent; empty when nothing asked for that."""
    LANG.set(lang)  # the worker's thread has no reader whose language it could know
    name = label(target, cfg.names)
    if note.error:
        title, body = t("Note not transcribed"), t(note.error)
    elif sent:
        title = t("Sent: {name}", name=name)
        body = " · ".join(filter(None, (note.created_title, note.created_when))) or note.transcript
    elif target:
        title, body = t("Not sent: {name}", name=name), note.transcript
    else:
        title, body = t("New note"), note.transcript or t("No text")
    url = f"archive#{note.id}" if note.archived_at else f"#{note.id}"
    body = body if len(body) <= 200 else body[:199] + "…"
    write(cfg, {"type": "push", "title": title, "body": body, "url": url, "tag": note.id})
