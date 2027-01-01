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
    assert store.get("old").mailed_at == 0 and store.get("old").mail_error == ""


# ---- routing: work mail and space inboxes ----

WORK = ("arbeit", "work")
SPACES = {
    "coach": ("coaching", "training"),
    "usa-2026": ("usa trip", "usa"),
    "dev": ("raspberry pi", "pi"),
}


@pytest.mark.parametrize(
    "text, rest",
    [
        ("Arbeit: Angebot für Kunde X schreiben", "Angebot für Kunde X schreiben"),
        ("Für die Arbeit. Meeting verschieben", "Meeting verschieben"),
        ("Das ist für die Arbeit, bitte Ticket anlegen", "bitte Ticket anlegen"),
        ("arbeit Termin", "Termin"),
        ("Work: call back", "call back"),
        ("Ich gehe heute nicht zur Arbeit", None),
        ("Arbeitsschuhe kaufen", None),
        ("Beine schwer bei km 8", None),
    ],
)
def test_work_keyword_at_the_start(text, rest):
    from voice_notes.route import strip

    assert strip(text, WORK) == rest


@pytest.mark.parametrize(
    "text, target, rest",
    [
        ("Das ist für den USA-Trip: Motel in Moab buchen", "usa-2026", "Motel in Moab buchen"),
        ("USA. Mietwagen prüfen", "usa-2026", "Mietwagen prüfen"),
        ("Für die Session Raspberry Pi, Backup prüfen", "dev", "Backup prüfen"),
        ("Pi: Watchtower Log ansehen", "dev", "Watchtower Log ansehen"),
        ("Coaching: Knie zwickt bei km 8", "coach", "Knie zwickt bei km 8"),
        ("Arbeit: Coaching-Termin absagen", "work", "Coaching-Termin absagen"),
        ("Heute war das Training hart", None, None),
    ],
)
def test_first_matching_route_wins(text, target, rest):
    from voice_notes.route import WORK as W
    from voice_notes.route import Route, match

    routes = (Route(W, WORK),) + tuple(Route(f"inbox:{k}", v) for k, v in SPACES.items())
    hit = match(text, routes)
    if target is None:
        assert hit is None
    else:
        assert (hit[0].target.removeprefix("inbox:"), hit[1]) == (target, rest)


def test_parse_inboxes():
    from voice_notes.route import parse_inboxes

    assert parse_inboxes("coach=Coaching, training;dev=raspberry pi,pi;bad name=x;") == {
        "coach": ("coaching", "training"),
        "dev": ("raspberry pi", "pi"),
    }


def make_config(tmp_path, **extra) -> Config:
    return Config(
        data_dir=tmp_path,
        upload_token="t0ken",
        proxy_secret="s3cret",
        proxy_header="X-Notes-Proxy-Secret",
        public_upload_url="",
        public_static_url="",
        page_url="/",
        stt_url="https://stt.test/v1",
        stt_key="k",
        stt_model="m",
        stt_language="de",
        timezone="Europe/Berlin",
        **extra,
    )


@pytest.fixture
def route_env(tmp_path):
    inboxes = tmp_path / "inbox"
    (inboxes / "coach").mkdir(parents=True)  # usa-2026 is configured but not mounted
    cfg = make_config(
        tmp_path,
        smtp_host="smtp.test",
        smtp_user="me@example.test",
        work_mail_to="w@example.test",
        inbox_dir=inboxes,
        inboxes={"coach": ("coaching",), "usa-2026": ("usa",)},
    )
    store = Store(tmp_path)
    # The fake transcriber answers by audio content, so each test picks its transcript.
    texts = {
        b"WORK": "Arbeit: Angebot schreiben",
        b"PRIV": "Beine schwer",
        b"COACH": "Coaching: Knie zwickt",
        b"USA": "USA: Motel buchen",
    }
    sent = []

    def send(_cfg, note, audio):
        if note.id == "bad":
            raise RuntimeError("535 auth failed")
        sent.append((note.id, note.transcript, audio.read_bytes()))

    worker = Worker(cfg, store, fn=lambda _c, audio, _f="ogg": texts[audio], send=send)
    worker.start = lambda: None
    worker.enqueue = worker.process
    return TestClient(create_app(cfg, store, worker)), store, sent, inboxes


