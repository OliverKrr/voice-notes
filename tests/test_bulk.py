"""One action on several notes, and the words that mean spending."""

import pytest
from test_app import put
from test_tenants import OTHER, as_user, bearer, service

from voice_notes import hooks, route

BOOK = hooks.Hook("http://books.test/voice", ("ausgabe",), "hs", ("einkaufen", "eingekauft"))


@pytest.fixture
def several(tmp_path):
    client, tenants, log = service(tmp_path, hooks={"books": BOOK})
    t = tenants.get(OTHER)
    for n in ("n1", "n2", "n3", "n4", "n5"):
        put(client, n, 0, 1, b"x", headers=bearer(t))

    def do(action, ids, who=OTHER, **more):
        data = {"action": action, "ids": ids} | more
        return client.post("/notes/bulk", data=data, headers=as_user(who))

    return client, t, log, do


def test_archive_category_delete(several):
    client, t, _, do = several
    r = do("archive", ["n1", "n2", "gone"])
    assert (r.status_code, r.headers["location"]) == (303, "/?done=archive-2-1")
    page = client.get("/?done=archive-2-1", headers=as_user(OTHER)).text
    assert "2 notes archived. 1 could not be" in page and 'id="n1"' not in page
    assert t.store.get("n1").archived_at and not t.store.get("n3").archived_at
    do("category", ["n1", "n3"], category="hook:books")
    assert [t.store.get(n).category for n in ("n1", "n2", "n3")] == ["hook:books", "", "hook:books"]
    assert do("delete", ["n1", "n3"], page="/archive").headers["location"].startswith("/archive?")
    assert t.store.get("n1") is None and t.store.get("n2") is not None


def test_send_a_few_now_and_many_afterwards(several):
    _, t, log, do = several
    assert do("send", ["n1"], target="hook:books").headers["location"] == "/?done=send-1-0"
    r = do("send", ["n2", "n3", "n4", "n5"], target="hook:books")
    assert r.headers["location"] == "/?done=sending-4-0"
    assert [x[2] for x in log] == ["n1", "n2", "n3", "n4", "n5"]
    assert t.store.get("n5").archived_at


def test_refused(several):
    client, t, _, do = several
    assert do("send", ["n1"], target="nope").status_code == 404
    assert do("category", ["n1"], category="nope").status_code == 404
    assert do("explode", ["n1"]).status_code == 422
    assert do("archive", [], page="https://evil.test").status_code == 422
    assert client.post("/notes/bulk", data={"action": "delete", "ids": "n1"}).status_code == 403
    do("delete", ["n1"], who="third@example.test")  # someone else's note is not theirs to delete
    assert t.store.get("n1") is not None
    assert "<script>x" not in client.get("/?done=<script>x", headers=as_user(OTHER)).text


@pytest.mark.parametrize(
    "text,hit",
    [
        ("Ich war einkaufen, 23 Euro 50 beim Markt.", True),
        ("Heute eingekauft für 12,40 €", True),
        ("Ich habe gestern im Laden für 31 Euro eingekauft.", True),
        ("Wir waren kurz einkaufen. Das hat 8 € gekostet.", True),
        ("Einkaufen: Milch, 2 Liter Saft und Brot", False),
        ("Ich muss noch einkaufen, höchstens 20 Euro.", False),
        ("Morgen gehen wir einkaufen. Das Ticket kostet 5 Euro.", False),
        ("Ausgabe: Brot", True),  # addressed by name, no amount needed
        ("Aufgabe: für 20 Euro einkaufen", False),
    ],
)
def test_words_that_mean_spending(text, hit):
    task = route.Route(route.TASK, ("aufgabe",))
    got = route.match(text, (task, route.Route("hook:books", BOOK.keywords, BOOK.money_keywords)))
    assert (got is not None and got[0].target == "hook:books") is hit


def test_hook_spec_with_money_words():
    env = {"NOTES_HOOK_BOOKS_SECRET": "hs"}
    spec = "books=http://books.test/voice|ausgabe|Einkaufen, eingekauft"
    assert hooks.parse(spec, env) == {"books": BOOK}
    with pytest.raises(ValueError):
        hooks.parse(spec + "|x", env)
