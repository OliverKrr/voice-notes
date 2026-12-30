"""Notifications: one message per note that came in, to its own person, and none for the rest."""

import json

import pytest
from test_tenants import OTHER, OWNER, as_user, bearer, service

from voice_notes import pages

SUB = {"what": "on", "endpoint": "https://push.example/1", "p256dh": "k", "auth": "a"}


@pytest.fixture
def box(tmp_path):
    d = tmp_path / "push"
    d.mkdir()
    (d / "public-key").write_text("BKey\n")
    return d


def events(box):
    out = [json.loads(f.read_text()) for f in sorted(box.glob("*.json"))]
    for f in box.glob("*.json"):
        f.unlink()
    return out


def start(tmp_path, box, transcript, lang="en", **extra):
    c, tenants, _ = service(tmp_path, transcript, push_dir=box, **extra)
    c.post("/push", data=SUB, headers=as_user(OWNER) | {"Accept-Language": lang})
    [sub] = events(box)
    assert sub["type"] == "subscribe" and sub["user"] == OWNER
    return c, tenants


def note(c, tenants, note_id="n1", who=OWNER, **kw):
    c.post(
        f"/api/notes/{note_id}/parts/0",
        params={"total": 1, "recorded": 1760000000, "duration": 5, **kw},
        content=b"OggS",
        headers=bearer(tenants.get(who)),
    )


def test_a_note_that_waits_says_so(tmp_path, box):
    c, tenants = start(tmp_path, box, "Milch kaufen")
    note(c, tenants)
    [ev] = events(box)
    assert ev == {
        "type": "push",
        "user": OWNER,
        "title": "New note",
        "body": "Milch kaufen",
        "url": "#n1",
        "tag": "n1",
    }


def test_a_note_that_was_sent_says_where_and_links_the_archive(tmp_path, box):
    c, tenants = start(tmp_path, box, "Arbeit: Bericht", lang="de")
    note(c, tenants)
    [ev] = events(box)
    assert (ev["title"], ev["url"]) == ("Gesendet: Arbeitsmail", "archive#n1")


def test_what_failed_is_told(tmp_path, box):
    c, tenants = start(tmp_path, box, "Arbeit: Bericht")
    worker = tenants.get(OWNER).worker

    def broken(*_):
        raise RuntimeError("no connection")

    worker._send = broken
    note(c, tenants)
    worker._fn = broken
    note(c, tenants, "n2")
    not_sent, not_heard = events(box)
    assert not_sent["title"] == "Not sent: Work mail" and not_sent["url"] == "#n1"
    assert (not_heard["title"], not_heard["body"]) == ("Note not transcribed", "no connection")


def test_only_who_asked_is_told_and_nothing_done_on_the_page(tmp_path, box):
    c, tenants = start(tmp_path, box, "Milch")
    note(c, tenants, who=OTHER)
    assert events(box) == []
    note(c, tenants)
    events(box)
    c.post("/notes/n1/send", data={"target": "work"}, headers=as_user(OWNER))
    c.post("/notes/n1/archive", headers=as_user(OWNER))
    assert events(box) == []


def test_a_broken_sender_does_not_stop_the_note(tmp_path, box):
    c, tenants = start(tmp_path, box, "Arbeit: Bericht")
    box.chmod(0o500)
    try:
        note(c, tenants)
    finally:
        box.chmod(0o700)
    assert tenants.get(OWNER).store.get("n1").mailed_at


def test_the_page_offers_it_only_with_a_sender(tmp_path, box):
    c, _, _ = service(tmp_path, push_dir=box)
    assert 'data-key="BKey"' in c.get("/settings", headers=as_user(OWNER)).text
    assert c.get("/sw.js", headers=as_user(OWNER)).text == pages.SW_JS
    assert c.get("/sw.js").status_code == 403
    assert c.post("/push", data=SUB).status_code == 403
    assert c.post("/push", data={"what": "all"}, headers=as_user(OWNER)).status_code == 404
    for what in ("test", "off"):
        assert c.post("/push", data=SUB | {"what": what}, headers=as_user(OWNER)).is_success
    assert [ev["type"] for ev in events(box)] == ["push", "unsubscribe"]
    (box / "public-key").unlink()
    assert "data-key" not in c.get("/settings", headers=as_user(OWNER)).text
    assert c.post("/push", data=SUB, headers=as_user(OWNER)).status_code == 404