def test_work_note_is_mailed_once(route_env):
    client, store, sent, _ = route_env
    put(client, "w1", 0, 1, b"WORK")
    assert sent == [("w1", "Arbeit: Angebot schreiben", b"WORK")]
    assert store.get("w1").mailed_at > 0
    # Sent notes are archived: audio gone, so no second transcription and no second mail.
    assert client.post("/notes/w1/retry", headers=PROXY).status_code == 409
    assert len(sent) == 1
    assert "w1" not in client.get("/", headers=PROXY).text
    page = client.get("/archive", headers=PROXY).text
    assert "Mailed to work" in page and "by keyword" in page
    note = store.get("w1")
    assert note.archived_at > 0 and note.category == "work" and note.sent_via == "keyword"
    assert not store.audio_path("w1").exists()


def test_coaching_note_is_filed_to_the_inbox(route_env):
    client, store, sent, inboxes = route_env
    put(client, "c1", 0, 1, b"COACH")
    files = list((inboxes / "coach").iterdir())
    assert sent == [] and len(files) == 1 and files[0].name.endswith("-c1.md")
    text = files[0].read_text()
    assert text.startswith("---\nnote: c1\n") and text.endswith("Coaching: Knie zwickt\n")
    assert files[0].stat().st_mode & 0o777 == 0o660
    note = store.get("c1")
    assert note.filed_to == "coach" and note.filed_at > 0
    assert "Filed to the Coach inbox" in client.get("/archive", headers=PROXY).text


def test_watch_addressed_note_is_filed_without_keyword(route_env):
    client, store, sent, inboxes = route_env
    r = client.post(
        "/api/notes/a1/parts/0",
        params={"total": 1, "recorded": 1_760_000_000, "duration": 42, "target": "coach"},
        content=b"PRIV",
        headers=TOKEN,
    )
    assert r.json()["complete"] is True
    files = list((inboxes / "coach").iterdir())
    assert sent == [] and len(files) == 1 and files[0].read_text().endswith("Beine schwer\n")
    note = store.get("a1")
    assert note.filed_to == "coach" and note.sent_via == "watch"


@pytest.mark.parametrize("target", ["usa-2026", "Coach", "../x", "nope"])
def test_watch_target_must_be_a_mounted_inbox(route_env, target):
    client, store, sent, inboxes = route_env
    client.post(
        "/api/notes/b1/parts/0",
        params={"total": 1, "recorded": 1_760_000_000, "duration": 42, "target": target},
        content=b"PRIV",
        headers=TOKEN,
    )
    assert store.get("b1").filed_at == 0 and list((inboxes / "coach").iterdir()) == []


def test_unmounted_inbox_is_no_target(route_env):
    client, store, _, inboxes = route_env
    put(client, "u1", 0, 1, b"USA")
    assert store.get("u1").filed_at == 0 and not (inboxes / "usa-2026").exists()
    page = client.get("/", headers=PROXY).text
    assert 'value="inbox:coach"' in page and "usa-2026" not in page
    assert (
        client.post("/notes/u1/send", data={"target": "inbox:usa-2026"}, headers=PROXY).status_code
        == 404
    )


def test_other_notes_go_only_from_the_page(route_env):
    client, store, sent, inboxes = route_env
    put(client, "p1", 0, 1, b"PRIV")
    page = client.get("/", headers=PROXY).text
    assert sent == [] and 'action="/notes/p1/send"' in page and 'value="work"' in page
    r = client.post(
        "/notes/p1/send", data={"target": "work"}, headers=PROXY, follow_redirects=False
    )
    assert r.status_code == 303 and sent[0][0] == "p1" and store.get("p1").mailed_at > 0
    client.post("/notes/p1/send", data={"target": "inbox:coach"}, headers=PROXY)
    assert store.get("p1").filed_to == "coach" and len(list((inboxes / "coach").iterdir())) == 1


