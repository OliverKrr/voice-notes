import time

import pytest
from fastapi.testclient import TestClient

from voice_notes.app import create_app
from voice_notes.config import Config
from voice_notes.store import Store
from voice_notes.transcribe import Worker

TOKEN = {"Authorization": "Bearer t0ken"}
PROXY = {"X-Notes-Proxy-Secret": "s3cret"}


@pytest.fixture
def env(tmp_path):
    cfg = Config(
        data_dir=tmp_path,
        upload_token="t0ken",
        proxy_secret="s3cret",
        proxy_header="X-Notes-Proxy-Secret",
        public_upload_url="https://example.test/notes/api/notes",
        public_static_url="https://example.test/notes/static",
        page_url="/coaching/apps/notes/",
        stt_url="https://stt.test/v1",
        stt_key="k",
        stt_model="m",
        stt_language="de",
        timezone="Europe/Berlin",
    )
    store = Store(tmp_path)
    calls = []

    def fake(_cfg, audio, _fmt="ogg"):
        calls.append(audio)
        return "hallo welt"

    worker = Worker(cfg, store, fn=fake)
    # Run transcription inline instead of on the thread, so tests see the result at once.
    worker.start = lambda: None
    worker.enqueue = worker.process
    client = TestClient(create_app(cfg, store, worker))
    return client, store, calls


def put(client, nid, n, total, body, headers=TOKEN):
    return client.post(
        f"/api/notes/{nid}/parts/{n}",
        params={"total": total, "recorded": 1_760_000_000, "duration": 42},
        content=body,
        headers=headers,
    )


def test_parts_join_in_order_and_transcribe(env):
    client, store, calls = env
    r = put(client, "n1", 1, 2, b"BBBB")
    assert r.json() == {"id": "n1", "received": 1, "total": 2, "complete": False}
    r = put(client, "n1", 0, 2, b"OggS")
    assert r.json()["complete"] is True
    assert store.audio_path("n1").read_bytes() == b"OggSBBBB"
    assert calls == [b"OggSBBBB"]
    note = store.get("n1")
    assert (note.status, note.transcript, note.duration_s) == ("done", "hallo welt", 42)


def test_resent_parts_are_idempotent(env):
    client, store, calls = env
    put(client, "n2", 0, 1, b"OggS")
    r = put(client, "n2", 0, 1, b"OggS")
    assert r.status_code == 200 and r.json()["complete"] is True
    assert len(calls) == 1


def test_upload_needs_the_token(env):
    client, _, _ = env
    assert put(client, "n3", 0, 1, b"x", headers={}).status_code == 401
    assert put(client, "n3", 0, 1, b"x", headers={"Authorization": "Bearer no"}).status_code == 401


@pytest.mark.parametrize(
    "nid,n,total,body",
    [("bad id!", 0, 1, b"x"), ("n4", 1, 1, b"x"), ("n4", 0, 0, b"x"), ("n4", 0, 1, b"")],
)
def test_bad_parts_are_rejected(env, nid, n, total, body):
    client, _, _ = env
    assert put(client, nid, n, total, body).status_code in (400, 404)


def test_total_must_not_change(env):
    client, _, _ = env
    put(client, "n5", 0, 3, b"a")
    assert put(client, "n5", 1, 2, b"b").status_code == 400


def test_page_needs_the_proxy_header(env):
    client, _, _ = env
    put(client, "n6", 0, 1, b"OggS")
    assert client.get("/").status_code == 403
    page = client.get("/", headers=PROXY)
    assert page.status_code == 200 and "hallo welt" in page.text
    assert 'src="/notes/n6/audio"' in page.text
    assert client.get("/notes/n6/audio", headers=PROXY).content == b"OggS"
    assert "t0ken" in client.get("/settings", headers=PROXY).text


def test_edit_retry_delete(env):
    client, store, calls = env
    put(client, "n7", 0, 1, b"OggS")
    r = client.post(
        "/notes/n7/transcript", data={"transcript": " neu "}, headers=PROXY, follow_redirects=False
    )
    assert r.status_code == 303 and store.get("n7").transcript == "neu"
    client.post("/notes/n7/retry", headers=PROXY)
    assert len(calls) == 2
    client.post("/notes/n7/delete", headers=PROXY)
    assert store.get("n7") is None and not store.audio_path("n7").exists()


