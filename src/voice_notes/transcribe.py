"""Transcription through an OpenAI-compatible /audio/transcriptions endpoint (Scaleway by default).

One worker thread drains the notes waiting for a transcript, so uploads never wait on it, and a
restart picks up whatever was left.
"""

import logging
import queue
import threading
import time
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime
from zoneinfo import ZoneInfo

import httpx

from . import extract, hooks, inbox, jev, mail, route
from .config import Config
from .google import Google
from .store import FORMATS, Note, Store

log = logging.getLogger(__name__)


def transcribe(cfg: Config, audio: bytes, fmt: str = "ogg") -> str:
    data = {"model": cfg.stt_model, "response_format": "json"}
    if cfg.stt_language:
        data["language"] = cfg.stt_language
    r = httpx.post(
        f"{cfg.stt_url}/audio/transcriptions",
        headers={"Authorization": f"Bearer {cfg.stt_key}"},
        data=data,
        files={"file": (f"note.{fmt}", audio, FORMATS[fmt])},
        timeout=120,
    )
    r.raise_for_status()
    return r.json()["text"].strip()


class Worker:
    def __init__(
        self,
        cfg: Config,
        store: Store,
        fn=transcribe,
        send=mail.send,
        ask=jev.suggest,
        read=extract.ask,
        google: Google | None = None,
        post=hooks.post,
    ):
        self._cfg = cfg
        self._store = store
        self._fn = fn
        self._send = send
        self._ask = ask
        self._read = read
        self._google = google or Google(cfg)
        self._post = post
        self._queue: queue.Queue[str] = queue.Queue()
        # Told once what became of a note that came in: the note, its target and whether it went.
        self.tell: Callable[[Note, str, bool], None] | None = None

    def configure(self, cfg: Config) -> None:
        """Take over changed settings; the next note uses them."""
        self._cfg = cfg
        self._google = Google(cfg)

    def start(self) -> None:
        for note_id in self._store.pending_transcription():
            self._queue.put(note_id)
        threading.Thread(target=self._run, daemon=True, name="transcribe").start()

    def enqueue(self, note_id: str) -> None:
        self._queue.put(note_id)

    def _run(self) -> None:
        while True:
            self.process(self._queue.get())

    def process(self, note_id: str) -> None:
        outcome = self._process(note_id)
        note = self._store.get(note_id)
        if outcome is None or note is None or self.tell is None:
            return
        try:
            self.tell(note, *outcome)
        except Exception as e:  # the note is where it belongs, with or without a message
            log.warning("telling about %s failed: %s", note_id, e)

    def _process(self, note_id: str) -> tuple[str, bool] | None:
        """Transcribe the note and send it where it belongs. Answers its target ("" for none) and
        whether it went there; None when there is nothing new to tell."""
        note = self._store.get(note_id)
        if note is None:
            return None
        if not self._cfg.stt_key:
            self._store.mark_failed(note_id, "no transcription key configured")
            return "", False
        try:
            text = self._fn(self._cfg, self._store.audio_path(note_id).read_bytes(), note.fmt)
        except Exception as e:  # any failure leaves the audio and shows a retry button
            log.warning("transcription of %s failed: %s", note_id, e)
            self._store.mark_failed(note_id, _short(e))
            return "", False
        self._store.set_transcript(note_id, text)
        jev_pick = self.suggest(note_id, text)
        # Sent on its own once; a later "transcribe again" does not send it a second time.
        if note.mailed_at or note.filed_at or note.created_at or note.archived_at:
            return None
        routes = self.routes()
        # Addressed by the watch app at upload (or picked on the page before the transcript
        # came back): the coach or that inbox wins over keywords.
        addressed = note.category == route.COACH or note.category.startswith("inbox:")
        if addressed and note.category in {r.target for r in routes}:
            return note.category, self.send(note_id, note.category, "watch")
        hit = route.match(text, routes)
        if hit:
            return hit[0].target, self.send(note_id, hit[0].target, "keyword")
        if jev_pick is None:
            return "", False
        if not note.category:
            self._store.set_category(note_id, jev_pick.target)
        sendable = jev_pick.target in {r.target for r in routes}
        mails = self._cfg.usable_mails
        if jev_pick.target in mails and not mails[jev_pick.target].jev:
            sendable = False
        if sendable and 0 < self._cfg.jev_send_min <= jev_pick.confidence:
            return jev_pick.target, self.send(note_id, jev_pick.target, "jev")
        return "", False

    def suggest(self, note_id: str, text: str) -> jev.Suggestion | None:
        """Ask Jev where the note would go and store the answer; the caller decides on sending."""
        if not self._cfg.jev_key or not text:
            return None
        try:
            options = self.categories()
            # Two coaches would split Jev's confidence; only the chosen one is asked about.
            if inbox.coaches(self._cfg):
                first = self._cfg.coach_inbox_first
                options.pop(route.COACH if first else route.COACH_INBOX, None)
            s = self._ask(self._cfg, text, options)
        except Exception as e:  # a suggestion is optional; the note is done either way
            log.warning("asking Jev about %s failed: %s", note_id, e)
            self._store.set_jev(note_id, "", 0.0, _short(e))
            return None
        log.info("Jev suggests %s for %s (%.2f)", s.target, note_id, s.confidence)
        self._store.set_jev(note_id, s.target, s.confidence)
        return s

    def categories(self) -> dict[str, str]:
        """Every category a note can carry: the targets Jev chooses from."""
        return jev.criteria(self.routes(), {m.id for m in self._cfg.mails if m.removed})

    def routes(self) -> tuple[route.Route, ...]:
        """Where notes can go, in the order that decides between equal keywords: mails first."""
        out = [
            route.Route(m.id, m.keywords, strict=m.id.startswith(route.MAIL), name=m.name)
            for m in self._cfg.usable_mails.values()
        ]
        if self._cfg.can_calendar:
            out.append(route.Route(route.CALENDAR, self._cfg.calendar_keywords))
        if self._cfg.can_tasks:
            out.append(route.Route(route.TASK, self._cfg.task_keywords))
        out += [
            route.Route(route.HOOK + n, h.keywords, h.money_keywords, name=h.label)
            for n, h in self._cfg.hooks.items()
        ]
        inboxes = [
            route.Route(f"inbox:{s}", self._cfg.inboxes[s]) for s in inbox.available(self._cfg)
        ]
        # The journal and the inbox named coach may share words: the person's choice comes first.
        journal = [route.Route(route.COACH, self._cfg.coach_keywords)] * self._cfg.can_coach
        out += inboxes + journal if self._cfg.coach_inbox_first else journal + inboxes
        return tuple(out)

    def send(self, note_id: str, target: str, via: str = "page") -> bool:
        """Send the note on; once it went, it carries the target as its category and is archived."""
        space = target.removeprefix("inbox:")
        if target in self._cfg.usable_mails:
            ok = self.mail(note_id, target)
        elif (target == route.CALENDAR and self._cfg.can_calendar) or (
            target == route.TASK and self._cfg.can_tasks
        ):
            ok = self.create(note_id, target)
        elif target.startswith("inbox:") and space in inbox.available(self._cfg):
            ok = self.file(note_id, space)
        elif target.startswith(route.HOOK) and target.removeprefix(route.HOOK) in self._cfg.hooks:
            ok = self.hand_over(note_id, target)
        elif target == route.COACH and self._cfg.can_coach:
            ok = self.hand_over(note_id, target)
        else:
            return False
        if ok:
            self._store.set_category(note_id, target)
            self._store.archive(note_id, via)
        return ok

    def file(self, note_id: str, space: str) -> bool:
        """File the note into a space's inbox now; the outcome is recorded on the note."""
        note = self._store.get(note_id)
        if note is None:
            return False
        try:
            inbox.file(self._cfg, note, space)
        except Exception as e:
            log.warning("filing %s to %s failed: %s", note_id, space, e)
            self._store.set_filed(note_id, space, 0, _short(e))
            return False
        log.info("filed %s to the %s inbox", note_id, space)
        self._store.set_filed(note_id, space, int(time.time()))
        return True

    def create(self, note_id: str, kind: str) -> bool:
        """Read the event or task out of the transcript and create it in Google."""
        note = self._store.get(note_id)
        if note is None or not note.transcript:
            return False
        tz = ZoneInfo(self._cfg.timezone)
        recorded = datetime.fromtimestamp(note.recorded_at or note.received_at, tz)
        context = f"{note.transcript}\n\n(Sprachnotiz vom {recorded:%d.%m.%Y %H:%M})"
        try:
            data = self._read(self._cfg, kind, note.transcript, recorded)
            if kind == route.CALENDAR:
                ev = extract.snap_weekday(extract.parse_event(data, tz), note.transcript, recorded)
                made = self._google.add_event(ev, context)
            else:
                made = self._google.add_task(extract.parse_task(data), context)
        except Exception as e:  # the page shows why and offers the target again
            log.warning("creating a %s from %s failed: %s", kind, note_id, e)
            self._store.set_created(note_id, kind, 0, error=_short(e))
            return False
        log.info("created a %s from %s", kind, note_id)
        self._store.set_created(note_id, kind, int(time.time()), made.title, made.when, made.link)
        return True

    def hand_over(self, note_id: str, target: str) -> bool:
        """Hand the note to another service; its answer is shown like a created entry."""
        note = self._store.get(note_id)
        if note is None or not note.transcript:
            return False
        try:
            made = self._post(self._cfg, target.removeprefix(route.HOOK), note)
        except Exception as e:
            log.warning("handing %s to %s failed: %s", note_id, target, e)
            self._store.set_created(note_id, target, 0, error=_short(e))
            return False
        log.info("handed %s to %s", note_id, target)
        self._store.set_created(note_id, target, int(time.time()), made.title, "", made.link)
        return True

    def mail(self, note_id: str, target: str = route.WORK) -> bool:
        """Mail the note to one of the person's targets now; the outcome is recorded on it."""
        note = self._store.get(note_id)
        to = self._cfg.usable_mails.get(target)
        if note is None or to is None:
            return False
        if self._store.mailed_since(int(time.time()) - 86400) >= mail.DAILY:
            log.warning("mailing %s (%s) refused: daily limit", note_id, target)
            self._store.set_mailed(note_id, 0, mail.LIMIT)
            return False
        # Every mail is the work mail with the target's recipient and keywords.
        cfg = replace(self._cfg, work_mail_to=to.to, work_keywords=to.keywords)
        try:
            self._send(cfg, note, self._store.audio_path(note_id))
        except Exception as e:  # the page shows the error and offers the button again
            log.warning("mailing %s (%s) failed: %s", note_id, target, e)
            self._store.set_mailed(note_id, 0, _short(e))
            return False
        log.info("mailed %s (%s)", note_id, target)
        self._store.set_mailed(note_id, int(time.time()), to=target)
        return True


def _short(e: Exception) -> str:
    """One line for the page: the HTTP status and the start of the API's answer."""
    if isinstance(e, httpx.HTTPStatusError):
        return f"HTTP {e.response.status_code}: {e.response.text.strip()[:160]}"
    return str(e).splitlines()[0][:200] if str(e) else type(e).__name__