def test_mail_failure_is_shown(route_env):
    client, store, _, _ = route_env
    put(client, "bad", 0, 1, b"PRIV")
    client.post("/notes/bad/send", data={"target": "work"}, headers=PROXY)
    note = store.get("bad")
    assert note.mailed_at == 0 and "535" in note.mail_error
    assert "Mail failed: 535" in client.get("/", headers=PROXY).text


def test_no_targets_without_config(env):
    client, _, _ = env
    put(client, "n10", 0, 1, b"OggS")
    assert "/send" not in client.get("/", headers=PROXY).text
    assert client.post("/notes/n10/send", data={"target": "work"}, headers=PROXY).status_code == 404


def test_mail_message(tmp_path):
    from email import message_from_bytes, policy
    from unittest import mock

    from voice_notes import mail
    from voice_notes.store import Note

    cfg = make_config(
        tmp_path,
        smtp_host="smtp.test",
        smtp_user="me@example.test",
        smtp_password="pw",
        work_mail_to="work@example.test",
    )
    note = Note("w1", 1_760_000_000, 75, 1, 0, "done", 4, "Arbeit: Angebot schreiben", "")
    audio = tmp_path / "w1.ogg"
    audio.write_bytes(b"OggS")
    with mock.patch("smtplib.SMTP") as smtp:
        mail.send(cfg, note, audio)
    s = smtp.return_value.__enter__.return_value
    s.starttls.assert_called_once()
    s.login.assert_called_once_with("me@example.test", "pw")
    raw = s.send_message.call_args[0][0].as_bytes()
    msg = message_from_bytes(raw, policy=policy.default)
    assert msg["To"] == "work@example.test" and msg["Subject"] == "Sprachnotiz: Angebot schreiben"
    body, att = list(msg.iter_parts())
    assert "Arbeit: Angebot schreiben" in body.get_content() and "1:15 min" in body.get_content()
    assert att.get_content_type() == "audio/ogg" and att.get_payload(decode=True) == b"OggS"


# ---- Jev suggestions (shadow mode) ----


def jev_env(tmp_path, ask, key="jk"):
    inboxes = tmp_path / "inbox"
    (inboxes / "coach").mkdir(parents=True)
    cfg = make_config(
        tmp_path,
        smtp_host="smtp.test",
        work_mail_to="w@example.test",
        inbox_dir=inboxes,
        inboxes={"coach": ("coaching", "training")},
        jev_key=key,
    )
    store = Store(tmp_path)
    sent = []
    worker = Worker(
        cfg,
        store,
        fn=lambda _c, _a, _f="ogg": "Knie zwickt seit dem Lauf",
        send=lambda _c, note, _a: sent.append(note.id),
        ask=ask,
    )
    worker.start = lambda: None
    worker.enqueue = worker.process
    return TestClient(create_app(cfg, store, worker)), store, sent


def test_jev_suggestion_is_stored_and_shown_but_sends_nothing(tmp_path):
    from voice_notes.jev import Suggestion

    seen = {}

    def ask(_cfg, text, options):
        seen.update(text=text, options=options)
        return Suggestion("inbox:coach", 0.92)

    client, store, sent = jev_env(tmp_path, ask)
    put(client, "j1", 0, 1, b"OggS")
    assert seen["text"] == "Knie zwickt seit dem Lauf"
    assert set(seen["options"]) == {"note", "work", "inbox:coach", "private", "calendar", "task"}
    assert "coaching, training" in seen["options"]["inbox:coach"]
    note = store.get("j1")
    assert (note.jev_target, note.jev_confidence) == ("inbox:coach", 0.92)
    assert sent == [] and note.filed_at == 0  # keywords stay the only trigger
    assert "Jev: Inbox: Coach (92 %)" in client.get("/", headers=PROXY).text
    listed = client.get("/api/notes", headers=TOKEN).json()[0]
    assert listed["jev_target"] == "inbox:coach"


