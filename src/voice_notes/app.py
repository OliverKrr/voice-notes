"""HTTP routes: the watch's upload API (bearer token) and the web page (behind the proxy).

The page is served through an authenticating reverse proxy that adds a secret header and maps it
under a path prefix. Its links are root-absolute; the proxy moves them onto the prefix.
"""

import hmac
import logging
import re
from collections.abc import Callable
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

import httpx
from fastapi import BackgroundTasks, Depends, FastAPI, Form, HTTPException, Request
from fastapi.responses import (
    FileResponse,
    HTMLResponse,
    JSONResponse,
    RedirectResponse,
    Response,
)

from . import connect, inbox, pages, push, route
from .config import Config
from .i18n import LANG, choose, t
from .store import DONE, FAILED, FORMATS, NOTE_ID, Store, StoreError
from .tenants import SettingsError, Tenant, Tenants
from .transcribe import Worker

# A space name a watch may address a note to (?target=coach), as NOTES_INBOXES spells them.
TARGET = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")


DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
DID = {
    "archive": ("1 note archived.", "{n} notes archived."),
    "delete": ("1 note deleted.", "{n} notes deleted."),
    "send": ("1 note sent.", "{n} notes sent."),
    "unsent": ("1 note archived, not sent.", "{n} notes archived, not sent."),
    "category": (
        "Category set for 1 note. That sends nothing.",
        "Category set for {n} notes. That sends nothing.",
    ),
    "sending": ("{n} notes on their way; reload in a moment.",) * 2,
}


