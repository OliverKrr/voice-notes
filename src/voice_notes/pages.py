"""Server-rendered HTML. No build step; one small script for the share button."""

from collections.abc import Callable
from html import escape
from urllib.parse import quote

from .config import Config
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
select { font:inherit; padding:6px; border-radius:8px; border:1px solid var(--muted);
  background:var(--bg); color:var(--fg); }
button { font:inherit; padding:6px 14px; border-radius:8px; border:1px solid var(--muted);
  background:var(--bg); color:var(--fg); cursor:pointer; }
button.danger { color:var(--danger); border-color:var(--danger); }
.status { color:var(--muted); font-style:italic; }
.error { color:var(--danger); font-size:.9rem; }
.recorder { display:flex; align-items:center; gap:12px; }
button.big { font-size:1.1rem; padding:10px 22px; }
button:disabled { opacity:.5; }
h2 { font-size:1.1rem; margin:24px 0 8px; }
input { width:100%; font:inherit; padding:8px; border-radius:8px;
  border:1px solid var(--muted); background:var(--bg); color:var(--fg); }
code { word-break: break-all; background:var(--card); padding:2px 4px; border-radius:4px; }
.chip { display:inline-block; padding:2px 10px; border-radius:999px; border:1px solid var(--muted);
  color:var(--fg); text-decoration:none; font-size:.9rem; margin:0 6px 6px 0; }