def test_jev_failure_is_shown_and_the_note_is_done(tmp_path):
    def ask(*_):
        raise RuntimeError("quota exceeded")

    client, store, _ = jev_env(tmp_path, ask)
    put(client, "j2", 0, 1, b"OggS")
    note = store.get("j2")
    assert note.status == "done" and note.jev_target == "" and "quota" in note.jev_error
    assert "Jev failed: quota exceeded" in client.get("/", headers=PROXY).text


def test_no_jev_key_asks_nothing(tmp_path):
    calls = []
    client, store, _ = jev_env(tmp_path, lambda *a: calls.append(a), key="")
    put(client, "j3", 0, 1, b"OggS")
    assert calls == [] and "Jev" not in client.get("/", headers=PROXY).text


def test_jev_request_and_answer(tmp_path):
    from unittest import mock

    import httpx

    from voice_notes import jev

    cfg = make_config(tmp_path, jev_key="jk")
    reply = {
        "model": "jev-1.13.0",
        "answers": {
            "target": {
                "type": "choice",
                "choice": "inbox_coach",
                "confidence": 0.81,
                "probabilities": {"inbox_coach": 0.81, "note": 0.19},
            }
        },
    }
    resp = httpx.Response(200, json=reply, request=httpx.Request("POST", "https://x.test"))
    with mock.patch.object(jev.httpx, "post", return_value=resp) as post:
        s = jev.suggest(cfg, "Coaching Knie", {"note": "keep", "inbox:coach": "coach"})
    assert s == jev.Suggestion("inbox:coach", 0.81)
    url, kw = post.call_args.args[0], post.call_args.kwargs
    assert url == "https://api.typesafe.ai/v1/systemone"
    assert kw["headers"] == {"Authorization": "Bearer jk"}
    q = kw["json"]["questions"]["target"]
    assert kw["json"]["model"] == "jev-latest" and kw["json"]["state"] == "Coaching Knie"
    assert q["type"] == "choice" and set(q["criteria"]) == {"note", "inbox_coach"}


# ---- archive, categories, Jev auto-send ----


def test_archive_keeps_the_transcript_and_drops_the_audio(env):
    client, store, _ = env
    put(client, "a1", 0, 1, b"OggS")
    r = client.post("/notes/a1/archive", headers=PROXY, follow_redirects=False)
    assert r.status_code == 303
    note = store.get("a1")
    assert note.archived_at > 0 and note.transcript == "hallo welt"
    assert not store.audio_path("a1").exists()
    assert client.get("/notes/a1/audio", headers=PROXY).status_code == 404
    front = client.get("/", headers=PROXY).text
    assert 'id="a1"' not in front
    page = client.get("/archive", headers=PROXY).text
    assert 'id="a1"' in page and "/notes/a1/audio" not in page and "audio deleted" in page
    assert len(client.get("/api/notes", headers=TOKEN).json()) == 1  # the API lists both


def test_category_by_hand_and_archive_filter(tmp_path):
    from voice_notes.jev import Suggestion

    client, store, _ = jev_env(tmp_path, lambda *a: Suggestion("calendar", 0.99))
    put(client, "c1", 0, 1, b"OggS")
    put(client, "c2", 0, 1, b"OggS")
    # calendar is no target, so even at 99 % nothing is sent; it only becomes the category.
    assert store.get("c1").category == "calendar" and store.get("c1").archived_at == 0
    client.post("/notes/c2/category", data={"category": "task"}, headers=PROXY)
    assert store.get("c2").category == "task"
    assert (
        client.post("/notes/c2/category", data={"category": "nope"}, headers=PROXY).status_code
        == 404
    )
    client.post("/notes/c1/archive", headers=PROXY)
    client.post("/notes/c2/archive", headers=PROXY)
    page = client.get("/archive", headers=PROXY).text
    assert "Calendar (1)" in page and "Task (1)" in page and "All (2)" in page
    only = client.get("/archive", params={"category": "task"}, headers=PROXY).text
    assert 'id="c2"' in only and 'id="c1"' not in only


