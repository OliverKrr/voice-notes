"""File a note into a Claude space's inbox: one Markdown file, transcript plus frontmatter.

Each space's `inbox/` directory is mounted at `<inbox_dir>/<space>`; its group is the space user's,
so the session there can read and delete what lands. Files are written whole (temp file, rename)
and group-readable, and a session deletes one once it has handled it.
"""

import os
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from .config import Config
from .store import Note


def path(cfg: Config, space: str) -> Path:
    assert cfg.inbox_dir is not None
    return cfg.inbox_dir / space


def mounted(cfg: Config) -> list[str]:
    """Spaces whose inbox is configured and mounted; none for a person who may not use them."""
    if cfg.inbox_dir is None:
        return []
    return [s for s in cfg.inboxes if path(cfg, s).is_dir()]


def available(cfg: Config) -> list[str]:
    """Those a note can go to now: the person has not switched them off."""
    return [s for s in mounted(cfg) if s not in cfg.inboxes_off]


def coaches(cfg: Config) -> bool:
    """Whether this person has both coaches, a coaching server and an inbox, and so a choice."""
    return cfg.can_coach and "coach" in available(cfg)


def file(cfg: Config, note: Note, space: str) -> Path:
    if space not in available(cfg):
        raise FileNotFoundError(f"no inbox for {space}")
    when = datetime.fromtimestamp(note.recorded_at, ZoneInfo(cfg.timezone))
    duration = f"{note.duration_s // 60}:{note.duration_s % 60:02d}"
    text = (
        "---\n"
        f"note: {note.id}\n"
        f"recorded: {when.isoformat(timespec='minutes')}\n"
        f"duration: {duration}\n"
        "source: voice-notes (Whisper transcript; names and numbers may be misheard)\n"
        "---\n\n"
        f"{note.transcript.strip()}\n"
    )
    out = path(cfg, space) / f"{when:%Y-%m-%d-%H%M}-{note.id}.md"
    tmp = out.with_name(f".{out.name}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o660)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    os.chmod(tmp, 0o660)  # the umask must not take the group's read and delete away
    tmp.replace(out)
    return out
