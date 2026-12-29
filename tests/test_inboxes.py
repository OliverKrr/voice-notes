"""The inboxes on the settings page: words and a switch, for those they are meant for."""

import json

import pytest
from test_app import put
from test_tenants import OTHER, OWNER, as_user, bearer, service

from voice_notes import jev
from voice_notes.hooks import Hook, parse
from voice_notes.tenants import Tenants

SPACES = {"coach": ("coaching",), "dev": ("server",), "money": ("budget",)}
BOOKS = Hook("http://books.test/voice", ("expense",), "s", label="Expenses")


@pytest.fixture
def env(tmp_path):
    root = tmp_path / "inbox"
    for s in SPACES:
        (root / s).mkdir(parents=True)

    def make(transcript="hallo", **extra):
        given = {"inbox_dir": root, "inboxes": SPACES | {"gone": ("gone",)}} | extra
        return *service(tmp_path / "data", transcript, **given)[:2], root

    return make


def save(client, space, keywords, on=True, who=OWNER):
    data = {"space": space, "keywords": keywords} | ({"on": "on"} if on else {})
    return client.post("/settings/inbox", headers=as_user(who), data=data)


def files(root):
    return {s: len(list((root / s).iterdir())) for s in SPACES}


def test_words_can_be_changed_and_survive_a_restart(env):
    client, tenants, root = env("Haushalt: Strom prüfen")
    page = client.get("/settings", headers=as_user(OWNER)).text
    assert page.count('action="/settings/inbox"') == 3 and "gone" not in page
    assert save(client, "money", "Budget, Haushalt").status_code == 303
    t = tenants.get(OWNER)
    put(client, "n1", 0, 1, b"x", headers=bearer(t))
    assert files(root) == {"coach": 0, "dev": 0, "money": 1}
    assert "Filed to the Money inbox" in client.get("/archive", headers=as_user(OWNER)).text
    again = Tenants(tenants._base).get(OWNER).cfg
    assert again.inboxes == t.cfg.inboxes and again.inboxes["money"] == ("budget", "haushalt")
    # No words at all is a choice too: only the page, the watch and Jev reach it then.
    assert save(client, "money", "").status_code == 303 and t.cfg.inboxes["money"] == ()


def test_switched_off_it_takes_nothing_from_anywhere(env):
    client, tenants, root = env("Budget: Strom prüfen")
    save(client, "money", "budget", on=False)
    t = tenants.get(OWNER)
    put(client, "n1", 0, 1, b"x", headers=bearer(t))
    url = "/api/notes/n2/parts/0?total=1&recorded=1760000000&duration=5&target=money"
    client.post(url, content=b"x", headers=bearer(t))
    to = {"target": "inbox:money"}
    assert client.post("/notes/n1/send", headers=as_user(OWNER), data=to).status_code == 404
    many = to | {"action": "send", "ids": ["n1", "n2"]}
    assert client.post("/notes/bulk", headers=as_user(OWNER), data=many).status_code == 404
    assert files(root)["money"] == 0 and "inbox:money" not in t.worker.categories()
    # It stays on the page, its words stay its own, and it can be switched on again.
    assert "already belongs to Inbox: Money" in save(client, "dev", "budget").text
    save(client, "money", "budget")
    assert client.post("/notes/n1/send", headers=as_user(OWNER), data=to).status_code == 303
    assert files(root)["money"] == 1


@pytest.mark.parametrize("space", SPACES)
def test_every_way_leads_to_every_inbox(env, space):
    client, tenants, root = env("ohne Stichwort")
    t = tenants.get(OWNER)
    url = f"/api/notes/w1/parts/0?total=1&recorded=1760000000&duration=5&target={space}"
    client.post(url, content=b"x", headers=bearer(t))
    for i in ("n1", "n2", "n3"):
        put(client, i, 0, 1, b"x", headers=bearer(t))
    page = client.get("/", headers=as_user(OWNER)).text
    assert page.count(f'<option value="inbox:{space}">') == 3 * 2 + 2  # each note and the bulk bar
    to = {"target": f"inbox:{space}"}
    client.post("/notes/n1/send", headers=as_user(OWNER), data=to)
    many = to | {"action": "send", "ids": ["n2", "n3"]}
    client.post("/notes/bulk", headers=as_user(OWNER), data=many)
    assert files(root)[space] == 4 == sum(files(root).values())
    assert space in jev.criteria(t.worker.routes())[f"inbox:{space}"]


