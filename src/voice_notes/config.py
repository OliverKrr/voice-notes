"""Settings, read once from the environment."""

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .hooks import Hook

CALENDAR_SCOPE = "https://www.googleapis.com/auth/calendar.events"
TASKS_SCOPE = "https://www.googleapis.com/auth/tasks"
GMAIL_SCOPE = "https://www.googleapis.com/auth/gmail.send"


@dataclass(frozen=True)
class MailTarget:
    """Somewhere a person mails notes to."""

    id: str  # "work", "private", or "mail:<random>": stays the same when it is renamed
    name: str  # empty for the first two: the page's own word for them
    to: str  # empty: not in use
    keywords: tuple[str, ...] = ()
    jev: bool = False  # Jev may send here without a keyword
    removed: bool = False  # kept only so that old notes can still name it


@dataclass(frozen=True)
class InboxTarget:
    """How a person uses one of the inboxes the environment offers."""

    space: str
    keywords: tuple[str, ...] = ()
    on: bool = True


@dataclass(frozen=True)
class Config:
    data_dir: Path
    # Bearer token the watch app sends with every upload.
    upload_token: str
    # Header value the reverse proxy in front of the web page adds; requests without it get 403.
    proxy_secret: str
    proxy_header: str
    # Shown on the settings page so the watch app can be pointed at it.
    public_upload_url: str
    # Public URL under which /static is reachable without the proxy's login (the web app
    # manifest and icons, which Chrome fetches without cookies). Empty: no install support.
    public_static_url: str
    # Where the proxy serves the page: the installed app's start URL and scope.
    page_url: str
    stt_url: str
    stt_key: str
    stt_model: str
    # Empty lets the model detect the language.
    stt_language: str
    timezone: str
    # Mail through an SMTP server with STARTTLS. Empty host or recipient: no work mail.
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    # Where notes that start with a work keyword go, and the keywords (comma separated).
    work_mail_to: str = ""
    work_keywords: tuple[str, ...] = ("arbeit", "work")
    # Notes for oneself: same SMTP account, another recipient. Empty recipient: no private mail.
    private_mail_to: str = ""
    private_keywords: tuple[str, ...] = ("privat", "private")
    # The person's own list, once saved; None: the two above.
    mail_targets: tuple[MailTarget, ...] | None = None
    # Google Calendar and Tasks for one account (installed-app refresh token); empty: off.
    google_client_id: str = ""
    google_client_secret: str = ""
    google_refresh_token: str = ""
    google_calendar_id: str = "primary"
    google_tasklist: str = "@default"
    calendar_keywords: tuple[str, ...] = ("termin", "kalender")
    task_keywords: tuple[str, ...] = ("aufgabe", "todo", "to-do")
    # Chat model (same Generative APIs endpoint and key as transcription) that reads event and
    # task fields out of a transcript.
    extract_model: str = "mistral-small-3.2-24b-instruct-2506"
    # Claude spaces' inboxes, mounted at <inbox_dir>/<space>, and the keywords addressing each.
    inbox_dir: Path | None = None
    inboxes: dict[str, tuple[str, ...]] = field(default_factory=dict)
    # Those the person switched off on the settings page.
    inboxes_off: tuple[str, ...] = ()
    # TypeSafe's Jev suggests a target for each note (shadow mode). Empty key: no suggestions.
    jev_url: str = "https://api.typesafe.ai/v1"
    jev_key: str = ""
    jev_model: str = "jev-latest"
    # Jev sends a note no keyword addressed when at least this sure (0..1); 0 never.
    jev_send_min: float = 0.0
    # What the page and the installed app are called.
    app_name: str = "Voice notes"
    # Several people: the proxy names the signed-in one in this header. Empty: a single user.
    user_header: str = ""
    # Whose the personal values above are (recipients, SMTP, Google token) and the notes of a
    # former single-user install.
    owner_email: str = ""
    # Whose notes may be filed into the space inboxes.
    inbox_users: tuple[str, ...] = ()
    # A coaching server's address for notes (coaching-mcp's `/capture`); empty: not offered. The
    # key is each person's own, from their settings page, never from the environment.
    coach_url: str = ""
    coach_key: str = ""
    coach_keywords: tuple[str, ...] = ("coach", "coaching")
    # For a person with both a coaching server and an inbox named `coach`: whether the inbox takes
    # "talk to coach" and the words both have. One note never goes to both.
    coach_inbox_first: bool = False
    # The person this config is for; set per tenant.
    user_email: str = ""
    # What the linked Google account allows.
    google_scopes: tuple[str, ...] = (CALENDAR_SCOPE, TASKS_SCOPE)
    # OAuth web client people link their own Google account with, from the settings page.
    google_web_client_id: str = ""
    google_web_client_secret: str = ""
    google_redirect_uri: str = ""
    # Where a push sender on this host picks up notifications (push.py). None: none are offered.
    push_dir: Path | None = None
    # Other services a note can be handed to, by name.
    hooks: dict[str, "Hook"] = field(default_factory=dict)

    @property
    def google_linked(self) -> bool:
        return bool(
            self.google_client_id and self.google_client_secret and self.google_refresh_token
        )

    @property
    def can_link_google(self) -> bool:
        return bool(
            self.google_web_client_id and self.google_web_client_secret and self.google_redirect_uri
        )

    @property
    def can_gmail(self) -> bool:
        return self.google_linked and GMAIL_SCOPE in self.google_scopes

    @property
    def can_send_mail(self) -> bool:
        return bool(self.smtp_host) or self.can_gmail

    @property
    def mails(self) -> tuple[MailTarget, ...]:
        """Every mail target, removed ones too."""
        if self.mail_targets is not None:
            return self.mail_targets
        return (
            MailTarget("work", "", self.work_mail_to, self.work_keywords, jev=True),
            MailTarget("private", "", self.private_mail_to, self.private_keywords, jev=True),
        )

    @property
    def usable_mails(self) -> dict[str, MailTarget]:
        """Those a note can go to now, by id."""
        if not self.can_send_mail:
            return {}
        return {m.id: m for m in self.mails if m.to and not m.removed}

    @property
    def names(self) -> dict[str, str]:
        """Targets with a name of their own: the person's mail targets (removed ones too) and
        hooks the deployment labels."""
        hooks = {f"hook:{n}": h.label for n, h in self.hooks.items() if h.label}
        return hooks | {m.id: m.name for m in self.mails if m.name}

    @property
    def can_coach(self) -> bool:
        return bool(self.coach_url and self.coach_key)

    @property
    def can_calendar(self) -> bool:
        return bool(self.google_linked and self.stt_key and CALENDAR_SCOPE in self.google_scopes)

    @property
    def can_tasks(self) -> bool:
        return bool(self.google_linked and self.stt_key and TASKS_SCOPE in self.google_scopes)

    @classmethod
    def from_env(cls) -> "Config":
        from .hooks import parse as parse_hooks
        from .route import parse_inboxes

        env = os.environ
        header = env.get("NOTES_USER_HEADER", "").strip()
        owner = env.get("NOTES_OWNER_EMAIL", "").strip().lower()
        return cls(
            data_dir=Path(env.get("NOTES_DATA_DIR", "/data")),
            upload_token=env.get("NOTES_UPLOAD_TOKEN", "") if header else env["NOTES_UPLOAD_TOKEN"],
            proxy_secret=env["NOTES_PROXY_SECRET"],
            proxy_header=env.get("NOTES_PROXY_HEADER", "X-Notes-Proxy-Secret"),
            public_upload_url=env.get("NOTES_PUBLIC_UPLOAD_URL", ""),
            public_static_url=env.get("NOTES_PUBLIC_STATIC_URL", "").rstrip("/"),
            app_name=env.get("NOTES_APP_NAME", "").strip() or "Voice notes",
            page_url=env.get("NOTES_PAGE_URL", "/"),
            stt_url=env.get("NOTES_STT_URL", "https://api.scaleway.ai/v1").rstrip("/"),
            stt_key=env.get("NOTES_STT_KEY", ""),
            stt_model=env.get("NOTES_STT_MODEL", "whisper-large-v3"),
            stt_language=env.get("NOTES_STT_LANGUAGE", "de"),
            timezone=env.get("NOTES_TIMEZONE", "Europe/Berlin"),
            smtp_host=env.get("NOTES_SMTP_HOST", ""),
            smtp_port=int(env.get("NOTES_SMTP_PORT", "587")),
            smtp_user=env.get("NOTES_SMTP_USER", ""),
            smtp_password=env.get("NOTES_SMTP_PASSWORD", ""),
            work_mail_to=env.get("NOTES_WORK_MAIL_TO", ""),
            work_keywords=words(env.get("NOTES_WORK_KEYWORDS", "arbeit,work")),
            private_mail_to=env.get("NOTES_PRIVATE_MAIL_TO", ""),
            private_keywords=words(env.get("NOTES_PRIVATE_KEYWORDS", "privat,private")),
            google_client_id=env.get("NOTES_GOOGLE_CLIENT_ID", ""),
            google_client_secret=env.get("NOTES_GOOGLE_CLIENT_SECRET", ""),
            google_refresh_token=env.get("NOTES_GOOGLE_REFRESH_TOKEN", ""),
            google_calendar_id=env.get("NOTES_GOOGLE_CALENDAR_ID", "") or "primary",
            google_tasklist=env.get("NOTES_GOOGLE_TASKLIST", "") or "@default",
            calendar_keywords=words(env.get("NOTES_CALENDAR_KEYWORDS", "termin,kalender")),
            task_keywords=words(env.get("NOTES_TASK_KEYWORDS", "aufgabe,todo,to-do")),
            extract_model=env.get("NOTES_EXTRACT_MODEL", "")
            or "mistral-small-3.2-24b-instruct-2506",
            inbox_dir=Path(env["NOTES_INBOX_DIR"]) if env.get("NOTES_INBOX_DIR") else None,
            inboxes=parse_inboxes(env.get("NOTES_INBOXES", "")),
            jev_url=env.get("NOTES_JEV_URL", "https://api.typesafe.ai/v1").rstrip("/"),
            jev_key=env.get("NOTES_JEV_KEY", ""),
            jev_model=env.get("NOTES_JEV_MODEL", "jev-latest"),
            jev_send_min=float(env.get("NOTES_JEV_SEND_MIN", "0") or 0),
            user_header=header,
            owner_email=owner,
            inbox_users=words(env.get("NOTES_INBOX_USERS", "") or owner),
            google_web_client_id=env.get("NOTES_GOOGLE_WEB_CLIENT_ID", ""),
            google_web_client_secret=env.get("NOTES_GOOGLE_WEB_CLIENT_SECRET", ""),
            google_redirect_uri=env.get("NOTES_GOOGLE_REDIRECT_URI", ""),
            push_dir=Path(env["NOTES_PUSH_DIR"]) if env.get("NOTES_PUSH_DIR") else None,
            coach_url=env.get("NOTES_COACH_URL", "").strip(),
            coach_keywords=words(env.get("NOTES_COACH_KEYWORDS", "coach,coaching")),
            hooks=parse_hooks(env.get("NOTES_HOOKS", ""), dict(env)),
        )


def words(spec: str) -> tuple[str, ...]:
    return tuple(k.strip().lower() for k in spec.split(",") if k.strip())
