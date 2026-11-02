"""Server-rendered HTML. No build step; one small script for the share button."""

from collections.abc import Callable
from html import escape

from .store import DONE, FAILED, Note

STYLE = """
:root { color-scheme: light dark; --bg:#fff; --fg:#1b1b1b; --muted:#666; --card:#f4f4f4;
  --accent:#0a66c2; --danger:#b3261e; }
@media (prefers-color-scheme: dark) { :root { --bg:#121212; --fg:#eee; --muted:#9a9a9a;
  --card:#1f1f1f; --accent:#6ab0ff; --danger:#ff8a80; } }
* { box-sizing: border-box; }
body { margin:0; background:var(--bg); color:var(--fg);
  font: 16px/1.45 system-ui, -apple-system, sans-serif; }
main { max-width: 720px; margin: 0 auto; padding: 16px; }
header { display:flex; justify-content:space-between; align-items:baseline; }
h1 { font-size: 1.4rem; margin: 0 0 12px; }
a { color: var(--accent); }
.note { background:var(--card); border-radius:12px; padding:12px; margin:12px 0; }
.meta { color:var(--muted); font-size:.9rem; display:flex; justify-content:space-between; }
audio { width:100%; margin:8px 0; }
textarea { width:100%; min-height:5em; font:inherit; padding:8px; border-radius:8px;
  border:1px solid var(--muted); background:var(--bg); color:var(--fg); }
.row { display:flex; gap:8px; flex-wrap:wrap; margin-top:8px; }
button { font:inherit; padding:6px 14px; border-radius:8px; border:1px solid var(--muted);
  background:var(--bg); color:var(--fg); cursor:pointer; }
button.danger { color:var(--danger); border-color:var(--danger); }
.status { color:var(--muted); font-style:italic; }
.error { color:var(--danger); font-size:.9rem; }
code { word-break: break-all; background:var(--card); padding:2px 4px; border-radius:4px; }
"""

SHARE_JS = """
document.querySelectorAll('button[data-share]').forEach(function (b) {
  if (!navigator.share) { b.hidden = true; return; }
  b.addEventListener('click', async function () {
    var card = b.closest('.note');
    var text = card.querySelector('textarea').value;
    var data = { title: 'Voice note', text: text };
    if (b.dataset.share === 'audio') {
      var blob = await (await fetch(card.querySelector('audio').src)).blob();
      var file = new File([blob], card.id + '.ogg', { type: 'audio/ogg' });
      if (navigator.canShare && navigator.canShare({ files: [file] })) data.files = [file];
    }
    try { await navigator.share(data); } catch (e) { /* dismissed */ }
  });
});
"""


def _page(title: str, body: str, static_url: str = "") -> str:
    # Absolute URLs on purpose: the proxy rewrites root-absolute ones onto its login prefix.
    install = (
        f'<link rel="manifest" href="{escape(static_url)}/manifest.webmanifest">'
        f'<link rel="icon" href="{escape(static_url)}/icon-192.png">'
        f'<link rel="apple-touch-icon" href="{escape(static_url)}/icon-192.png">'
        if static_url
        else ""
    )
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        '<meta name="theme-color" content="#121212">'
        f"{install}<title>{escape(title)}</title><style>{STYLE}</style></head>"
        f"<body><main>{body}</main><script>{SHARE_JS}</script></body></html>"
    )


def _duration(s: int) -> str:
    return f"{s // 60}:{s % 60:02d}"


def _note(n: Note, when: Callable[[int], str]) -> str:
    nid = escape(n.id)
    if n.status == DONE:
        status = ""
    elif n.status == FAILED:
        status = f'<p class="error">Transcription failed: {escape(n.error)}</p>'
    else:
        status = '<p class="status">Transcribing…</p>'
    retry = (
        f'<form method="post" action="/notes/{nid}/retry"><button>Transcribe again</button></form>'
        if n.status in (DONE, FAILED)
        else ""
    )
    return f"""
<section class="note" id="{nid}">
  <div class="meta"><span>{escape(when(n.recorded_at))}</span>
    <span>{_duration(n.duration_s)} · {n.size_bytes // 1024} KB</span></div>
  <audio controls preload="none" src="/notes/{nid}/audio"></audio>
  {status}
  <form method="post" action="/notes/{nid}/transcript">
    <textarea name="transcript" aria-label="Transcript">{escape(n.transcript)}</textarea>
    <div class="row"><button>Save</button>
      <button type="button" data-share="text">Share text</button>
      <button type="button" data-share="audio">Share with audio</button></div>
  </form>
  <div class="row">{retry}
    <form method="post" action="/notes/{nid}/delete"
      onsubmit="return confirm('Delete this note and its audio?')">
      <button class="danger">Delete</button></form></div>
</section>"""


def index(notes: list[Note], when: Callable[[int], str], static_url: str = "") -> str:
    items = "".join(_note(n, when) for n in notes) or "<p>No notes yet.</p>"
    head = '<header><h1>Voice notes</h1><a href="/settings">Watch setup</a></header>'
    return _page("Voice notes", head + items, static_url)


def settings(upload_url: str, token: str, static_url: str = "") -> str:
    body = f"""
<header><h1>Watch setup</h1><a href="/">Notes</a></header>
<p>In the Connect IQ app on the phone, open Voice Notes → Settings and enter:</p>
<p>Upload URL<br><code>{escape(upload_url)}</code></p>
<p>Upload token<br><code>{escape(token)}</code></p>
<p>The token uploads notes and reads them through <code>/api/notes</code>,
so keep it private.</p>"""
    return _page("Watch setup", body, static_url)
