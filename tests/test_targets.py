"""Mail targets people make themselves."""

import json

import pytest
from test_app import make_config, put
from test_tenants import OTHER, OWNER, as_user, bearer, service

from voice_notes import jev, mail
from voice_notes.config import GMAIL_SCOPE
from voice_notes.hooks import Hook
from voice_notes.route import MAIL, Route, match
from voice_notes.store import Store
from voice_notes.tenants import MAX_MAILS, Tenants
from voice_notes.transcribe import Worker

ANNA = {"name": "Anna", "to": "anna@example.test", "keywords": "Anna"}


def setup(tmp_path, transcript="Anna: bis morgen", **extra):
    client, tenants, log = service(tmp_path, transcript, **extra)
    tenants.link_google(tenants.get(OTHER), "r", (GMAIL_SCOPE,))
    return client, tenants, log


def save(client, who=OTHER, target="", **form):
    return client.post("/settings/mail", headers=as_user(who), data={"target": target} | form)


def mine(tenants, who=OTHER):
    return [m for m in tenants.get(who).cfg.mails if not m.removed]


@pytest.mark.parametrize(
    "text, rest",
    [
        ("Anna: kommst du morgen?", "kommst du morgen?"),
        ("Anna. Kommst du?", "Kommst du?"),
        ("Für Anna, bitte Brot kaufen", "bitte Brot kaufen"),
        ("Anna – bis morgen", "bis morgen"),
        ("Anna hat morgen Geburtstag, Geschenk besorgen", None),
        ("Für Anna ein Geschenk kaufen", None),
        ("Anna-Lena: anrufen", None),
        ("anna.b@example.test anschreiben", None),
        ("Heute Anna: angerufen", None),
    ],
)
def test_own_targets_need_a_stop_after_the_word(text, rest):
    hit = match(text, (Route(f"{MAIL}1", ("anna",), strict=True),))
    assert (hit[1] if hit else None) == rest


def test_the_longest_word_wins_then_the_order():
    a, b, c = Route("a", ("anna",)), Route("b", ("anna arbeit",)), Route("c", ("anna",))
    assert match("Anna Arbeit: hallo", (a, b))[0] is b
    assert match("Anna: hallo", (a, b))[0] is a
    assert match("Anna: hallo", (c, a))[0] is c


def test_add_rename_remove(tmp_path):
    client, tenants, log = setup(tmp_path)
    t = tenants.get(OTHER)
    assert save(client, **ANNA).status_code == 303
    new = mine(tenants)[-1]
    assert new.id.startswith(MAIL) and (new.name, new.keywords, new.jev) == (
        "Anna",
        ("anna",),
        False,
    )
    put(client, "n1", 0, 1, b"x", headers=bearer(t))
    assert log == [("mail", OTHER, "anna@example.test", "n1")]
    note = t.store.get("n1")
    assert (note.category, note.mailed_to, note.sent_via) == (new.id, new.id, "keyword")

    assert save(client, target=new.id, **ANNA | {"name": "Anna B."}).status_code == 303
    page = client.get("/archive", headers=as_user(OTHER)).text
    assert "Mailed to Anna B. " in page and "Anna B. (1)" in page and new.id not in _shown(page)

    gone = {"target": new.id}
    assert (
        client.post("/settings/mail/remove", headers=as_user(OTHER), data=gone).status_code == 303
    )
    assert "Mailed to Anna B. " in client.get("/archive", headers=as_user(OTHER)).text
    saved = json.loads((t.dir / "profile.json").read_text())["targets"][-1]
    assert saved["removed"] and saved["to"] == "" and saved["keywords"] == []
    assert new.id not in t.worker.categories() and new.id not in {
        r.target for r in t.worker.routes()
    }
    put(client, "n2", 0, 1, b"x", headers=bearer(t))
    assert len(log) == 1
    for path in ("/settings/mail/remove", "/settings/mail"):
        assert client.post(path, headers=as_user(OTHER), data=gone).status_code == 404
    # The word is free again, and everything is still so after a restart.
    assert save(client, **ANNA).status_code == 303
    assert Tenants(tenants._base).get(OTHER).cfg.mails == t.cfg.mails


