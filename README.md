# voice-notes

Receives voice notes from the Voice Notes watch app (garmin-connectiq), transcribes them with
Whisper through an OpenAI-compatible API (Scaleway by default) and lists them on a web page with
the audio, an editable transcript, and share buttons for the phone's share sheet.

## API

Every `/api` call needs `Authorization: Bearer <NOTES_UPLOAD_TOKEN>`.

- `POST /api/notes/<id>/parts/<n>?total=<N>&recorded=<unix s>&duration=<s>`, body: part `n` of
  the note's Ogg file (at most 64 KB). The watch picks `<id>` (letters, digits, `-`) and sends
  parts 0..N-1 in any order. Each call is idempotent; the answer is
  `{"id", "received", "total", "complete"}`. When the last part arrives the note is joined and
  queued for transcription. A note with one part is a single call.
- `GET /api/notes?since=<unix s>`: complete notes, newest first, with transcript and status.

## Web page

`/`, `/settings` and `/notes/<id>/...` answer only requests that carry the proxy header
(`NOTES_PROXY_HEADER`, default `X-Notes-Proxy-Secret`, equal to `NOTES_PROXY_SECRET`). An
authenticating reverse proxy adds it and maps the page under its own path prefix; the page's
links are root-absolute and the proxy rewrites them. `/settings` shows the upload URL and token
for the watch app's settings. The page also records: its Record button uses the browser's
MediaRecorder (WebM/Opus in Chrome) and uploads through `POST /notes/<id>/parts/<n>`, the same
part logic as the API, behind the proxy instead of the token.

## Mail to work

With `NOTES_SMTP_HOST` and `NOTES_WORK_MAIL_TO` set, a note whose transcript starts with a work
keyword ("Arbeit: …", "Für die Arbeit, …", "Das ist für die Arbeit. …"; the keywords are
`NOTES_WORK_KEYWORDS`) is mailed there once, right after transcription: the transcript in the
body, the audio attached. "Transcribe again" does not mail it a second time. Every transcribed note
also gets a "Mail to work" button, and the page shows when a note was mailed or why the mail failed.

## Install on the phone

`/static/manifest.webmanifest` and the icons beside it need no proxy header, because Chrome
fetches them without the page's login cookie; route `/static/` to the service publicly. With
`NOTES_PUBLIC_STATIC_URL` set, the page links them, and Chrome's menu offers "Install app",
which opens `NOTES_PAGE_URL` full screen. `src/voice_notes/static/icon.svg` is the icon source
(`rsvg-convert -w 512 -h 512 icon.svg -o icon-512.png`, and 192 likewise).

## Configuration

| Variable | Default | Meaning |
| --- | --- | --- |
| `NOTES_DATA_DIR` | `/data` | SQLite database, `audio/<id>.ogg`, `parts/` |
| `NOTES_UPLOAD_TOKEN` | required | Bearer token of the API |
| `NOTES_PROXY_SECRET` | required | Value of the proxy header |
| `NOTES_PUBLIC_UPLOAD_URL` | empty | Shown on the settings page |
| `NOTES_PUBLIC_STATIC_URL` | empty | Public URL of `/static`; set it to make the page installable |
| `NOTES_PAGE_URL` | `/` | The page's URL path behind the proxy: the installed app's start URL and scope |
| `NOTES_STT_URL` | `https://api.scaleway.ai/v1` | OpenAI-compatible base URL |
| `NOTES_STT_KEY` | empty | API key; without one every note shows "transcription failed" |
| `NOTES_STT_MODEL` | `whisper-large-v3` | Model name at that endpoint |
| `NOTES_STT_LANGUAGE` | `de` | Empty lets the model detect it |
| `NOTES_TIMEZONE` | `Europe/Berlin` | For the dates on the page |
| `NOTES_SMTP_HOST` | empty | SMTP server (STARTTLS); empty turns work mail off |
| `NOTES_SMTP_PORT` | `587` | |
| `NOTES_SMTP_USER` | empty | Login and sender address |
| `NOTES_SMTP_PASSWORD` | empty | |
| `NOTES_WORK_MAIL_TO` | empty | Recipient of work notes; empty turns work mail off |
| `NOTES_WORK_KEYWORDS` | `arbeit,work` | Words that mark a note as work when it starts with one |

## Develop

```sh
just ci     # ruff + pytest
just dev    # serve on :8080 with throwaway secrets, data in .data/
```
