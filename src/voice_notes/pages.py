"""Server-rendered HTML. No build step; one small script for the share button."""

import json
import re
from collections.abc import Callable, Iterable
from contextvars import ContextVar
from html import escape
from pathlib import Path
from urllib.parse import parse_qsl, quote, urlencode

from starlette.requests import Request
from starlette.responses import RedirectResponse

from . import inbox, route
from .config import Config, InboxTarget, MailTarget
from .i18n import LANG, NAMES, SCRIPT, t
from .store import DONE, FAILED, Note

STYLE = (
    (Path(__file__).parent / "static" / "cockpit.css").read_text()
    + """
/* Only what the shared cockpit.css does not have. */
.note { scroll-margin-top:14px; }
.note .meta { display:flex; justify-content:space-between; gap:8px; }
.note .meta label { display:none; }
audio { width:100%; height:40px; margin:8px 0 4px; }
textarea { min-height:5em; }
.status { color:var(--muted); font-size:.9rem; margin:.4rem 0; }
.went { margin:.4rem 0; font-weight:600; }
.waits { display:flex; flex-wrap:wrap; align-items:center; gap:8px; margin:.5rem 0;
  padding:8px 10px; background:var(--soft);
  border-left:3px solid var(--accent); border-radius:4px; }
.waits span { flex:1; min-width:9em; }
.note details { margin-top:8px; }
.note details form { display:flex; gap:8px; margin-top:8px; }
.note details select { flex:1; }
.recorder { display:flex; align-items:center; gap:12px; }
code { word-break:break-all; background:var(--soft); padding:2px 4px; border-radius:4px; }
.chips { display:flex; flex-wrap:wrap; gap:6px; margin:0 0 12px; }
form.settings p { margin:.7rem 0; }
h3 { font-size:1rem; margin:1.1rem 0 .5rem; }
.target > form { margin-top:10px; }
.tools { display:flex; justify-content:flex-end; margin:-4px 0 4px; }
#bulk { display:none; }
/* Selecting: a card is its date and its text, a tap anywhere on it ticks it. */
.selecting .tools, .selecting .recorder, .selecting .note audio, .selecting .note form,
.selecting .note details, .selecting .note .status, .selecting .note .went { display:none; }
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
    out.textContent = say('Recording ') + Math.floor(s / 60) + ':' +
      String(s % 60).padStart(2, '0');
  };
  btn.addEventListener('click', async function (e) {
    e.preventDefault();
    if (pending) { upload(pending.blob, pending.dur); return; }
    if (mr && mr.state === 'recording') { mr.stop(); return; }
    var stream;
    try { stream = await navigator.mediaDevices.getUserMedia({ audio: true }); }
    catch (err) { out.textContent = say('Microphone blocked: ') + err.message; return; }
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
    btn.textContent = say('Stop');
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
      out.textContent = say('Uploading ') + (i + 1) + '/' + total;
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
          out.textContent = say('Upload failed (') + err.message +
            say('); the recording is kept here.');
          pending = { blob: blob, dur: dur };
          btn.textContent = say('Retry upload');
          btn.disabled = false;
          return;
        }
      }
    }
    location.reload();
  }
} else if (rec) {
  rec.querySelector('.status').textContent = say('This browser cannot record audio.');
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
    count.textContent = n + say(' selected');
    all.textContent = say(n === boxes.length ? 'None' : 'All');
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
    var on = all.textContent === say('All');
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
    var many = n + say(n === 1 ? ' note' : ' notes');
    var ask = { delete: say('Delete # with audio?'),
      archive: say('Archive #? The audio is deleted, the text stays.'),
      send: say('Send # to "@"?') }[what];
    if (!ask) return;
    var open = boxes.filter(function (b) {
      return b.checked && b.closest('.note').hasAttribute('data-unsent'); }).length;
    if (what === 'archive' && open) ask += ' ' + say('Not sent yet: ') + open + '.';
    var to = bulk.elements.target ? bulk.elements.target.selectedOptions[0].text : '';
    ask = ask.replace('#', function () { return many; });
    ask = ask.replace('@', function () { return to; });
    if (!confirm(ask)) e.preventDefault();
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
      count.textContent = say('Copied');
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
var words = JSON.parse(document.body.dataset.words || '{}');
function say(text) { return words[text] || text; }
document.querySelectorAll('button[data-copy]').forEach(function (b) {
  b.addEventListener('click', async function () {
    await navigator.clipboard.writeText(document.getElementById(b.dataset.copy).textContent);
    b.textContent = say('Copied');
  });
});
document.querySelectorAll('button[data-share]').forEach(function (b) {
  if (!navigator.share) { b.hidden = true; return; }
  b.addEventListener('click', async function () {
    var card = b.closest('.note');
    var text = card.querySelector('textarea').value;
    var data = { title: say('Voice note'), text: text };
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


# Notifications (push.py). The settings page subscribes this device; the service worker shows what
# arrives. Its scope is the page's place behind the proxy, taken from the form like the recorder's.
PUSH_JS = """
var push = document.getElementById('push');
if (push) (function () {
  var out = push.querySelector('.status'), at = push.action.replace(/push$/, ''), reg, sub;
  var buttons = Array.prototype.slice.call(push.querySelectorAll('button'));
  var show = function (text, on) {
    out.textContent = text;
    buttons.forEach(function (b) { b.hidden = on === null || (b.value === 'on') === on; });
  };
  var failed = function (e) { show(say('That did not work: ') + e.message, reg ? !!sub : null); };
  var bytes = function (s) {
    return Uint8Array.from(atob(s.replace(/-/g, '+').replace(/_/g, '/')), function (c) {
      return c.charCodeAt(0); });
  };
  var post = async function (what) {
    var j = sub ? sub.toJSON() : { keys: {} };
    var r = await fetch(push.action, { method: 'POST', credentials: 'same-origin',
      body: new URLSearchParams({ what: what, endpoint: j.endpoint || '',
        p256dh: j.keys.p256dh || '', auth: j.keys.auth || '',
        device: (/iPhone|iPad|Android|Macintosh|Windows|Linux/.exec(navigator.userAgent) || [''])[0]
      }) });
    if (!r.ok) throw new Error('HTTP ' + r.status);
  };
  var state = function () {
    show(say(sub ? 'On for this device.' : 'Off for this device.'), !!sub);
  };
  var act = {
    on: async function () {
      if (await Notification.requestPermission() !== 'granted') {
        show(say('Your browser blocks notifications for this page.'), false);
        return;
      }
      show(say('Turning on…'), null);
      sub = await reg.pushManager.subscribe({ userVisibleOnly: true,
        applicationServerKey: bytes(push.dataset.key) });
      await post('on');
      state();
    },
    off: async function () {
      await post('off');
      await sub.unsubscribe();
      sub = null;
      state();
    },
    test: async function () {
      await post('test');
      out.textContent = say('Sent. It arrives within seconds.');
    }
  };
  buttons.forEach(function (b) {
    b.addEventListener('click', function () { act[b.value]().catch(failed); });
  });
  if (!('serviceWorker' in navigator) || !('PushManager' in window)) {
    show(say('Not possible in this browser. On an iPhone, open the page from the home screen.'),
      null);
    return;
  }
  (async function () {
    await navigator.serviceWorker.register(at + 'sw.js', { scope: at });
    reg = await navigator.serviceWorker.getRegistration(at);
    sub = await reg.pushManager.getSubscription();
    if (sub) await post('on');
    state();
  })().catch(failed);
})();
"""

SW_JS = """
self.addEventListener('install', function () { self.skipWaiting(); });
self.addEventListener('push', function (ev) {
  var m = {};
  try { m = ev.data.json(); } catch (e) { /* shown without text */ }
  ev.waitUntil(self.registration.showNotification(m.title || 'Voice notes', {
    body: m.body || '', tag: m.tag || undefined, renotify: !!m.tag,
    icon: self.registration.scope + 'static/icon-192.png', data: m.url || '' }));
});
self.addEventListener('notificationclick', function (ev) {
  ev.notification.close();
  var to = new URL(ev.notification.data, self.registration.scope).href;
  if (to.indexOf(self.registration.scope) !== 0) to = self.registration.scope;
  ev.waitUntil(self.clients.openWindow(to));
});
"""


def label(target: str, own: dict[str, str] | None = None) -> str:
    """A target as the page names it; `own` holds those with a name of their own."""
    if own and target in own:
        return own[target]
    if target == "work":
        return t("Work mail")
    if target.startswith("inbox:"):
        return t("Inbox: {name}", name=target.removeprefix("inbox:").capitalize())
    if target.startswith("hook:"):
        return target.removeprefix("hook:").capitalize()
    names = {
        "note": t("Just a note"),
        "private": t("Private mail"),
        "calendar": t("Calendar"),
        "task": t("Task"),
        route.COACH: t("Coach"),
    }
    return names.get(target, target.capitalize())


# Whether the menu on the left is hidden, and the open page's query, which its switch keeps.
# None: no switch, after a POST.
MENU: ContextVar[tuple[bool, str | None]] = ContextVar("menu", default=(False, None))
MENU_COOKIE = "menu={}; Max-Age=31536000; Path=/; HttpOnly; Secure; SameSite=Lax"


def read_menu(query: str, cookie: str) -> None:
    kept = urlencode([(k, v) for k, v in parse_qsl(query, keep_blank_values=True) if k != "menu"])
    MENU.set((bool(re.search(r"(?:^|;)\s*menu=off\s*(?:;|$)", cookie)), kept))


def fold(word: str, label: str, few: str) -> str:
    """The switch that hides or shows the menu: a link to the same page, answered with a cookie."""
    query = MENU.get()[1]
    if query is None:
        return ""
    kept = escape(query + "&") if query else ""
    return f'<a class="fold{few}" href="?{kept}menu={word}">{label}</a>'


def switched(request: Request) -> RedirectResponse | None:
    """Reads the choice about the menu; a tap on its switch gets the same page and the cookie."""
    query = request.url.query
    if request.method != "GET":
        return None
    read_menu(query, request.headers.get("cookie", ""))
    want = request.query_params.get("menu")
    if want not in ("on", "off"):
        return None
    kept = MENU.get()[1]
    to = "/" + request.url.path.lstrip("/") + (f"?{kept}" if kept else "")
    return RedirectResponse(to, 303, {"Set-Cookie": MENU_COOKIE.format(want)})


def with_side(body: str) -> str:
    """The body with a menu of its sections on the left, built from its headings; one needs none."""
    found: list[str] = []

    def mark(m: re.Match[str]) -> str:
        name = re.sub(r"<span.*?</span>|<[^>]+>", "", m[2], flags=re.S).strip()
        known = re.search(r"\bid=[\"']?([\w-]+)", m[1])
        anchor = known[1] if known else f"s{len(found) + 1}"
        found.append(f'<a href="#{anchor}">{name}</a>')
        return m[0] if known else f'<h2 id="{anchor}"{m[1]}>{m[2]}</h2>'

    marked = re.sub(r"<h2([^>]*)>(.*?)</h2>", mark, body, flags=re.S)
    if len(found) < 2:
        return f'<div class="content">{body}</div>'
    few = " few" if len(found) == 2 else ""
    if MENU.get()[0]:
        show = fold("on", f"☰ {t('Show menu')}", few)
        return f'<div class="content">{show}{body}</div>'
    found.insert(0, fold("off", f"« {t('Hide menu')}", ""))
    menu = f'<nav class="side{few}" aria-label="Menu">{"".join(found)}</nav>'
    return f'<div class="withside">{menu}<div class="content">{marked}</div></div>'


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
        f'<a href="{path}"{' aria-current="page"' if path == here else ""}>{t(name)}</a>'
        for path, name in (("/", "Notes"), ("/archive", "Archive"), ("/settings", "Settings"))
    )
    name = escape(cfg.app_name)
    # The tab, and the name a bookmark gets: the start page is the app itself.
    tab = name if here == "/" else f"{escape(title)} · {name}"
    words = f' data-words="{escape(json.dumps(SCRIPT))}"' if LANG.get() == "de" else ""
    return (
        f'<!doctype html><html lang="{LANG.get()}" data-app="notes"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        '<meta name="theme-color" content="#0E1726">'
        f"{install}<title>{tab}</title><style>{STYLE}</style></head>"
        f'<body{words}><main><header class="top"><h1><img src="/static/icon-192.png" alt="">'
        f'<a href="/">{name}</a> <span>· {escape(title)}</span></h1><nav>{places}</nav></header>'
        f"{with_side(body)}</main><script>{SHARE_JS}{SELECT_JS}{RECORD_JS}{PUSH_JS}</script></body></html>"
    )


def _duration(s: int) -> str:
    return f"{s // 60}:{s % 60:02d}"


ADDED = {
    "calendar": "Added to the calendar: {what} {via}",
    "task": "Added to tasks: {what} {via}",
}
VIA = {"keyword": "by keyword", "jev": "by Jev", "page": "from the page", "watch": "from the watch"}


def _options(choices: list[tuple[str, str]], selected: str = "") -> str:
    return "".join(
        f'<option value="{escape(v)}"{" selected" if v == selected else ""}>{escape(lbl)}</option>'
        for v, lbl in choices
    )


def _line(text: str) -> str:
    return f'<p class="status">{escape(text)}</p>'


def _went(text: str, link: str = "") -> str:
    return f'<p class="went">✓ {escape(text)}{link}</p>'


def unsent(n: Note, targets: Iterable[str]) -> bool:
    """Its category names a place it can be sent to, but it never went there."""
    went = n.mailed_at or n.filed_at or n.created_at
    return bool(n.category in targets and n.transcript and n.status == DONE and not went)


def _problem(text: str, error: str) -> str:
    return f'<p class="error">{escape(t(text, error=t(error)))}</p>'


def _note(
    n: Note,
    when: Callable[[int], str],
    targets: list[tuple[str, str]],
    categories: list[tuple[str, str]],
    own: dict[str, str],
) -> str:
    nid = escape(n.id)
    archived = n.archived_at > 0
    if n.status == DONE:
        status = ""
    elif n.status == FAILED:
        status = _problem("Transcription failed: {error}", n.error)
    else:
        status = f'<p class="status status-pending">{t("Transcribing…")}</p>'
    retry = (
        f'<form method="post" action="/notes/{nid}/retry">'
        f"<button>{t('Transcribe again')}</button></form>"
        if n.status in (DONE, FAILED) and not archived
        else ""
    )
    waits = unsent(n, dict(targets))
    archive_text = t("Archive without sending") if waits else t("Archive it")
    archive = (
        f'<form method="post" action="/notes/{nid}/archive"><button>{archive_text}</button></form>'
        if n.status in (DONE, FAILED) and not archived
        else ""
    )
    via = t(VIA[n.sent_via]) if n.sent_via in VIA else ""
    sent = ""
    if n.mailed_at:
        at = when(n.mailed_at)
        sent += _went(
            t("Mailed to {name} {when} {via}", name=own[n.mailed_to], when=at, via=via)
            if n.mailed_to in own
            else t("Mailed to you (private) {when} {via}", when=at, via=via)
            if n.mailed_to == "private"
            else t("Mailed to work {when} {via}", when=at, via=via)
        )
    if n.mail_error:
        sent += _problem("Mail failed: {error}", n.mail_error)
    if n.filed_at:
        text = "Filed to the {name} inbox {when} {via}"
        sent += _went(t(text, name=n.filed_to.capitalize(), when=when(n.filed_at), via=via))
    if n.created_at:
        what = " ".join(x for x in (n.created_when, n.created_title) if x)
        text = ADDED.get(n.created_kind, "Added to {name}: {what} {via}")
        text = t(text, name=label(n.created_kind, own), what=what, via=via)
        link = (
            f' <a href="{escape(n.created_link)}" target="_blank" rel="noopener">{t("open")}</a>'
            if n.created_link.startswith("https://")
            else ""
        )
        sent += _went(text, link)
    if n.create_error:
        sent += _problem("Adding it failed: {error}", n.create_error)
    if waits:
        name = label(n.category, own)
        sent += (
            f'<form class="waits" method="post" action="/notes/{nid}/send">'
            f"<span>{escape(t('Not sent yet. Category: {name}', name=name))}</span>"
            f'<input type="hidden" name="target" value="{escape(n.category)}">'
            f'<button class="main">{escape(t("Send: {name}", name=name))}</button></form>'
        )
    elif not sent and n.status == DONE:
        sent += _line(t("Kept here, sent nowhere"))
    if archived:
        sent += _line(t("Archived {when}; audio deleted", when=when(n.archived_at)))

    if n.file_error:
        sent += _problem("Filing to an inbox failed: {error}", n.file_error)
    if n.jev_target:
        sent += (
            f'<p class="status">Jev: {escape(label(n.jev_target, own))} '
            f"({round(n.jev_confidence * 100)} %)</p>"
        )
    if n.jev_error:
        sent += _problem("Jev failed: {error}", n.jev_error)
    send = (
        f'<form method="post" action="/notes/{nid}/send">'
        f'<select name="target" aria-label="{t("Send to")}">{_options(targets)}</select> '
        f"<button>{t('Send')}</button></form>"
        if targets and n.status in (DONE, FAILED) and n.transcript
        else ""
    )
    choices = [("", t("No category"))] + categories
    if n.category and n.category not in dict(categories):
        choices.append((n.category, label(n.category, own)))
    category = (
        f'<form method="post" action="/notes/{nid}/category">'
        f'<select name="category" aria-label="{t("Category")}">'
        f"{_options(choices, n.category)}</select> "
        f"<button>{t('Set')}</button></form>"
        f'<p class="status">{t("A category only sorts the note. Sending is the button above.")}</p>'
        if categories and n.status in (DONE, FAILED)
        else ""
    )
    share_audio = (
        ""
        if archived
        else f'<button type="button" data-share="audio">{t("Share with audio")}</button>'
    )
    audio = "" if archived else f'<audio controls preload="none" src="/notes/{nid}/audio"></audio>'
    open_ = " open" if n.status == FAILED else ""
    return f"""
<section class="card note" id="{nid}"{" data-unsent" if waits else ""}>
  <div class="meta muted"><label><input type="checkbox" name="ids" value="{nid}" form="bulk"
    aria-label="{t("Select this note")}"></label>
    <span class="when">{escape(when(n.recorded_at))}</span>
    <span>{_duration(n.duration_s)}</span></div>
  <p class="short">{escape(n.transcript[:200] or t("No text"))}</p>
  {status}{sent}
  {audio}
  <form method="post" action="/notes/{nid}/transcript">
    <textarea name="transcript" aria-label="{t("Transcript")}">{escape(n.transcript)}</textarea>
    <div class="row"><button data-save>{t("Save")}</button>
      <button type="button" data-share="text">{t("Share")}</button></div>
  </form>
  <details{open_}><summary>{t("More")}</summary>
    {send}{category}
    <div class="row">{share_audio}{retry}{archive}
    <form method="post" action="/notes/{nid}/delete"
      onsubmit="return confirm('{t("Delete this note and its audio?")}')">
      <button class="danger">{t("Delete")}</button></form></div></details>
</section>"""


def _bulk(targets: list[tuple[str, str]], categories: list[tuple[str, str]], here: str) -> str:
    """The bar for several selected notes; the cards' checkboxes belong to this form."""
    send = (
        f'<div class="row"><select name="target" aria-label="{t("Send to")}">'
        f"{_options(targets)}</select>"
        f'<button name="action" value="send">{t("Send")}</button></div>'
        if targets
        else ""
    )
    choices = [("", t("No category")), *categories]
    category = (
        f'<div class="row"><select name="category" aria-label="{t("Category")}">'
        f"{_options(choices)}</select>"
        f'<button name="action" value="category">{t("Set")}</button></div>'
        if categories
        else ""
    )
    archive = (
        f'<button name="action" value="archive">{t("Archive it")}</button>' if here == "/" else ""
    )
    return (
        '<form id="bulk" method="post" action="/notes/bulk">'
        f'<input type="hidden" name="page" value="{here}">'
        f'<div class="row"><strong class="count grow">{t("{n} selected", n=0)}</strong>'
        f'<button type="button" class="quiet" data-all>{t("All")}</button>'
        f'<button type="button" class="quiet" data-cancel>{t("Cancel")}</button></div>'
        f'{send}{category}<div class="row">{archive}'
        f'<button type="button" data-text>{t("Share text")}</button>'
        f'<button class="danger" name="action" value="delete">{t("Delete")}</button></div></form>'
    )


def _pick() -> str:
    return (
        '<div class="tools"><button type="button" class="quiet" id="pick" hidden>'
        f"{t('Select')}</button></div>"
    )


def _notes(
    notes: list[Note],
    when: Callable[[int], str],
    targets: list[tuple[str, str]],
    categories: list[tuple[str, str]],
    here: str,
    own: dict[str, str],
) -> str:
    if not notes:
        return f'<p class="card">{t("Nothing here.")}</p>'
    items = "".join(_note(n, when, targets, categories, own) for n in notes)
    return _pick() + items + _bulk(targets, categories, here)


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
        f'<button class="main">{t("Record")}</button> <span class="status"></span></form>'
    )
    body = _said(message) + recorder
    body += _notes(notes, when, targets, categories, "/", cfg.names)
    return page(cfg, t("Notes"), body, "/")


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
    own = cfg.names
    total = sum(counts.values())
    chips = f'<a class="chip{" on" if current is None else ""}" href="/archive">'
    chips += f"{t('All ({n})', n=total)}</a>"
    for cat, count in sorted(counts.items(), key=lambda kv: label(kv[0], own).lower()):
        on = " on" if cat == current else ""
        name = label(cat, own) if cat else t("No category")
        chips += (
            f'<a class="chip{on}" href="/archive?category={quote(cat)}">'
            f"{escape(name)} ({count})</a>"
        )
    body = f'{_said(message)}<div class="chips">{chips}</div>'
    body += _notes(notes, when, targets, categories, "/archive", own)
    return page(cfg, t("Archive"), body, "/archive")


