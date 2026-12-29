"""Several people on one service: nothing of one person reaches another."""

import json
import shutil
import sqlite3
import stat
from dataclasses import replace
from unittest import mock
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from fastapi.testclient import TestClient
from test_app import make_config, put

from voice_notes import connect, google, hooks
from voice_notes.app import create_app
from voice_notes.config import CALENDAR_SCOPE, GMAIL_SCOPE, TASKS_SCOPE, Config
from voice_notes.google import Created
from voice_notes.store import Store
from voice_notes.tenants import Tenants
from voice_notes.transcribe import Worker

OWNER, OTHER = "owner@example.test", "other@example.test"
WEB = dict(
    google_web_client_id="web-id",
    google_web_client_secret="web-secret",
    google_redirect_uri="https://example.test/google/callback",
)


def as_user(email: str) -> dict[str, str]:
    return {"X-Notes-Proxy-Secret": "s3cret", "X-Forwarded-Email": email}


def service(tmp_path, transcript="hallo", **extra):
    settings = dict(
        user_header="X-Forwarded-Email",
        owner_email=OWNER,
        inbox_users=(OWNER,),
        smtp_host="smtp.test",
        smtp_user=OWNER,
        work_mail_to="boss@example.test",
        google_client_id="desk-id",
        google_client_secret="desk-secret",
        google_refresh_token="owner-refresh",
    )
    cfg = make_config(tmp_path, **(settings | WEB | extra))
    log = []

    def make(cfg, store):
        w = Worker(
            cfg,
            store,
            fn=lambda *_: transcript,
            send=lambda c, n, _a: log.append(("mail", c.user_email, c.work_mail_to, n.id)),
            post=lambda c, name, n: (
                log.append((name, c.user_email, n.id)) or Created("booked", "", "https://x.test/1")
            ),
        )
        w.start = lambda: None
        w.enqueue = w.process
        return w

    tenants = Tenants(cfg, make)
    return TestClient(create_app(cfg, tenants=tenants), follow_redirects=False), tenants, log


def bearer(t) -> dict[str, str]:
    return {"Authorization": f"Bearer {t.cfg.upload_token}"}


def test_notes_are_separate_on_page_and_api(tmp_path):
    client, tenants, _ = service(tmp_path)
    other = tenants.get(OTHER)
    owner = tenants.get(OWNER)
    assert owner.cfg.upload_token == "t0ken" != other.cfg.upload_token
    # Both watches may even pick the same id.
    put(client, "n1", 0, 1, b"MINE", headers=bearer(owner))
    put(client, "n1", 0, 1, b"HERS", headers=bearer(other))
    put(client, "n2", 0, 1, b"HERS", headers=bearer(other))
    assert client.get("/notes/n1/audio", headers=as_user(OWNER)).content == b"MINE"
    assert client.get("/notes/n1/audio", headers=as_user(OTHER)).content == b"HERS"
    assert 'id="n2"' not in client.get("/", headers=as_user(OWNER)).text
    for path in ("transcript", "archive", "category", "retry", "send", "delete"):
        assert client.post(f"/notes/n2/{path}", headers=as_user(OWNER)).status_code == 404
    assert [n["id"] for n in client.get("/api/notes", headers=bearer(owner)).json()] == ["n1"]
    assert len(client.get("/api/notes", headers=bearer(other)).json()) == 2


def test_page_without_a_named_user_is_refused(tmp_path):
    client, _, _ = service(tmp_path)
    assert client.get("/", headers={"X-Notes-Proxy-Secret": "s3cret"}).status_code == 403
    assert client.get("/", headers=as_user("nonsense")).status_code == 403
    assert client.get("/", headers={"X-Forwarded-Email": OWNER}).status_code == 403


def test_empty_token_matches_nobody(tmp_path):
    client, tenants, _ = service(tmp_path)
    tenants.get(OWNER).cfg = replace(tenants.get(OWNER).cfg, upload_token="")
    assert client.get("/api/notes", headers={"Authorization": "Bearer "}).status_code == 401


def test_owner_settings_do_not_leak(tmp_path):
    inboxes = tmp_path / "inbox"
    (inboxes / "coach").mkdir(parents=True)
    client, tenants, log = service(
        tmp_path / "data", "Arbeit: x", inbox_dir=inboxes, inboxes={"coach": ("coaching",)}
    )
    other, owner = tenants.get(OTHER), tenants.get(OWNER)
    assert {r.target for r in owner.worker.routes()} == {"work", "calendar", "task", "inbox:coach"}
    assert other.worker.routes() == ()
    page = client.get("/settings", headers=as_user(OTHER)).text
    assert "boss@" not in page and "t0ken" not in page and OTHER in page
    put(client, "n1", 0, 1, b"x", headers=bearer(other))
    assert log == []
    put(client, "n1", 0, 1, b"x", headers=bearer(owner))
    assert log == [("mail", OWNER, "boss@example.test", "n1")]


