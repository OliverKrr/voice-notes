"""Link a person's own Google account from the settings page (OAuth web client, PKCE).

https://developers.google.com/identity/protocols/oauth2/web-server
"""

import base64
import hashlib
import secrets
import time
from urllib.parse import urlencode

import httpx

from .config import CALENDAR_SCOPE, GMAIL_SCOPE, TASKS_SCOPE, Config
from .google import TOKEN_URL
from .i18n import t

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
SCOPES = (CALENDAR_SCOPE, TASKS_SCOPE, GMAIL_SCOPE)
TTL = 900


class ConnectError(ValueError):
    """Why the link did not come about; shown on the settings page."""


def start(cfg: Config, pending: dict[str, tuple[str, float]]) -> str:
    """The address to send the person to; `pending` remembers the attempt."""
    now = time.time()
    for state in [s for s, (_, until) in list(pending.items()) if until < now]:
        pending.pop(state, None)
    state, verifier = secrets.token_urlsafe(24), secrets.token_urlsafe(48)
    pending[state] = (verifier, now + TTL)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
    query = {
        "client_id": cfg.google_web_client_id,
        "redirect_uri": cfg.google_redirect_uri,
        "response_type": "code",
        "scope": " ".join(SCOPES),
        "access_type": "offline",
        "prompt": "consent",  # without it a second link returns no refresh token
        "state": state,
        "code_challenge": challenge.rstrip(b"=").decode(),
        "code_challenge_method": "S256",
    }
    if cfg.user_email:
        query["login_hint"] = cfg.user_email
    return f"{AUTH_URL}?{urlencode(query)}"


def finish(
    cfg: Config, pending: dict[str, tuple[str, float]], state: str, code: str
) -> tuple[str, tuple[str, ...]]:
    """The refresh token and the scopes the person granted."""
    verifier, until = pending.pop(state, ("", 0.0))
    if not verifier or until < time.time():
        raise ConnectError(t("this sign-in has expired, start it again"))
    if not code:
        raise ConnectError(t("Google was not linked"))
    r = httpx.post(
        TOKEN_URL,
        data={
            "client_id": cfg.google_web_client_id,
            "client_secret": cfg.google_web_client_secret,
            "code": code,
            "code_verifier": verifier,
            "grant_type": "authorization_code",
            "redirect_uri": cfg.google_redirect_uri,
        },
        timeout=30,
    )
    if r.status_code != 200:
        raise ConnectError(t("Google refused the sign-in (HTTP {code})", code=r.status_code))
    body = r.json()
    token = body.get("refresh_token", "")
    scopes = tuple(s for s in body.get("scope", "").split() if s in SCOPES)
    if not token or not scopes:
        raise ConnectError(t("Google granted nothing; tick the boxes on its page"))
    return token, scopes
