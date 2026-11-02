"""Transcription through an OpenAI-compatible /audio/transcriptions endpoint (Scaleway by default).

One worker thread drains the notes waiting for a transcript, so uploads never wait on it, and a
restart picks up whatever was left.
"""

import logging
import queue
import threading

import httpx

from .config import Config
from .store import FORMATS, Store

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
    def __init__(self, cfg: Config, store: Store, fn=transcribe):
        self._cfg = cfg
        self._store = store
        self._fn = fn
        self._queue: queue.Queue[str] = queue.Queue()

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
        note = self._store.get(note_id)
        if note is None:
            return
        if not self._cfg.stt_key:
            self._store.mark_failed(note_id, "no transcription key configured")
            return
        try:
            text = self._fn(self._cfg, self._store.audio_path(note_id).read_bytes(), note.fmt)
        except Exception as e:  # any failure leaves the audio and shows a retry button
            log.warning("transcription of %s failed: %s", note_id, e)
            self._store.mark_failed(note_id, _short(e))
            return
        self._store.set_transcript(note_id, text)


def _short(e: Exception) -> str:
    """One line for the page: the HTTP status and the start of the API's answer."""
    if isinstance(e, httpx.HTTPStatusError):
        return f"HTTP {e.response.status_code}: {e.response.text.strip()[:160]}"
    return str(e).splitlines()[0][:200] if str(e) else type(e).__name__
