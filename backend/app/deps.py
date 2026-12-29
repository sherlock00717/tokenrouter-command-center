"""FastAPI authentication dependencies."""
from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import urlparse

from fastapi import HTTPException, Request

from .state import AppState
from .security import COOKIE_NAME, secret_equals, validate_session

__all__ = [
    "COOKIE_NAME",
    "AuthContext",
    "get_state",
    "require_api_auth",
    "require_mutation_auth",
    "require_gateway_auth",
]


@dataclass(frozen=True)
class AuthContext:
    method: str  # "session" | "bearer"
    expires_at: float | None = None


def get_state(request: Request) -> AppState:
    return request.app.state.trcc


def _bearer_token(request: Request) -> str | None:
    header = request.headers.get("authorization", "")
    if not header:
        return None
    parts = header.split(None, 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return None
    token = parts[1].strip()
    return token or None


def require_api_auth(request: Request) -> AuthContext:
    """Authenticate dashboard APIs via session cookie or gateway Bearer key."""
    state: AppState = request.app.state.trcc
    cookie = request.cookies.get(COOKIE_NAME)
    if cookie:
        expires_at = validate_session(state.db, cookie)
        if expires_at is not None:
            return AuthContext(method="session", expires_at=expires_at)
    token = _bearer_token(request)
    if token and secret_equals(token, state.gateway_key):
        return AuthContext(method="bearer")
    # No WWW-Authenticate header here: browsers treat a Bearer challenge on
    # same-origin fetch() as an auth prompt and stall the request. The /v1
    # gateway keeps its Bearer challenge (client libraries expect it).
    raise HTTPException(
        status_code=401,
        detail="Not authenticated. Open the dashboard from the application launcher or sign in with the gateway key.",
    )


def require_mutation_auth(request: Request) -> AuthContext:
    """Authenticated mutation: CSRF header + same-origin check for cookies."""
    ctx = require_api_auth(request)
    if ctx.method == "session":
        if request.headers.get("x-trcc-csrf") != "1":
            raise HTTPException(status_code=403, detail="Missing X-TRCC-CSRF header")
        origin = request.headers.get("origin")
        if origin:
            host = request.headers.get("host", "")
            if urlparse(origin).netloc.lower() != host.lower():
                raise HTTPException(status_code=403, detail="Cross-origin request rejected")
    return ctx


def require_gateway_auth(request: Request) -> None:
    """Authenticate /v1 endpoints with the local gateway Bearer key only."""
    state: AppState = request.app.state.trcc
    token = _bearer_token(request)
    if not token or not secret_equals(token, state.gateway_key):
        raise HTTPException(
            status_code=401,
            detail="Invalid or missing gateway API key. Use 'Authorization: Bearer <gateway key>'.",
            headers={"WWW-Authenticate": "Bearer"},
        )
