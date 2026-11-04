"""Mail a note to work: the transcript in the body, the audio attached.

A note goes out on its own when its transcript starts with a work keyword ("Arbeit: ...",
"Für die Arbeit, ...", "Das ist für die Arbeit. ..."), and from the page's button for any note.
"""

import re
import smtplib
from datetime import datetime
from email.message import EmailMessage
from pathlib import Path
from zoneinfo import ZoneInfo

from .config import Config
from .store import FORMATS, Note


def _lead(keywords: tuple[str, ...]) -> re.Pattern:
    words = "|".join(re.escape(k) for k in keywords)
    return re.compile(
        rf"^\W*(?:das\s+ist\s+)?(?:(?:was\s+)?f(?:ü|ue)r\s+(?:die\s+)?)?(?:{words})\b[\W_]*",
        re.IGNORECASE,
    )


def work_body(text: str, keywords: tuple[str, ...]) -> str | None:
    """The transcript without its work keyword, or None when it does not start with one."""
    if not keywords:
        return None
    m = _lead(keywords).match(text)
    return text[m.end() :] if m else None


def subject(note: Note, cfg: Config) -> str:
    rest = work_body(note.transcript, cfg.work_keywords)
    text = " ".join((rest if rest is not None else note.transcript).split())
    if len(text) > 60:
        text = text[:60].rsplit(" ", 1)[0] + " …"
    return f"Sprachnotiz: {text}" if text else "Sprachnotiz"


def send(cfg: Config, note: Note, audio: Path) -> None:
    when = datetime.fromtimestamp(note.recorded_at, ZoneInfo(cfg.timezone))
    msg = EmailMessage()
    msg["Subject"] = subject(note, cfg)
    msg["From"] = cfg.smtp_user
    msg["To"] = cfg.work_mail_to
    duration = f"{note.duration_s // 60}:{note.duration_s % 60:02d}"
    msg.set_content(f"{note.transcript}\n\n-- \nAufgenommen {when:%d.%m.%Y %H:%M}, {duration} min")
    if audio.exists():
        maintype, subtype = FORMATS[note.fmt].split("/")
        msg.add_attachment(
            audio.read_bytes(),
            maintype=maintype,
            subtype=subtype,
            filename=f"{when:%Y-%m-%d_%H%M}.{note.fmt}",
        )
    with smtplib.SMTP(cfg.smtp_host, cfg.smtp_port, timeout=60) as smtp:
        smtp.starttls()
        if cfg.smtp_user:
            smtp.login(cfg.smtp_user, cfg.smtp_password)
        smtp.send_message(msg)