def test_jev_sends_when_sure_enough(tmp_path):
    from voice_notes.jev import Suggestion

    client, store, sent = jev_env(tmp_path, lambda *a: Suggestion("work", 0.9))
    cfg = client.app.state.cfg
    object.__setattr__(cfg, "jev_send_min", 0.85)
    put(client, "s1", 0, 1, b"OggS")
    note = store.get("s1")
    assert sent == ["s1"] and note.sent_via == "jev" and note.archived_at > 0
    assert "by Jev" in client.get("/archive", headers=PROXY).text


def test_jev_below_threshold_or_off_sends_nothing(tmp_path):
    from voice_notes.jev import Suggestion

    client, store, sent = jev_env(tmp_path, lambda *a: Suggestion("inbox:coach", 0.6))
    object.__setattr__(client.app.state.cfg, "jev_send_min", 0.85)
    put(client, "s2", 0, 1, b"OggS")
    assert sent == [] and store.get("s2").filed_at == 0
    assert store.get("s2").category == "inbox:coach"  # still the category


def test_keyword_beats_jev(tmp_path):
    from voice_notes.jev import Suggestion

    client, store, sent = jev_env(tmp_path, lambda *a: Suggestion("work", 0.99))
    object.__setattr__(client.app.state.cfg, "jev_send_min", 0.85)
    worker = Worker(
        client.app.state.cfg,
        store,
        fn=lambda *a: "Coaching: Knie zwickt",
        send=lambda *a: sent.append("mail"),
        ask=lambda *a: Suggestion("work", 0.99),
    )
    store.put_part("k1", 0, 1, 0, 1, b"OggS")
    worker.process("k1")
    note = store.get("k1")
    assert sent == [] and note.filed_to == "coach" and note.sent_via == "keyword"
    assert note.category == "inbox:coach"


def test_old_sent_notes_move_to_the_archive(tmp_path):
    import sqlite3

    store = Store(tmp_path)
    store.put_part("o1", 0, 1, 1, 1, b"OggS")
    store.put_part("o2", 0, 1, 2, 1, b"OggS")
    store.set_filed("o1", "coach", 1_700_000_000)
    store._db.close()
    db = sqlite3.connect(tmp_path / "notes.db")  # as before the archive existed
    for col in ("archived_at", "category", "sent_via"):
        db.execute(f"ALTER TABLE notes DROP COLUMN {col}")
    db.commit()
    db.close()
    store = Store(tmp_path)
    o1, o2 = store.get("o1"), store.get("o2")
    assert (o1.archived_at, o1.category) == (1_700_000_000, "inbox:coach")
    assert not store.audio_path("o1").exists()
    assert o2.archived_at == 0 and store.audio_path("o2").exists()


# ---- private mail ----


def test_private_keyword_mails_to_the_private_address(tmp_path):
    cfg = make_config(
        tmp_path,
        smtp_host="smtp.test",
        work_mail_to="w@example.test",
        private_mail_to="me@example.test",
    )
    store = Store(tmp_path)
    got = []
    worker = Worker(
        cfg,
        store,
        fn=lambda *a: "Privat: Geschenk für Mama besorgen",
        send=lambda c, note, _a: got.append((c.work_mail_to, c.work_keywords, note.id)),
    )
    worker.start = lambda: None
    worker.enqueue = worker.process
    client = TestClient(create_app(cfg, store, worker))
    put(client, "p1", 0, 1, b"OggS")
    assert got == [("me@example.test", ("privat", "private"), "p1")]
    note = store.get("p1")
    assert note.mailed_to == "private" and note.category == "private" and note.archived_at > 0
    assert "Mailed to you (private)" in client.get("/archive", headers=PROXY).text
    assert cfg.work_mail_to == "w@example.test"  # the shared config is untouched