def test_everyone_gets_the_same_functions_once_linked(tmp_path):
    _, tenants, _ = service(tmp_path)
    scopes = (CALENDAR_SCOPE, TASKS_SCOPE, GMAIL_SCOPE)
    for email in (OWNER, OTHER):
        t = tenants.get(email)
        tenants.link_google(t, f"r-{email}", scopes)
        tenants.save_mail(t, "work", {"to": "w@example.test", "keywords": "Büro, job"})
    routes = [tenants.get(e).worker.routes() for e in (OWNER, OTHER)]
    assert routes[0] == routes[1] and len(routes[0]) == 3
    assert routes[0][0].keywords == ("büro", "job")
    # Restart: everything comes back from disk, secrets readable by the service only.
    again = Tenants(tenants._base)
    other = again.get(OTHER)
    assert other.cfg.google_refresh_token == f"r-{OTHER}" and other.cfg.google_client_id == "web-id"
    assert other.cfg.upload_token == tenants.get(OTHER).cfg.upload_token
    assert stat.S_IMODE((other.dir / "secrets.json").stat().st_mode) == 0o600
    assert set(again._all) == {OWNER, OTHER}


def test_single_user_notes_become_the_owners(tmp_path):
    old = Store(tmp_path)
    old.put_part("old", 0, 1, 1, 1, b"OggS")
    old._db.close()
    client, tenants, _ = service(tmp_path)
    assert tenants.get(OWNER).store.get("old") is not None
    assert client.get("/notes/old/audio", headers=as_user(OWNER)).content == b"OggS"
    assert tenants.get(OTHER).store.get("old") is None
    assert not (tmp_path / "notes.db").exists()
    assert service(tmp_path)[1].get(OWNER).store.get("old") is not None


def test_the_move_takes_notes_still_in_the_wal(tmp_path):
    """A stopped container leaves a database whose rows are only in notes.db-wal."""
    live = Store(tmp_path / "live")
    live._db.execute("PRAGMA wal_autocheckpoint=0")
    for i in range(5):
        live.put_part(f"n{i}", 0, 1, i + 1, 1, b"OggS")
    root = tmp_path / "root"
    shutil.copytree(tmp_path / "live", root)  # the connection is open: nothing checkpointed
    alone = sqlite3.connect(f"file:{root}/notes.db?immutable=1", uri=True)
    with pytest.raises(sqlite3.OperationalError):
        alone.execute("SELECT count(*) FROM notes")
    alone.close()
    assert len(service(root)[1].get(OWNER).store.list()) == 5


def test_settings_form(tmp_path):
    client, tenants, _ = service(tmp_path)
    words = {"calendar_keywords": "Kalender", "task_keywords": ""}
    r = client.post("/settings", headers=as_user(OTHER), data=words)
    assert r.status_code == 303
    assert tenants.get(OTHER).cfg.calendar_keywords == ("kalender",)
    assert tenants.get(OTHER).cfg.task_keywords == ("aufgabe", "todo", "to-do")  # the default
    assert tenants.get(OWNER).cfg.calendar_keywords == ("termin", "kalender")
    # A word can move between the two, but not be in both.
    r = client.post("/settings", headers=as_user(OTHER), data=words | {"task_keywords": "kalender"})
    assert r.status_code == 400 and "already belongs to Calendar" in r.text
    moved = {"calendar_keywords": "todo", "task_keywords": "kalender"}
    assert client.post("/settings", headers=as_user(OTHER), data=moved).status_code == 303