def _field(name: str, text: str, value: str, kind: str = "text", focus: bool = False) -> str:
    return (
        f'<p><label>{escape(text)}<br><input type="{kind}" name="{name}" '
        f'value="{escape(value)}"{" autofocus" if focus else ""}></label></p>'
    )


UNLINKED = (
    "Unlinked here. To withdraw the access at Google too, remove it on "
    "myaccount.google.com/connections."
)


def _push(key: str) -> str:
    if not key:
        return ""
    how = t("One message per note that comes in: where it went, or that it waits here.")
    return (
        f"<h2>{t('Notifications')}</h2><p>{how}</p>"
        f'<form id="push" method="post" action="/push" data-key="{escape(key)}">'
        '<p class="status">…</p><div class="row">'
        f'<button type="button" class="main" value="on" hidden>{t("Turn on")}</button>'
        f'<button type="button" value="test" hidden>{t("Send a test")}</button>'
        f'<button type="button" value="off" hidden>{t("Turn off")}</button></div></form>'
    )


def _google(cfg: Config) -> str:
    if cfg.google_linked:
        allowed = {
            t("calendar"): cfg.can_calendar,
            t("tasks"): cfg.can_tasks,
            t("sending mail"): cfg.can_gmail,
        }
        state = (
            f"<p>{t('Linked: {what}.', what=', '.join(k for k, on in allowed.items() if on))}</p>"
        )
        off = (
            '<form method="post" action="/google/disconnect" '
            f"onsubmit=\"return confirm('{t('Unlink Google?')}')\">"
            f'<button class="danger">{t("Unlink")}</button></form>'
        )
    else:
        none = t("Not linked. Notes cannot become calendar entries, tasks or mails yet.")
        state = f"<p>{none}</p>"
        off = ""
    link = (
        '<form method="post" action="/google/connect"><button>'
        f"{t('Link again') if cfg.google_linked else t('Link Google account')}</button></form>"
        if cfg.can_link_google
        else ""
    )
    return f'<h2>{t("Google account")}</h2>{state}<div class="row">{link}{off}</div>'


