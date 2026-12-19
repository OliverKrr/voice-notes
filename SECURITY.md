# Security

voice-notes keeps your recordings and transcripts, accepts uploads with a bearer token, and can
send notes on to mail, calendar and agent inboxes, so a flaw can expose or forge notes.

## Reporting a vulnerability

Report it privately through GitHub: the repo's **Security** tab, **Report a vulnerability**. Please
do not open a public issue for it. Include the endpoint or file, what an attacker can do, and the
conditions (configuration, proxy setup).

## Scope

In scope: the service (API, web page, transcription and routing), the Docker image built from this
repo, and the proxy setup `README.md` describes.

Out of scope: the transcription endpoint, Google, your mail relay and your reverse proxy (report
those upstream), and the watch app, which lives in
[garmin-connectiq](https://github.com/OliverKrr/garmin-connectiq).

## What the defaults assume

- The web page trusts a request only when it carries the proxy header with `NOTES_PROXY_SECRET`,
  so the service must be reachable only through your authenticating proxy (publish it on
  `127.0.0.1`, as the README does).
- `/api/` checks `NOTES_UPLOAD_TOKEN` itself; anyone with the token can upload and list notes.
