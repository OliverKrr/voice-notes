"""HTTP routes: the watch's upload API (bearer token) and the web page (behind the proxy).

The page is served through an authenticating reverse proxy that adds a secret header and maps it
under a path prefix. Its links are root-absolute; the proxy moves them onto the prefix.
"""

import hmac
import logging
import re
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from fastapi import Depends, FastAPI, Form, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse

from . import pages
from .config import Config
from .store import FORMATS, NOTE_ID, Store, StoreError
from .transcribe import Worker

# A space name a watch may address a note to (?target=coach), as NOTES_INBOXES spells them.
TARGET = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")


def create_app(cfg: Config, store: Store | None = None, worker: Worker | None = None) -> FastAPI:
    store = store or Store(cfg.data_dir)
    worker = worker or Worker(cfg, store)
    tz = ZoneInfo(cfg.timezone)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        worker.start()
        yield

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.state.cfg = cfg

    def require_token(request: Request) -> None:
        got = request.headers.get("authorization", "")
        if not hmac.compare_digest(got.encode(), f"Bearer {cfg.upload_token}".encode()):
            raise HTTPException(401, "bad token")

    def require_proxy(request: Request) -> None:
        got = request.headers.get(cfg.proxy_header, "")
        if not hmac.compare_digest(got.encode(), cfg.proxy_secret.encode()):
            raise HTTPException(403, "forbidden")

    def note_or_404(note_id: str):
        note = store.get(note_id) if NOTE_ID.match(note_id) else None
        if note is None:
            raise HTTPException(404, "no such note")
        return note

    @app.get("/health")
    def health() -> dict:
        return {"ok": True}

    # ---- install as an app (public: Chrome fetches these without the login cookie) ----

    static = Path(__file__).parent / "static"

    @app.get("/static/manifest.webmanifest")
    def manifest() -> JSONResponse:
        icons = [
            {
                "src": f"{cfg.public_static_url}/icon-{n}.png",
                "sizes": f"{n}x{n}",
                "type": "image/png",
                "purpose": "any maskable",
            }
            for n in (192, 512)
        ]
        return JSONResponse(
            {
                "name": "Voice notes",
                "short_name": "Voice notes",
                "start_url": cfg.page_url,
                "scope": cfg.page_url,
                "display": "standalone",
                "background_color": "#121212",
                "theme_color": "#121212",
                "icons": icons,
            },
            media_type="application/manifest+json",
        )

    @app.get("/static/{name}")
    def static_file(name: str) -> FileResponse:
        if name not in ("icon-192.png", "icon-512.png"):
            raise HTTPException(404, "not found")
        return FileResponse(
            static / name,
            media_type="image/png",
            headers={"Cache-Control": "public, max-age=86400"},
        )

    # ---- watch API ----

    async def receive_part(
        note_id: str,
        n: int,
        request: Request,
        total: int,
        recorded: int,
        duration: int,
        fmt: str,
        target: str = "",
    ) -> JSONResponse:
        body = await request.body()
        try:
            res = store.put_part(note_id, n, total, recorded, duration, body, fmt)
        except StoreError as e:
            raise HTTPException(400, str(e)) from e
        # A watch app that knows where the note goes ("talk to coach") says so up front; the
        # worker files it there instead of waiting for a spoken keyword (Worker.process).
        if TARGET.fullmatch(target):
            note = store.get(note_id)
            if note is not None and not note.category:
                store.set_category(note_id, f"inbox:{target}")
        if res.joined:
            worker.enqueue(note_id)
        logging.info("note %s part %d/%d (%d B)", note_id, n + 1, total, len(body))
        return JSONResponse(
            {"id": note_id, "received": res.received, "total": res.total, "complete": res.complete}
        )

    @app.post("/api/notes/{note_id}/parts/{n}", dependencies=[Depends(require_token)])
    async def put_part(
        note_id: str,
        n: int,
        request: Request,
        total: int,
        recorded: int = 0,
        duration: int = 0,
        fmt: str = "ogg",
        target: str = "",
    ) -> JSONResponse:
        return await receive_part(note_id, n, request, total, recorded, duration, fmt, target)

    @app.get("/api/notes", dependencies=[Depends(require_token)])
    def list_notes(since: int = 0) -> list[dict]:
        return [
            {
                "id": n.id,
                "recorded_at": n.recorded_at,
                "duration_s": n.duration_s,
                "status": n.status,
                "transcript": n.transcript,
                "jev_target": n.jev_target,
                "jev_confidence": n.jev_confidence,
                "category": n.category,
                "archived_at": n.archived_at,
                "sent_via": n.sent_via,
                "created_kind": n.created_kind,
                "created_at": n.created_at,
                "created_title": n.created_title,
                "created_when": n.created_when,
                "created_link": n.created_link,
                "create_error": n.create_error,
            }
            for n in store.list(since)
        ]

    # ---- web page ----

    def when(ts: int) -> str:
        return datetime.fromtimestamp(ts, tz).strftime("%a %d.%m.%Y %H:%M")

    def choices() -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
        targets = [(r.target, pages.label(r.target)) for r in worker.routes()]
        categories = [(c, pages.label(c)) for c in worker.categories()]
        return targets, categories

    @app.get("/", response_class=HTMLResponse, dependencies=[Depends(require_proxy)])
    def index() -> str:
        targets, categories = choices()
        archived = len(store.list(archived=True))
        return pages.index(
            store.list(archived=False), when, cfg.public_static_url, targets, categories, archived
        )

    @app.get("/archive", response_class=HTMLResponse, dependencies=[Depends(require_proxy)])
    def archive_page(category: str | None = None) -> str:
        targets, categories = choices()
        counts: dict[str, int] = {}
        for n in store.list(archived=True):
            counts[n.category] = counts.get(n.category, 0) + 1
        notes = store.list(archived=True, category=category)
        return pages.archive(
            notes, counts, category, when, cfg.public_static_url, targets, categories
        )

    @app.get("/settings", response_class=HTMLResponse, dependencies=[Depends(require_proxy)])
    def settings() -> str:
        return pages.settings(cfg.public_upload_url, cfg.upload_token, cfg.public_static_url)

    # The page's own recorder (behind the proxy's login) uploads through the same part logic.
    @app.post("/notes/{note_id}/parts/{n}", dependencies=[Depends(require_proxy)])
    async def put_part_from_page(
        note_id: str,
        n: int,
        request: Request,
        total: int,
        recorded: int = 0,
        duration: int = 0,
        fmt: str = "webm",
    ) -> JSONResponse:
        return await receive_part(note_id, n, request, total, recorded, duration, fmt)

    @app.get("/notes/{note_id}/audio", dependencies=[Depends(require_proxy)])
    def audio(note_id: str) -> FileResponse:
        note = note_or_404(note_id)
        if note.archived_at:
            raise HTTPException(404, "audio deleted when archived")
        return FileResponse(store.audio_path(note_id), media_type=FORMATS[note.fmt])

    @app.post("/notes/{note_id}/transcript", dependencies=[Depends(require_proxy)])
    def edit(note_id: str, transcript: str = Form("")) -> RedirectResponse:
        note = note_or_404(note_id)
        store.set_transcript(note_id, transcript.strip(), note.status, note.error)
        return back(note)

    def back(note) -> RedirectResponse:
        page = "/archive" if note.archived_at else "/"
        return RedirectResponse(f"{page}#{note.id}", status_code=303)

    @app.post("/notes/{note_id}/archive", dependencies=[Depends(require_proxy)])
    def archive(note_id: str) -> RedirectResponse:
        note_or_404(note_id)
        store.archive(note_id)
        return RedirectResponse("/", status_code=303)

    @app.post("/notes/{note_id}/category", dependencies=[Depends(require_proxy)])
    def category(note_id: str, category: str = Form("")) -> RedirectResponse:
        note = note_or_404(note_id)
        if category and category not in worker.categories() and category != note.category:
            raise HTTPException(404, "no such category")
        store.set_category(note_id, category)
        return back(note)

    @app.post("/notes/{note_id}/retry", dependencies=[Depends(require_proxy)])
    def retry(note_id: str) -> RedirectResponse:
        if note_or_404(note_id).archived_at:
            raise HTTPException(409, "archived notes have no audio left")
        store.retry(note_id)
        worker.enqueue(note_id)
        return RedirectResponse(f"/#{note_id}", status_code=303)

    @app.post("/notes/{note_id}/send", dependencies=[Depends(require_proxy)])
    def send(note_id: str, target: str = Form("")) -> RedirectResponse:
        note_or_404(note_id)
        if target not in {r.target for r in worker.routes()}:
            raise HTTPException(404, "no such target")
        worker.send(note_id, target)
        return back(note_or_404(note_id))

    @app.post("/notes/{note_id}/delete", dependencies=[Depends(require_proxy)])
    def delete(note_id: str) -> RedirectResponse:
        note = note_or_404(note_id)
        store.delete(note_id)
        return RedirectResponse("/archive" if note.archived_at else "/", status_code=303)

    return app
