"""English and German. The code holds the English text, DE its translation."""

from contextvars import ContextVar

NAMES = {"en": "English", "de": "Deutsch"}
LANG: ContextVar[str] = ContextVar("lang", default="en")

DE = {
    # frame
    "Notes": "Notizen",
    "Archive": "Archiv",
    "Settings": "Einstellungen",
    "Hide menu": "Menü ausblenden",
    "Show menu": "Menü einblenden",
    # targets and categories
    "Work mail": "Arbeitsmail",
    "Private mail": "Private Mail",
    "Inbox: {name}": "Eingang: {name}",
    "Just a note": "Nur eine Notiz",
    "Calendar": "Kalender",
    "Task": "Aufgabe",
    "No category": "Ohne Kategorie",
    # one note
    "by keyword": "über ein Stichwort",
    "by Jev": "durch Jev",
    "from the page": "von der Seite aus",
    "from the watch": "von der Uhr aus",
    "Transcription failed: {error}": "Umschrift fehlgeschlagen: {error}",
    "Transcribing…": "Wird umgeschrieben …",
    "Transcribe again": "Neu umschreiben",
    "Mailed to you (private) {when} {via}": "Privat gemailt {when} {via}",
    "Mailed to work {when} {via}": "An die Arbeit gemailt {when} {via}",
    "Mailed to {name} {when} {via}": "An {name} gemailt {when} {via}",
    "30 mails in 24 hours are the limit, send it later": "mehr als 30 Mails in 24 Stunden gehen "
    "nicht, sende sie später",
    "Mail failed: {error}": "Mail fehlgeschlagen: {error}",
    "Filed to the {name} inbox {when} {via}": "In den Eingang {name} gelegt {when} {via}",
    "Added to the calendar: {what} {via}": "Im Kalender eingetragen: {what} {via}",
    "Added to tasks: {what} {via}": "Als Aufgabe eingetragen: {what} {via}",
    "Added to {name}: {what} {via}": "Bei {name} eingetragen: {what} {via}",
    "open": "öffnen",
    "Adding it failed: {error}": "Eintragen fehlgeschlagen: {error}",
    "Not sent yet. Category: {name}": "Noch nicht gesendet. Kategorie: {name}",
    "Send: {name}": "Senden: {name}",
    "Kept here, sent nowhere": "Bleibt hier, nirgends hingeschickt",
    "A category only sorts the note. Sending is the button above.": "Eine Kategorie sortiert die "
    "Notiz nur. Gesendet wird mit dem Knopf darüber.",
    "Archive without sending": "Archivieren ohne Senden",
    "Archived {when}; audio deleted": "Archiviert {when}; Aufnahme gelöscht",
    "Filing to an inbox failed: {error}": "Ablegen im Eingang fehlgeschlagen: {error}",
    "Jev failed: {error}": "Jev fehlgeschlagen: {error}",
    "Send to": "Senden an",
    "Send": "Senden",
    "Category": "Kategorie",
    "Set": "Setzen",
    "Share": "Teilen",
    "Share with audio": "Mit Aufnahme teilen",
    "Share text": "Text teilen",
    "Select this note": "Diese Notiz auswählen",
    "No text": "Kein Text",
    "Transcript": "Text",
    "Save": "Speichern",
    "More": "Mehr",
    "Archive it": "Archivieren",
    "Delete": "Löschen",
    "Delete this note and its audio?": "Diese Notiz mit Aufnahme löschen?",
    # several notes
    "Select": "Auswählen",
    "{n} selected": "{n} ausgewählt",
    "All": "Alle",
    "Cancel": "Abbrechen",
    "Nothing here.": "Nichts da.",
    "Record": "Aufnehmen",
    "All ({n})": "Alle ({n})",
    "1 note archived.": "1 Notiz archiviert.",
    "{n} notes archived.": "{n} Notizen archiviert.",
    "1 note deleted.": "1 Notiz gelöscht.",
    "{n} notes deleted.": "{n} Notizen gelöscht.",
    "1 note sent.": "1 Notiz gesendet.",
    "{n} notes sent.": "{n} Notizen gesendet.",
    "1 note archived, not sent.": "1 Notiz archiviert, nicht gesendet.",
    "{n} notes archived, not sent.": "{n} Notizen archiviert, nicht gesendet.",
    "Category set for 1 note. That sends nothing.": "Kategorie für 1 Notiz gesetzt. Das sendet "
    "nichts.",
    "Category set for {n} notes. That sends nothing.": "Kategorie für {n} Notizen gesetzt. Das "
    "sendet nichts.",
    "{n} notes on their way; reload in a moment.": "{n} Notizen sind unterwegs; lade gleich neu.",
    "{n} could not be, see there.": "Bei {n} ging es nicht, sieh dort nach.",
    # weekdays
    "Mon": "Mo",
    "Tue": "Di",
    "Wed": "Mi",
    "Thu": "Do",
    "Fri": "Fr",
    "Sat": "Sa",
    "Sun": "So",
    # notifications
    "Note not transcribed": "Notiz nicht umgeschrieben",
    "Sent: {name}": "Gesendet: {name}",
    "Not sent: {name}": "Nicht gesendet: {name}",
    "New note": "Neue Notiz",
    "Notifications work.": "Benachrichtigungen funktionieren.",
    "Notifications": "Benachrichtigungen",
    "One message per note that comes in: where it went, or that it waits here.": "Eine Nachricht "
    "pro Notiz, die ankommt: wohin sie ging, oder dass sie hier wartet.",
    "Turn on": "Einschalten",
    "Turn off": "Ausschalten",
    "Send a test": "Test senden",
    # settings
    "Signed in as {email}.": "Angemeldet als {email}.",
    "Language": "Sprache",
    "Same as the device": "Wie das Gerät",
    "Saved.": "Gespeichert.",
    "Google is linked.": "Google ist verknüpft.",
    "Unlinked here. To withdraw the access at Google too, remove it on "
    "myaccount.google.com/connections.": "Hier getrennt. Um den Zugriff auch bei Google zu "
    "entziehen, entferne ihn auf myaccount.google.com/connections.",
    "calendar": "Kalender",
    "tasks": "Aufgaben",
    "sending mail": "Mails senden",
    "Linked: {what}.": "Verknüpft: {what}.",
    "Not linked. Notes cannot become calendar entries, tasks or mails yet.": "Nicht verknüpft. "
    "Notizen können noch keine Termine, Aufgaben oder Mails werden.",
    "Unlink Google?": "Google trennen?",
    "Unlink": "Trennen",
    "Link again": "Neu verknüpfen",
    "Link Google account": "Google-Konto verknüpfen",
    "Google account": "Google-Konto",
    "By mail": "Per Mail",
    "To Google": "An Google",
    "Coach": "Coach",
    "To your coach": "An deinen Coach",
    "The coaching journal of your coaching server. Your coach reads it at the next session.": "Das "
    "Coaching-Journal deines Coaching-Servers. Dein Coach liest es in der nächsten Session.",
    "Coaching journal": "Coaching-Journal",
    "“Talk to coach” on the watch goes to": "„Talk to coach“ auf der Uhr geht an",
    "A word that both have goes there too. A note never goes to both.": "Ein Wort, das beide "
    "haben, geht auch dorthin. Eine Notiz geht nie an beide.",
    "“Talk to coach” on the watch goes there too.": "„Talk to coach“ auf der Uhr geht auch dorthin.",
    "Create the key on the account page of your coaching server, under “Voice notes”.": "Den "
    "Schlüssel erstellst du auf der Kontoseite deines Coaching-Servers unter „Sprachnotizen“.",
    "Key": "Schlüssel",
    "Connect": "Verbinden",
    "Connected.": "Verbunden.",
    "Disconnect": "Trennen",
    "Disconnect the coach?": "Coach trennen?",
    "The coaching server does not know this key.": "Der Coaching-Server kennt diesen Schlüssel "
    "nicht.",
    "The coaching server did not answer. Nothing was saved.": "Der Coaching-Server hat nicht "
    "geantwortet. Es wurde nichts gespeichert.",
    "To a Claude inbox": "An einen Claude-Eingang",
    "A Claude session reads a note there as a request from you.": "Eine Claude-Sitzung liest eine "
    "Notiz dort als Auftrag von dir.",
    "Notes may go here": "Notizen dürfen hierhin",
    "off": "aus",
    "Name": "Name",
    "Mail address": "Mailadresse",
    "Words, separated by commas": "Wörter, mit Kommas getrennt",
    "Say the word and pause: “Anna: …” goes to Anna, “Anna has a birthday” stays here. "
    "The page sends a note that was missed.": "Sag das Wort und mach eine Pause: „Anna: …“ geht an "
    "Anna, „Anna hat Geburtstag“ bleibt hier. Eine verpasste Notiz sendest du von der Seite aus.",
    "Jev may send here without one of the words": "Jev darf auch ohne eines der Wörter hierhin "
    "senden",
    "not in use": "nicht benutzt",
    "Remove": "Entfernen",
    "Without an address it is off.": "Ohne Adresse ist es aus.",
    "Remove this target? Notes that went there stay.": "Dieses Ziel entfernen? Notizen, die dorthin "
    "gingen, bleiben.",
    "Add a target": "Ziel hinzufügen",
    "Add": "Hinzufügen",
    "Mails go out once your Google account is linked and may send them.": "Mails gehen raus, sobald "
    "dein Google-Konto verknüpft ist und senden darf.",
    "too common to address a note: {word}": "zu alltäglich für ein Stichwort: {word}",
    "“{word}” already belongs to {name}": "„{word}“ gehört schon zu {name}",
    "{n} mail targets are the limit": "mehr als {n} Mailziele gehen nicht",
    "the target needs a name": "das Ziel braucht einen Namen",
    "there is already a target called {name}": "es gibt schon ein Ziel namens {name}",
    "Words for the calendar": "Wörter für den Kalender",
    "Words for tasks": "Wörter für Aufgaben",
    "Watch": "Uhr",
    "In the Connect IQ app on the phone, open Voice Notes → Settings and enter:": "Öffne in der "
    "Connect-IQ-App auf dem Handy Voice Notes → Einstellungen und trage ein:",
    "Copy": "Kopieren",
    "The token uploads notes and reads them through {path}, so keep it private.": "Mit dem Token "
    "lassen sich Notizen hochladen und über {path} lesen. Gib es nicht weiter.",
    "Sending notes on": "Notizen weiterleiten",
    "A note that starts with one of the words goes there by itself. Separate words with commas.": (
        "Eine Notiz, die mit einem der Wörter beginnt, geht von selbst dorthin. Trenne die Wörter "
        "mit Kommas."
    ),
    "not a mail address: {text}": "keine Mailadresse: {text}",
    "this sign-in has expired, start it again": "diese Anmeldung ist abgelaufen, starte sie neu",
    "Google was not linked": "Google wurde nicht verknüpft",
    "Google refused the sign-in (HTTP {code})": "Google hat die Anmeldung abgelehnt (HTTP {code})",
    "Google granted nothing; tick the boxes on its page": "Google hat nichts erlaubt; setze dort "
    "die Häkchen",
}

