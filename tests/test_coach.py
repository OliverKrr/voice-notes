"""The coaching server as a target: one address for all, one key per person."""

import json
import stat

import httpx
import pytest
from test_app import put
from test_tenants import OTHER, OWNER, as_user, bearer, service

from voice_notes import hooks, jev, route
from voice_notes.hooks import Hook
from voice_notes.tenants import Tenants

URL = "https://coach.test/capture"


@pytest.fixture
def server(monkeypatch):
    """A coaching server that knows the key `good`; it answers what the test sets."""
    seen = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.headers["authorization"] != "Bearer good":
            return httpx.Response(401)
        return httpx.Response(200, json={"title": "coaching journal"})

    client = httpx.Client(transport=httpx.MockTransport(handle))
    monkeypatch.setattr(hooks.httpx, "get", client.get)
    monkeypatch.setattr(hooks.httpx, "post", client.post)
    return seen


def connect(client, key="good", who=OTHER):
    return client.post("/settings/coach", headers=as_user(who), data={"key": key})


def talk(client, t, note="w1", target="coach"):
    url = f"/api/notes/{note}/parts/0?total=1&recorded=1760000000&duration=5&target={target}"
    client.post(url, content=b"x", headers=bearer(t))


def test_talk_to_coach_reaches_the_journal_whatever_is_said(tmp_path, server):
    client, tenants, _ = service(tmp_path, "Termin: Wade zieht", coach_url=URL)
    t = tenants.get(OTHER)
    assert connect(client).status_code == 303
    t.worker._post = hooks.post
    talk(client, t)
    sent = server[-1]
    assert str(sent.url) == URL and sent.headers["authorization"] == "Bearer good"
    assert json.loads(sent.content) == {
        "id": "w1",
        "recorded_at": 1760000000,
        "transcript": "Termin: Wade zieht",
    }
    n = t.store.get("w1")
    assert n.category == route.COACH and n.sent_via == "watch" and n.archived_at
    page = client.get("/archive", headers=as_user(OTHER)).text
    assert "Added to Coach: coaching journal from the watch" in page and "Coach (1)" in page


def test_a_word_and_the_page_reach_it_too(tmp_path, server):
    client, tenants, log = service(tmp_path, "Coach: Wade zieht", coach_url=URL)
    t = tenants.get(OTHER)
    put(client, "n1", 0, 1, b"x", headers=bearer(t))
    assert log == [] and route.COACH not in client.get("/", headers=as_user(OTHER)).text
    connect(client)
    put(client, "n2", 0, 1, b"x", headers=bearer(t))
    client.post("/notes/n1/send", headers=as_user(OTHER), data={"target": route.COACH})
    assert log == [(route.COACH, OTHER, "n2"), (route.COACH, OTHER, "n1")]
    assert "coach" in jev.criteria(t.worker.routes())[route.COACH]


def test_the_key_is_checked_kept_private_and_taken_back(tmp_path, server):
    client, tenants, _ = service(tmp_path, coach_url=URL)
    for bad in ("wrong", "schlüssel", "two words"):
        r = connect(client, bad)
        assert r.status_code == 400 and "does not know this key" in r.text
    assert not tenants.get(OTHER).cfg.can_coach
    connect(client, " good ")
    t = tenants.get(OTHER)
    page = client.get("/settings", headers=as_user(OTHER)).text
    assert "Connected." in page and "good" not in page
    assert stat.S_IMODE((t.dir / "secrets.json").stat().st_mode) == 0o600
    assert Tenants(tenants._base).get(OTHER).cfg.coach_key == "good"  # survives a restart
    assert not tenants.get(OWNER).cfg.can_coach  # and is nobody else's
    connect(client, "")
    assert (
        not t.cfg.can_coach and 'name="key"' in client.get("/settings", headers=as_user(OTHER)).text
    )


def test_a_silent_server_changes_nothing(tmp_path, monkeypatch):
    def down(*_, **__):
        raise httpx.ConnectError("down")

    client, tenants, _ = service(tmp_path, coach_url=URL)
    monkeypatch.setattr(hooks.httpx, "get", down)
    r = connect(client)
    assert r.status_code == 400 and "did not answer" in r.text
    assert not tenants.get(OTHER).cfg.can_coach


def test_a_failed_note_waits_with_a_button(tmp_path, server):
    client, tenants, _ = service(tmp_path, coach_url=URL)
    connect(client)
    t = tenants.get(OTHER)
    t.worker._post = lambda *_: (_ for _ in ()).throw(httpx.ConnectError("down"))
    talk(client, t)
    page = client.get("/", headers=as_user(OTHER)).text
    assert "Adding it failed" in page and "Send: Coach" in page


def test_without_a_connection_the_inbox_takes_it_as_before(tmp_path, server):
    root = tmp_path / "inbox"
    (root / "coach").mkdir(parents=True)
    extra = {"inbox_dir": root, "inboxes": {"coach": ("coach",)}, "coach_url": URL}
    client, tenants, log = service(tmp_path / "data", "hallo", **extra)
    t = tenants.get(OWNER)
    talk(client, t)
    assert len(list((root / "coach").iterdir())) == 1 and log == []
    connect(client, who=OWNER)
    talk(client, t, "w2")
    assert len(list((root / "coach").iterdir())) == 1 and log == [(route.COACH, OWNER, "w2")]


def test_not_offered_without_an_address(tmp_path, server):
    client, _, _ = service(tmp_path, hooks={"coach": Hook("http://h.test", ("hook",), "s")})
    assert "settings/coach" not in client.get("/settings", headers=as_user(OTHER)).text
    assert connect(client).status_code == 404 and server == []