def _shown(page: str) -> str:
    import re

    return re.sub(r"<[^>]*>", "", page)


def test_settings_of_older_versions_become_the_first_two(tmp_path):
    home = tmp_path / "users" / Tenants._id(OTHER)
    home.mkdir(parents=True)
    old = {"work_mail_to": "w@example.test", "work_keywords": ["büro"], "private_mail_to": ""}
    (home / "profile.json").write_text(json.dumps({"email": OTHER, "settings": old}))
    (home / "secrets.json").write_text(json.dumps({"upload_token": "hers"}))
    client, tenants, log = setup(tmp_path, "Büro Bericht fertig")
    t = tenants.get(OTHER)
    assert [(m.id, m.to, m.jev) for m in t.cfg.mails] == [
        ("work", "w@example.test", True),
        ("private", "", True),
    ]
    # Work and private match without a stop, as they always did, also once the list is saved.
    save(client, **ANNA)
    put(client, "n1", 0, 1, b"x", headers=bearer(t))
    assert log == [("mail", OTHER, "w@example.test", "n1")]
    profile = json.loads((home / "profile.json").read_text())
    assert profile["settings"] == old and len(profile["targets"]) == 3
    # The other settings leave both alone.
    client.post("/settings", headers=as_user(OTHER), data={"task_keywords": "todo"})
    after = json.loads((home / "profile.json").read_text())
    assert after["settings"].items() >= old.items() and after["targets"] == profile["targets"]


def test_targets_stay_with_their_person(tmp_path):
    client, tenants, log = setup(tmp_path)
    save(client, OWNER, **ANNA)
    theirs = mine(tenants, OWNER)[-1].id
    assert "anna@" not in client.get("/settings", headers=as_user(OTHER)).text
    assert save(client, target=theirs, **ANNA).status_code == 404
    put(client, "n1", 0, 1, b"x", headers=bearer(tenants.get(OTHER)))
    assert log == []
    r = client.post("/notes/n1/send", headers=as_user(OTHER), data={"target": theirs})
    assert r.status_code == 404 and log == []


@pytest.mark.parametrize(
    "form, said",
    [
        ({"to": "a@b.test\nBcc: x"}, "not a mail address"),
        ({"to": ""}, "not a mail address"),
        ({"name": " "}, "needs a name"),
        ({"name": "work MAIL"}, "already a target called"),
        ({"keywords": "Arbeit"}, "already belongs to Work mail"),
        ({"keywords": "to do"}, "already belongs to Task"),
        ({"keywords": "Ausgabe"}, "already belongs to Books"),
        ({"keywords": "das"}, "too common"),
        ({"keywords": "für die"}, "too common"),
    ],
)
def test_refused_and_shown_again(tmp_path, form, said):
    hooks = {"books": Hook("http://books.test/voice", ("ausgabe",), "s", ("einkaufen",))}
    client, tenants, _ = setup(tmp_path, hooks=hooks)
    r = save(client, **ANNA | form)
    assert r.status_code == 400 and said in r.text and len(mine(tenants)) == 2
    assert (form.get("to", "anna@example.test").split("\n")[0]) in r.text


def test_an_inbox_word_is_refused_only_for_whom_the_inbox_is(tmp_path):
    (tmp_path / "inbox" / "coach").mkdir(parents=True)
    inboxes = dict(inbox_dir=tmp_path / "inbox", inboxes={"coach": ("coaching",)})
    client, _, _ = setup(tmp_path / "data", **inboxes)
    form = ANNA | {"keywords": "coaching"}
    assert "already belongs to Inbox: coach" in save(client, OWNER, **form).text
    assert save(client, OTHER, **form).status_code == 303  # and learns nothing of it


def test_only_mail_and_only_so_many(tmp_path):
    client, tenants, _ = setup(tmp_path)
    save(client, **ANNA | {"type": "hook", "url": "http://127.0.0.1/"})
    assert mine(tenants)[-1].id.startswith(MAIL)
    for i in range(MAX_MAILS - 3):
        assert save(client, name=f"P{i}", to="p@example.test", keywords="").status_code == 303
    r = save(client, name="one more", to="p@example.test")
    assert r.status_code == 400 and "are the limit" in r.text
    assert len(mine(tenants)) == MAX_MAILS