def create_app(
    cfg: Config,
    store: Store | None = None,
    worker: Worker | None = None,
    tenants: Tenants | None = None,
) -> FastAPI:
    if tenants is None:
        single = store is not None and worker is not None
        tenants = Tenants.single(cfg, store, worker) if single else Tenants(cfg)
    tz = ZoneInfo(cfg.timezone)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        tenants.start()
        yield

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.state.cfg = cfg

    @app.middleware("http")
    async def speak(request: Request, call_next):
        # Only the language; whether the header may be believed is from_proxy's to decide.
        email = request.headers.get(cfg.user_header, "") if cfg.user_header else ""
        saved = tenants.language(email.strip().lower())
        LANG.set(choose(saved, request.headers.get("accept-language", "")))
        return pages.switched(request) or await call_next(request)

    def from_token(request: Request) -> Tenant:
        """The person whose upload token the watch sent."""
        got = request.headers.get("authorization", "")
        me = tenants.by_token(got.removeprefix("Bearer ")) if got.startswith("Bearer ") else None
        if me is None:
            raise HTTPException(401, "bad token")
        return me

    def from_proxy(request: Request) -> Tenant:
        """The person the proxy signed in. Its secret proves the name came from the proxy."""
        got = request.headers.get(cfg.proxy_header, "")
        if not hmac.compare_digest(got.encode(), cfg.proxy_secret.encode()):
            raise HTTPException(403, "forbidden")
        email = request.headers.get(cfg.user_header, "") if cfg.user_header else ""
        try:
            return tenants.get(email.strip().lower())
        except KeyError as e:
            raise HTTPException(403, "no signed-in user") from e

    Watch = Annotated[Tenant, Depends(from_token)]
    Me = Annotated[Tenant, Depends(from_proxy)]

    def note_or_404(me: Tenant, note_id: str):
        note = me.store.get(note_id) if NOTE_ID.match(note_id) else None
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
                "name": cfg.app_name,
                "short_name": cfg.app_name,
                "start_url": cfg.page_url,
                "scope": cfg.page_url,
                "display": "standalone",
                "background_color": "#0E1726",
                "theme_color": "#0E1726",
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
        me: Tenant,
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
            res = me.store.put_part(note_id, n, total, recorded, duration, body, fmt)
        except StoreError as e:
            raise HTTPException(400, str(e)) from e
        # A watch app that knows where the note goes ("talk to coach") says so up front; the
        # worker files it there instead of waiting for a spoken keyword (Worker.process).
        if TARGET.fullmatch(target):
            note = me.store.get(note_id)
            if note is not None and not note.category:
                coach = target == "coach" and me.cfg.can_coach
                if coach and me.cfg.coach_inbox_first and inbox.coaches(me.cfg):
                    coach = False
                me.store.set_category(note_id, route.COACH if coach else f"inbox:{target}")
        if res.joined:
            me.worker.enqueue(note_id)
        logging.info("note %s part %d/%d (%d B)", note_id, n + 1, total, len(body))
        return JSONResponse(
            {"id": note_id, "received": res.received, "total": res.total, "complete": res.complete}
        )

    @app.post("/api/notes/{note_id}/parts/{n}")
    async def put_part(
        me: Watch,
        note_id: str,
        n: int,
        request: Request,
        total: int,
        recorded: int = 0,
        duration: int = 0,
        fmt: str = "ogg",
        target: str = "",
    ) -> JSONResponse:
        return await receive_part(me, note_id, n, request, total, recorded, duration, fmt, target)

    @app.get("/api/notes")
    def list_notes(me: Watch, since: int = 0) -> list[dict]:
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
            for n in me.store.list(since)
        ]

    # ---- web page ----

    def when(ts: int) -> str:
        at = datetime.fromtimestamp(ts, tz)
        return f"{t(DAYS[at.weekday()])} {at:%d.%m.%Y %H:%M}"

    def choices(me: Tenant) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
        names = me.cfg.names
        targets = [(r.target, pages.label(r.target, names)) for r in me.worker.routes()]
        categories = [(c, pages.label(c, names)) for c in me.worker.categories()]
        return targets, categories

    def outcome(done: str) -> str:
        """What the last action on several notes did, from the redirect's own parameter."""
        m = re.fullmatch(r"(archive|unsent|delete|send|sending|category)-(\d{1,4})-(\d{1,4})", done)
        if not m:
            return ""
        n, left = int(m[2]), int(m[3])
        text = t(DID[m[1]][n != 1], n=n)
        return f"{text} {t('{n} could not be, see there.', n=left)}" if left else text

    @app.get("/", response_class=HTMLResponse)
    def index(me: Me, done: str = "") -> str:
        targets, categories = choices(me)
        notes = me.store.list(archived=False)
        return pages.index(me.cfg, notes, when, targets, categories, outcome(done))

    @app.get("/archive", response_class=HTMLResponse)
    def archive_page(me: Me, category: str | None = None, done: str = "") -> str:
        targets, categories = choices(me)
        counts: dict[str, int] = {}
        for n in me.store.list(archived=True):
            counts[n.category] = counts.get(n.category, 0) + 1
        notes = me.store.list(archived=True, category=category)
        said = outcome(done)
        return pages.archive(me.cfg, notes, counts, category, when, targets, categories, said)

    def send_all(me: Tenant, ids: list[str], target: str) -> None:
        for note_id in ids:
            me.worker.send(note_id, target)

    @app.post("/notes/bulk")
    def bulk(
        me: Me,
        later: BackgroundTasks,
        action: Annotated[Literal["archive", "delete", "send", "category"], Form()],
        ids: Annotated[list[str], Form(max_length=1000)],
        target: Annotated[str, Form()] = "",
        category: Annotated[str, Form()] = "",
        page: Annotated[Literal["/", "/archive"], Form()] = "/",
    ) -> RedirectResponse:
        """One action on several notes. What it cannot be done to is left alone and counted."""
        if action == "send" and target not in {r.target for r in me.worker.routes()}:
            raise HTTPException(404, "no such target")
        if action == "category" and category and category not in me.worker.categories():
            raise HTTPException(404, "no such category")
        if action == "send" and len(ids) > 3:  # each may take seconds, a proxy would give up
            known = [i for i in dict.fromkeys(ids) if NOTE_ID.match(i) and me.store.get(i)]
            later.add_task(send_all, me, known, target)
            return RedirectResponse(f"{page}?done=sending-{len(known)}-0", status_code=303)
        done = left = 0
        for note_id in dict.fromkeys(ids):
            note = me.store.get(note_id) if NOTE_ID.match(note_id) else None
            ready = note is not None and note.status in (DONE, FAILED)
            if note is None:
                ok = False
            elif action == "delete":
                me.store.delete(note_id)
                ok = True
            elif action == "category":
                me.store.set_category(note_id, category)
                ok = True
            elif action == "archive":
                ok = ready and not note.archived_at
                if ok:
                    me.store.archive(note_id)
            else:
                ok = bool(note.transcript) and me.worker.send(note_id, target)
            done, left = done + ok, left + (not ok)
        return RedirectResponse(f"{page}?done={action}-{done}-{left}", status_code=303)

    @app.get("/settings", response_class=HTMLResponse)
    def settings(me: Me, said: str = "") -> str:
        messages = {
            "saved": t("Saved."),
            "linked": t("Google is linked."),
            "unlinked": t(pages.UNLINKED),
        }
        return pages.settings(
            me.cfg, tenants.language(me.email), messages.get(said, ""), push_key=push.key(me.cfg)
        )

    @app.post("/language")
    def language(me: Me, lang: Annotated[Literal["", "de", "en"], Form()] = "") -> RedirectResponse:
        tenants.set_language(me, lang)
        return RedirectResponse("/settings", status_code=303)

    async def save(
        me: Tenant, request: Request, how: Callable[[dict[str, str]], None]
    ) -> HTMLResponse | RedirectResponse:
        form = {k: v for k, v in (await request.form()).items() if isinstance(v, str)}
        return attempt(me, lambda: how(form))

    def attempt(me: Tenant, how: Callable[[], None]) -> HTMLResponse | RedirectResponse:
        try:
            how()
        except KeyError as e:
            raise HTTPException(404, "no such target") from e
        except SettingsError as e:
            lang = tenants.language(me.email)
            return HTMLResponse(
                pages.settings(
                    me.cfg, lang, error=str(e), draft=e.draft, push_key=push.key(me.cfg)
                ),
                status_code=400,
            )
        return RedirectResponse("/settings?said=saved", status_code=303)

    @app.post("/settings", response_model=None)
    async def save_settings(me: Me, request: Request) -> HTMLResponse | RedirectResponse:
        return await save(me, request, lambda form: tenants.save_settings(me, form))

    # Mail is the only type of target people make themselves. A note in an inbox instructs an agent
    # and a hook calls another service, so which of them exist, and where they lead, comes from the
    # environment and the mounts alone, never from the page. Whom the inboxes are for
    # (NOTES_INBOX_USERS) may change an inbox's words and switch it off (/settings/inbox).
    @app.post("/settings/mail", response_model=None)
    async def save_mail(me: Me, request: Request) -> HTMLResponse | RedirectResponse:
        return await save(
            me, request, lambda form: tenants.save_mail(me, form.get("target", ""), form)
        )

    @app.post("/settings/mail/remove", response_model=None)
    async def remove_mail(me: Me, request: Request) -> HTMLResponse | RedirectResponse:
        return await save(me, request, lambda form: tenants.remove_mail(me, form.get("target", "")))

    @app.post("/settings/inbox", response_model=None)
    async def save_inbox(me: Me, request: Request) -> HTMLResponse | RedirectResponse:
        return await save(
            me, request, lambda form: tenants.save_inbox(me, form.get("space", ""), form)
        )

    # The address is the environment's (NOTES_COACH_URL); only the key is the person's.
    @app.post("/settings/coach", response_model=None)
    def save_coach(me: Me, key: Annotated[str, Form()] = "") -> HTMLResponse | RedirectResponse:
        return attempt(me, lambda: tenants.connect_coach(me, key))

    @app.post("/settings/coach/words", response_model=None)
    async def save_coach_words(me: Me, request: Request) -> HTMLResponse | RedirectResponse:
        return await save(me, request, lambda form: tenants.save_coach_words(me, form))

    @app.get("/sw.js")
    def service_worker(_me: Me) -> Response:
        return Response(pages.SW_JS, media_type="text/javascript")

    @app.post("/push")
    async def notifications(me: Me, request: Request) -> dict:
        if not push.key(me.cfg):
            raise HTTPException(404, "no push sender configured")
        form = {k: v for k, v in (await request.form()).items() if isinstance(v, str)}
        try:
            tenants.push(me, form, LANG.get())
        except KeyError as e:
            raise HTTPException(404, "on, off or test") from e
        return {"ok": True}

    @app.post("/google/connect")
    def google_connect(me: Me) -> RedirectResponse:
        if not me.cfg.can_link_google:
            raise HTTPException(404, "no Google client configured")
        return RedirectResponse(connect.start(me.cfg, me.pending), status_code=303)

    @app.get("/google/callback", response_model=None)
    def google_callback(me: Me, state: str = "", code: str = "") -> HTMLResponse | RedirectResponse:
        # `pending` is this person's own: a link started by someone else finds no state here.
        try:
            token, scopes = connect.finish(me.cfg, me.pending, state, code)
        except (connect.ConnectError, httpx.HTTPError) as e:
            return HTMLResponse(
                pages.settings(
                    me.cfg,
                    tenants.language(me.email),
                    error=str(e),
                    push_key=push.key(me.cfg),
                ),
                status_code=400,
            )
        tenants.link_google(me, token, scopes)
        return RedirectResponse("/settings?said=linked", status_code=303)

    @app.post("/google/disconnect")
    def google_disconnect(me: Me) -> RedirectResponse:
        # Only our copy goes: revoking at Google would end every grant of the same Google project.
        tenants.link_google(me, "", ())
        return RedirectResponse("/settings?said=unlinked", status_code=303)

    # The page's own recorder (behind the proxy's login) uploads through the same part logic.
    @app.post("/notes/{note_id}/parts/{n}")
    async def put_part_from_page(
        me: Me,
        note_id: str,
        n: int,
        request: Request,
        total: int,
        recorded: int = 0,
        duration: int = 0,
        fmt: str = "webm",
    ) -> JSONResponse:
        return await receive_part(me, note_id, n, request, total, recorded, duration, fmt)

    @app.get("/notes/{note_id}/audio")
    def audio(me: Me, note_id: str) -> FileResponse:
        note = note_or_404(me, note_id)
        if note.archived_at:
            raise HTTPException(404, "audio deleted when archived")
        return FileResponse(me.store.audio_path(note_id), media_type=FORMATS[note.fmt])

    @app.post("/notes/{note_id}/transcript")
    def edit(me: Me, note_id: str, transcript: str = Form("")) -> RedirectResponse:
        note = note_or_404(me, note_id)
        me.store.set_transcript(note_id, transcript.strip(), note.status, note.error)
        return back(note)

    def back(note, done: str = "") -> RedirectResponse:
        page = "/archive" if note.archived_at else "/"
        said = f"?done={done}" if done else ""
        return RedirectResponse(f"{page}{said}#{note.id}", status_code=303)

    @app.post("/notes/{note_id}/archive")
    def archive(me: Me, note_id: str) -> RedirectResponse:
        note = note_or_404(me, note_id)
        waits = pages.unsent(note, {r.target for r in me.worker.routes()})
        me.store.archive(note_id)
        return RedirectResponse(f"/?done={'unsent' if waits else 'archive'}-1-0", status_code=303)

    @app.post("/notes/{note_id}/category")
    def category(me: Me, note_id: str, category: str = Form("")) -> RedirectResponse:
        note = note_or_404(me, note_id)
        if category and category not in me.worker.categories() and category != note.category:
            raise HTTPException(404, "no such category")
        me.store.set_category(note_id, category)
        return back(note, "category-1-0")

    @app.post("/notes/{note_id}/retry")
    def retry(me: Me, note_id: str) -> RedirectResponse:
        if note_or_404(me, note_id).archived_at:
            raise HTTPException(409, "archived notes have no audio left")
        me.store.retry(note_id)
        me.worker.enqueue(note_id)
        return RedirectResponse(f"/#{note_id}", status_code=303)

    @app.post("/notes/{note_id}/send")
    def send(me: Me, note_id: str, target: str = Form("")) -> RedirectResponse:
        note_or_404(me, note_id)
        if target not in {r.target for r in me.worker.routes()}:
            raise HTTPException(404, "no such target")
        ok = me.worker.send(note_id, target)
        return back(note_or_404(me, note_id), "send-1-0" if ok else "send-0-1")

    @app.post("/notes/{note_id}/delete")
    def delete(me: Me, note_id: str) -> RedirectResponse:
        note = note_or_404(me, note_id)
        me.store.delete(note_id)
        return RedirectResponse("/archive" if note.archived_at else "/", status_code=303)

    return app
