# CLAUDE.md for voice-notes

A small FastAPI service: the watch uploads Ogg Opus notes in parts, a worker thread transcribes
them, and a server-rendered page lists them. `README.md` holds the API and the settings.

- `just ci` (ruff check, ruff format check, pytest) must pass before a commit.
- `store.py` owns the disk layout and the note states (`receiving` → `stored` → `done` or
  `failed`). Part writes stay idempotent: the watch resends anything it did not see acknowledged,
  and deletes a note from its queue only on `"complete": true`.
- `tenants.py` keeps people apart: a route reaches notes only through its `Me` (proxy header) or
  `Watch` (upload token) tenant, never through the shared `cfg`. A new personal setting goes into
  `PERSONAL` there, or it leaks the owner's value to everyone; `tests/test_tenants.py` guards it.
- The page lives behind a reverse proxy under a path prefix. Write links root-absolute
  (`href="/..."`, `action="/..."`, `src="/..."`) and never build URLs in script from
  `location`; the proxy rewrites HTML attributes, not JavaScript (the recorder takes its base from its form's `action`).
- The page speaks English and German: the code holds the English text in `t()` (scripts: `say()`),
  `i18n.py` the German. `tests/test_i18n.py` fails on a missing or unused pair.
- The README's screenshots show the page as it is now: after a change to it run `just screenshots`
  and commit the pictures with it. They hold made-up notes only.
- No secret has a default. The deployment (Docker Compose on the Pi) provides them; this repo
  holds code only, no notes and no keys.
