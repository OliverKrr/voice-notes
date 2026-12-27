"""Server-rendered HTML. No build step; one small script for the share button."""

from collections.abc import Callable
from html import escape
from pathlib import Path
from urllib.parse import quote

from .config import Config
from .store import DONE, FAILED, Note

STYLE = (
    (Path(__file__).parent / "static" / "cockpit.css").read_text()
    + """
/* Only what the shared cockpit.css does not have. */
.note { scroll-margin-top:100px; }
.note .meta { display:flex; justify-content:space-between; gap:8px; }
.note .meta label { display:none; }
audio { width:100%; height:40px; margin:8px 0 4px; }
textarea { min-height:5em; }
.status { color:var(--muted); font-size:.9rem; margin:.4rem 0; }
.note details { margin-top:8px; }
.note details form { display:flex; gap:8px; margin-top:8px; }
.note details select { flex:1; }
.recorder { display:flex; align-items:center; gap:12px; }
code { word-break:break-all; background:var(--soft); padding:2px 4px; border-radius:4px; }
.chips { display:flex; flex-wrap:wrap; gap:6px; margin:0 0 12px; }
form.settings p { margin:.7rem 0; }
.tools { display:flex; justify-content:flex-end; margin:-4px 0 4px; }
#bulk { display:none; }
/* Selecting: a card is its date and its text, a tap anywhere on it ticks it. */
.selecting .tools, .selecting .recorder, .selecting .note audio, .selecting .note form,
.selecting .note details, .selecting .note .status { display:none; }
.selecting .note { cursor:pointer; padding:10px 14px; }
.selecting .note .meta { justify-content:flex-start; align-items:center; }
.selecting .note .meta label { display:flex; }
.selecting .note:has(input:checked) { border-color:var(--accent); background:var(--soft); }
.note .short { display:none; }
.selecting .note .short { display:-webkit-box; -webkit-line-clamp:2; -webkit-box-orient:vertical;
  overflow:hidden; margin:4px 0 0; }
.selecting #bulk { display:block; position:sticky; bottom:0; z-index:4; background:var(--bg);
  border-top:1px solid var(--line); margin:0 -14px; padding:10px 14px 14px; }
#bulk .row { margin:0 0 8px; }
#bulk .row:last-child { margin:0; }
#bulk select { flex:1; width:auto; min-width:0; }
#bulk .grow { flex:1; }
"""
)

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
    busy = busy || document.body.classList.contains('selecting') ||
      Array.prototype.some.call(document.querySelectorAll('.note textarea'), function (t) {
        return t.value !== t.defaultValue; });
    if (!busy && !(typeof mr !== 'undefined' && mr && mr.state === 'recording')) location.reload();
  }, 8000);
}
"""

# Selecting several notes. Without script there is no button for it and every note works alone.
SELECT_JS = """
var bulk = document.getElementById('bulk'), pick = document.getElementById('pick');
if (bulk && pick) {
  pick.hidden = false;
  var boxes = Array.prototype.slice.call(document.querySelectorAll('input[name=ids]'));
  var count = bulk.querySelector('.count'), all = bulk.querySelector('[data-all]');
  var update = function () {
    var n = boxes.filter(function (b) { return b.checked; }).length;
    count.textContent = n + ' selected';
    all.textContent = n === boxes.length ? 'None' : 'All';
    bulk.querySelectorAll('button[name=action], [data-text]').forEach(function (b) {
      b.disabled = !n;
    });
    return n;
  };
  var mode = function (on) {
    document.body.classList.toggle('selecting', on);
    if (!on) boxes.forEach(function (b) { b.checked = false; });
    update();
  };
  pick.addEventListener('click', function () { mode(true); });
  bulk.querySelector('[data-cancel]').addEventListener('click', function () { mode(false); });
  all.addEventListener('click', function () {
    var on = all.textContent === 'All';
    boxes.forEach(function (b) { b.checked = on; });
    update();
  });
  document.querySelectorAll('.note').forEach(function (card) {
    var box = card.querySelector('input[name=ids]');
    if (!box) return;
    card.addEventListener('click', function (e) {
      if (!document.body.classList.contains('selecting') || e.target.closest('label')) return;
      box.checked = !box.checked;
      update();
    });
    box.addEventListener('change', update);
  });
  bulk.addEventListener('submit', function (e) {
    var n = update(), what = e.submitter && e.submitter.value;
    if (!n) { e.preventDefault(); return; }
    var many = n + (n === 1 ? ' note' : ' notes');
    var ask = { delete: 'Delete ' + many + ' with audio?',
      archive: 'Archive ' + many + '? The audio is deleted, the text stays.',
      send: 'Send ' + many + ' to "' + (bulk.elements.target
        ? bulk.elements.target.selectedOptions[0].text : '') + '"?' }[what];
    if (ask && !confirm(ask)) e.preventDefault();
  });
  bulk.querySelector('[data-text]').addEventListener('click', async function () {
    var text = boxes.filter(function (b) { return b.checked; }).map(function (b) {
      var c = b.closest('.note');
      return c.querySelector('.when').textContent + '\\n' + c.querySelector('textarea').value;
    }).join('\\n\\n');
    if (navigator.share) {
      try { await navigator.share({ text: text }); } catch (e) { /* dismissed */ }
    } else {
      await navigator.clipboard.writeText(text);
      count.textContent = 'Copied';
    }
  });
}
// Save appears once there is something to save.
document.querySelectorAll('.note textarea').forEach(function (t) {
  var save = t.closest('form').querySelector('[data-save]');
  save.hidden = true;
  t.addEventListener('input', function () { save.hidden = t.value === t.defaultValue; });
});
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


