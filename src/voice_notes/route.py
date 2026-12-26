"""Where a note goes, from the words it starts with.

A note is addressed by a keyword near its start, after at most a few filler words: "Arbeit: ...",
"Für die Arbeit, ...", "Das ist für den USA-Trip. ...", "Coaching ...". A keyword later in the
sentence ("Ich gehe heute nicht zur Arbeit") addresses nothing.
"""

import re
from dataclasses import dataclass

HOOK = "hook:"
WORK = "work"
PRIVATE = "private"
CALENDAR = "calendar"
TASK = "task"
# Words that may come before the keyword without changing what the note is about.
FILLER = (
    "das ist ist was für fuer die den der das an in zum zur eine ein notiz session nachricht "
    "this is for the a note to"
).split()


@dataclass(frozen=True)
class Route:
    target: str  # "work", or "inbox:<space>"
    keywords: tuple[str, ...]


def _keyword(k: str) -> str:
    return r"\W+".join(re.escape(w) for w in re.findall(r"\w+", k))


def _pattern(keywords: tuple[str, ...]) -> re.Pattern | None:
    # Longest first, so "usa trip" wins over "usa" and the rest does not start with "Trip".
    words = sorted((k for k in keywords if re.search(r"\w", k)), key=len, reverse=True)
    if not words:
        return None
    filler = "|".join(sorted(set(FILLER), key=len, reverse=True))
    kw = "|".join(_keyword(k) for k in words)
    return re.compile(rf"^\W*(?:(?:{filler})\W+){{0,5}}(?:{kw})(?!\w)[\W_]*", re.IGNORECASE)


def strip(text: str, keywords: tuple[str, ...]) -> str | None:
    """The text without its leading keyword, or None when it does not start with one."""
    p = _pattern(keywords)
    m = p.match(text) if p else None
    return text[m.end() :] if m else None


def match(text: str, routes: tuple[Route, ...]) -> tuple[Route, str] | None:
    """The first route the text is addressed to, and the text after its keyword."""
    for r in routes:
        rest = strip(text, r.keywords)
        if rest is not None:
            return r, rest
    return None


def parse_inboxes(spec: str) -> dict[str, tuple[str, ...]]:
    """`coach=coaching,training;dev=raspberry pi,pi` -> {"coach": ("coaching", "training"), ...}"""
    out: dict[str, tuple[str, ...]] = {}
    for entry in spec.split(";"):
        name, _, words = entry.partition("=")
        name = name.strip()
        if re.fullmatch(r"[a-z0-9][a-z0-9-]{0,39}", name):
            out[name] = tuple(w.strip().lower() for w in words.split(",") if w.strip())
    return out