def _mail_form(cfg: Config, m: MailTarget, button: str, error: str = "") -> str:
    """The fields of one mail target; `m.id` is empty for a new one."""
    strict = t(
        "Say the word and pause: “Anna: …” goes to Anna, “Anna has a birthday” stays here. "
        "The page sends a note that was missed."
    )
    said = f'<p class="error">{escape(error)}</p>' if error else ""
    hint = "" if m.id in ("work", "private") else f'<p class="muted">{strict}</p>'
    jev = (
        f'<p><label><input type="checkbox" name="jev"{" checked" if m.jev else ""}> '
        f"{t('Jev may send here without one of the words')}</label></p>"
        if cfg.jev_key
        else ""
    )
    return (
        '<form class="settings" method="post" action="/settings/mail">'
        f'<input type="hidden" name="target" value="{escape(m.id)}">{said}'
        + _field("name", t("Name"), m.name or (label(m.id) if m.id else ""), focus=bool(error))
        + _field("to", t("Mail address"), m.to, "email")
        + _field("keywords", t("Words, separated by commas"), ", ".join(m.keywords))
        + f'{hint}{jev}<button class="main">{button}</button></form>'
    )


def _mails(cfg: Config, draft: MailTarget | None, error: str) -> str:
    """The person's mail targets, each folded behind its name, and the form for another one."""
    out = ""
    active = [m for m in cfg.mails if not m.removed]
    for m in active:
        open_ = draft is not None and draft.id == m.id
        name = escape(label(m.id, cfg.names))
        gone = t("Remove this target? Notes that went there stay.")
        remove = (
            f'<p class="muted">{t("Without an address it is off.")}</p>'
            if m.id in ("work", "private")
            else '<form method="post" action="/settings/mail/remove" '
            f"onsubmit=\"return confirm('{gone}')\">"
            f'<input type="hidden" name="target" value="{escape(m.id)}">'
            f'<button class="danger">{t("Remove")}</button></form>'
        )
        out += (
            f'<details class="card target"{" open" if open_ else ""}><summary>{name} '
            f'<span class="muted">{escape(m.to or t("not in use"))}</span></summary>'
            f"{_mail_form(cfg, draft if open_ else m, t('Save'), error if open_ else '')}"
            f"{remove}</details>"
        )
    new = draft is not None and not draft.id
    blank = draft if new else MailTarget("", "", "")
    out += (
        f'<details class="card target"{" open" if new else ""}><summary>{t("Add a target")}'
        f"</summary>{_mail_form(cfg, blank, t('Add'), error if new else '')}</details>"
    )
    off = (
        ""
        if cfg.can_send_mail
        else f"<p>{t('Mails go out once your Google account is linked and may send them.')}</p>"
    )
    return off + out


