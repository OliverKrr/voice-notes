"""Notes on disk: one SQLite table for metadata, one Ogg file per note, parts until complete.

A note arrives as numbered parts (the watch uploads in pieces it can hold in memory). Every part
write is idempotent, so the watch may resend anything it did not see acknowledged. When the last
missing part lands, the parts are joined into `audio/<id>.ogg` and the note waits for
transcription.
"""

from __future__ import annotations

import re
import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path

NOTE_ID = re.compile(r"^[A-Za-z0-9-]{1,40}$")
MAX_PARTS = 400
MAX_PART_BYTES = 64 * 1024
# Container formats a note may arrive in: the watch sends Ogg, Chrome's recorder WebM.
FORMATS = {"ogg": "audio/ogg", "webm": "audio/webm"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS notes (
    id TEXT PRIMARY KEY,
    recorded_at INTEGER NOT NULL,
    duration_s INTEGER NOT NULL,
    parts_total INTEGER NOT NULL,
    received_at INTEGER NOT NULL,
    status TEXT NOT NULL,
    size_bytes INTEGER NOT NULL DEFAULT 0,
    transcript TEXT NOT NULL DEFAULT '',
    error TEXT NOT NULL DEFAULT '',
    fmt TEXT NOT NULL DEFAULT 'ogg',
    mailed_at INTEGER NOT NULL DEFAULT 0,
    mail_error TEXT NOT NULL DEFAULT '',
    filed_to TEXT NOT NULL DEFAULT '',
    filed_at INTEGER NOT NULL DEFAULT 0,
    file_error TEXT NOT NULL DEFAULT '',
    jev_target TEXT NOT NULL DEFAULT '',
    jev_confidence REAL NOT NULL DEFAULT 0,
    jev_error TEXT NOT NULL DEFAULT '',
    category TEXT NOT NULL DEFAULT '',
    archived_at INTEGER NOT NULL DEFAULT 0,
    sent_via TEXT NOT NULL DEFAULT '',
    mailed_to TEXT NOT NULL DEFAULT '',
    created_kind TEXT NOT NULL DEFAULT '',
    created_at INTEGER NOT NULL DEFAULT 0,
    created_title TEXT NOT NULL DEFAULT '',
    created_when TEXT NOT NULL DEFAULT '',
    created_link TEXT NOT NULL DEFAULT '',
    create_error TEXT NOT NULL DEFAULT ''
);
"""

# Columns added after the first release, for databases that predate them.
ADDED_COLUMNS = {
    "fmt": "TEXT NOT NULL DEFAULT 'ogg'",  # web recording
    "mailed_at": "INTEGER NOT NULL DEFAULT 0",  # work mail
    "mail_error": "TEXT NOT NULL DEFAULT ''",
    "filed_to": "TEXT NOT NULL DEFAULT ''",  # space inboxes
    "filed_at": "INTEGER NOT NULL DEFAULT 0",
    "file_error": "TEXT NOT NULL DEFAULT ''",
    "jev_target": "TEXT NOT NULL DEFAULT ''",  # Jev's suggestion, shadow mode
    "jev_confidence": "REAL NOT NULL DEFAULT 0",
    "jev_error": "TEXT NOT NULL DEFAULT ''",
    "category": "TEXT NOT NULL DEFAULT ''",  # archive
    "archived_at": "INTEGER NOT NULL DEFAULT 0",
    "sent_via": "TEXT NOT NULL DEFAULT ''",
    "mailed_to": "TEXT NOT NULL DEFAULT ''",  # private mail
    "created_kind": "TEXT NOT NULL DEFAULT ''",  # Google Calendar and Tasks
    "created_at": "INTEGER NOT NULL DEFAULT 0",
    "created_title": "TEXT NOT NULL DEFAULT ''",
    "created_when": "TEXT NOT NULL DEFAULT ''",
    "created_link": "TEXT NOT NULL DEFAULT ''",
    "create_error": "TEXT NOT NULL DEFAULT ''",
}

# receiving -> stored -> done | failed; stored and failed go back to stored on a retry.
RECEIVING, STORED, DONE, FAILED = "receiving", "stored", "done", "failed"


class StoreError(ValueError):
    """A request the store refuses; the message goes back to the client."""


@dataclass
class Note:
    id: str
    recorded_at: int
    duration_s: int
    parts_total: int
    received_at: int
    status: str
    size_bytes: int
    transcript: str
    error: str
    fmt: str = "ogg"
    # When the note was last mailed to work (0: never), and why the last try failed.
    mailed_at: int = 0
    mail_error: str = ""
    # The space inbox the note was last filed to, when, and why the last try failed.
    filed_to: str = ""
    filed_at: int = 0
    file_error: str = ""
    # Where Jev would send the note and how sure it is (shown only), or why asking failed.
    jev_target: str = ""
    jev_confidence: float = 0.0
    jev_error: str = ""
    # A target name ("inbox:coach", "calendar", ...): from the keyword, Jev, or set by hand.
    category: str = ""
    # When the note left the front page; its audio is deleted then, the transcript stays.
    archived_at: int = 0
    # What sent it on: "keyword", "jev" or "page".
    sent_via: str = ""
    # Where the last mail went: "work" ('' on rows from before) or "private".
    mailed_to: str = ""
    # What the note became in Google ("calendar" or "task"), when, its title, time and link, or
    # why the last try failed.
    created_kind: str = ""
    created_at: int = 0
    created_title: str = ""
    created_when: str = ""
    created_link: str = ""
    create_error: str = ""


@dataclass
class PartResult:
    received: int
    total: int
    complete: bool
    # True only for the call whose part completed the note.
    joined: bool = False


class Store:
    def __init__(self, data_dir: Path):
        self.audio_dir = data_dir / "audio"
        self.parts_dir = data_dir / "parts"
        self.audio_dir.mkdir(parents=True, exist_ok=True)
        self.parts_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._db = sqlite3.connect(data_dir / "notes.db", check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.executescript(SCHEMA)
        cols = {r["name"] for r in self._db.execute("PRAGMA table_info(notes)")}
        for name, decl in ADDED_COLUMNS.items():
            if name not in cols:
                self._db.execute(f"ALTER TABLE notes ADD COLUMN {name} {decl}")
        self._db.commit()
        if "archived_at" not in cols:
            self._archive_sent()

    def _archive_sent(self) -> None:
        """Once, when the archive arrives: notes already sent on go there, as new ones will."""
        rows = self._db.execute(
            "SELECT id, fmt, mailed_at, filed_at, filed_to FROM notes"
            " WHERE mailed_at > 0 OR filed_at > 0"
        ).fetchall()
        for r in rows:
            category = "work" if r["mailed_at"] else f"inbox:{r['filed_to']}"
            self._db.execute(
                "UPDATE notes SET archived_at = ?, category = ? WHERE id = ?",
                (max(r["mailed_at"], r["filed_at"]), category, r["id"]),
            )
            (self.audio_dir / f"{r['id']}.{r['fmt']}").unlink(missing_ok=True)
        self._db.commit()

    # ---- upload ----

    def put_part(
        self,
        note_id: str,
        n: int,
        total: int,
        recorded_at: int,
        duration_s: int,
        body: bytes,
        fmt: str = "ogg",
    ) -> PartResult:
        if not NOTE_ID.match(note_id):
            raise StoreError("bad note id")
        if fmt not in FORMATS:
            raise StoreError("bad format")
        if not 1 <= total <= MAX_PARTS or not 0 <= n < total:
            raise StoreError("bad part number")
        if not body or len(body) > MAX_PART_BYTES:
            raise StoreError("bad part size")
        with self._lock:
            note = self._get(note_id)
            if note is None:
                self._db.execute(
                    "INSERT INTO notes (id, recorded_at, duration_s, parts_total, received_at,"
                    " status, fmt) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (note_id, recorded_at, duration_s, total, int(time.time()), RECEIVING, fmt),
                )
                self._db.commit()
            elif note.parts_total != total:
                raise StoreError("part count differs from the first part")
            elif note.status != RECEIVING:
                # Already joined: a late resend of a part the watch never saw acknowledged.
                return PartResult(total, total, True)
            part_dir = self.parts_dir / note_id
            part_dir.mkdir(exist_ok=True)
            tmp = part_dir / f"{n}.tmp"
            tmp.write_bytes(body)
            tmp.replace(part_dir / f"{n}.bin")
            have = sorted(int(p.stem) for p in part_dir.glob("*.bin"))
            if len(have) < total:
                return PartResult(len(have), total, False)
            self._join(note_id, total, note.fmt if note else fmt)
            return PartResult(total, total, True, joined=True)

    def _join(self, note_id: str, total: int, fmt: str) -> None:
        part_dir = self.parts_dir / note_id
        out = self.audio_dir / f"{note_id}.{fmt}"
        tmp = out.with_suffix(".tmp")
        with tmp.open("wb") as f:
            for i in range(total):
                f.write((part_dir / f"{i}.bin").read_bytes())
        tmp.replace(out)
        for p in part_dir.iterdir():
            p.unlink()
        part_dir.rmdir()
        self._db.execute(
            "UPDATE notes SET status = ?, size_bytes = ? WHERE id = ?",
            (STORED, out.stat().st_size, note_id),
        )
        self._db.commit()

    # ---- reading ----

    def _get(self, note_id: str) -> Note | None:
        row = self._db.execute("SELECT * FROM notes WHERE id = ?", (note_id,)).fetchone()
        return Note(**dict(row)) if row else None

    def get(self, note_id: str) -> Note | None:
        with self._lock:
            return self._get(note_id)

    def list(
        self, since: int = 0, archived: bool | None = None, category: str | None = None
    ) -> list[Note]:
        """Notes past receiving, newest first; `archived` and `category` filter when given."""
        sql, args = "SELECT * FROM notes WHERE status != ? AND recorded_at >= ?", [RECEIVING, since]
        if archived is not None:
            sql += " AND archived_at " + ("> 0" if archived else "= 0")
        if category is not None:
            sql += " AND category = ?"
            args.append(category)
        with self._lock:
            rows = self._db.execute(sql + " ORDER BY recorded_at DESC", args).fetchall()
        return [Note(**dict(r)) for r in rows]

    def mailed_since(self, ts: int) -> int:
        """How many notes were mailed after this moment."""
        with self._lock:
            row = self._db.execute("SELECT count(*) FROM notes WHERE mailed_at > ?", (ts,))
            return row.fetchone()[0]

    def pending_transcription(self) -> list[str]:
        with self._lock:
            rows = self._db.execute(
                "SELECT id FROM notes WHERE status = ? ORDER BY recorded_at", (STORED,)
            ).fetchall()
        return [r["id"] for r in rows]

    def audio_path(self, note_id: str) -> Path:
        note = self.get(note_id)
        return self.audio_dir / f"{note_id}.{note.fmt if note else 'ogg'}"

    # ---- changes ----

    def set_transcript(self, note_id: str, text: str, status: str = DONE, error: str = "") -> None:
        with self._lock:
            self._db.execute(
                "UPDATE notes SET transcript = ?, status = ?, error = ? WHERE id = ?",
                (text, status, error, note_id),
            )
            self._db.commit()

    def mark_failed(self, note_id: str, error: str) -> None:
        with self._lock:
            self._db.execute(
                "UPDATE notes SET status = ?, error = ? WHERE id = ?", (FAILED, error, note_id)
            )
            self._db.commit()

    def set_mailed(self, note_id: str, at: int, error: str = "", to: str = "work") -> None:
        """Record a mail attempt: `at` on success, the error (and the old time) on failure."""
        with self._lock:
            if error:
                self._db.execute("UPDATE notes SET mail_error = ? WHERE id = ?", (error, note_id))
            else:
                self._db.execute(
                    "UPDATE notes SET mailed_at = ?, mailed_to = ?, mail_error = '' WHERE id = ?",
                    (at, to, note_id),
                )
            self._db.commit()

    def set_filed(self, note_id: str, space: str, at: int, error: str = "") -> None:
        """Record filing into a space's inbox: space and time on success, else the error."""
        with self._lock:
            if error:
                self._db.execute("UPDATE notes SET file_error = ? WHERE id = ?", (error, note_id))
            else:
                self._db.execute(
                    "UPDATE notes SET filed_to = ?, filed_at = ?, file_error = '' WHERE id = ?",
                    (space, at, note_id),
                )
            self._db.commit()

    def set_jev(self, note_id: str, target: str, confidence: float, error: str = "") -> None:
        """Record Jev's suggestion, or the error that replaced it."""
        with self._lock:
            self._db.execute(
                "UPDATE notes SET jev_target = ?, jev_confidence = ?, jev_error = ? WHERE id = ?",
                (target, confidence, error, note_id),
            )
            self._db.commit()

    def set_created(
        self,
        note_id: str,
        kind: str,
        at: int,
        title: str = "",
        when: str = "",
        link: str = "",
        error: str = "",
    ) -> None:
        """Record a Google Calendar or Tasks entry, or the error of the last try."""
        with self._lock:
            if error:
                self._db.execute("UPDATE notes SET create_error = ? WHERE id = ?", (error, note_id))
            else:
                self._db.execute(
                    "UPDATE notes SET created_kind = ?, created_at = ?, created_title = ?,"
                    " created_when = ?, created_link = ?, create_error = '' WHERE id = ?",
                    (kind, at, title, when, link, note_id),
                )
            self._db.commit()

    def set_category(self, note_id: str, category: str) -> None:
        with self._lock:
            self._db.execute("UPDATE notes SET category = ? WHERE id = ?", (category, note_id))
            self._db.commit()

    def archive(self, note_id: str, via: str = "") -> None:
        """Move the note off the front page and delete its audio; the transcript stays."""
        with self._lock:
            note = self._get(note_id)
            if note is None:
                return
            self._db.execute(
                "UPDATE notes SET archived_at = ?, sent_via = CASE WHEN ? = '' THEN sent_via"
                " ELSE ? END WHERE id = ?",
                (note.archived_at or int(time.time()), via, via, note_id),
            )
            self._db.commit()
            (self.audio_dir / f"{note_id}.{note.fmt}").unlink(missing_ok=True)

    def retry(self, note_id: str) -> None:
        """Queue the note for transcription again; an archived note has no audio left."""
        with self._lock:
            self._db.execute(
                "UPDATE notes SET status = ?, error = '' WHERE id = ? AND status IN (?, ?)"
                " AND archived_at = 0",
                (STORED, note_id, FAILED, DONE),
            )
            self._db.commit()

    def delete(self, note_id: str) -> None:
        with self._lock:
            note = self._get(note_id)
            self._db.execute("DELETE FROM notes WHERE id = ?", (note_id,))
            self._db.commit()
            if note:
                (self.audio_dir / f"{note_id}.{note.fmt}").unlink(missing_ok=True)