def test_failed_transcription_keeps_audio(env):
    client, store, _ = env

    def boom(_cfg, _audio, _fmt="ogg"):
        raise RuntimeError("422 bad audio")

    put(client, "n8", 0, 1, b"OggS")
    store.retry("n8")
    Worker(client.app.state.cfg, store, fn=boom).process("n8")
    note = store.get("n8")
    assert note.status == "failed" and "422" in note.error and store.audio_path("n8").exists()


def test_list_api(env):
    client, _, _ = env
    put(client, "n9", 0, 1, b"OggS")
    assert client.get("/api/notes").status_code == 401
    notes = client.get("/api/notes", params={"since": 0}, headers=TOKEN).json()
    assert notes[0]["id"] == "n9" and notes[0]["transcript"] == "hallo welt"
    assert (
        client.get("/api/notes", params={"since": int(time.time()) + 10**9}, headers=TOKEN).json()
        == []
    )


def test_install_files_are_public(env):
    client, _, _ = env
    m = client.get("/static/manifest.webmanifest")
    assert m.status_code == 200 and m.headers["content-type"].startswith(
        "application/manifest+json"
    )
    data = m.json()
    assert data["start_url"] == data["scope"] == "/coaching/apps/notes/"
    assert data["icons"][0]["src"] == "https://example.test/notes/static/icon-192.png"
    icon = client.get("/static/icon-512.png")
    assert icon.status_code == 200 and icon.content[:4] == b"\x89PNG"
    assert client.get("/static/notes.db").status_code == 404
    page = client.get("/", headers=PROXY).text
    assert (
        '<link rel="manifest" href="https://example.test/notes/static/manifest.webmanifest">'
        in page
    )


def test_page_recorder_uploads_webm(env):
    client, store, calls = env
    assert 'id="rec"' in client.get("/", headers=PROXY).text
    r = client.post(
        "/notes/web1-1/parts/0",
        params={"total": 1, "recorded": 1_760_000_000, "duration": 5, "fmt": "webm"},
        content=b"\x1aE\xdf\xa3webm",
    )
    assert r.status_code == 403  # the page route needs the proxy header
    r = client.post(
        "/notes/web1-1/parts/0",
        params={"total": 1, "recorded": 1_760_000_000, "duration": 5, "fmt": "webm"},
        content=b"\x1aE\xdf\xa3webm",
        headers=PROXY,
    )
    assert r.json()["complete"] is True
    assert store.audio_path("web1-1").name == "web1-1.webm"
    audio = client.get("/notes/web1-1/audio", headers=PROXY)
    assert audio.headers["content-type"] == "audio/webm" and audio.content.startswith(b"\x1aE")
    assert store.get("web1-1").transcript == "hallo welt"
    bad = put(client, "x1", 0, 1, b"x").status_code  # ogg default still fine
    assert bad == 200
    r = client.post(
        "/api/notes/x2/parts/0", params={"total": 1, "fmt": "mp3"}, content=b"x", headers=TOKEN
    )
    assert r.status_code == 400


def test_old_database_gains_fmt_column(tmp_path):
    import sqlite3

    db = sqlite3.connect(tmp_path / "notes.db")
    db.executescript(
        "CREATE TABLE notes (id TEXT PRIMARY KEY, recorded_at INTEGER NOT NULL,"
        " duration_s INTEGER NOT NULL, parts_total INTEGER NOT NULL,"
        " received_at INTEGER NOT NULL, status TEXT NOT NULL,"
        " size_bytes INTEGER NOT NULL DEFAULT 0, transcript TEXT NOT NULL DEFAULT '',"
        " error TEXT NOT NULL DEFAULT '');"
        "INSERT INTO notes VALUES ('old', 1, 2, 1, 3, 'done', 4, 'hi', '');"
    )
    db.commit()
    db.close()
    store = Store(tmp_path)
    assert store.get("old").fmt == "ogg" and store.audio_path("old").name == "old.ogg"