def _inboxes(cfg: Config, draft: InboxTarget | None, error: str) -> str:
    """The inboxes this person may use, each folded behind its name; nothing for anyone else."""
    spaces = inbox.mounted(cfg)
    if not spaces:
        return ""
    out = f"<h3>{t('To a Claude inbox')}</h3><p>"
    out += t("A Claude session reads a note there as a request from you.") + "</p>"
    for s in spaces:
        shown = InboxTarget(s, cfg.inboxes[s], s not in cfg.inboxes_off)
        state = ", ".join(shown.keywords) if shown.on else t("off")
        typed = draft if draft is not None and draft.space == s else None
        now = typed or shown
        said = f'<p class="error">{escape(error)}</p>' if typed else ""
        out += (
            f'<details class="card target"{" open" if typed else ""}>'
            f"<summary>{escape(s.capitalize())} "
            f'<span class="muted">{escape(state)}</span></summary>'
            '<form class="settings" method="post" action="/settings/inbox">'
            f'<input type="hidden" name="space" value="{escape(s)}">{said}'
            + _field(
                "keywords",
                t("Words, separated by commas"),
                ", ".join(now.keywords),
                focus=bool(typed),
            )
            + f'<p><label><input type="checkbox" name="on"{" checked" if now.on else ""}> '
            f"{t('Notes may go here')}</label></p>"
            f'<button class="main">{t("Save")}</button></form></details>'
        )
    return out


