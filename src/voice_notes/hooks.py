"""Hand a note to another service: one JSON POST per note, with a bearer secret.

The service answers `{"title": ..., "link": ...}` (both optional), which the page shows. The note's
id is sent along, so a receiver can refuse to book the same note twice.
"""

import re
from dataclasses import dataclass

import httpx

from .config import Config
from .google import Created
from .store import Note


@dataclass(frozen=True)
class Hook:
    url: str
    keywords: tuple[str, ...]
    secret: str = ""


def parse(spec: str, env: dict[str, str]) -> dict[str, Hook]:
    """`books=http://books:8080/voice|expense,spent;…`, secrets in NOTES_HOOK_<NAME>_SECRET."""
    out: dict[str, Hook] = {}
    for entry in filter(None, (e.strip() for e in spec.split(";"))):
        name, _, rest = entry.partition("=")
        url, _, keywords = rest.partition("|")
        name = name.strip()
        if not re.fullmatch(r"[a-z0-9]{1,20}", name) or not url.startswith(("http://", "https://")):
            raise ValueError(f"NOTES_HOOKS entry not understood: {entry[:60]}")
        words = tuple(k.strip().lower() for k in keywords.split(",") if k.strip())
        secret = env.get(f"NOTES_HOOK_{name.upper()}_SECRET", "")
        if not secret:
            raise ValueError(f"NOTES_HOOK_{name.upper()}_SECRET is missing")
        out[name] = Hook(url.strip(), words, secret)
    return out


def post(cfg: Config, name: str, note: Note) -> Created:
    hook = cfg.hooks[name]
    r = httpx.post(
        hook.url,
        headers={"Authorization": f"Bearer {hook.secret}"},
        json={
            "user": cfg.user_email,
            "id": note.id,
            "recorded_at": note.recorded_at,
            "transcript": note.transcript,
        },
        timeout=90,
    )
    r.raise_for_status()
    body = r.json()
    return Created(str(body.get("title") or "")[:200], "", str(body.get("link") or ""))
