"""Anonymous visitors: a random cookie decides which library a request can touch."""

import hashlib
import re
import secrets

from fastapi import Request, Response

COOKIE = "doctool_visitor"
MAX_AGE = 30 * 24 * 3600  # outlives the documents, so they never become unreachable early
_TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")  # secrets.token_urlsafe(32)


def identify(request: Request, enabled: bool) -> str | None:
    """Set request.state.owner. Returns a token when the response must hand out a new cookie."""
    if not enabled:
        request.state.owner = ""
        return None
    token = request.cookies.get(_cookie_name(request), "")
    is_new = not _TOKEN.fullmatch(token)
    if is_new:
        token = secrets.token_urlsafe(32)
    # Only the hash is stored: reading the database does not give access to a library.
    request.state.owner = hashlib.sha256(token.encode()).hexdigest()
    path = request.url.path
    # Page loads and writes hand out the cookie. API reads and assets run in parallel, and each
    # one would hand out a different identity.
    hands_out = request.method == "POST" or not path.startswith(("/api/", "/assets/", "/fonts/"))
    return token if is_new and hands_out else None


def _is_https(request: Request) -> bool:
    proto = request.headers.get("x-forwarded-proto", request.url.scheme)
    return proto.split(",")[0].strip() == "https"


def _cookie_name(request: Request) -> str:
    # Browsers refuse to let another subdomain, or plain HTTP, set a __Host- cookie.
    return f"__Host-{COOKIE}" if _is_https(request) else COOKIE


def set_cookie(request: Request, response: Response, token: str) -> None:
    # A shared cache must never replay one identity to several people.
    response.headers["Cache-Control"] = "private, no-store"
    response.set_cookie(
        _cookie_name(request),
        token,
        max_age=MAX_AGE,
        httponly=True,
        # Lax: with Strict, arriving from a link on another site would look like a new visitor.
        samesite="lax",
        secure=_is_https(request),
    )