def _coach(cfg: Config) -> str:
    """The person's coaching server; nothing when the environment names none."""
    if not cfg.coach_url:
        return ""
    what = t(
        "The coaching journal of your coaching server. Your coach reads it at the next session."
    )
    if cfg.coach_key:
        gone = t("Disconnect the coach?")
        both = inbox.coaches(cfg)
        choices = [("journal", t("Coaching journal")), ("inbox", label(route.COACH_INBOX))]
        picked = "inbox" if cfg.coach_inbox_first else "journal"
        first = (
            f"<p><label>{t('“Talk to coach” on the watch goes to')}<br>"
            f'<select name="first">{_options(choices, picked)}</select></label></p>'
            f"<p>{t('A word that both have goes there too. A note never goes to both.')}</p>"
            if both
            else f"<p>{t('“Talk to coach” on the watch goes there too.')}</p>"
        )
        form = (
            '<form class="settings" method="post" action="/settings/coach/words">'
            + _field("keywords", t("Words, separated by commas"), ", ".join(cfg.coach_keywords))
            + f'{first}<button class="main">{t("Save")}</button></form>'
            f'<p>{t("Connected.")}</p><form method="post" action="/settings/coach" '
            f"onsubmit=\"return confirm('{gone}')\">"
            f'<button class="danger">{t("Disconnect")}</button></form>'
        )
    else:
        where = t(
            "Create the key on the account page of your coaching server, under “Voice notes”."
        )
        form = (
            f'<form class="settings" method="post" action="/settings/coach"><p>{escape(where)}</p>'
            f"<p><label>{t('Key')}<br>"
            '<input type="password" name="key" autocomplete="off" required>'
            f'</label></p><button class="main">{t("Connect")}</button></form>'
        )
    return f"<h3>{t('To your coach')}</h3><p>{escape(what)}</p>{form}"