def test_daily_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(mail, "DAILY", 2)
    client, tenants, log = setup(tmp_path)
    t = tenants.get(OTHER)
    save(client, **ANNA)
    for i in range(3):
        put(client, f"n{i}", 0, 1, b"x", headers=bearer(t))
    assert len(log) == 2
    note = t.store.get("n2")
    assert not note.archived_at and note.mail_error == mail.LIMIT
    page = client.get("/", headers=as_user(OTHER) | {"Accept-Language": "de"}).text
    assert "mehr als 30 Mails" in page
    # The owner has their own count, and a day later there is room again.
    tenants.get(OWNER)
    t.store._db.execute("UPDATE notes SET mailed_at = mailed_at - 86401 WHERE mailed_at > 0")
    client.post("/notes/n2/send", headers=as_user(OTHER), data={"target": note.category or "work"})
    assert t.worker.mail("n2", mine(tenants)[-1].id) and len(log) == 3


@pytest.mark.parametrize("allowed", [False, True])
def test_jev_sends_to_an_own_target_only_when_allowed(tmp_path, allowed):
    client, tenants, _ = setup(tmp_path, jev_key="k", jev_send_min=0.8)
    save(client, **ANNA, **({"jev": "on"} if allowed else {}))
    t, sent, asked = tenants.get(OTHER), [], {}
    target = mine(tenants)[-1].id

    def ask(_cfg, _text, options):
        asked.update(options)
        return jev.Suggestion(target, 0.99)

    store = Store(tmp_path / "w")
    store.put_part("n1", 0, 1, 1, 1, b"x")
    w = Worker(
        t.cfg,
        store,
        fn=lambda *_: "Was Anna wissen sollte",
        send=lambda *a: sent.append(a),
        ask=ask,
    )
    w.process("n1")
    assert bool(sent) == allowed and store.get("n1").category == target
    assert "Anna" in asked[target] and "anna@" not in str(asked)


def test_without_jev_the_choice_is_kept(tmp_path):
    client, tenants, _ = setup(tmp_path)
    save(client, target="work", name="Office", to="w@example.test", keywords="arbeit")
    work = mine(tenants)[0]
    assert (work.id, work.name, work.jev) == ("work", "Office", True)
    assert 'name="jev"' not in client.get("/settings", headers=as_user(OTHER)).text


def test_single_user_config_still_names_two(tmp_path):
    cfg = make_config(tmp_path, smtp_host="s", work_mail_to="w@example.test")
    assert list(cfg.usable_mails) == ["work"]


def test_work_and_private_are_always_offered(tmp_path):
    client, tenants, _ = setup(tmp_path)
    page = client.get("/settings", headers=as_user(OTHER)).text
    assert 'value="work"' in page and 'value="private"' in page and "/mail/remove" not in page
    for target in ("work", "private"):
        r = client.post("/settings/mail/remove", headers=as_user(OTHER), data={"target": target})
        assert r.status_code == 404
    save(client, **ANNA)
    assert client.get("/settings", headers=as_user(OTHER)).text.count("/mail/remove") == 1
    # An empty address switches one off and on again, the words stay.
    for to in ("w@example.test", "", "w@example.test"):
        assert save(client, target="work", to=to, keywords="büro").status_code == 303
        t = tenants.get(OTHER)
        assert ("work" in t.cfg.usable_mails) == bool(to)
        assert mine(tenants)[0].keywords == ("büro",)
    # One that an earlier version let go comes back, off, with its usual words.
    path = t.dir / "profile.json"
    profile = json.loads(path.read_text())
    profile["targets"][0] |= {"removed": True, "to": "", "keywords": []}
    del profile["targets"][1]
    path.write_text(json.dumps(profile))
    again = Tenants(tenants._base).get(OTHER).cfg
    assert [(m.id, m.to, m.removed) for m in again.mails[:2]] == [
        ("work", "", False),
        ("private", "", False),
    ]
    assert again.mails[0].keywords == ("arbeit", "work") and again.mails[2].name == "Anna"
