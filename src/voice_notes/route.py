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
MAIL = "mail:"  # a person's own mail target
CALENDAR = "calendar"
TASK = "task"
# The journal of a coaching server; the colon keeps it apart from a hook someone named "coach".
COACH = "coach:journal"
COACH_INBOX = "inbox:coach"
# Words that may come before the keyword without changing what the note is about.
FILLER = (
    "das ist ist was für fuer die den der das an in zum zur eine ein notiz session nachricht "
    "this is for the a note to"
).split()


# "I went shopping": the everyday way to begin telling what was spent.
TELLING = (
    "ich wir war waren habe haben hab bin sind heute gestern eben gerade kurz mal schon".split()
)
MONEY = re.compile(
    r"\d(?:[\d.,]*\d)?\s*(?:€|eur\b|euros?\b|cents?\b|chf\b|franken\b|usd\b|dollars?\b|gbp\b)"
    r"|[€$£]\s*\d",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Route:
    target: str  # "work", "mail:<id>", or "inbox:<space>"
    keywords: tuple[str, ...]
    # Everyday words that count only when the note names an amount of money: "Einkaufen: Milch"
    # is a shopping list, "Ich war einkaufen, 23 Euro" is an expense.
    money_keywords: tuple[str, ...] = ()
    # Punctuation must follow the keyword: "Anna: ..." is for Anna, "Anna hat Geburtstag" is not.
    strict: bool = False
    # What the person calls the target, when that is not the page's own word for it.
    name: str = ""


def normal(keyword: str) -> str:
    """The form in which two keywords are the same to the matcher ("To-do", "to do")."""
    return " ".join(re.findall(r"\w+", keyword.casefold()))


def everyday(keyword: str) -> bool:
    """Whether notes begin with this all the time, so that it can address nothing."""
    return all(w in FILLER or w in TELLING for w in normal(keyword).split())


# A stop after the keyword, not the hyphen or dot inside "Anna-Lena" or "anna.b".
STOP = r"(?=\s*[:;,.!…](?:\s|$)|\s+[-–—]\s)"


def _keyword(k: str) -> str:
    return r"\W+".join(re.escape(w) for w in re.findall(r"\w+", k))


def _pattern(keywords: tuple[str, ...], strict: bool = False) -> re.Pattern | None:
    # Longest first, so "usa trip" wins over "usa" and the rest does not start with "Trip".
    words = sorted((k for k in keywords if re.search(r"\w", k)), key=len, reverse=True)
    if not words:
        return None
    filler = "|".join(sorted(set(FILLER), key=len, reverse=True))
    kw = "|".join(_keyword(k) for k in words)
    stop = STOP if strict else ""
    return re.compile(rf"^\W*(?:(?:{filler})\W+){{0,5}}({kw})(?!\w){stop}[\W_]*", re.IGNORECASE)


def strip(text: str, keywords: tuple[str, ...]) -> str | None:
    """The text without its leading keyword, or None when it does not start with one."""
    p = _pattern(keywords)
    m = p.match(text) if p else None
    return text[m.end() :] if m else None


def spends(text: str, keywords: tuple[str, ...]) -> bool:
    """Whether the note tells of spending with one of these words, and says how much."""
    words = sorted((_keyword(k) for k in keywords if re.search(r"\w", k)), key=len, reverse=True)
    if not words or not MONEY.search(text):
        return False
    kw = "|".join(words)
    begin = "|".join((*FILLER, *TELLING))
    # Right at the start, or within the first words of "Ich habe ..." / "Wir waren ...".
    return bool(
        re.match(rf"^\W*(?:(?:{begin})\W+){{0,6}}(?:{kw})(?!\w)", text, re.IGNORECASE)
        or re.match(
            rf"^\W*(?:(?:{begin})\W+){{0,3}}(?:ich|wir)\W+(?:war|waren|habe|haben|hab)\W+"
            rf"(?:[^\s.!?]+[\s,]+){{0,10}}?(?:{kw})(?!\w)",
            text,
            re.IGNORECASE,
        )
    )


def match(text: str, routes: tuple[Route, ...]) -> tuple[Route, str] | None:
    """The route the text is addressed to, and the text after its keyword.

    The longest keyword wins ("anna work" before "anna"), then the first route.
    """
    best, longest = None, 0
    for r in routes:
        p = _pattern(r.keywords, r.strict)
        m = p.match(text) if p else None
        if m and len(normal(m[1])) > longest:
            best, longest = (r, text[m.end() :]), len(normal(m[1]))
    if best:
        return best
    # Only after every addressed route: "Aufgabe: 20 Euro ..." stays a task.
    for r in routes:
        if spends(text, r.money_keywords):
            return r, text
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
