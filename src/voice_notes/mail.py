"""Mail a note: the transcript in the body, the audio attached.

A note goes out on its own when its transcript starts with a target's keyword ("Arbeit: ...",
"Für die Arbeit, ...", "Das ist für die Arbeit. ..."), and from the page's button for any note.
The worker puts the target's address and keywords into `work_mail_to` and `work_keywords`.
"""

import smtplib
from datetime import datetime
from email.message import EmailMessage
from pathlib import Path
from zoneinfo import ZoneInfo

from .config import Config
from .google import Google
from .route import strip
from .store import FORMATS, Note

# Mails per person within 24 hours. It bounds what a leaked upload token can send.
DAILY = 30
LIMIT = "30 mails in 24 hours are the limit, send it later"


def subject(note: Note, cfg: Config) -> str:
    rest = strip(note.transcript, cfg.work_keywords)
    text = " ".join((rest if rest is not None else note.transcript).split())
    if len(text) > 60:
        text = text[:60].rsplit(" ", 1)[0] + " …"
    return f"Sprachnotiz: {text}" if text else "Sprachnotiz"


def build(cfg: Config, note: Note, audio: Path) -> EmailMessage:
    when = datetime.fromtimestamp(note.recorded_at, ZoneInfo(cfg.timezone))
    msg = EmailMessage()
    msg["Subject"] = subject(note, cfg)
    msg["From"] = cfg.user_email if cfg.can_gmail and cfg.user_email else cfg.smtp_user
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
    return msg


def send(cfg: Config, note: Note, audio: Path) -> None:
    """From the person's own linked Gmail when it may send, else through the SMTP account."""
    msg = build(cfg, note, audio)
    if cfg.can_gmail:
        if not msg["From"]:
            del msg["From"]  # Gmail fills in the account's address
        Google(cfg).send_mail(msg.as_bytes())
        return
    with smtplib.SMTP(cfg.smtp_host, cfg.smtp_port, timeout=60) as smtp:
        smtp.starttls()
        if cfg.smtp_user:
            smtp.login(cfg.smtp_user, cfg.smtp_password)
        smtp.send_message(msg)