def test_linking_google(tmp_path):
    client, tenants, _ = service(tmp_path)
    to = client.post("/google/connect", headers=as_user(OTHER)).headers["location"]
    q = {k: v[0] for k, v in parse_qs(urlparse(to).query).items()}
    assert to.startswith("https://accounts.google.com/") and q["login_hint"] == OTHER
    assert q["client_id"] == "web-id" and q["code_challenge_method"] == "S256"
    sent = []

    def post(url, **kw):
        sent.append(kw["data"])
        body = {"refresh_token": "r2", "scope": f"{CALENDAR_SCOPE} openid"}
        return httpx.Response(200, json=body, request=httpx.Request("POST", url))

    back = {"state": q["state"], "code": "c"}
    with mock.patch.object(connect.httpx, "post", side_effect=post):
        # Someone else's browser cannot finish it, and it does not land in their account.
        assert (
            client.get("/google/callback", params=back, headers=as_user(OWNER)).status_code == 400
        )
        assert sent == []
        r = client.get("/google/callback", params=back, headers=as_user(OTHER))
        assert r.status_code == 303
        assert (
            client.get("/google/callback", params=back, headers=as_user(OTHER)).status_code == 400
        )
    assert sent[0]["code"] == "c" and sent[0]["client_secret"] == "web-secret"
    assert [r.target for r in tenants.get(OTHER).worker.routes()] == ["calendar"]
    assert tenants.get(OWNER).cfg.google_refresh_token == "owner-refresh"
    # The proxy moves only double-quoted attributes onto its prefix.
    assert ' action="/google/disconnect"' in client.get("/settings", headers=as_user(OWNER)).text
    client.post("/google/disconnect", headers=as_user(OWNER))
    assert not tenants.get(OWNER).cfg.google_linked


def test_linked_gmail_sends_from_the_own_account(tmp_path):
    _, tenants, _ = service(tmp_path)
    t = tenants.get(OTHER)
    tenants.link_google(t, "r", (GMAIL_SCOPE,))
    tenants.save_mail(t, "work", {"to": "w@example.test"})
    t.store.put_part("n1", 0, 1, 1, 1, b"OggS")
    sent = []

    def post(url, **kw):
        sent.append((url, kw))
        body = {"access_token": "at"}
        return httpx.Response(200, json=body, request=httpx.Request("POST", url))

    with mock.patch.object(google.httpx, "post", side_effect=post):
        worker = Worker(t.cfg, t.store)
        assert worker.mail("n1", "work")
    url, kw = sent[-1]
    assert url == google.GMAIL_URL and kw["headers"]["Authorization"] == "Bearer at"
    assert f"From: {OTHER}".encode() in kw["content"] and b"To: w@example.test" in kw["content"]


def test_hook_gets_the_note_and_its_answer_is_shown(tmp_path):
    book = hooks.Hook("http://books.test/voice", ("ausgabe",), "hs")
    client, tenants, log = service(tmp_path, "Ausgabe: 12 Euro Brot", hooks={"books": book})
    t = tenants.get(OTHER)
    put(client, "n1", 0, 1, b"x", headers=bearer(t))
    assert log == [("books", OTHER, "n1")]
    note = t.store.get("n1")
    assert (note.category, note.created_title) == ("hook:books", "booked") and note.archived_at
    assert "Added to books: booked" in client.get("/archive", headers=as_user(OTHER)).text
    r = httpx.Response(200, json={"title": "t"}, request=httpx.Request("POST", book.url))
    with mock.patch.object(hooks.httpx, "post", return_value=r) as p:
        assert hooks.post(t.cfg, "books", note).title == "t"
    assert p.call_args.kwargs["json"]["user"] == OTHER
    assert p.call_args.kwargs["headers"] == {"Authorization": "Bearer hs"}


def test_hooks_spec():
    env = {"NOTES_HOOK_BOOKS_SECRET": "s"}
    got = hooks.parse("books=http://b:1/v|Ausgabe, spent", env)
    assert got == {"books": hooks.Hook("http://b:1/v", ("ausgabe", "spent"), "s")}
    with pytest.raises(ValueError):
        hooks.parse("books=http://b:1/v|x", {})
    with pytest.raises(ValueError):
        hooks.parse("books", env)


def test_config_from_env(monkeypatch):
    for k, v in {
        "NOTES_PROXY_SECRET": "p",
        "NOTES_USER_HEADER": "X-Forwarded-Email",
        "NOTES_OWNER_EMAIL": "Owner@Example.test",
    }.items():
        monkeypatch.setenv(k, v)
    cfg = Config.from_env()
    assert cfg.owner_email == OWNER and cfg.inbox_users == (OWNER,)
    monkeypatch.delenv("NOTES_USER_HEADER")
    with pytest.raises(KeyError):  # a single user needs the token from the environment
        Config.from_env()


def test_profile_of_another_directory_is_ignored(tmp_path):
    _, tenants, _ = service(tmp_path)
    home = tmp_path / "users" / "0123456789abcdef"
    home.mkdir(parents=True)
    (home / "profile.json").write_text(json.dumps({"email": OTHER}))
    assert OTHER not in Tenants(tenants._base)._all