def test_private_is_a_jev_target_only_with_a_recipient(tmp_path):
    from voice_notes import jev

    with_private = Worker(make_config(tmp_path, smtp_host="s", private_mail_to="me@x.test"), None)
    without = Worker(make_config(tmp_path, smtp_host="s"), None)
    assert [r.target for r in with_private.routes()] == ["private"]
    assert without.routes() == ()
    assert "private" in jev.criteria(with_private.routes())
    assert "private" in jev.criteria(without.routes())  # still a category, shadow only


def test_jev_sends_private_when_sure(tmp_path):
    from voice_notes.jev import Suggestion

    cfg = make_config(
        tmp_path,
        smtp_host="smtp.test",
        private_mail_to="me@example.test",
        jev_key="k",
        jev_send_min=0.85,
    )
    store = Store(tmp_path)
    got = []
    worker = Worker(
        cfg,
        store,
        fn=lambda *a: "Geschenk für Mama besorgen",
        send=lambda c, note, _a: got.append(c.work_mail_to),
        ask=lambda *a: Suggestion("private", 0.95),
    )
    store.put_part("p2", 0, 1, 0, 1, b"OggS")
    worker.process("p2")
    assert got == ["me@example.test"] and store.get("p2").sent_via == "jev"


# ---- Google Calendar and Tasks ----

GOOGLE = dict(
    smtp_host="",
    google_client_id="cid",
    google_client_secret="csec",
    google_refresh_token="rtok",
)


class FakeGoogle:
    def __init__(self):
        self.events, self.tasks = [], []

    def add_event(self, ev, description):
        from voice_notes.google import Created

        self.events.append((ev, description))
        return Created(ev.title, f"{ev.start:%a %d.%m. %H:%M}", "https://calendar.test/e1")

    def add_task(self, task, notes):
        from voice_notes.google import Created

        self.tasks.append((task, notes))
        return Created(task.title, "", "https://tasks.test/t1")


def google_env(tmp_path, text, answer, ask=None, **extra):
    cfg = make_config(tmp_path, **(GOOGLE | extra))
    store = Store(tmp_path)
    g = FakeGoogle()
    seen = []

    def read(_cfg, kind, transcript, recorded):
        seen.append((kind, transcript, recorded))
        return answer

    worker = Worker(
        cfg, store, fn=lambda *a: text, read=read, google=g, **({"ask": ask} if ask else {})
    )
    worker.start = lambda: None
    worker.enqueue = worker.process
    return TestClient(create_app(cfg, store, worker)), store, g, seen


def test_calendar_keyword_creates_the_event(tmp_path):
    client, store, g, seen = google_env(
        tmp_path,
        "Termin: morgen um zehn Zahnarzt",
        {"title": "Zahnarzt", "start": "2025-10-10T10:00", "duration_min": 30, "all_day": False},
    )
    put(client, "g1", 0, 1, b"OggS")
    assert seen[0][0] == "calendar" and str(seen[0][2].tzinfo) == "Europe/Berlin"
    ev, description = g.events[0]
    assert ev.title == "Zahnarzt" and ev.start.hour == 10 and (ev.end - ev.start).seconds == 1800
    assert "Termin: morgen um zehn Zahnarzt" in description
    note = store.get("g1")
    assert note.created_kind == "calendar" and note.created_at > 0 and note.archived_at > 0
    assert note.category == "calendar" and note.sent_via == "keyword"
    page = client.get("/archive", headers=PROXY).text
    assert "Added to the calendar: Fri 10.10. 10:00 Zahnarzt" in page
    assert 'href="https://calendar.test/e1"' in page
    assert (
        client.get("/api/notes", headers=TOKEN).json()[0]["created_link"]
        == "https://calendar.test/e1"
    )


def test_calendar_note_without_a_time_stays_on_the_front_page(tmp_path):
    client, store, g, _ = google_env(
        tmp_path, "Termin: irgendwann Zahnarzt", {"title": "Zahnarzt", "start": None}
    )
    put(client, "g2", 0, 1, b"OggS")
    note = store.get("g2")
    assert g.events == [] and note.archived_at == 0 and note.create_error == "no time found"
    assert "Adding it failed: no time found" in client.get("/", headers=PROXY).text


