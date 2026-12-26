"""Create Google Calendar events and Google Tasks with one account's refresh token.

The token comes from a one-time installed-app sign-in (scopes calendar.events and tasks). An
access token lives about an hour; it is cached here and exchanged again shortly before expiry.
"""

import threading
import time
from dataclasses import dataclass
from datetime import date, datetime

import httpx

from .config import Config
from .extract import Event, Task

TOKEN_URL = "https://oauth2.googleapis.com/token"
CALENDAR_URL = "https://www.googleapis.com/calendar/v3/calendars/{cal}/events"
GMAIL_URL = "https://gmail.googleapis.com/upload/gmail/v1/users/me/messages/send?uploadType=media"
TASKS_URL = "https://tasks.googleapis.com/tasks/v1/lists/{tasklist}/tasks"


@dataclass(frozen=True)
class Created:
    title: str
    when: str  # what the page shows: "Sat 08.11. 10:00", "Sat 08.11." or ""
    link: str


class Google:
    def __init__(self, cfg: Config):
        self._cfg = cfg
        self._lock = threading.Lock()
        self._token = ""
        self._expires = 0.0

    def token(self) -> str:
        with self._lock:
            if self._token and time.time() < self._expires - 60:
                return self._token
            r = httpx.post(
                TOKEN_URL,
                data={
                    "client_id": self._cfg.google_client_id,
                    "client_secret": self._cfg.google_client_secret,
                    "refresh_token": self._cfg.google_refresh_token,
                    "grant_type": "refresh_token",
                },
                timeout=30,
            )
            r.raise_for_status()
            body = r.json()
            self._token = body["access_token"]
            self._expires = time.time() + float(body.get("expires_in", 3600))
            return self._token

    def _post(self, url: str, payload: dict) -> dict:
        r = httpx.post(
            url, headers={"Authorization": f"Bearer {self.token()}"}, json=payload, timeout=30
        )
        r.raise_for_status()
        return r.json()

    def send_mail(self, message: bytes) -> None:
        """Send a finished RFC 822 message from the account's own Gmail."""
        r = httpx.post(
            GMAIL_URL,
            headers={"Authorization": f"Bearer {self.token()}", "Content-Type": "message/rfc822"},
            content=message,
            timeout=60,
        )
        r.raise_for_status()

    def add_event(self, ev: Event, description: str) -> Created:
        tz = self._cfg.timezone
        if isinstance(ev.start, datetime):
            start = {"dateTime": ev.start.isoformat(), "timeZone": tz}
            end = {"dateTime": ev.end.isoformat(), "timeZone": tz}
            when = f"{ev.start:%a %d.%m. %H:%M}"
        else:
            start, end = {"date": ev.start.isoformat()}, {"date": ev.end.isoformat()}
            when = f"{ev.start:%a %d.%m.}"
        body = self._post(
            CALENDAR_URL.format(cal=self._cfg.google_calendar_id),
            {"summary": ev.title, "description": description, "start": start, "end": end},
        )
        return Created(ev.title, when, body.get("htmlLink", ""))

    def add_task(self, task: Task, notes: str) -> Created:
        payload: dict = {"title": task.title, "notes": notes}
        when = ""
        if isinstance(task.due, date):
            # Tasks keeps only the date part of `due`, but wants an RFC 3339 timestamp.
            payload["due"] = f"{task.due.isoformat()}T00:00:00.000Z"
            when = f"{task.due:%a %d.%m.}"
        body = self._post(TASKS_URL.format(tasklist=self._cfg.google_tasklist), payload)
        return Created(task.title, when, body.get("webViewLink", ""))