def page(cfg: Config, title: str, body: str, here: str = "") -> str:
    """The frame every page shares: icon, app name, page title and the places."""
    # Absolute URLs on purpose: the proxy rewrites root-absolute ones onto its login prefix.
    static = escape(cfg.public_static_url)
    install = (
        f'<link rel="manifest" href="{static}/manifest.webmanifest">'
        f'<link rel="icon" href="{static}/icon-192.png">'
        f'<link rel="apple-touch-icon" href="{static}/icon-192.png">'
        if static
        else ""
    )
    places = "".join(
        f'<a href="{path}"{' aria-current="page"' if path == here else ""}>{name}</a>'
        for path, name in (("/", "Notes"), ("/archive", "Archive"), ("/settings", "Settings"))
    )
    name = escape(cfg.app_name)
    return (
        '<!doctype html><html lang="en" data-app="notes"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        '<meta name="theme-color" content="#0E1726">'
        f"{install}<title>{escape(title)} · {name}</title><style>{STYLE}</style></head>"
        '<body><main><header class="top"><h1><img src="/static/icon-192.png" alt="">'
        f'<a href="/">{name}</a> <span>· {escape(title)}</span></h1><nav>{places}</nav></header>'
        f"{body}</main><script>{SHARE_JS}{SELECT_JS}{RECORD_JS}</script></body></html>"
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
    share_audio = (
        "" if archived else '<button type="button" data-share="audio">Share with audio</button>'
    )
    audio = "" if archived else f'<audio controls preload="none" src="/notes/{nid}/audio"></audio>'
    open_ = " open" if n.status == FAILED else ""
    return f"""
<section class="card note" id="{nid}">
  <div class="meta muted"><label><input type="checkbox" name="ids" value="{nid}" form="bulk"
    aria-label="Select this note"></label><span class="when">{escape(when(n.recorded_at))}</span>
    <span>{_duration(n.duration_s)}</span></div>
  <p class="short">{escape(n.transcript[:200] or "No text")}</p>
  {audio}
  {status}{sent}
  <form method="post" action="/notes/{nid}/transcript">
    <textarea name="transcript" aria-label="Transcript">{escape(n.transcript)}</textarea>
    <div class="row"><button data-save>Save</button>
      <button type="button" data-share="text">Share</button></div>
  </form>
  <details{open_}><summary>More</summary>
    {send}{category}
    <div class="row">{share_audio}{retry}{archive}
    <form method="post" action="/notes/{nid}/delete"
      onsubmit="return confirm('Delete this note and its audio?')">
      <button class="danger">Delete</button></form></div></details>
</section>"""


def _bulk(targets: list[tuple[str, str]], categories: list[tuple[str, str]], here: str) -> str:
    """The bar for several selected notes; the cards' checkboxes belong to this form."""
    send = (
        f'<div class="row"><select name="target" aria-label="Send to">{_options(targets)}</select>'
        '<button name="action" value="send">Send</button></div>'
        if targets
        else ""
    )
    choices = [("", "No category"), *categories]
    category = (
        '<div class="row"><select name="category" aria-label="Category">'
        f'{_options(choices)}</select><button name="action" value="category">Set</button></div>'
        if categories
        else ""
    )
    archive = '<button name="action" value="archive">Archive</button>' if here == "/" else ""
    return (
        '<form id="bulk" method="post" action="/notes/bulk">'
        f'<input type="hidden" name="page" value="{here}">'
        '<div class="row"><strong class="count grow">0 selected</strong>'
        '<button type="button" class="quiet" data-all>All</button>'
        '<button type="button" class="quiet" data-cancel>Cancel</button></div>'
        f'{send}{category}<div class="row">{archive}'
        '<button type="button" data-text>Share text</button>'
        '<button class="danger" name="action" value="delete">Delete</button></div></form>'
    )


PICK = (
    '<div class="tools"><button type="button" class="quiet" id="pick" hidden>Select</button></div>'
)


def _notes(
    notes: list[Note],
    when: Callable[[int], str],
    targets: list[tuple[str, str]],
    categories: list[tuple[str, str]],
    here: str,
) -> str:
    if not notes:
        return '<p class="card">Nothing here.</p>'
    items = "".join(_note(n, when, targets, categories) for n in notes)
    return PICK + items + _bulk(targets, categories, here)


def _said(message: str) -> str:
    return f'<p class="card" role="status">{escape(message)}</p>' if message else ""


def index(
    cfg: Config,
    notes: list[Note],
    when: Callable[[int], str],
    targets: list[tuple[str, str]],
    categories: list[tuple[str, str]],
    message: str = "",
) -> str:
    recorder = (
        '<form class="card recorder" id="rec" method="post" action="/notes/new/parts">'
        '<button class="main">Record</button> <span class="status"></span></form>'
    )
    body = _said(message) + recorder + _notes(notes, when, targets, categories, "/")
    return page(cfg, "Notes", body, "/")


def archive(
    cfg: Config,
    notes: list[Note],
    counts: dict[str, int],
    current: str | None,
    when: Callable[[int], str],
    targets: list[tuple[str, str]],
    categories: list[tuple[str, str]],
    message: str = "",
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
    body = f'{_said(message)}<div class="chips">{chips}</div>'
    body += _notes(notes, when, targets, categories, "/archive")
    return page(cfg, "Archive", body, "/archive")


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
<form class="settings" method="post" action="/settings">{fields}
<button class="main">Save</button></form>"""
    return page(cfg, "Settings", body, "/settings")