def test_jev_creates_a_task_when_sure(tmp_path):
    from voice_notes.jev import Suggestion

    client, store, g, _ = google_env(
        tmp_path,
        "Reifen wechseln lassen bis Ende des Monats",
        {"title": "Reifen wechseln lassen", "due": "2025-10-31", "notes": ""},
        ask=lambda *a: Suggestion("task", 0.93),
        jev_key="k",
        jev_send_min=0.85,
    )
    put(client, "g3", 0, 1, b"OggS")
    task, _ = g.tasks[0]
    assert task.title == "Reifen wechseln lassen" and task.due.isoformat() == "2025-10-31"
    note = store.get("g3")
    assert note.created_kind == "task" and note.sent_via == "jev" and note.archived_at > 0
    assert "Added to tasks: Reifen wechseln lassen" in client.get("/archive", headers=PROXY).text


def test_calendar_and_task_need_the_google_config(tmp_path):
    from voice_notes import jev

    off = Worker(make_config(tmp_path), None)
    on = Worker(make_config(tmp_path, **GOOGLE), None, google=FakeGoogle())
    assert off.routes() == ()
    assert [r.target for r in on.routes()] == ["calendar", "task"]
    assert {"calendar", "task"} <= set(jev.criteria(off.routes()))  # still categories
    assert off.send("x", "calendar") is False


def test_parse_event_and_task():
    from zoneinfo import ZoneInfo

    import pytest as pt

    from voice_notes.extract import ExtractError, parse_event, parse_task

    tz = ZoneInfo("Europe/Berlin")
    ev = parse_event({"title": " Zahnarzt ", "start": "2025-10-10T10:00"}, tz)
    assert ev.title == "Zahnarzt" and (ev.end - ev.start).seconds == 3600 and ev.start.tzinfo
    day = parse_event({"title": "Geburtstag Mama", "start": "2025-10-12", "all_day": True}, tz)
    assert day.start.isoformat() == "2025-10-12" and day.end.isoformat() == "2025-10-13"
    for bad in ({"title": "x"}, {"title": "x", "start": "nächste Woche"}, {"start": "2025-10-10"}):
        with pt.raises(ExtractError):
            parse_event(bad, tz)
    assert parse_task({"title": "Milch", "due": None}).due is None
    assert (
        parse_task({"title": "Milch", "due": "2025-10-11", "notes": "2 Liter"}).notes == "2 Liter"
    )


def test_extract_request(tmp_path):
    import json
    from datetime import datetime
    from unittest import mock

    import httpx

    from voice_notes import extract

    cfg = make_config(tmp_path)
    answer = {"choices": [{"message": {"content": json.dumps({"title": "Zahnarzt"})}}]}
    resp = httpx.Response(200, json=answer, request=httpx.Request("POST", "https://x.test"))
    with mock.patch.object(extract.httpx, "post", return_value=resp) as post:
        data = extract.ask(cfg, "calendar", "Termin Zahnarzt", datetime(2025, 10, 9, 18, 30))
    assert data == {"title": "Zahnarzt"}
    url, body = post.call_args.args[0], post.call_args.kwargs["json"]
    assert url == "https://stt.test/v1/chat/completions"
    assert body["model"] == cfg.extract_model and body["response_format"] == {"type": "json_object"}
    assert "2025-10-09 18:30" in body["messages"][1]["content"]