def settings(
    cfg: Config,
    lang: str = "",
    message: str = "",
    error: str = "",
    draft: MailTarget | InboxTarget | None = None,
    push_key: str = "",
) -> str:
    who = escape(t("Signed in as {email}.", email=cfg.user_email)) if cfg.user_email else ""
    langs = _options([("", t("Same as the device")), *((k, v) for k, v in NAMES.items())], lang)
    said = f'<p class="status">{escape(message)}</p>' if message else ""
    # What was wrong with a target stands in its form, which the browser scrolls to.
    said += f'<p class="error">{escape(error)}</p>' if error and draft is None else ""
    fields = _field(
        "calendar_keywords", t("Words for the calendar"), ", ".join(cfg.calendar_keywords)
    ) + _field("task_keywords", t("Words for tasks"), ", ".join(cfg.task_keywords))
    keep = t(
        "The token uploads notes and reads them through {path}, so keep it private.",
        path="<code>/api/notes</code>",
    )
    how = t(
        "A note that starts with one of the words goes there by itself. Separate words with commas."
    )
    body = f"""
{said}<p>{who}</p>
<form method="post" action="/language"><p><label>{t("Language")}<br>
<select name="lang">{langs}</select></label></p><button>{t("Save")}</button></form>
<h2>{t("Watch")}</h2>
<p>{t("In the Connect IQ app on the phone, open Voice Notes → Settings and enter:")}</p>
<p>Upload URL <button type="button" data-copy="url">{t("Copy")}</button><br>
<code id="url">{escape(cfg.public_upload_url)}</code></p>
<p>Upload token <button type="button" data-copy="token">{t("Copy")}</button><br>
<code id="token">{escape(cfg.upload_token)}</code></p>
<p>{keep}</p>
{_push(push_key)}
{_google(cfg)}
<h2>{t("Sending notes on")}</h2>
<p>{how}</p>
<h3>{t("By mail")}</h3>
{_mails(cfg, draft if isinstance(draft, MailTarget) else None, error)}
{_coach(cfg)}
{_inboxes(cfg, draft if isinstance(draft, InboxTarget) else None, error)}
<h3>{t("To Google")}</h3>
<form class="settings" method="post" action="/settings">{fields}
<button class="main">{t("Save")}</button></form>"""
    return page(cfg, t("Settings"), body, "/settings")
