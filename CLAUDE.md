# CLAUDE.md for voice-notes

A small FastAPI service: the watch uploads Ogg Opus notes in parts, a worker thread transcribes
them, and a server-rendered page lists them. `README.md` holds the API and the settings.

- `just ci` (ruff check, ruff format check, pytest) must pass before a commit.
- `store.py` owns the disk layout and the note states (`receiving` → `stored` → `done` or
  `failed`). Part writes stay idempotent: the watch resends anything it did not see acknowledged,
  and deletes a note from its queue only on `"complete": true`.
- The page lives behind a reverse proxy under a path prefix. Write links root-absolute
  (`href="/..."`, `action="/..."`, `src="/..."`) and never build URLs in script from
  `location`; the proxy rewrites HTML attributes, not JavaScript (the recorder takes its base from its form's `action`).
- No secret has a default. The deployment (Docker Compose on the Pi) provides them; this repo
  holds code only, no notes and no keys.