# What the scripts in pages.py say; the page hands it over.
SCRIPT = {
    "Recording ": "Aufnahme ",
    "Microphone blocked: ": "Mikrofon gesperrt: ",
    "Stop": "Fertig",
    "Uploading ": "Wird hochgeladen ",
    "Upload failed (": "Hochladen fehlgeschlagen (",
    "); the recording is kept here.": "); die Aufnahme bleibt hier.",
    "Retry upload": "Nochmal hochladen",
    "This browser cannot record audio.": "Dieser Browser kann nicht aufnehmen.",
    " selected": " ausgewählt",
    "None": "Keine",
    "All": "Alle",
    " note": " Notiz",
    " notes": " Notizen",
    "Delete # with audio?": "# mit Aufnahme löschen?",
    "Archive #? The audio is deleted, the text stays.": "# archivieren? Die Aufnahme wird gelöscht, "
    "der Text bleibt.",
    "Not sent yet: ": "Noch nicht gesendet: ",
    'Send # to "@"?': '# an "@" senden?',
    "Copied": "Kopiert",
    "Voice note": "Sprachnotiz",
    "That did not work: ": "Das ging nicht: ",
    "On for this device.": "Auf diesem Gerät an.",
    "Off for this device.": "Auf diesem Gerät aus.",
    "Your browser blocks notifications for this page.": "Dein Browser blockiert Benachrichtigungen "
    "für diese Seite.",
    "Turning on…": "Wird eingeschaltet …",
    "Sent. It arrives within seconds.": "Gesendet. Er kommt in wenigen Sekunden an.",
    "Not possible in this browser. On an iPhone, open the page from the home screen.": "In diesem "
    "Browser geht es nicht. Öffne die Seite auf dem iPhone vom Home-Bildschirm aus.",
}


def t(text: str, /, **values) -> str:
    """The text in the reader's language, with {names} filled in."""
    if LANG.get() == "de":
        text = DE.get(text, text)
    return text.format(**values).strip() if values else text


def choose(saved: str, accepted: str) -> str:
    """The person's own choice, else the first language their browser asks for that we have."""
    if saved in NAMES:
        return saved
    for part in accepted.lower().split(","):
        if (code := part.split(";")[0].strip()[:2]) in NAMES:
            return code
    return "en"
