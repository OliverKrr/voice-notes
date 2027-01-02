# <img src="src/voice_notes/static/icon-192.png" width="40" alt=""> voice-notes

[![ci](https://github.com/OliverKrr/voice-notes/actions/workflows/ci.yml/badge.svg)](https://github.com/OliverKrr/voice-notes/actions/workflows/ci.yml)

Receives voice notes from the [Voice Notes watch app](https://github.com/OliverKrr/garmin-connectiq/tree/main/apps/voice-notes)
for Garmin watches ([Connect IQ Store](https://apps.garmin.com/apps/e931390f-b18c-4461-b535-8c3c7205a479)), transcribes them with Whisper through an OpenAI-compatible API (Scaleway by
default) and lists them on a web page with the audio, an editable transcript, and share buttons
for the phone's share sheet. Optionally it routes each note on by its first words: to a mail
address, Google Calendar or Tasks, your AI coach's journal, or a folder an agent reads as its inbox.

![You speak into the watch, your server writes it down, and the first word sorts it to mail, calendar or an agent](docs/flow.svg)

The same with pictures, and what goes well with it: [oliverkrr.de/projects/voice-notes](https://oliverkrr.de/projects/voice-notes/)

The whole way, step by step: [One lap: from a spoken note to tomorrow's session](https://oliverkrr.de/posts/one-lap/)

| Notes | Archive | Settings |
| --- | --- | --- |
| <img src="docs/screenshots/notes-page.png" width="270" alt="Two notes with audio and transcript; one became a calendar entry, the other has a suggestion where to send it"> | <img src="docs/screenshots/archive.png" width="270" alt="Notes that were sent on, with filters for the coach, tasks, work mail and an inbox"> | <img src="docs/screenshots/settings.png" width="270" alt="The settings for sending notes on by their first word"> |

## Run your own

You need a host that runs Docker and is reachable over HTTPS from the phone (a Raspberry Pi,
a Debian VM on Proxmox or any small VPS works), an API key for an OpenAI-compatible Whisper endpoint (the default is
[Scaleway](https://www.scaleway.com/en/generative-apis/), which runs in Paris), and a reverse proxy
that authenticates you for the web page.

1. Build and start the service; it keeps everything in `/data`:

   ```sh
   docker build -t voice-notes .
   docker run -d --name voice-notes --restart unless-stopped -p 127.0.0.1:8080:8080 \
     -v voice-notes-data:/data \
     -e NOTES_UPLOAD_TOKEN="$(openssl rand -hex 32)" \
     -e NOTES_PROXY_SECRET="$(openssl rand -hex 32)" \
     -e NOTES_STT_KEY=<your key> \
     voice-notes
   ```

   Keep both generated values: the watch needs the token, the proxy needs the secret.
2. Put a proxy in front. `/api/` and `/static/` pass straight through (the API checks the bearer
   token itself); everything else needs your login and gets the proxy header. With Caddy:

   ```caddyfile
   notes.example.com {
       @open path /api/* /static/*
       handle @open {
           reverse_proxy 127.0.0.1:8080
       }
       handle {
           basic_auth {
               you <hash from `caddy hash-password`>
           }
           reverse_proxy 127.0.0.1:8080 {
               header_up X-Notes-Proxy-Secret <NOTES_PROXY_SECRET>
           }
       }
   }
   ```

3. Install the [Voice Notes watch app from the Connect IQ Store](https://apps.garmin.com/apps/e931390f-b18c-4461-b535-8c3c7205a479)
   ([source](https://github.com/OliverKrr/garmin-connectiq/tree/main/apps/voice-notes)) and set, in its settings in the Connect IQ phone app, the Upload URL
   `https://notes.example.com/api/notes` and the Upload token.
4. Record a note on the watch; it shows up on `https://notes.example.com/` once transcribed.

The service is for one person as set up here; see [Several people](#several-people) for more.

Mail, calendar and inbox routing are off until their variables are set (see
[Configuration](#configuration)).

## API

Every `/api` call needs `Authorization: Bearer <NOTES_UPLOAD_TOKEN>`.

- `POST /api/notes/<id>/parts/<n>?total=<N>&recorded=<unix s>&duration=<s>`, body: part `n` of
  the note's Ogg file (at most 64 KB). The watch picks `<id>` (letters, digits, `-`) and sends
  parts 0..N-1 in any order. Each call is idempotent; the answer is
  `{"id", "received", "total", "complete"}`. When the last part arrives the note is joined and
  queued for transcription. A note with one part is a single call.
  Optional `&target=<space>` addresses the note to a space inbox (see below).
- `GET /api/notes?since=<unix s>`: complete notes, newest first, with transcript and status.

## Several people

Set `NOTES_USER_HEADER` to the header in which the reverse proxy names the signed-in person by
mail address (`X-Forwarded-Email`, for example), and make the proxy replace a copy the client
sent. Everyone then has notes, audio, an upload token, settings and a Google link of their own in
`<data>/users/<id>/` (`src/voice_notes/tenants.py`), created on the first visit; whom the proxy
lets in decides who can use the service. Everyone has the same functions. A request without the
header gets 403.

`NOTES_OWNER_EMAIL` names the person the personal variables below belong to (upload token,
recipients, SMTP account, Google refresh token). They apply to nobody else. The notes of a former
single-user install move to that person on the first start. Space inboxes take notes only from
`NOTES_INBOX_USERS`, because a note there instructs an agent.

People link their own Google account on the settings page once a **web** OAuth client is
configured (`NOTES_GOOGLE_WEB_CLIENT_ID`, `NOTES_GOOGLE_WEB_CLIENT_SECRET`, and
`NOTES_GOOGLE_REDIRECT_URI` = the page's public address + `/google/callback`, registered on the
client). It asks for `calendar.events`, `tasks` and `gmail.send`; mails then go out from the
person's own Gmail instead of the SMTP account. Keep the Google project "in production", since
links made in testing mode expire after a week.

Back up `users/*/notes.db` with SQLite's backup call. `users/*/secrets.json` holds the tokens:
leave it out of a backup others can read.

## Web page

`/`, `/settings` and `/notes/<id>/...` answer only requests that carry the proxy header
(`NOTES_PROXY_HEADER`, default `X-Notes-Proxy-Secret`, equal to `NOTES_PROXY_SECRET`). An
authenticating reverse proxy adds it and maps the page under its own path prefix; the page's
links are root-absolute and the proxy rewrites them. `/settings` shows the upload URL and token
for the watch app's settings, and changes the mail targets, the keywords and the Google link. The page also records: its Record button uses the browser's
MediaRecorder (WebM/Opus in Chrome) and uploads through `POST /notes/<id>/parts/<n>`, the same
part logic as the API, behind the proxy instead of the token.

Under "Sending notes on", each person adds, renames and removes mail targets of their own, up to 10, each
with a name, an address and keywords. Work and private mail are always the first two: they
cannot be removed, and an empty address switches one off. Targets are saved in
`profile.json`; a removed one keeps only its name there, for the notes that went to it. People can make
mail targets only: which inboxes and hooks exist comes from the environment alone, because they instruct an
agent or call another service. Whoever may use the inboxes (`NOTES_INBOX_USERS`) sees each mounted one there
too, can change its keywords (`NOTES_INBOXES` holds the first ones) and switch it off. Nobody else sees that
section, and the server refuses their requests to it.

The page speaks English and German: the browser's language decides, unless the person picks one
under Settings.

## Sending notes on: work mail and space inboxes

A note addressed by a keyword near its start, after at most five filler words ("Arbeit: …",
"Für die Arbeit, …", "Das ist für den USA-Trip. …"), goes on once, right after transcription
(`src/voice_notes/route.py`). A keyword later in the sentence addresses nothing. When several match, the longest keyword wins
("anna work" before "anna"), then the order: mail targets, calendar, tasks, hooks, inboxes. The
settings page refuses a keyword another of the person's targets already has, and everyday words such
as "das" or "ich". "Transcribe
again" never sends a note a second time. Every transcribed note also has a "Send" selector for
any target, and the page shows where a note went or why it failed.

- **Work mail** (`NOTES_SMTP_HOST` and `NOTES_WORK_MAIL_TO` set): the transcript in the body,
  the audio attached.
- **Private mail** (`NOTES_SMTP_HOST` and `NOTES_PRIVATE_MAIL_TO` set): the same mail to one's own
  address, addressed by `NOTES_PRIVATE_KEYWORDS` ("Privat: ..."); tried after work, before the
  inboxes.
- **Own mail targets**, from the settings page: the same mail to any address. Their keyword needs a stop
  after it: "Anna: ..." or "Für Anna, ..." goes to Anna, "Anna hat morgen Geburtstag" stays a note. The
  transcription sets the punctuation, so one may be missed; the Send selector sends it. An address is not
  confirmed, because mail leaves from the person's own account.
- **30 mails per person within 24 hours** at most, over all mail targets. A note above that stays on
  the page and says so.
- **Google Calendar and Tasks** (`NOTES_GOOGLE_CLIENT_ID`, `NOTES_GOOGLE_CLIENT_SECRET` and
  `NOTES_GOOGLE_REFRESH_TOKEN` set): "Termin: ..." or "Aufgabe: ..." (keywords below), Jev's
  `calendar`/`task` pick, or the Send selector. A chat model at the transcription endpoint
  (`NOTES_EXTRACT_MODEL`, same key) reads title and time, or title and due date, out of the
  transcript (`src/voice_notes/extract.py`); relative dates count from the recording time. The
  event (60 min unless a duration is said) or task is created with the transcript as its
  description (`src/voice_notes/google.py`), and the page shows "Added to the calendar: Fri 10.10.
  10:00 Zahnarzt" with a link. A calendar note without a resolvable date is not created; it stays
  on the front page with "no time found". The refresh token comes from a one-time installed-app
  sign-in with the scopes `calendar.events` and `tasks`.
- **Space inboxes** (`NOTES_INBOX_DIR` and `NOTES_INBOXES` set): a Markdown file
  `<YYYY-MM-DD-HHMM>-<id>.md` (frontmatter with id, time, duration; the transcript) in
  `<NOTES_INBOX_DIR>/<space>/`, mode 0660. A space is a target only while its directory is
  mounted and the person has not switched it off. The deployment mounts each Claude space's `inbox/` there, group-owned by the space's
  user, whose sessions read and delete the files.
- **Hooks** (`NOTES_HOOKS` set): the note is posted as JSON (`user`, `id`, `recorded_at`,
  `transcript`) to another service with a bearer secret (`src/voice_notes/hooks.py`). The answer's
  optional `title` and `link` are shown on the note. The receiver should treat `id` as unique per
  user, since a send can be repeated. Words in the third field are everyday ones ("einkaufen"):
  they send a note only when it begins with them or tells "ich habe ..., wir waren ...", names an
  amount of money, and no other route's keyword matched. A shopping list stays a note.
- **Coaching journal** (`NOTES_COACH_URL` set): the note goes to a
  [coaching-mcp](https://github.com/OliverKrr/coaching-mcp) server, into the journal of the person whose
  key it carries. Each person enters their own key on the settings page; the server checks it before it
  is saved. Keywords: `NOTES_COACH_KEYWORDS`, until the person changes them on the settings page. See [Talk to an AI coach](#talk-to-an-ai-coach).
- **Addressed by the watch:** an upload with `&target=<space>` (the watch app's "talk to coach"
  hand-over sends `target=coach`) files the note into that space's inbox right after
  transcription, without a spoken keyword. `target=coach` means the coaching journal for a person who
  connected one, else the inbox named `coach`; who has both picks on the settings page. The target must be a mounted inbox that is not switched off; anything else is
  ignored and the keywords decide as usual. It is shown as sent "from the watch".

**Jev** (`NOTES_JEV_KEY` set): after each transcription the worker asks TypeSafe's Jev
(`src/voice_notes/jev.py`) one `choice` question: just a note, one of the targets above, or a
private mail, calendar event or task, which nothing sends yet. The page shows the answer
("Jev: Inbox: Coach (92 %)"), and it becomes the note's category unless one was set by hand. A
keyword always wins; without one, Jev sends the note when its pick is a target and it is at least
`NOTES_JEV_SEND_MIN` sure (0, the default, never). To a mail target it sends only when that target allows
it on the settings page: on for work and private, off for new ones. Jev sees a target's name and
keywords, never its address. A failed request shows its error and leaves
the note done.

**Archive:** a note that went out (by keyword, Jev or the page's Send) moves to `/archive` and
its audio is deleted; the transcript stays for good. "Archive" on the front page does the same by
hand. The archive filters by category, and a note's category can be changed on either page.

A category only sorts: it sends nothing. A note whose category names a place it never went to says "Not
sent yet" with a button that sends it, and archiving it says so too. What went out carries a ✓ line
with where, when and how.

`GET /api/notes` lists front-page and archived notes alike, with `category`, `archived_at`,
`sent_via` ("keyword", "jev", "page", "watch"), `jev_target` and `jev_confidence`. A person's own mail
target appears as `mail:<id>`, which stays the same when it is renamed.

## Talk to an AI coach

Say "Coach: my calf is tight today", or install
[Coach Glance](https://github.com/OliverKrr/garmin-connectiq/tree/main/apps/coach-glance), whose "Talk to
coach" opens the recorder already addressed: the note goes to the coach whatever you say. Coach Glance
also shows the coach's daily note on the watch
([setup guide for AI assistants](https://github.com/OliverKrr/garmin-connectiq/blob/main/apps/coach-glance/COACH_SETUP.md)).
How the note reaches the coach depends on where the coach lives:

**In Claude, ChatGPT or another AI app**, with a [coaching-mcp](https://github.com/OliverKrr/coaching-mcp) server:

1. Set `NOTES_COACH_URL` to that server's public address followed by `/capture`.
2. On the server's account page, under "Voice notes", create a key.
3. Paste it on this service's settings page, under "To your coach".

The note lands in the coaching journal, and the coach reads it at the start of the next session. Once connected, the
settings page also changes the words, and for a person who has an inbox named `coach` too (below) it asks which of the two "Talk to
coach" and the words both have go to. A note never goes to both; a word only one of them has always reaches that one.

**As an agent that reads files**, for example Claude Code with
[coachctl](https://github.com/OliverKrr/coachctl):

1. Mount the agent's inbox folder as `<NOTES_INBOX_DIR>/coach` and set `NOTES_INBOXES` to
   `coach=coach,training`.
2. Tell the agent, in its `CLAUDE.md` or `AGENTS.md`, to read that folder at the start of a session,
   treat each file as a message from you, and delete it once handled.

## Install on the phone

`/static/manifest.webmanifest` and the icons beside it need no proxy header, because Chrome
fetches them without the page's login cookie; route `/static/` to the service publicly. With
`NOTES_PUBLIC_STATIC_URL` set, the page links them, and Chrome's menu offers "Install app",
which opens `NOTES_PAGE_URL` full screen. `src/voice_notes/static/cockpit.css`
holds the base styles and colours, light and dark.

**Several notes at once:** "Select" on either page turns the cards into a short list to tick, with
send, category, archive, share and delete for all ticked ones (`POST /notes/bulk`).

## Notifications

With `NOTES_PUSH_DIR` set, the settings page can switch on notifications for a device: one message per note that
comes in, saying where it went, that it could not be sent or transcribed, or that it waits on the page. What
somebody does on the page itself is not announced.

The service opens no connection for this. It writes JSON files into that directory (`src/voice_notes/push.py`
describes them), and a Web Push sender on the same host delivers them; you bring that sender. It has to leave its VAPID
public key there as `public-key`, delete each file it has read, and check the endpoints it is given.

## Configuration

| Variable | Default | Meaning |
| --- | --- | --- |
| `NOTES_DATA_DIR` | `/data` | SQLite database, `audio/<id>.ogg`, `parts/` |
| `NOTES_UPLOAD_TOKEN` | required | Bearer token of the API; with several people the owner's, and optional |
| `NOTES_USER_HEADER` | empty | Header naming the signed-in person; empty: one person |
| `NOTES_OWNER_EMAIL` | empty | Whose the personal values and the notes of a single-user install are |
| `NOTES_PROXY_SECRET` | required | Value of the proxy header |
| `NOTES_PUBLIC_UPLOAD_URL` | empty | Shown on the settings page |
| `NOTES_PUBLIC_STATIC_URL` | empty | Public URL of `/static`; set it to make the page installable |
| `NOTES_APP_NAME` | `Voice notes` | Name shown on the page and of the installed app |
| `NOTES_PAGE_URL` | `/` | The page's URL path behind the proxy: the installed app's start URL and scope |
| `NOTES_STT_URL` | `https://api.scaleway.ai/v1` | OpenAI-compatible base URL |
| `NOTES_STT_KEY` | empty | API key; without one every note shows "transcription failed" |
| `NOTES_STT_MODEL` | `whisper-large-v3` | Model name at that endpoint |
| `NOTES_STT_LANGUAGE` | `de` | Empty lets the model detect it |
| `NOTES_PUSH_DIR` | empty | Directory a push sender reads (see Notifications); empty: none are offered |
| `NOTES_TIMEZONE` | `Europe/Berlin` | For the dates on the page |
| `NOTES_SMTP_HOST` | empty | SMTP server (STARTTLS); empty turns work mail off |
| `NOTES_SMTP_PORT` | `587` | |
| `NOTES_SMTP_USER` | empty | Login and sender address |
| `NOTES_SMTP_PASSWORD` | empty | |
| `NOTES_WORK_MAIL_TO` | empty | Recipient of work notes; empty turns work mail off |
| `NOTES_WORK_KEYWORDS` | `arbeit,work` | Words that mark a note as work when it starts with one |
| `NOTES_PRIVATE_MAIL_TO` | empty | Recipient of private notes; empty turns private mail off |
| `NOTES_PRIVATE_KEYWORDS` | `privat,private` | Words that mark a note as private |
| `NOTES_GOOGLE_CLIENT_ID` | empty | OAuth client (Desktop app) of the Google account; any of the three empty turns calendar and tasks off |
| `NOTES_GOOGLE_CLIENT_SECRET` | empty | |
| `NOTES_GOOGLE_REFRESH_TOKEN` | empty | Refresh token with the scopes `calendar.events` and `tasks` |
| `NOTES_GOOGLE_CALENDAR_ID` | `primary` | Calendar new events go to |
| `NOTES_GOOGLE_TASKLIST` | `@default` | Task list new tasks go to |
| `NOTES_GOOGLE_WEB_CLIENT_ID` | empty | OAuth client (Web application) for the settings page's Google link |
| `NOTES_GOOGLE_WEB_CLIENT_SECRET` | empty | |
| `NOTES_GOOGLE_REDIRECT_URI` | empty | `<public page address>/google/callback` |
| `NOTES_CALENDAR_KEYWORDS` | `termin,kalender` | Words that make a note a calendar event |
| `NOTES_TASK_KEYWORDS` | `aufgabe,todo,to-do` | Words that make a note a task |
| `NOTES_EXTRACT_MODEL` | `mistral-small-3.2-24b-instruct-2506` | Chat model at `NOTES_STT_URL` that reads event and task fields |
| `NOTES_INBOX_DIR` | empty | Directory holding one mounted inbox per space; empty turns inboxes off |
| `NOTES_INBOXES` | empty | `space=keyword,keyword;space=…`, e.g. `coach=coaching,training;dev=raspberry pi,pi` |
| `NOTES_INBOX_USERS` | the owner | Addresses whose notes may go to the inboxes, comma separated |
| `NOTES_COACH_URL` | empty | `<coaching-mcp address>/capture`; empty: no coaching journal is offered |
| `NOTES_COACH_KEYWORDS` | `coach,coaching` | The first words that send a note there; each person can change theirs |
| `NOTES_HOOKS` | empty | `name=url\|keyword,keyword\|money word,money word;…`, e.g. `books=http://books:8080/voice\|expense\|bought,paid` |
| `NOTES_HOOK_<NAME>_SECRET` | empty | Bearer secret for that hook; required for each |
| `NOTES_HOOK_<NAME>_LABEL` | the name | What the page calls that hook |
| `NOTES_JEV_KEY` | empty | TypeSafe API key; empty turns Jev suggestions off |
| `NOTES_JEV_URL` | `https://api.typesafe.ai/v1` | TypeSafe API base URL |
| `NOTES_JEV_MODEL` | `jev-latest` | |
| `NOTES_JEV_SEND_MIN` | `0` | Jev sends a note no keyword addressed at this confidence or above; 0 never |

## Development

```sh
just ci     # ruff + pytest
just dev    # serve on :8080 with throwaway secrets, data in .data/
just screenshots    # renew the pictures above from made-up notes (needs Chrome)
```

## Related projects

![You speak into the watch, your server writes it down, the AI coach decides, your calendar gets the note, and the watch shows it](docs/together.svg)

This is how they play together. Each also works alone: **[oliverkrr.de](https://oliverkrr.de/)** shows them all with pictures and helps you pick the parts you need.

- [**garmin-connectiq**](https://github.com/OliverKrr/garmin-connectiq): Garmin watch apps for running (Run Cockpit), sauna, voice notes and the coach's daily note
- [**Coach Glance**](https://github.com/OliverKrr/garmin-connectiq/tree/main/apps/coach-glance) ([Connect IQ Store](https://apps.garmin.com/apps/89c26703-facc-46fc-81ab-c012d02f5a10)): shows the coach's daily note on a Garmin watch, and records a note to the coach
- [**coachctl**](https://github.com/OliverKrr/coachctl): the single-user coaching CLI for coding agents, with the record as plain files
- [**agent-homelab**](https://github.com/OliverKrr/agent-homelab): runs Claude Code agents unattended on a home server or Raspberry Pi

**Need a hand?** Give your AI assistant the link to this repository and ask it to help you set up the server and the watch app:
https://github.com/OliverKrr/voice-notes

## Support

voice-notes is free. If it is useful to you, you can
[leave a tip on Ko-fi](https://ko-fi.com/oliverkrr). It is optional and unlocks nothing.

## License

MIT — see [LICENSE](LICENSE).
