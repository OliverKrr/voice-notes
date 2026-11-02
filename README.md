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
for the watch app's settings.

## Configuration

| Variable | Default | Meaning |
| --- | --- | --- |
| `NOTES_DATA_DIR` | `/data` | SQLite database, `audio/<id>.ogg`, `parts/` |
| `NOTES_UPLOAD_TOKEN` | required | Bearer token of the API |
| `NOTES_PROXY_SECRET` | required | Value of the proxy header |
| `NOTES_PUBLIC_UPLOAD_URL` | empty | Shown on the settings page |
| `NOTES_STT_URL` | `https://api.scaleway.ai/v1` | OpenAI-compatible base URL |
| `NOTES_STT_KEY` | empty | API key; without one every note shows "transcription failed" |
| `NOTES_STT_MODEL` | `whisper-large-v3` | Model name at that endpoint |
| `NOTES_STT_LANGUAGE` | `de` | Empty lets the model detect it |
| `NOTES_TIMEZONE` | `Europe/Berlin` | For the dates on the page |

## Develop

```sh
just ci     # ruff + pytest
just dev    # serve on :8080 with throwaway secrets, data in .data/
```