def test_google_token_is_cached_and_payloads(tmp_path):
    from datetime import date, datetime
    from unittest import mock
    from zoneinfo import ZoneInfo

    import httpx

    from voice_notes import google
    from voice_notes.extract import Event, Task

    cfg = make_config(tmp_path, **GOOGLE)
    req = httpx.Request("POST", "https://x.test")
    calls = []

    def post(url, **kw):
        calls.append((url, kw))
        if url == google.TOKEN_URL:
            return httpx.Response(200, json={"access_token": "at", "expires_in": 3600}, request=req)
        if "calendar" in url:
            return httpx.Response(200, json={"htmlLink": "https://cal/e"}, request=req)
        return httpx.Response(200, json={"webViewLink": "https://tasks/t"}, request=req)

    g = google.Google(cfg)
    tz = ZoneInfo("Europe/Berlin")
    start = datetime(2025, 10, 10, 10, 0, tzinfo=tz)
    with mock.patch.object(google.httpx, "post", side_effect=post):
        made = g.add_event(Event("Zahnarzt", start, start.replace(hour=11)), "desc")
        t = g.add_task(Task("Milch", date(2025, 10, 11), ""), "n")
    assert [c[0] for c in calls].count(google.TOKEN_URL) == 1  # cached
    token_form = calls[0][1]["data"]
    assert token_form["refresh_token"] == "rtok" and token_form["grant_type"] == "refresh_token"
    ev_url, ev_kw = calls[1]
    assert ev_url.endswith("/calendars/primary/events")
    assert ev_kw["headers"] == {"Authorization": "Bearer at"}
    assert ev_kw["json"]["start"] == {"dateTime": start.isoformat(), "timeZone": "Europe/Berlin"}
    assert made.link == "https://cal/e" and made.when == "Fri 10.10. 10:00"
    task_url, task_kw = calls[2]
    assert task_url.endswith("/lists/@default/tasks")
    assert task_kw["json"]["due"] == "2025-10-11T00:00:00.000Z" and t.link == "https://tasks/t"


def test_calendar_table_names_german_weekdays():
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from voice_notes.extract import calendar_table

    table = calendar_table(datetime(2026, 11, 7, 18, 40, tzinfo=ZoneInfo("Europe/Berlin")), 4)
    assert table.splitlines() == [
        "Samstag 2026-11-07 (heute)",
        "Sonntag 2026-11-08 (morgen)",
        "Montag 2026-11-09",
        "Dienstag 2026-11-10",
    ]


def test_snap_weekday_to_the_first_occurrence():
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo

    from voice_notes.extract import Event, snap_weekday

    tz = ZoneInfo("Europe/Berlin")
    sat = datetime(2026, 11, 7, 18, 40, tzinfo=tz)
    late = datetime(2026, 11, 17, 15, 0, tzinfo=tz)  # Tuesday a week too late
    ev = Event("Telefonat", late, late + timedelta(minutes=30))
    snapped = snap_weekday(ev, "Nächsten Dienstag 15 Uhr Telefonat", sat)
    assert snapped.start == datetime(2026, 11, 10, 15, 0, tzinfo=tz)
    assert snapped.end - snapped.start == timedelta(minutes=30)
    # "übernächsten" or "nächste Woche" keep the model's date; so do dates already right.
    assert snap_weekday(ev, "Übernächsten Dienstag Telefonat", sat) == ev
    assert snap_weekday(ev, "Dienstag nächste Woche Telefonat", sat) == ev
    right = Event("x", late - timedelta(days=7), late - timedelta(days=7, minutes=-30))
    assert snap_weekday(right, "Dienstag 15 Uhr", sat) == right
    # A weekday the date does not fall on is not touched.
    assert snap_weekday(ev, "Mittwoch Telefonat", sat) == ev


def test_tab_title_names_the_app(route_env):
    client = route_env[0]
    assert "<title>Voice notes</title>" in client.get("/", headers=PROXY).text
    assert "<title>Archive · Voice notes</title>" in client.get("/archive", headers=PROXY).text


def test_the_menu_can_be_hidden_and_stays_so(env) -> None:
    client = env[0]
    r = client.get("/settings?menu=off&a=1", headers=PROXY, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/settings?a=1"
    assert r.headers["set-cookie"].startswith("menu=off; Max-Age=")
    page = client.get("/settings", headers=PROXY).text
    assert '<nav class="side' in page and 'href="?menu=off">« ' in page
    page = client.get("/settings", headers={**PROXY, "Cookie": "menu=off"}).text
    assert '<nav class="side' not in page and 'href="?menu=on">☰ ' in page
