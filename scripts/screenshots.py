# /// script
# requires-python = ">=3.13"
# dependencies = ["playwright", "voice-notes"]
#
# [tool.uv.sources]
# voice-notes = { path = "..", editable = true }
# ///
"""Take the README's screenshots of the page with made-up notes: `just screenshots`.

Needs Google Chrome. Run it after every change that alters one of these pages.
"""

import tempfile
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

import uvicorn
from playwright.sync_api import sync_playwright

from voice_notes.app import create_app
from voice_notes.config import Config
from voice_notes.store import Store
from voice_notes.transcribe import Worker

OUT = Path(__file__).resolve().parents[1] / "docs" / "screenshots"
PORT = 18792


def at(days: int, hour: int, minute: int) -> int:
    day = datetime.now() - timedelta(days=days)
    return int(day.replace(hour=hour, minute=minute, second=0).timestamp())


def config(tmp: Path) -> Config:
    for space in ("projects", "garden"):
        (tmp / "inbox" / space).mkdir(parents=True)
    return Config(
        data_dir=tmp,
        upload_token="made-up-token",
        proxy_secret="demo",
        proxy_header="X-Notes-Proxy-Secret",
        public_upload_url="https://notes.example.com/api/notes",
        public_static_url="",
        page_url="/",
        stt_url="http://127.0.0.1:9",
        stt_key="k",
        stt_model="m",
        stt_language="en",
        timezone="Europe/Berlin",
        smtp_host="smtp.example.com",
        smtp_user="alex@example.com",
        work_mail_to="alex@work.example.com",
        private_mail_to="alex@example.com",
        google_client_id="id",
        google_client_secret="s",
        google_refresh_token="r",
        calendar_keywords=("appointment", "calendar"),
        task_keywords=("task", "todo"),
        inbox_dir=tmp / "inbox",
        inboxes={"projects": ("project",), "garden": ("garden",)},
        coach_url="https://coaching.example.com/capture",
        coach_key="k",
        jev_key="k",
    )


def fill(store: Store) -> None:
    def note(nid: str, when: int, seconds: int, text: str) -> None:
        store.put_part(nid, 0, 1, when, seconds, b"made up")
        store.set_transcript(nid, text)

    note("n1", at(0, 7, 36), 14, "Idea for the shed: the long shelf goes under the window.")
    store.set_jev("n1", "inbox:projects", 0.87)
    note("n2", at(0, 8, 5), 9, "Appointment: dentist on Friday at ten.")
    store.set_created("n2", "calendar", at(0, 8, 5), "Dentist", "Fri 10:00", "https://example.com")
    store.set_category("n2", "calendar")
    note("a1", at(1, 18, 20), 12, "Coach: legs heavy after the long run, slept six hours.")
    store.set_created("a1", "coach", at(1, 18, 21))
    note("a2", at(2, 12, 2), 8, "Work: send Kim the numbers before the meeting.")
    store.set_mailed("a2", at(2, 12, 3))
    note("a3", at(3, 9, 47), 5, "Task: order new running shoes.")
    store.set_created("a3", "task", at(3, 9, 48), "Order new running shoes")
    note("a4", at(5, 17, 15), 11, "Garden: the tomatoes need higher sticks.")
    store.set_filed("a4", "garden", at(5, 17, 16))
    for nid, category in (("a1", "coach"), ("a2", "work"), ("a3", "task"), ("a4", "inbox:garden")):
        store.set_category(nid, category)
        store.archive(nid, "keyword")


def main() -> None:
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as p:
        cfg = config(Path(tmp))
        store = Store(cfg.data_dir)
        fill(store)
        worker = Worker(cfg, store, fn=lambda *_: "")
        worker.start = lambda: None
        app = create_app(cfg, store, worker)
        server = uvicorn.Server(uvicorn.Config(app, port=PORT, log_level="warning"))
        thread = threading.Thread(target=server.run)
        thread.start()
        try:
            while not server.started:
                time.sleep(0.05)
            chrome = p.chromium.launch(channel="chrome")
            for path, name, scheme in (
                ("/", "notes-page", "dark"),
                ("/archive", "archive", "dark"),
                ("/settings", "settings", "light"),
            ):
                page = chrome.new_page(
                    viewport={"width": 405, "height": 860},
                    device_scale_factor=2,
                    color_scheme=scheme,
                    locale="en-GB",
                    extra_http_headers={cfg.proxy_header: cfg.proxy_secret},
                )
                page.goto(f"http://127.0.0.1:{PORT}{path}", wait_until="networkidle")
                if name == "settings":  # its most telling part is further down
                    page.get_by_role("heading", name="Sending notes on").evaluate(
                        "h => h.scrollIntoView()"
                    )
                page.screenshot(path=OUT / f"{name}.png")
                print(name)
            chrome.close()
        finally:
            server.should_exit = True
            thread.join()


if __name__ == "__main__":
    main()