@pytest.mark.parametrize(
    "word, said",
    [
        ("das", "too common"),
        ("Arbeit", "already belongs to Work mail"),
        ("coaching", "already belongs to Inbox: Coach"),
        ("expense", "already belongs to Expenses"),
        ("termin", "already belongs to Calendar"),
    ],
)
def test_refused_and_shown_again(env, word, said):
    client, tenants, _ = env(hooks={"books": BOOKS})
    r = save(client, "money", f"budget, {word}", on=False)
    assert r.status_code == 400 and said in r.text and f"budget, {word.lower()}" in r.text
    assert r.text.count('class="error"') == 1
    cfg = tenants.get(OWNER).cfg
    assert cfg.inboxes["money"] == ("budget",) and cfg.inboxes_off == ()


def test_the_page_makes_no_inbox(env):
    client, tenants, root = env()
    for name in ("gone", "new", "../coach", "", "."):
        assert save(client, name, "x").status_code == 404
    path = tenants.get(OWNER).dir / "profile.json"
    profile = json.loads(path.read_text())
    path.write_text(json.dumps(profile | {"inboxes": {"new": {"keywords": ["x"], "on": True}}}))
    assert "new" not in Tenants(tenants._base).get(OWNER).cfg.inboxes
    assert sorted(p.name for p in root.iterdir()) == sorted(SPACES)


def test_nobody_else_sees_or_reaches_them(env):
    client, tenants, root = env("Coaching: hallo")
    t = tenants.get(OTHER)
    put(client, "n1", 0, 1, b"x", headers=bearer(t))
    url = "/api/notes/n2/parts/0?total=1&recorded=1760000000&duration=5&target=coach"
    client.post(url, content=b"x", headers=bearer(t))
    for path in ("/settings", "/", "/archive"):
        page = client.get(path, headers=as_user(OTHER)).text
        assert "settings/inbox" not in page and "Claude inbox" not in page
        assert 'option value="inbox:' not in page.replace('value="inbox:coach" selected', "")
    for space in SPACES:
        assert save(client, space, "x", who=OTHER).status_code == 404
        to = {"target": f"inbox:{space}"}
        assert client.post("/notes/n1/send", headers=as_user(OTHER), data=to).status_code == 404
        many = to | {"action": "send", "ids": ["n1", "n2"]}
        assert client.post("/notes/bulk", headers=as_user(OTHER), data=many).status_code == 404
    # Not even through a profile that says so.
    path = t.dir / "profile.json"
    profile = json.loads(path.read_text())
    path.write_text(json.dumps(profile | {"inboxes": {"coach": {"keywords": ["x"], "on": True}}}))
    assert Tenants(tenants._base).get(OTHER).worker.routes() == ()
    assert sum(files(root).values()) == 0


def test_a_hook_goes_by_its_label(env):
    env_vars = {"NOTES_HOOK_BOOKS_SECRET": "s", "NOTES_HOOK_BOOKS_LABEL": "Expenses"}
    assert parse("books=http://books.test/voice|expense", env_vars) == {"books": BOOKS}
    client, tenants, _ = env("Expense: 5 Euro", hooks={"books": BOOKS})
    t = tenants.get(OWNER)
    assert "'Expenses'" in jev.criteria(t.worker.routes())["hook:books"]
    put(client, "n1", 0, 1, b"x", headers=bearer(t))
    page = client.get("/archive", headers=as_user(OWNER)).text
    assert "Added to Expenses: booked" in page and "Expenses (1)" in page
    assert t.store.get("n1").category == "hook:books"