.chip.on { background:var(--accent); border-color:var(--accent); color:var(--bg); }
nav.links a { margin-left:12px; }
"""

# The page's recorder. Its upload base comes from the form's action, an attribute the proxy has
# already moved onto its prefix; script never builds URLs from location.
RECORD_JS = """
var rec = document.getElementById('rec');
if (rec && window.MediaRecorder && navigator.mediaDevices) {
  var base = rec.action.replace(/\\/notes\\/new\\/parts$/, '');
  var btn = rec.querySelector('button'), out = rec.querySelector('.status');
  var mr, chunks, started, timer, pending = null;
  var clock = function () {
    var s = Math.round((Date.now() - started) / 1000);
    out.textContent = 'Recording ' + Math.floor(s / 60) + ':' + String(s % 60).padStart(2, '0');
  };
  btn.addEventListener('click', async function (e) {
    e.preventDefault();
    if (pending) { upload(pending.blob, pending.dur); return; }
    if (mr && mr.state === 'recording') { mr.stop(); return; }
    var stream;
    try { stream = await navigator.mediaDevices.getUserMedia({ audio: true }); }
    catch (err) { out.textContent = 'Microphone blocked: ' + err.message; return; }
    var type = ['audio/webm;codecs=opus', 'audio/ogg;codecs=opus']
      .find(function (t) { return MediaRecorder.isTypeSupported(t); }) || '';
    mr = new MediaRecorder(stream, type ? { mimeType: type, audioBitsPerSecond: 24000 } : {});
    chunks = [];
    mr.ondataavailable = function (ev) { if (ev.data.size) chunks.push(ev.data); };
    mr.onstop = function () {
      clearInterval(timer);
      stream.getTracks().forEach(function (t) { t.stop(); });
      btn.classList.remove('danger');
      upload(new Blob(chunks, { type: mr.mimeType }), Math.round((Date.now() - started) / 1000));
    };
    mr.start(1000);
    started = Date.now();
    btn.textContent = 'Stop';
    btn.classList.add('danger');
    clock();
    timer = setInterval(clock, 500);
  });
  async function upload(blob, dur) {
    pending = null;
    btn.disabled = true;
    var fmt = blob.type.indexOf('ogg') >= 0 ? 'ogg' : 'webm';
    var id = 'web' + Math.floor(started / 1000) + '-' + Math.floor(Math.random() * 100000);
    var size = 60 * 1024, total = Math.max(1, Math.ceil(blob.size / size));
    for (var i = 0; i < total; i++) {
      out.textContent = 'Uploading ' + (i + 1) + '/' + total;
      var url = base + '/notes/' + id + '/parts/' + i + '?total=' + total + '&recorded=' +
        Math.floor(started / 1000) + '&duration=' + dur + '&fmt=' + fmt;
      for (var attempt = 0; ; attempt++) {
        try {
          var r = await fetch(url, { method: 'POST', body: blob.slice(i * size, (i + 1) * size),
            credentials: 'same-origin' });
          if (r.ok) break;
          throw new Error('HTTP ' + r.status);
        } catch (err) {
          if (attempt < 2) {
            await new Promise(function (res) { setTimeout(res, 1500); });
            continue;
          }
          out.textContent = 'Upload failed (' + err.message + '); the recording is kept here.';
          pending = { blob: blob, dur: dur };
          btn.textContent = 'Retry upload';
          btn.disabled = false;
          return;
        }
      }
    }
    location.reload();
  }
} else if (rec) {
  rec.querySelector('.status').textContent = 'This browser cannot record audio.';
  rec.querySelector('button').hidden = true;
}
// While a note is transcribing, refresh now and then, unless someone is typing or recording.
if (document.querySelector('.status-pending')) {
  setInterval(function () {
    var busy = document.activeElement && document.activeElement.tagName === 'TEXTAREA';
    if (!busy && !(typeof mr !== 'undefined' && mr && mr.state === 'recording')) location.reload();
  }, 8000);
}
"""

SHARE_JS = """
document.querySelectorAll('button[data-copy]').forEach(function (b) {
  b.addEventListener('click', async function () {
    await navigator.clipboard.writeText(document.getElementById(b.dataset.copy).textContent);
    b.textContent = 'Copied';
  });
});
document.querySelectorAll('button[data-share]').forEach(function (b) {
  if (!navigator.share) { b.hidden = true; return; }
  b.addEventListener('click', async function () {
    var card = b.closest('.note');
    var text = card.querySelector('textarea').value;
    var data = { title: 'Voice note', text: text };
    if (b.dataset.share === 'audio') {
      var blob = await (await fetch(card.querySelector('audio').src)).blob();
      var ext = blob.type.indexOf('webm') >= 0 ? '.webm' : '.ogg';
      var file = new File([blob], card.id + ext, { type: blob.type || 'audio/ogg' });
      if (navigator.canShare && navigator.canShare({ files: [file] })) data.files = [file];
    }
    try { await navigator.share(data); } catch (e) { /* dismissed */ }
  });
});
"""


def label(target: str) -> str:
    """A target as the page names it."""
    if target == "work":
        return "Work mail"
    if target.startswith("inbox:"):
        return f"Inbox: {target.removeprefix('inbox:')}"
    if target.startswith("hook:"):
        return target.removeprefix("hook:").capitalize()
    names = {
        "note": "Just a note",
        "private": "Private mail",
        "calendar": "Calendar",
        "task": "Task",
    }
    return names.get(target, target.capitalize())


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
        f"<body><main>{body}</main><script>{SHARE_JS}{RECORD_JS}</script></body></html>"
    )


def _duration(s: int) -> str:
    return f"{s // 60}:{s % 60:02d}"


VIA = {"keyword": "by keyword", "jev": "by Jev", "page": "from the page", "watch": "from the watch"}


def _options(choices: list[tuple[str, str]], selected: str = "") -> str:
    return "".join(
        f'<option value="{escape(v)}"{" selected" if v == selected else ""}>{escape(lbl)}</option>'
        for v, lbl in choices
    )


def _note(
    n: Note,
    when: Callable[[int], str],
    targets: list[tuple[str, str]],
    categories: list[tuple[str, str]],
) -> str:
    nid = escape(n.id)
    archived = n.archived_at > 0
    if n.status == DONE:
        status = ""
    elif n.status == FAILED:
        status = f'<p class="error">Transcription failed: {escape(n.error)}</p>'
    else:
        status = '<p class="status status-pending">Transcribing…</p>'
    retry = (
        f'<form method="post" action="/notes/{nid}/retry"><button>Transcribe again</button></form>'
        if n.status in (DONE, FAILED) and not archived
        else ""
    )
    archive = (
        f'<form method="post" action="/notes/{nid}/archive"><button>Archive</button></form>'
        if n.status in (DONE, FAILED) and not archived
        else ""
    )
    via = f" {VIA[n.sent_via]}" if n.sent_via in VIA else ""
    sent = ""
    mailed = "Mailed to you (private)" if n.mailed_to == "private" else "Mailed to work"
    if n.mailed_at:
        sent += f'<p class="status">{mailed} {escape(when(n.mailed_at))}{via}</p>'
    if n.mail_error:
        sent += f'<p class="error">Mail failed: {escape(n.mail_error)}</p>'
    if n.filed_at:
        sent += (
            f'<p class="status">Filed to the {escape(n.filed_to)} inbox '
            f"{escape(when(n.filed_at))}{via}</p>"
        )
    if n.created_at:
        kinds = {"calendar": "calendar", "task": "tasks"}
        where = escape(kinds.get(n.created_kind, n.created_kind.removeprefix("hook:")))
        what = escape(" ".join(x for x in (n.created_when, n.created_title) if x))
        link = (
            f' <a href="{escape(n.created_link)}" target="_blank" rel="noopener">open</a>'
            if n.created_link.startswith("https://")
            else ""
        )
        sent += f'<p class="status">Added to {where}: {what}{via}{link}</p>'
    if n.create_error:
        sent += f'<p class="error">Adding it failed: {escape(n.create_error)}</p>'
    if archived:
        sent += f'<p class="status">Archived {escape(when(n.archived_at))}; audio deleted</p>'

    if n.file_error:
        sent += f'<p class="error">Filing to an inbox failed: {escape(n.file_error)}</p>'
    if n.jev_target:
        sent += (
            f'<p class="status">Jev: {escape(label(n.jev_target))} '
            f"({round(n.jev_confidence * 100)} %)</p>"
        )
    if n.jev_error:
        sent += f'<p class="error">Jev failed: {escape(n.jev_error)}</p>'
    send = (
        f'<form method="post" action="/notes/{nid}/send">'
        f'<select name="target" aria-label="Send to">{_options(targets)}</select> '
        "<button>Send</button></form>"
        if targets and n.status in (DONE, FAILED) and n.transcript
        else ""
    )
    choices = [("", "No category")] + categories
    if n.category and n.category not in dict(categories):
        choices.append((n.category, label(n.category)))
    category = (
        f'<form method="post" action="/notes/{nid}/category">'
        f'<select name="category" aria-label="Category">{_options(choices, n.category)}</select> '
        "<button>Set</button></form>"
        if categories and n.status in (DONE, FAILED)
        else ""
    )
    audio = "" if archived else f'<audio controls preload="none" src="/notes/{nid}/audio"></audio>'
    return f"""
