"""Ask TypeSafe's Jev where a note should go, in shadow mode: the answer is stored, never acted on.

Jev answers typed questions instead of writing text. One `choice` question lists the targets;
the reply names one and gives its confidence. Keywords stay the only thing that sends a note
(`route.py`); the suggestion is shown on the page so it can be compared with what was wanted.
"""

from collections.abc import Iterable
from dataclasses import dataclass

import httpx

from . import route
from .config import Config

NOTE = "note"
# Targets Jev may always suggest; each is sendable only when configured (a private recipient,
# Google for calendar and task), else it is a category only.
SHADOW_ONLY = {
    "private": "A private mail to myself: personal errands, family, things to read later",
    "calendar": "A calendar event: an appointment, a meeting or a date to remember at a time",
    "task": "A task on a to-do list: something to do, without a fixed time",
}

INSTRUCTIONS = (
    "This is the transcript of a voice note, usually in German, recorded on a watch. "
    "Where should it go? Pick by what the speaker asks for, or else by what it is about. "
    "Pick 'note' when it only needs keeping."
)


@dataclass(frozen=True)
class Suggestion:
    target: str  # "note", "work", "inbox:<space>", or one of SHADOW_ONLY
    confidence: float


def criteria(routes: tuple[route.Route, ...], removed: Iterable[str] = ()) -> dict[str, str]:
    """Jev's options, keyed by target. A space is described by the keywords that address it, a
    person's own mail target by its name and keywords, never by its address."""
    out = {NOTE: "Just keep the note; it needs no sending"}
    for r in routes:
        if r.target.startswith(route.HOOK):
            name = r.name or r.target.removeprefix(route.HOOK)
            out[r.target] = f"An entry for '{name}', about: {', '.join(r.keywords) or name}"
        elif r.target == route.COACH:
            out[r.target] = "A note to my coach: training, how I feel, sleep, pain, food"
        elif r.name:
            out[r.target] = f"A mail to '{r.name}', about: {', '.join(r.keywords) or r.name}"
        elif r.target in SHADOW_ONLY:
            out[r.target] = SHADOW_ONLY[r.target]
        elif r.target == route.WORK:
            out[r.target] = (
                "A mail to my work account: anything about my job, colleagues, customers"
            )
        else:
            space = r.target.removeprefix("inbox:")
            about = ", ".join(r.keywords) or space
            out[r.target] = f"The inbox of the '{space}' Claude workspace, about: {about}"
    return out | {k: v for k, v in SHADOW_ONLY.items() if k not in out and k not in removed}


def _qid(target: str) -> str:
    # Criteria ids stay plain words; nothing in the docs says ':' is allowed.
    return target.replace(":", "_")


def suggest(cfg: Config, text: str, options: dict[str, str]) -> Suggestion:
    ids = {_qid(t): t for t in options}
    r = httpx.post(
        f"{cfg.jev_url}/systemone",
        headers={"Authorization": f"Bearer {cfg.jev_key}"},
        json={
            "model": cfg.jev_model,
            "state": text,
            "questions": {
                "target": {
                    "type": "choice",
                    "instructions": INSTRUCTIONS,
                    "criteria": {_qid(t): d for t, d in options.items()},
                }
            },
        },
        timeout=30,
    )
    r.raise_for_status()
    answer = r.json()["answers"]["target"]
    choice = answer["choice"]
    if choice not in ids:
        raise ValueError(f"Jev chose an unknown option: {choice}")
    return Suggestion(ids[choice], float(answer.get("confidence", 0.0)))
