import ast
import re
import string
from html import unescape
from pathlib import Path

import pytest
from test_tenants import OTHER, OWNER, as_user, bearer, service

import voice_notes
from voice_notes import app, i18n, mail, pages

SRC = Path(voice_notes.__file__).parent
DE = {"Accept-Language": "de-DE,de;q=0.9,en;q=0.8"}


def fields(text: str) -> set[str]:
    return {name for _, name, _, _ in string.Formatter().parse(text) if name}


def used() -> set[str]:
    out = {pages.UNLINKED, mail.LIMIT, *app.DAYS, *pages.VIA.values(), *pages.ADDED.values()}
    out |= {x for pair in app.DID.values() for x in pair} | {"Notes", "Archive", "Settings"}
    out |= {"Added to {name}: {what} {via}", "Filed to the {name} inbox {when} {via}"}
    for file in SRC.glob("*.py"):
        for n in ast.walk(ast.parse(file.read_text())):
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Name):
                if n.func.id in ("t", "text", "_problem") and isinstance(n.args[0], ast.Constant):
                    out.add(n.args[0].value)
    return out


def test_every_text_has_its_translation_and_none_is_left_over():
    assert used() == set(i18n.DE)
    assert all(fields(en) == fields(de) for en, de in i18n.DE.items())
    js = pages.SHARE_JS + pages.SELECT_JS + pages.RECORD_JS + pages.PUSH_JS
    said = set(re.findall(r"say\('([^']+)'\)", js)) | {"None", "All", " note", " notes"}
    said |= {"On for this device.", "Off for this device."}
    assert said == set(i18n.SCRIPT)


@pytest.fixture
def notes(tmp_path):
    c, tenants, _ = service(tmp_path, transcript="Milch")
    for i in ("n1", "n2"):
        url = f"/api/notes/{i}/parts/0?total=1&recorded=1760000000&duration=5"
        c.post(url, content=b"OggS", headers=bearer(tenants.get(OTHER)))
    return c


@pytest.mark.parametrize("path", ["/", "/archive", "/settings", "/?done=delete-2-1"])
def test_german_pages_hold_no_english(notes, path):
    page = notes.get(path, headers=as_user(OTHER) | DE).text
    assert '<html lang="de"' in page
    shown = unescape(
        re.sub(r"<(script|style)>.*?</\1>| data-words=\"[^\"]*\"", "", page, flags=re.S)
    )
    english = [w for w in i18n.DE if len(w) > 3 and "{" not in w and i18n.DE[w] != w]
    english = [w for w in english if w not in ("open", "Notes", "calendar", "tasks", "Watch")]
    assert [w for w in english if re.search(rf"(?<![\w/-]){re.escape(w)}(?![\w=-])", shown)] == []


def test_ones_own_choice_wins_over_the_device(notes):
    assert '<html lang="en"' in notes.get("/", headers=as_user(OTHER)).text
    notes.post("/language", data={"lang": "de"}, headers=as_user(OTHER))
    assert "Aufnehmen" in notes.get("/", headers=as_user(OTHER)).text
    assert "Record</button>" in notes.get("/", headers=as_user(OWNER)).text
    # Saving the other settings keeps it.
    notes.post("/settings", data={"task_keywords": "todo"}, headers=as_user(OTHER))
    assert '<html lang="de"' in notes.get("/", headers=as_user(OTHER)).text
    notes.post("/language", data={"lang": "en"}, headers=as_user(OTHER))
    assert '<html lang="en"' in notes.get("/", headers=as_user(OTHER) | DE).text


def test_a_stranger_gets_no_tenant_from_the_language_lookup(notes, tmp_path):
    before = list((tmp_path / "users").iterdir())
    r = notes.get("/", headers={"X-Forwarded-Email": "who@example.test"} | DE)
    assert r.status_code == 403 and list((tmp_path / "users").iterdir()) == before