<section class="note" id="{nid}">
  <div class="meta"><span>{escape(when(n.recorded_at))}</span>
    <span>{_duration(n.duration_s)} · {n.size_bytes // 1024} KB</span></div>
  {audio}
  {status}{sent}
  <form method="post" action="/notes/{nid}/transcript">
    <textarea name="transcript" aria-label="Transcript">{escape(n.transcript)}</textarea>
    <div class="row"><button>Save</button>
      <button type="button" data-share="text">Share text</button>
      <button type="button" data-share="audio">Share with audio</button></div>
  </form>
  <div class="row">{category}</div>
  <div class="row">{retry}{send}{archive}
    <form method="post" action="/notes/{nid}/delete"
      onsubmit="return confirm('Delete this note and its audio?')">
      <button class="danger">Delete</button></form></div>
</section>"""


def _header(title: str, archived: int | None) -> str:
    links = (
        '<a href="/">Notes</a>'
        if archived is None
        else f'<a href="/archive">Archive ({archived})</a>'
    )
    return (
        f'<header><h1>{escape(title)}</h1><nav class="links">{links}'
        '<a href="/settings">Settings</a></nav></header>'
    )


def index(
    notes: list[Note],
    when: Callable[[int], str],
    static_url: str = "",
    targets: list[tuple[str, str]] | None = None,
    categories: list[tuple[str, str]] | None = None,
    archived: int = 0,
) -> str:
    cats = categories or []
    items = "".join(_note(n, when, targets or [], cats) for n in notes) or "<p>No notes.</p>"
    recorder = (
        '<form class="note recorder" id="rec" method="post" action="/notes/new/parts">'
        '<button class="big">Record</button> <span class="status"></span></form>'
    )
    return _page("Voice notes", _header("Voice notes", archived) + recorder + items, static_url)


def archive(
    notes: list[Note],
    counts: dict[str, int],
    current: str | None,
    when: Callable[[int], str],
    static_url: str = "",
    targets: list[tuple[str, str]] | None = None,
    categories: list[tuple[str, str]] | None = None,
) -> str:
    """Archived notes (transcript only), filtered by category through chips."""
    total = sum(counts.values())
    chips = f'<a class="chip{" on" if current is None else ""}" href="/archive">All ({total})</a>'
    for cat, count in sorted(counts.items(), key=lambda kv: label(kv[0]).lower()):
        on = " on" if cat == current else ""
        name = label(cat) if cat else "No category"
        chips += (
            f'<a class="chip{on}" href="/archive?category={quote(cat)}">'
            f"{escape(name)} ({count})</a>"
        )
    cats = categories or []
    items = "".join(_note(n, when, targets or [], cats) for n in notes) or "<p>Nothing here.</p>"
    body = _header("Archive", None) + f"<p>{chips}</p>" + items
    return _page("Archive", body, static_url)


def _field(name: str, text: str, value: str, kind: str = "text") -> str:
    return (
        f'<p><label>{escape(text)}<br><input type="{kind}" name="{name}" '
        f'value="{escape(value)}"></label></p>'
    )


UNLINKED = (
    "Unlinked here. To withdraw the access at Google too, remove it on "
    "myaccount.google.com/connections."
)


def _google(cfg: Config) -> str:
    if cfg.google_linked:
        allowed = {
            "calendar": cfg.can_calendar,
            "tasks": cfg.can_tasks,
            "sending mail": cfg.can_gmail,
        }
        state = f"<p>Linked: {', '.join(k for k, on in allowed.items() if on)}.</p>"
        off = (
            '<form method="post" action="/google/disconnect" '
            "onsubmit=\"return confirm('Unlink Google?')\">"
            '<button class="danger">Unlink</button></form>'
        )
    else:
        state = "<p>Not linked. Notes cannot become calendar entries, tasks or mails yet.</p>"
        off = ""
    link = (
        '<form method="post" action="/google/connect"><button>'
        f"{'Link again' if cfg.google_linked else 'Link Google account'}</button></form>"
        if cfg.can_link_google
        else ""
    )
    return f'<h2>Google account</h2>{state}<div class="row">{link}{off}</div>'


def settings(cfg: Config, message: str = "", error: str = "") -> str:
    who = f"<p>Signed in as {escape(cfg.user_email)}.</p>" if cfg.user_email else ""
    said = f'<p class="status">{escape(message)}</p>' if message else ""
    said += f'<p class="error">{escape(error)}</p>' if error else ""
    fields = (
        _field("work_mail_to", "Work mail address", cfg.work_mail_to, "email")
        + _field("private_mail_to", "Private mail address", cfg.private_mail_to, "email")
        + _field("work_keywords", "Words for work mail", ", ".join(cfg.work_keywords))
        + _field("private_keywords", "Words for private mail", ", ".join(cfg.private_keywords))
        + _field("calendar_keywords", "Words for the calendar", ", ".join(cfg.calendar_keywords))
        + _field("task_keywords", "Words for tasks", ", ".join(cfg.task_keywords))
    )
    body = f"""
<header><h1>Settings</h1><a href="/">Notes</a></header>
{who}{said}
<h2>Watch</h2>
<p>In the Connect IQ app on the phone, open Voice Notes → Settings and enter:</p>
<p>Upload URL <button type="button" data-copy="url">Copy</button><br>
<code id="url">{escape(cfg.public_upload_url)}</code></p>
<p>Upload token <button type="button" data-copy="token">Copy</button><br>
<code id="token">{escape(cfg.upload_token)}</code></p>
<p>The token uploads notes and reads them through <code>/api/notes</code>,
so keep it private.</p>
{_google(cfg)}
<h2>Sending notes on</h2>
<p>A note that starts with one of the words goes there by itself. Separate words with commas.</p>
<form class="settings" method="post" action="/settings">{fields}<button>Save</button></form>"""
    return _page("Settings", body, cfg.public_static_url)
