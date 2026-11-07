"""Turn a transcript into a calendar event or a task: one JSON call to a chat model.

Scaleway's Generative APIs speak the OpenAI chat format, under the same key as the
transcription. The model answers JSON only; everything it returns is checked here, and a
calendar note whose start cannot be resolved is refused rather than guessed.
"""

import json
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import httpx

from .config import Config

CALENDAR, TASK = "calendar", "task"

PROMPTS = {
    CALENDAR: (
        "Du bekommst die Abschrift einer Sprachnotiz und den Zeitpunkt der Aufnahme. Lies daraus "
        "einen Kalendertermin. Antworte nur mit JSON: "
        '{"title": kurzer Titel ohne Datum, "start": "YYYY-MM-DDTHH:MM" Ortszeit oder '
        '"YYYY-MM-DD" bei ganztägig oder null, "duration_min": Zahl oder null, '
        '"all_day": true/false}. Relative Angaben ("morgen", "Freitag", "in zwei Wochen") '
        "rechnest du vom Aufnahmezeitpunkt aus und nimmst das Datum aus der Kalendertabelle; "
        '"Dienstag" oder "nächsten Dienstag" ist der erste Dienstag nach heute. '
        "Ohne erkennbares Datum ist start null. Erfinde nichts, was nicht im Text steht."
    ),
    TASK: (
        "Du bekommst die Abschrift einer Sprachnotiz und den Zeitpunkt der Aufnahme. Lies daraus "
        "eine Aufgabe. Antworte nur mit JSON: "
        '{"title": kurzer Titel als Aufgabe, "due": "YYYY-MM-DD" oder null, '
        '"notes": weitere Details oder ""}. Relative Angaben rechnest du vom Aufnahmezeitpunkt '
        "aus und nimmst das Datum aus der Kalendertabelle. Erfinde nichts: due nur, wenn der Text "
        "ein Datum oder eine Frist nennt, sonst null; notes nur mit Details, die im Text stehen "
        'und nicht schon im Titel, sonst "".'
    ),
}


WEEKDAYS = ("Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag")


def calendar_table(recorded: datetime, days: int = 21) -> str:
    """The next weeks with their German weekdays: models get weekday arithmetic wrong."""
    lines = []
    for i in range(days):
        d = recorded.date() + timedelta(days=i)
        tag = " (heute)" if i == 0 else " (morgen)" if i == 1 else ""
        lines.append(f"{WEEKDAYS[d.weekday()]} {d:%Y-%m-%d}{tag}")
    return "\n".join(lines)


class ExtractError(ValueError):
    """The model's answer was unusable; the message goes on the note."""


@dataclass(frozen=True)
class Event:
    title: str
    start: datetime | date  # a date for all-day events
    end: datetime | date


@dataclass(frozen=True)
class Task:
    title: str
    due: date | None
    notes: str


def ask(cfg: Config, kind: str, text: str, recorded: datetime) -> dict:
    """The model's raw JSON answer for one note."""
    r = httpx.post(
        f"{cfg.stt_url}/chat/completions",
        headers={"Authorization": f"Bearer {cfg.stt_key}"},
        json={
            "model": cfg.extract_model,
            "temperature": 0,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": PROMPTS[kind]},
                {
                    "role": "user",
                    "content": (
                        f"Aufgenommen: {WEEKDAYS[recorded.weekday()]}, "
                        f"{recorded:%Y-%m-%d %H:%M}\n\nKalendertabelle:\n"
                        f"{calendar_table(recorded)}\n\nNotiz:\n{text}"
                    ),
                },
            ],
        },
        timeout=60,
    )
    r.raise_for_status()
    content = r.json()["choices"][0]["message"]["content"]
    try:
        data = json.loads(content)
    except json.JSONDecodeError as e:
        raise ExtractError(f"model answered no JSON: {content[:80]}") from e
    if not isinstance(data, dict):
        raise ExtractError("model answered no JSON object")
    return data


def _title(data: dict) -> str:
    title = data.get("title")
    if not isinstance(title, str) or not title.strip():
        raise ExtractError("no title found")
    return " ".join(title.split())[:200]


def parse_event(data: dict, tz: ZoneInfo, default_min: int = 60) -> Event:
    title = _title(data)
    start = data.get("start")
    if not isinstance(start, str) or not start.strip():
        raise ExtractError("no time found")
    all_day = data.get("all_day") is True or len(start.strip()) == 10
    try:
        if all_day:
            day = date.fromisoformat(start.strip()[:10])
            return Event(title, day, day + timedelta(days=1))
        begin = datetime.fromisoformat(start.strip())
    except ValueError as e:
        raise ExtractError(f"no time found ({start[:40]})") from e
    begin = begin.replace(tzinfo=tz) if begin.tzinfo is None else begin.astimezone(tz)
    minutes = data.get("duration_min")
    if not isinstance(minutes, int | float) or isinstance(minutes, bool) or not 0 < minutes <= 1440:
        minutes = default_min
    return Event(title, begin, begin + timedelta(minutes=int(minutes)))


# "Dienstag", "nächsten Dienstag", "am Dienstag" mean the first Tuesday after the recording day;
# phrases that push it further out leave the model's date alone.
_FURTHER = re.compile(r"übernächst|nächste[nr]? woche|in \w+ wochen|kommende[nr]? woche", re.I)


def snap_weekday(ev: Event, text: str, recorded: datetime) -> Event:
    """Move an event the model put on a later occurrence of a named weekday to the first one."""
    if isinstance(ev.start, datetime):
        day = ev.start.date()
    else:
        day = ev.start
    named = [i for i, w in enumerate(WEEKDAYS) if re.search(rf"\b{w}\b", text, re.I)]
    if len(named) != 1 or day.weekday() != named[0] or _FURTHER.search(text):
        return ev
    first = recorded.date() + timedelta(days=(named[0] - recorded.weekday() - 1) % 7 + 1)
    shift = first - day
    if shift.days >= 0 or shift.days % 7:
        return ev
    return Event(ev.title, ev.start + shift, ev.end + shift)


def parse_task(data: dict) -> Task:
    title = _title(data)
    due = data.get("due")
    day = None
    if isinstance(due, str) and due.strip():
        try:
            day = date.fromisoformat(due.strip()[:10])
        except ValueError as e:
            raise ExtractError(f"due date unreadable ({due[:40]})") from e
    notes = data.get("notes")
    return Task(title, day, notes.strip() if isinstance(notes, str) else "")
