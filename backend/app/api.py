"""HTTP API routes for TokenRouter Command Center.

All dashboard routes authenticate through deps.py. Gateway key material is
write-only from the client's perspective: no response ever contains upstream
api_key_encrypted values or raw provider keys, and the raw local gateway key
is returned only by the explicitly authenticated POST /api/hermes/key route.
"""
from __future__ import annotations

import asyncio
import json
import subprocess
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse

from .config import (
    APP_VERSION,
    SERVICE_NAME,
    SSE_INTERVAL_SECONDS,
    ollama_service,
    ollama_url,
)
from .deps import (
    AuthContext,
    get_state,
    require_api_auth,
    require_gateway_auth,
    require_mutation_auth,
)
from .metrics import (
    build_dashboard_state,
    build_monitoring,
    export_history,
    get_account,
    hermes_info,
    history_facets,
    list_accounts,
    parse_time_bound,
    query_history,
)
from .security import (
    COOKIE_NAME,
    SESSION_TTL_SECONDS,
    TICKET_TTL_SECONDS,
    consume_login_ticket,
    create_login_ticket,
    create_session,
    redact_text,
    revoke_all_sessions,
    revoke_session,
    revoke_sessions_except,
    secret_equals,
    write_secret,
)
from .proxies import parse_proxy_list, tor_available, tor_endpoint
from .proxy_check import (
    ProxyCheckAlreadyRunning,
    get_proxy_check_status,
    start_test_and_clean,
)
from .settings import SettingsValidationError
from .state import (
    AccountPayload,
    AutostartRequest,
    LoginRequest,
    OllamaSettingsPayload,
    ProxyImportPayload,
    RotateGatewayKeyRequest,
    SettingsPayload,
    TicketExchangeRequest,
)

router = APIRouter()


# ---------------------------------------------------------------------------
# Auth helpers and routes
# ---------------------------------------------------------------------------

def _authenticated_response(state: Any) -> JSONResponse:
    raw_session, expires_at = create_session(state.db)
    response = JSONResponse(
        {"ok": True, "expires_at": expires_at},
        headers={"Cache-Control": "no-store"},
    )
    response.set_cookie(
        key=COOKIE_NAME,
        value=raw_session,
        max_age=int(SESSION_TTL_SECONDS),
        httponly=True,
        samesite="strict",
        path="/",
    )
    return response


@router.get("/healthz")
def healthz() -> dict[str, Any]:
    return {
        "status": "ok",
        "service": "tokenrouter-command-center",
        "version": APP_VERSION,
        "time": time.time(),
    }


@router.post("/api/auth/exchange")
def auth_exchange(
    payload: TicketExchangeRequest,
    state: Any = Depends(get_state),
) -> JSONResponse:
    if not consume_login_ticket(state.db, payload.ticket):
        raise HTTPException(status_code=401, detail="Invalid or expired login ticket")
    return _authenticated_response(state)


@router.post("/api/auth/login")
def auth_login(
    payload: LoginRequest,
    state: Any = Depends(get_state),
) -> JSONResponse:
    if not secret_equals(payload.key, state.gateway_key):
        raise HTTPException(status_code=401, detail="Invalid gateway key")
    return _authenticated_response(state)


@router.post("/api/auth/logout")
def auth_logout(
    request: Request,
    _: AuthContext = Depends(require_mutation_auth),
    state: Any = Depends(get_state),
) -> JSONResponse:
    revoke_session(state.db, request.cookies.get(COOKIE_NAME))
    response = JSONResponse({"ok": True}, headers={"Cache-Control": "no-store"})
    response.delete_cookie(
        key=COOKIE_NAME,
        path="/",
        httponly=True,
        samesite="strict",
    )
    return response


@router.get("/api/auth/me")
def auth_me(
    auth: AuthContext = Depends(require_api_auth),
    state: Any = Depends(get_state),
) -> dict[str, Any]:
    return {
        "authenticated": True,
        "method": auth.method,
        "expires_at": auth.expires_at,
        "key_file": str(state.paths.gateway_key),
    }


@router.post("/api/auth/rotate-key")
def auth_rotate_key(
    payload: RotateGatewayKeyRequest,
    request: Request,
    auth: AuthContext = Depends(require_mutation_auth),
    state: Any = Depends(get_state),
) -> JSONResponse:
    if not secret_equals(payload.current_key, state.gateway_key):
        raise HTTPException(status_code=403, detail="Current key is not correct.")
    new_key = payload.new_key
    if any(ch.isspace() for ch in new_key):
        raise HTTPException(status_code=400, detail="New key must not contain spaces.")
    if secret_equals(new_key, state.gateway_key):
        raise HTTPException(status_code=400, detail="New key must be different from the current key.")
    write_secret(state.paths.gateway_key, new_key)
    state.gateway_key = new_key
    if auth.method == "session":
        revoked = revoke_sessions_except(state.db, request.cookies.get(COOKIE_NAME))
    else:
        revoked = revoke_all_sessions(state.db)
    return JSONResponse(
        {
            "ok": True,
            "rotated_at": time.time(),
            "sessions_revoked": revoked,
            "message": "Gateway clients must use the new key now.",
        },
        headers={"Cache-Control": "no-store"},
    )


@router.post("/api/auth/ticket")
def auth_ticket(
    x_launcher_token: str | None = Header(default=None, alias="X-Launcher-Token"),
    state: Any = Depends(get_state),
) -> JSONResponse:
    if not secret_equals(x_launcher_token, state.launcher_key):
        raise HTTPException(
            status_code=401,
            detail="Invalid launcher token",
            headers={"Cache-Control": "no-store"},
        )
    ticket = create_login_ticket(state.db)
    return JSONResponse(
        {"ticket": ticket, "expires_in": TICKET_TTL_SECONDS},
        headers={"Cache-Control": "no-store"},
    )


# ---------------------------------------------------------------------------
# Account validation helpers
# ---------------------------------------------------------------------------

def _clean_label(raw: Any, field: str, max_length: int) -> str:
    cleaned = " ".join(str(raw if raw is not None else "").split())
    if not cleaned:
        raise HTTPException(status_code=400, detail=f"{field} must not be empty")
    if len(cleaned) > max_length:
        raise HTTPException(
            status_code=400,
            detail=f"{field} must be at most {max_length} characters",
        )
    return cleaned


def _validate_base_url(raw: Any) -> str:
    url = str(raw if raw is not None else "").strip()
    if not url:
        raise HTTPException(status_code=400, detail="base_url must not be empty")
    if len(url) > 500:
        raise HTTPException(status_code=400, detail="base_url must be at most 500 characters")
    if any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in url):
        raise HTTPException(
            status_code=400,
            detail="base_url must not contain whitespace or control characters",
        )
    if "?" in url or "#" in url:
        raise HTTPException(
            status_code=400,
            detail="base_url must not include a query string or fragment",
        )
    if "\\" in url:
        raise HTTPException(status_code=400, detail="base_url is not a valid URL")
    try:
        parsed = urlsplit(url)
    except ValueError:
        raise HTTPException(status_code=400, detail="base_url is not a valid URL")
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https"):
        raise HTTPException(
            status_code=400,
            detail="base_url must start with http:// or https://",
        )
    if "@" in parsed.netloc or parsed.username is not None or parsed.password is not None:
        raise HTTPException(
            status_code=400,
            detail="base_url must not include embedded credentials",
        )
    try:
        hostname = parsed.hostname
        parsed.port  # raises ValueError for malformed ports
    except ValueError:
        raise HTTPException(status_code=400, detail="base_url has an invalid host or port")
    if not hostname:
        raise HTTPException(status_code=400, detail="base_url must include a host")
    if scheme == "http" and hostname.lower() not in {"127.0.0.1", "localhost", "::1"}:
        raise HTTPException(
            status_code=400,
            detail=(
                "base_url must use https:// for remote hosts; http:// is only allowed "
                "for 127.0.0.1, localhost, or ::1"
            ),
        )
    path = parsed.path.rstrip("/")
    return f"{scheme}://{parsed.netloc}{path}"


def _validate_api_key(raw: str | None, *, required: bool) -> str | None:
    if raw is None:
        if required:
            raise HTTPException(
                status_code=400,
                detail="api_key is required when creating an account",
            )
        return None
    stripped = str(raw).strip()
    if not stripped:
        if required:
            raise HTTPException(
                status_code=400,
                detail="api_key is required when creating an account",
            )
        return None
    if len(stripped) > 4096:
        raise HTTPException(status_code=400, detail="api_key is too long")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in stripped):
        raise HTTPException(
            status_code=400,
            detail="api_key must not contain control characters",
        )
    return stripped


_ALLOWED_PROXY_SCHEMES = ("http", "https", "socks5", "socks5h")
_PROXY_DEFAULT_PORTS = {"http": 80, "https": 443, "socks5": 1080, "socks5h": 1080}
_ALLOWED_PROXY_MODES = ("direct", "manual", "pool", "tor")


def _validate_proxy_url(
    raw: str | None, *, enabled: bool, required: bool
) -> tuple[str | None, str]:
    """Validate an optional proxy URL and return (normalized_url, safe_display)."""
    if raw is None or not str(raw).strip():
        if enabled and required:
            raise HTTPException(
                status_code=400,
                detail="proxy_url is required when proxy_enabled is true",
            )
        return None, ""
    url = str(raw).strip()
    if len(url) > 2048:
        raise HTTPException(status_code=400, detail="proxy_url must be at most 2048 characters")
    if any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in url):
        raise HTTPException(
            status_code=400,
            detail="proxy_url must not contain whitespace or control characters",
        )
    if "?" in url or "#" in url or "\\" in url:
        raise HTTPException(
            status_code=400,
            detail="proxy_url must not include a query string, fragment, or backslash",
        )
    try:
        parsed = urlsplit(url)
        hostname = parsed.hostname
        port = parsed.port
    except ValueError:
        raise HTTPException(status_code=400, detail="proxy_url has an invalid host or port")
    scheme = parsed.scheme.lower()
    if scheme not in _ALLOWED_PROXY_SCHEMES:
        raise HTTPException(
            status_code=400,
            detail="proxy_url must start with http://, https://, socks5://, or socks5h://",
        )
    if not hostname:
        raise HTTPException(status_code=400, detail="proxy_url must include a host")
    if parsed.path not in ("", "/"):
        raise HTTPException(status_code=400, detail="proxy_url must not include a path")
    if port is not None and not (1 <= port <= 65535):
        raise HTTPException(status_code=400, detail="proxy_url has an invalid port")
    host = f"[{hostname}]" if ":" in hostname else hostname
    port_number = port if port is not None else _PROXY_DEFAULT_PORTS[scheme]
    display = f"{scheme}://{host}:{port_number}"
    return url.rstrip("/"), display


def _is_ollama_provider(provider: str) -> bool:
    return "ollama" in str(provider or "").strip().lower()


def _normalize_account_payload(payload: AccountPayload, *, create: bool) -> dict[str, Any]:
    name = _clean_label(payload.name, "name", 80)
    raw_provider = _clean_label(payload.provider, "provider", 80) if str(payload.provider or "").strip() else ""
    model = _clean_label(payload.model, "model", 200)
    base_url = _validate_base_url(payload.base_url)
    parsed_base = urlsplit(base_url)
    host = (parsed_base.hostname or "").lower()
    local_endpoint = host in {"127.0.0.1", "localhost", "::1"}
    if raw_provider:
        provider = raw_provider
    elif local_endpoint and parsed_base.port == 11434:
        provider = "Ollama (local)"
    elif local_endpoint:
        provider = "Local"
    else:
        provider = "Custom"
    is_ollama = _is_ollama_provider(provider)
    local_no_key = is_ollama or (local_endpoint and parsed_base.port == 11434)
    api_key = _validate_api_key(payload.api_key, required=create and not local_no_key)
    if create and api_key is None and local_no_key:
        # Local Ollama does not use keys. Store a fixed placeholder so the
        # account shape stays the same and the gateway can send a Bearer header.
        api_key = "ollama"
    assert payload.proxy_mode is None or isinstance(payload.proxy_mode, str)
    if payload.proxy_mode is not None:
        proxy_mode = payload.proxy_mode.strip().lower()
        if proxy_mode not in _ALLOWED_PROXY_MODES:
            raise HTTPException(
                status_code=400,
                detail="proxy_mode must be one of: direct, manual, pool, tor",
            )
    else:
        proxy_mode = "manual" if payload.proxy_enabled else "direct"
    manual_enabled = proxy_mode == "manual"
    proxy_url, proxy_display = _validate_proxy_url(
        payload.proxy_url, enabled=manual_enabled, required=create and manual_enabled
    )
    source = " ".join(str(payload.provider_limit_source or "").split())
    if len(source) > 500:
        raise HTTPException(
            status_code=400,
            detail="provider_limit_source must be at most 500 characters",
        )
    return {
        "name": name,
        "provider": provider,
        "base_url": base_url,
        "model": model,
        "api_key": api_key,
        "proxy_enabled": proxy_mode != "direct",
        "proxy_mode": proxy_mode,
        "proxy_url": proxy_url,
        "proxy_display": proxy_display,
        "enabled": bool(payload.enabled),
        "quota_rpm": payload.quota_rpm,
        "quota_tpm": payload.quota_tpm,
        "daily_token_limit": payload.daily_token_limit,
        "monthly_token_limit": payload.monthly_token_limit,
        "provider_rpm_limit": payload.provider_rpm_limit,
        "provider_tpm_limit": payload.provider_tpm_limit,
        "provider_limit_source": source,
    }


def _account_or_404(state: Any, account_id: int) -> dict[str, Any]:
    account = get_account(state, account_id, with_usage=True)
    if account is None:
        raise HTTPException(status_code=404, detail="Account not found")
    return account


# ---------------------------------------------------------------------------
# Accounts
# ---------------------------------------------------------------------------

@router.get("/api/accounts")
def accounts_list(
    _: AuthContext = Depends(require_api_auth),
    state: Any = Depends(get_state),
) -> dict[str, Any]:
    return {"accounts": list_accounts(state)}


@router.post("/api/accounts", status_code=201)
def account_create(
    payload: AccountPayload,
    _: AuthContext = Depends(require_mutation_auth),
    state: Any = Depends(get_state),
) -> dict[str, Any]:
    data = _normalize_account_payload(payload, create=True)
    encrypted = state.crypto.encrypt(data["api_key"])
    proxy_encrypted = (
        state.crypto.encrypt(data["proxy_url"]) if data["proxy_url"] else None
    )
    now = time.time()
    with state.db.transaction() as conn:
        # Every new enabled account joins the active rotation.
        is_active = 1 if data["enabled"] else 0
        cursor = conn.execute(
            """
            INSERT INTO accounts (
                name, provider, base_url, model, api_key_encrypted,
                enabled, is_active, quota_rpm, quota_tpm,
                daily_token_limit, monthly_token_limit,
                provider_rpm_limit, provider_tpm_limit, provider_limit_source,
                proxy_enabled, proxy_url_encrypted, proxy_display, proxy_mode,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                data["name"],
                data["provider"],
                data["base_url"],
                data["model"],
                encrypted,
                data["enabled"],
                is_active,
                data["quota_rpm"],
                data["quota_tpm"],
                data["daily_token_limit"],
                data["monthly_token_limit"],
                data["provider_rpm_limit"],
                data["provider_tpm_limit"],
                data["provider_limit_source"],
                1 if data["proxy_enabled"] else 0,
                proxy_encrypted,
                data["proxy_display"],
                data["proxy_mode"],
                now,
                now,
            ),
        )
        account_id = int(cursor.lastrowid)
        conn.execute(
            "INSERT OR IGNORE INTO provider_state(provider) VALUES(?)",
            (data["provider"],),
        )
    return _account_or_404(state, account_id)


@router.get("/api/accounts/{account_id}")
def account_detail(
    account_id: int,
    _: AuthContext = Depends(require_api_auth),
    state: Any = Depends(get_state),
) -> dict[str, Any]:
    return _account_or_404(state, account_id)


@router.put("/api/accounts/{account_id}")
def account_update(
    account_id: int,
    payload: AccountPayload,
    _: AuthContext = Depends(require_mutation_auth),
    state: Any = Depends(get_state),
) -> dict[str, Any]:
    data = _normalize_account_payload(payload, create=False)
    encrypted = (
        state.crypto.encrypt(data["api_key"]) if data["api_key"] is not None else None
    )
    proxy_encrypted = (
        state.crypto.encrypt(data["proxy_url"]) if data["proxy_url"] is not None else None
    )
    now = time.time()
    with state.db.transaction() as conn:
        row = conn.execute(
            "SELECT * FROM accounts WHERE id = ?", (account_id,)
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Account not found")
        existing = dict(row)
        new_enabled = 1 if data["enabled"] else 0
        new_is_active = int(existing["is_active"] or 0)
        if not new_enabled:
            new_is_active = 0
        key_blob = (
            encrypted if encrypted is not None else existing["api_key_encrypted"]
        )
        proxy_blob = (
            proxy_encrypted
            if proxy_encrypted is not None
            else existing.get("proxy_url_encrypted")
        )
        proxy_display = (
            data["proxy_display"]
            if data["proxy_url"] is not None
            else str(existing.get("proxy_display") or "")
        )
        if data["proxy_mode"] == "manual" and not proxy_blob:
            raise HTTPException(
                status_code=400,
                detail="proxy_url is required when proxy_mode is manual",
            )
        conn.execute(
            """
            UPDATE accounts
               SET name = ?, provider = ?, base_url = ?, model = ?,
                   api_key_encrypted = ?, enabled = ?, is_active = ?,
                   quota_rpm = ?, quota_tpm = ?,
                   daily_token_limit = ?, monthly_token_limit = ?,
                   provider_rpm_limit = ?, provider_tpm_limit = ?,
                   provider_limit_source = ?,
                   proxy_enabled = ?, proxy_url_encrypted = ?, proxy_display = ?, proxy_mode = ?,
                   updated_at = ?
             WHERE id = ?
            """,
            (
                data["name"],
                data["provider"],
                data["base_url"],
                data["model"],
                key_blob,
                new_enabled,
                new_is_active,
                data["quota_rpm"],
                data["quota_tpm"],
                data["daily_token_limit"],
                data["monthly_token_limit"],
                data["provider_rpm_limit"],
                data["provider_tpm_limit"],
                data["provider_limit_source"],
                1 if data["proxy_enabled"] else 0,
                proxy_blob,
                proxy_display,
                data["proxy_mode"],
                now,
                account_id,
            ),
        )
        conn.execute(
            "INSERT OR IGNORE INTO provider_state(provider) VALUES(?)",
            (data["provider"],),
        )
    return _account_or_404(state, account_id)


@router.delete("/api/accounts/{account_id}")
def account_delete(
    account_id: int,
    _: AuthContext = Depends(require_mutation_auth),
    state: Any = Depends(get_state),
) -> dict[str, Any]:
    with state.db.transaction() as conn:
        cursor = conn.execute("DELETE FROM accounts WHERE id = ?", (account_id,))
        if cursor.rowcount == 0:
            raise HTTPException(status_code=404, detail="Account not found")
    return {"ok": True}


@router.post("/api/accounts/{account_id}/toggle")
def account_toggle(
    account_id: int,
    _: AuthContext = Depends(require_mutation_auth),
    state: Any = Depends(get_state),
) -> dict[str, Any]:
    now = time.time()
    with state.db.transaction() as conn:
        row = conn.execute(
            "SELECT * FROM accounts WHERE id = ?", (account_id,)
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Account not found")
        existing = dict(row)
        new_enabled = 0 if existing["enabled"] else 1
        new_is_active = int(existing["is_active"] or 0)
        if new_enabled == 0:
            new_is_active = 0
        conn.execute(
            "UPDATE accounts SET enabled = ?, is_active = ?, updated_at = ? WHERE id = ?",
            (new_enabled, new_is_active, now, account_id),
        )
    return _account_or_404(state, account_id)


@router.post("/api/accounts/{account_id}/activate")
def account_activate(
    account_id: int,
    _: AuthContext = Depends(require_mutation_auth),
    state: Any = Depends(get_state),
) -> dict[str, Any]:
    now = time.time()
    with state.db.transaction() as conn:
        row = conn.execute(
            "SELECT * FROM accounts WHERE id = ?", (account_id,)
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Account not found")
        existing = dict(row)
        if not bool(existing["enabled"]):
            raise HTTPException(
                status_code=409,
                detail="Enable the account before activating it.",
            )
        if not bool(existing["is_active"]):
            conn.execute(
                "UPDATE accounts SET is_active = 1, updated_at = ? WHERE id = ?",
                (now, account_id),
            )
    return _account_or_404(state, account_id)


@router.post("/api/accounts/{account_id}/deactivate")
def account_deactivate(
    account_id: int,
    _: AuthContext = Depends(require_mutation_auth),
    state: Any = Depends(get_state),
) -> dict[str, Any]:
    now = time.time()
    with state.db.transaction() as conn:
        row = conn.execute(
            "SELECT * FROM accounts WHERE id = ?", (account_id,)
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Account not found")
        conn.execute(
            "UPDATE accounts SET is_active = 0, updated_at = ? WHERE id = ? AND is_active = 1",
            (now, account_id),
        )
    return _account_or_404(state, account_id)


@router.post("/api/accounts/{account_id}/test")
async def account_test(
    account_id: int,
    _: AuthContext = Depends(require_mutation_auth),
    state: Any = Depends(get_state),
) -> dict[str, Any]:
    row = state.db.query_one(
        "SELECT id FROM accounts WHERE id = ?", (account_id,)
    )
    if row is None:
        raise HTTPException(status_code=404, detail="Account not found")
    result = await state.gateway.test_account(account_id)
    if isinstance(result, dict):
        return result
    return {
        "ok": False,
        "status": 500,
        "error": "Account test did not return a summary",
    }


@router.post("/api/accounts/retry-errored")
async def accounts_retry_errored(
    _: AuthContext = Depends(require_mutation_auth),
    state: Any = Depends(get_state),
) -> dict[str, Any]:
    now = time.time()
    with state.db.transaction() as conn:
        rows = conn.execute(
            "SELECT id FROM accounts WHERE connection_status IN ('error', 'rate_limited')"
        ).fetchall()
        ids = [int(r["id"]) for r in rows]
        if ids:
            conn.execute(
                "UPDATE accounts SET connection_status = 'unknown', cooldown_until = 0, updated_at = ? "
                "WHERE connection_status IN ('error', 'rate_limited')",
                (now,),
            )
    await state.gateway.clear_cooldown()
    return {"ok": True, "updated": len(ids), "ids": ids}


@router.post("/api/accounts/switch-to-tor")
def accounts_switch_to_tor(
    _: AuthContext = Depends(require_mutation_auth),
    state: Any = Depends(get_state),
) -> dict[str, Any]:
    now = time.time()
    with state.db.transaction() as conn:
        rows = conn.execute(
            "SELECT id FROM accounts WHERE connection_status IN ('error', 'rate_limited')"
        ).fetchall()
        ids = [int(r["id"]) for r in rows]
        if ids:
            conn.execute(
                "UPDATE accounts SET proxy_mode = 'tor', updated_at = ? "
                "WHERE connection_status IN ('error', 'rate_limited')",
                (now,),
            )
    return {"ok": True, "updated": len(ids), "ids": ids}


# ---------------------------------------------------------------------------
# Proxy pool
# ---------------------------------------------------------------------------

def _public_proxy(row: dict[str, Any], now: float) -> dict[str, Any]:
    enabled = bool(row.get("enabled"))
    cooldown_until = float(row.get("cooldown_until") or 0.0)
    consecutive = int(row.get("consecutive_failures") or 0)
    success_count = int(row.get("success_count") or 0)
    failure_count = int(row.get("failure_count") or 0)
    if not enabled:
        status = "disabled"
    elif cooldown_until > now:
        status = "cooldown"
    elif consecutive == 0 and success_count > 0:
        status = "healthy"
    elif failure_count == 0:
        status = "untried"
    else:
        status = "failing"
    return {
        "id": int(row["id"]),
        "display": row.get("display") or "",
        "scheme": row.get("scheme") or "",
        "host": row.get("host") or "",
        "port": int(row.get("port") or 0),
        "enabled": enabled,
        "status": status,
        "success_count": success_count,
        "failure_count": failure_count,
        "consecutive_failures": consecutive,
        "last_used_at": row.get("last_used_at"),
        "last_success_at": row.get("last_success_at"),
        "last_failure_at": row.get("last_failure_at"),
        "last_error": row.get("last_error"),
        "cooldown_until": cooldown_until if cooldown_until > now else 0.0,
        "created_at": row.get("created_at"),
    }


@router.get("/api/proxies")
def proxies_list(
    limit: int = Query(default=200, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
    _: AuthContext = Depends(require_api_auth),
    state: Any = Depends(get_state),
) -> dict[str, Any]:
    now = time.time()
    total = int(state.db.scalar("SELECT COUNT(*) FROM proxy_pool", default=0) or 0)
    enabled = int(
        state.db.scalar("SELECT COUNT(*) FROM proxy_pool WHERE enabled = 1", default=0) or 0
    )
    healthy = int(
        state.db.scalar(
            "SELECT COUNT(*) FROM proxy_pool WHERE enabled = 1 AND consecutive_failures = 0 "
            "AND success_count > 0",
            default=0,
        )
        or 0
    )
    untried = int(
        state.db.scalar(
            "SELECT COUNT(*) FROM proxy_pool WHERE enabled = 1 AND failure_count = 0",
            default=0,
        )
        or 0
    )
    failing = int(
        state.db.scalar(
            "SELECT COUNT(*) FROM proxy_pool WHERE enabled = 1 AND failure_count > 0",
            default=0,
        )
        or 0
    )
    cooling = int(
        state.db.scalar(
            "SELECT COUNT(*) FROM proxy_pool WHERE enabled = 1 AND cooldown_until > ?",
            (now,),
            default=0,
        )
        or 0
    )
    rows = state.db.query_all(
        "SELECT * FROM proxy_pool ORDER BY "
        "CASE WHEN enabled = 0 THEN 3 WHEN cooldown_until > ? THEN 2 "
        "WHEN consecutive_failures = 0 AND success_count > 0 THEN 0 ELSE 1 END, "
        "success_count DESC, failure_count ASC, id ASC LIMIT ? OFFSET ?",
        (now, limit, offset),
    )
    _url, _host, _port, tor_scheme, tor_host_display = tor_endpoint()
    return {
        "total": total,
        "enabled": enabled,
        "healthy": healthy,
        "untried": untried,
        "failing": failing,
        "cooling_down": cooling,
        "limit": limit,
        "offset": offset,
        "proxies": [_public_proxy(row, now) for row in rows],
        "tor": {
            "display": f"{tor_scheme}://{tor_host_display}:{_port}",
            "available": tor_available(),
        },
    }


@router.post("/api/proxies/import")
def proxies_import(
    payload: ProxyImportPayload,
    _: AuthContext = Depends(require_mutation_auth),
    state: Any = Depends(get_state),
) -> dict[str, Any]:
    parsed = parse_proxy_list(payload.text)
    entries = parsed["entries"]
    assert isinstance(entries, list)
    now = time.time()
    added = 0
    duplicate = int(parsed["duplicate"])
    with state.db.transaction() as conn:
        for entry in entries:
            exists = conn.execute(
                "SELECT id FROM proxy_pool WHERE url_hash = ?", (entry.url_hash,)
            ).fetchone()
            if exists is not None:
                duplicate += 1
                continue
            encrypted = state.crypto.encrypt(entry.url)
            conn.execute(
                "INSERT INTO proxy_pool(url_hash, url_encrypted, display, scheme, host, port, "
                "enabled, source, created_at) VALUES(?, ?, ?, ?, ?, ?, 1, 'import', ?)",
                (
                    entry.url_hash,
                    encrypted,
                    entry.display,
                    entry.scheme,
                    entry.host,
                    entry.port,
                    now,
                ),
            )
            added += 1
    total = int(state.db.scalar("SELECT COUNT(*) FROM proxy_pool", default=0) or 0)
    return {
        "added": added,
        "duplicate": duplicate,
        "invalid": int(parsed["invalid"]),
        "unsupported": int(parsed["unsupported"]),
        "total_lines": int(parsed["total_lines"]),
        "total": total,
    }


@router.post("/api/proxies/test-clean")
async def proxies_test_clean(
    _: AuthContext = Depends(require_mutation_auth),
    state: Any = Depends(get_state),
) -> dict[str, Any]:
    try:
        job = start_test_and_clean(state)
    except ProxyCheckAlreadyRunning as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"job": job}


@router.get("/api/proxies/test-clean/status")
def proxies_test_clean_status(
    _: AuthContext = Depends(require_api_auth),
    state: Any = Depends(get_state),
) -> dict[str, Any]:
    return {"job": get_proxy_check_status(state)}


@router.post("/api/proxies/clear")
def proxies_clear(
    _: AuthContext = Depends(require_mutation_auth),
    state: Any = Depends(get_state),
) -> dict[str, Any]:
    with state.db.transaction() as conn:
        cursor = conn.execute("DELETE FROM proxy_pool")
        removed = int(cursor.rowcount or 0)
    return {"ok": True, "removed": removed}


@router.delete("/api/proxies/{proxy_id}")
def proxy_delete(
    proxy_id: int,
    _: AuthContext = Depends(require_mutation_auth),
    state: Any = Depends(get_state),
) -> dict[str, Any]:
    with state.db.transaction() as conn:
        cursor = conn.execute("DELETE FROM proxy_pool WHERE id = ?", (proxy_id,))
        if cursor.rowcount == 0:
            raise HTTPException(status_code=404, detail="Proxy not found")
    return {"ok": True}


# ---------------------------------------------------------------------------
# Local Ollama models
# ---------------------------------------------------------------------------

def _discover_ollama_models(base: str) -> dict[str, Any]:
    result: dict[str, Any] = {
        "available": False,
        "url": base,
        "openai_base_url": f"{base}/v1",
        "models": [],
        "error": None,
    }
    try:
        with httpx.Client(
            trust_env=False,
            timeout=httpx.Timeout(3.0, connect=1.0),
            follow_redirects=False,
        ) as client:
            resp = client.get(f"{base}/api/tags")
    except Exception:
        result["error"] = (
            f"Ollama is not reachable at {base}. Start Ollama, then check again."
        )
        return result
    if resp.status_code != 200:
        result["error"] = f"Ollama returned HTTP {resp.status_code}."
        return result
    try:
        data = resp.json()
    except Exception:
        result["error"] = "Ollama returned an invalid response."
        return result
    raw_models = data.get("models") if isinstance(data, dict) else None
    models: list[dict[str, Any]] = []
    if isinstance(raw_models, list):
        for item in raw_models:
            if not isinstance(item, dict):
                continue
            name = item.get("name") or item.get("model")
            if not isinstance(name, str) or not name.strip():
                continue
            details = item.get("details") if isinstance(item.get("details"), dict) else {}
            size = item.get("size")
            models.append(
                {
                    "name": name.strip(),
                    "size": size if isinstance(size, (int, float)) else None,
                    "modified_at": item.get("modified_at")
                    if isinstance(item.get("modified_at"), str)
                    else None,
                    "parameter_size": details.get("parameter_size")
                    if isinstance(details.get("parameter_size"), str)
                    else None,
                    "family": details.get("family")
                    if isinstance(details.get("family"), str)
                    else None,
                    "quantization_level": details.get("quantization_level")
                    if isinstance(details.get("quantization_level"), str)
                    else None,
                }
            )
    models.sort(key=lambda entry: entry["name"].lower())
    result["available"] = True
    result["models"] = models
    return result


OLLAMA_URL_SETTING_KEY = "ollama_url"
_OLLAMA_RANGE_BUCKETS = {15: 60, 60: 300, 1440: 3600}
_DEFAULT_OLLAMA_RANGE_MINUTES = 60


def _ollama_base_url(state: Any) -> str:
    """Stored Settings URL, else TRCC_OLLAMA_URL, else the default local URL."""
    try:
        row = state.db.query_one(
            "SELECT value FROM settings WHERE key = ?", (OLLAMA_URL_SETTING_KEY,)
        )
    except Exception:
        row = None
    if row:
        try:
            value = json.loads(row["value"])
        except Exception:
            value = None
        if isinstance(value, str) and value.strip():
            return value.strip().rstrip("/")
    return ollama_url()


def _validate_ollama_base_url(raw: Any) -> str:
    text = str(raw or "").strip().rstrip("/")
    try:
        parts = urlsplit(text)
        port = parts.port  # noqa: F841 - raises ValueError on a bad port
    except ValueError:
        raise HTTPException(
            status_code=400,
            detail="Ollama URL must look like http://127.0.0.1:11434.",
        )
    if (
        parts.scheme not in ("http", "https")
        or not parts.hostname
        or parts.username is not None
        or parts.password is not None
        or parts.path not in ("", "/")
        or parts.query
        or parts.fragment
    ):
        raise HTTPException(
            status_code=400,
            detail="Ollama URL must look like http://127.0.0.1:11434.",
        )
    return text


@router.get("/api/ollama/models")
def ollama_models(
    _: AuthContext = Depends(require_api_auth),
    state: Any = Depends(get_state),
) -> dict[str, Any]:
    return _discover_ollama_models(_ollama_base_url(state))


def _ollama_service_state() -> dict[str, Any]:
    """Inspect the systemd user unit that runs the local Ollama server."""
    unit = ollama_service()
    ok, proc = _run_systemctl(["is-active", unit], timeout=_SERVICE_TIMEOUT_SECONDS)
    output = ""
    if proc is not None:
        output = str(getattr(proc, "stdout", "") or "").strip().lower()
    active = bool(
        ok
        and proc is not None
        and getattr(proc, "returncode", 1) == 0
        and output == "active"
    )
    enabled_ok, enabled_proc = _run_systemctl(
        ["is-enabled", unit], timeout=_SERVICE_TIMEOUT_SECONDS
    )
    enabled_output = ""
    if enabled_proc is not None:
        enabled_output = str(getattr(enabled_proc, "stdout", "") or "").strip().lower()
    autostart = bool(
        enabled_ok
        and enabled_proc is not None
        and getattr(enabled_proc, "returncode", 1) == 0
        and enabled_output in {"enabled", "enabled-runtime"}
    )
    return {
        "unit_name": unit,
        "active": active,
        "autostart_enabled": autostart,
        "available": bool(ok),
    }


def _empty_ollama_stats() -> dict[str, Any]:
    return {
        "requests": 0,
        "avg_tokens_per_sec": None,
        "max_tokens_per_sec": None,
        "min_tokens_per_sec": None,
        "current_tokens_per_min": 0,
        "peak_tokens_per_min": 0,
        "total_tokens": 0,
        "series": [],
    }


def _ollama_model_stats(db: Any, range_minutes: int) -> dict[str, dict[str, Any]]:
    """Per-model speed stats and time series from completed local requests."""
    now = time.time()
    since = now - range_minutes * 60.0
    bucket_seconds = _OLLAMA_RANGE_BUCKETS[range_minutes]
    bucket_count = max(1, (range_minutes * 60) // bucket_seconds)
    current_bucket = int(now // bucket_seconds) * bucket_seconds
    first_bucket = current_bucket - (bucket_count - 1) * bucket_seconds
    rows = db.query_all(
        """
        SELECT COALESCE(upstream_model, model) AS model_name,
               input_tokens, output_tokens, duration_ms, finished_at
        FROM requests
        WHERE ok = 1 AND status > 0
          AND finished_at IS NOT NULL AND finished_at >= ?
          AND output_tokens > 0 AND duration_ms > 0
          AND (
              provider = 'Local LLM'
              OR account_id IN (
                  SELECT id FROM accounts WHERE lower(provider) LIKE '%ollama%'
              )
          )
        ORDER BY finished_at
        """,
        (since,),
    )
    # name -> list of (finished, total_tokens, output_tokens, seconds)
    grouped: dict[str, list[tuple[float, int, int, float]]] = {}
    for row in rows:
        name = str(row.get("model_name") or "").strip()
        if not name:
            continue
        finished = float(row.get("finished_at") or 0.0)
        output_tokens = max(0, int(row.get("output_tokens") or 0))
        total_tokens = max(0, int(row.get("input_tokens") or 0)) + output_tokens
        seconds = max(0.001, float(row.get("duration_ms") or 0.0) / 1000.0)
        grouped.setdefault(name, []).append(
            (finished, total_tokens, output_tokens, seconds)
        )

    stats: dict[str, dict[str, Any]] = {}
    for name, entries in grouped.items():
        speeds = [output / seconds for _, _, output, seconds in entries]
        current = sum(
            total for finished, total, _, _ in entries if finished >= now - 60.0
        )
        peak = 0
        window_start = 0
        window_tokens = 0
        for finished, total, _, _ in entries:
            window_tokens += total
            while entries[window_start][0] <= finished - 60.0:
                window_tokens -= entries[window_start][1]
                window_start += 1
            if window_tokens > peak:
                peak = window_tokens
        buckets: dict[int, list[float]] = {}
        for finished, _total, output, seconds in entries:
            bucket = int(finished // bucket_seconds) * bucket_seconds
            if bucket < first_bucket:
                continue
            slot = buckets.setdefault(bucket, [0.0, 0.0, 0.0])
            slot[0] += output
            slot[1] += seconds
            slot[2] += 1
        series = []
        for index in range(bucket_count):
            bucket = first_bucket + index * bucket_seconds
            slot = buckets.get(bucket)
            series.append(
                {
                    "ts": float(bucket),
                    "tokens_per_sec": round(slot[0] / slot[1], 2)
                    if slot and slot[1] > 0
                    else None,
                    "requests": int(slot[2]) if slot else 0,
                }
            )
        stats[name] = {
            "requests": len(entries),
            "avg_tokens_per_sec": round(sum(speeds) / len(speeds), 2),
            "max_tokens_per_sec": round(max(speeds), 2),
            "min_tokens_per_sec": round(min(speeds), 2),
            "current_tokens_per_min": int(current),
            "peak_tokens_per_min": int(peak),
            "total_tokens": int(sum(total for _, total, _, _ in entries)),
            "series": series,
        }
    return stats


@router.get("/api/ollama/status")
def ollama_status(
    _: AuthContext = Depends(require_api_auth),
    state: Any = Depends(get_state),
    range_minutes: int = Query(default=_DEFAULT_OLLAMA_RANGE_MINUTES),
) -> dict[str, Any]:
    if range_minutes not in _OLLAMA_RANGE_BUCKETS:
        raise HTTPException(
            status_code=422,
            detail="range_minutes must be 15, 60, or 1440.",
        )
    discovery = _discover_ollama_models(_ollama_base_url(state))
    models = discovery.pop("models")
    stats = _ollama_model_stats(state.db, range_minutes)
    accounts = state.db.query_all(
        "SELECT id, name, model, enabled, is_active FROM accounts "
        "WHERE lower(provider) LIKE '%ollama%' ORDER BY id"
    )
    active_by_account = (
        getattr(getattr(state, "gateway", None), "active_by_account", None) or {}
    )
    by_model: dict[str, list[dict[str, Any]]] = {}
    for row in accounts:
        by_model.setdefault(str(row.get("model") or ""), []).append(row)
    for model in models:
        name = model["name"]
        matches = by_model.get(name, [])
        model["stats"] = stats.get(name, _empty_ollama_stats())
        model["account"] = (
            {
                "id": int(matches[0]["id"]),
                "name": str(matches[0]["name"]),
                "enabled": bool(matches[0]["enabled"]),
                "is_active": bool(matches[0]["is_active"]),
            }
            if matches
            else None
        )
        model["active_requests"] = int(
            sum(active_by_account.get(int(match["id"]), 0) for match in matches)
        )
    return {
        **discovery,
        "service": _ollama_service_state(),
        "range_minutes": range_minutes,
        "generated_at": time.time(),
        "models": models,
    }


def _ollama_service_action(action: str) -> dict[str, Any]:
    unit = ollama_service()
    ok, proc = _run_systemctl([action, unit], timeout=20.0)
    if not ok or proc is None:
        raise HTTPException(
            status_code=500,
            detail="systemctl is not available on this system.",
        )
    if getattr(proc, "returncode", 1) != 0:
        raw = (
            getattr(proc, "stderr", "")
            or getattr(proc, "stdout", "")
            or "systemctl failed"
        )
        raise HTTPException(
            status_code=500,
            detail=(
                f"systemctl --user {action} {unit} failed: "
                f"{redact_text(str(raw).strip(), limit=240)}"
            ),
        )
    return {"ok": True, "service": _ollama_service_state()}


@router.post("/api/ollama/start")
def ollama_start(
    _: AuthContext = Depends(require_mutation_auth),
) -> dict[str, Any]:
    return _ollama_service_action("start")


@router.post("/api/ollama/stop")
def ollama_stop(
    _: AuthContext = Depends(require_mutation_auth),
) -> dict[str, Any]:
    return _ollama_service_action("stop")


@router.post("/api/ollama/autostart")
def ollama_autostart(
    payload: AutostartRequest,
    _: AuthContext = Depends(require_mutation_auth),
) -> dict[str, Any]:
    return _ollama_service_action("enable" if payload.enabled else "disable")


@router.put("/api/ollama/settings")
def ollama_settings_update(
    payload: OllamaSettingsPayload,
    _: AuthContext = Depends(require_mutation_auth),
    state: Any = Depends(get_state),
) -> dict[str, Any]:
    raw = str(payload.url or "").strip()
    if not raw:
        with state.db.transaction() as conn:
            conn.execute("DELETE FROM settings WHERE key = ?", (OLLAMA_URL_SETTING_KEY,))
        return {"ok": True, "url": ollama_url()}
    clean = _validate_ollama_base_url(raw)
    with state.db.transaction() as conn:
        conn.execute(
            "INSERT INTO settings(key, value) VALUES(?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (OLLAMA_URL_SETTING_KEY, json.dumps(clean)),
        )
    return {"ok": True, "url": clean}


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------

@router.get("/api/settings")
def settings_get(
    _: AuthContext = Depends(require_api_auth),
    state: Any = Depends(get_state),
) -> dict[str, Any]:
    return state.settings.get_all()


@router.put("/api/settings")
def settings_update(
    payload: SettingsPayload,
    _: AuthContext = Depends(require_mutation_auth),
    state: Any = Depends(get_state),
) -> dict[str, Any]:
    patch = payload.model_dump()
    try:
        state.settings.update(patch)
    except (SettingsValidationError, ValueError) as exc:
        detail = str(exc) or "Invalid settings"
        raise HTTPException(status_code=400, detail=detail)
    if state.gateway is not None:
        state.gateway.notify_settings_changed()
    return state.settings.get_all()


# ---------------------------------------------------------------------------
# Dashboard and SSE
# ---------------------------------------------------------------------------

def _validate_minutes(minutes: Any) -> int:
    try:
        value = int(minutes)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="minutes must be an integer")
    if value < 1 or value > 43200:
        raise HTTPException(
            status_code=400,
            detail="minutes must be between 1 and 43200",
        )
    return value


@router.get("/api/state")
def dashboard_state(
    minutes: int = Query(default=60),
    _: AuthContext = Depends(require_api_auth),
    state: Any = Depends(get_state),
) -> dict[str, Any]:
    return build_dashboard_state(state, _validate_minutes(minutes))


def _sse_event(state: Any, minutes: int) -> str:
    payload = build_dashboard_state(state, minutes)
    data = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    return f"event: metrics\ndata: {data}\n\n"


@router.get("/api/events")
async def dashboard_events(
    request: Request,
    minutes: int = Query(default=60),
    _: AuthContext = Depends(require_api_auth),
    state: Any = Depends(get_state),
) -> StreamingResponse:
    range_minutes = _validate_minutes(minutes)

    async def event_stream():
        try:
            yield "retry: 3000\n\n"
            yield _sse_event(state, range_minutes)
            while True:
                await asyncio.sleep(SSE_INTERVAL_SECONDS)
                if await request.is_disconnected():
                    break
                yield _sse_event(state, range_minutes)
        except asyncio.CancelledError:
            return

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


# ---------------------------------------------------------------------------
# Monitoring
# ---------------------------------------------------------------------------

@router.get("/api/monitoring")
def monitoring_get(
    _: AuthContext = Depends(require_api_auth),
    state: Any = Depends(get_state),
) -> dict[str, Any]:
    return build_monitoring(state)


@router.post("/api/monitoring/health-check")
async def monitoring_health_check(
    _: AuthContext = Depends(require_mutation_auth),
    state: Any = Depends(get_state),
) -> dict[str, Any]:
    result = await state.gateway.run_health_check()
    if result is None:
        return {
            "ran": False,
            "result": None,
            "message": "No active account is available for a health check.",
        }
    return {"ran": True, "result": result}


@router.post("/api/monitoring/providers/{provider}/clear-cooldown")
async def monitoring_clear_cooldown(
    provider: str,
    _: AuthContext = Depends(require_mutation_auth),
    state: Any = Depends(get_state),
) -> dict[str, Any]:
    await state.gateway.clear_cooldown(provider)
    return state.gateway.status_snapshot()


# ---------------------------------------------------------------------------
# History
# ---------------------------------------------------------------------------

def _history_filters(
    provider: str | None,
    model: str | None,
    status: int | None,
    failed: bool,
    kind: str | None,
    start: str | None,
    end: str | None,
) -> dict[str, Any]:
    try:
        start_ts = parse_time_bound(start)
        end_ts = parse_time_bound(end)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc) or "Invalid time filter")
    return {
        "provider": provider if provider not in (None, "") else None,
        "model": model if model not in (None, "") else None,
        "status": status,
        "failed": bool(failed),
        "kind": kind if kind not in (None, "") else None,
        "start": start_ts,
        "end": end_ts,
    }


@router.get("/api/history")
def history_list(
    provider: str | None = None,
    model: str | None = None,
    status: int | None = None,
    failed: bool = False,
    kind: str | None = None,
    start: str | None = None,
    end: str | None = None,
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    format: str | None = None,
    _: AuthContext = Depends(require_api_auth),
    state: Any = Depends(get_state),
) -> Any:
    filters = _history_filters(provider, model, status, failed, kind, start, end)
    fmt = format.strip().lower() if isinstance(format, str) else None
    if fmt == "":
        fmt = None
    if fmt is not None:
        if fmt not in ("csv", "json"):
            raise HTTPException(status_code=400, detail="format must be 'csv' or 'json'")
        try:
            body, media_type, filename = export_history(state.db, filters, fmt)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        return Response(
            content=body,
            media_type=media_type,
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"',
                "Cache-Control": "no-store",
            },
        )
    items, total = query_history(state.db, filters, limit=limit, offset=offset)
    return {
        "items": items,
        "total": total,
        "limit": limit,
        "offset": offset,
        "filters": filters,
    }


@router.get("/api/history/facets")
def history_facets_route(
    _: AuthContext = Depends(require_api_auth),
    state: Any = Depends(get_state),
) -> dict[str, Any]:
    return history_facets(state.db)


# ---------------------------------------------------------------------------
# Hermes
# ---------------------------------------------------------------------------

@router.get("/api/hermes")
def hermes_get(
    request: Request,
    _: AuthContext = Depends(require_api_auth),
    state: Any = Depends(get_state),
) -> dict[str, Any]:
    return hermes_info(state, str(request.base_url))


@router.post("/api/hermes/key")
def hermes_key(
    _: AuthContext = Depends(require_mutation_auth),
    state: Any = Depends(get_state),
) -> JSONResponse:
    return JSONResponse(
        {"gateway_key": state.gateway_key},
        headers={"Cache-Control": "no-store"},
    )


@router.post("/api/hermes/test")
async def hermes_test(
    _: AuthContext = Depends(require_mutation_auth),
    state: Any = Depends(get_state),
) -> dict[str, Any]:
    result = await state.gateway.hermes_test()
    if isinstance(result, dict):
        return result
    return {
        "ok": False,
        "status": 500,
        "error": "Hermes test did not return a summary",
    }


# ---------------------------------------------------------------------------
# System service
# ---------------------------------------------------------------------------

_SERVICE_TIMEOUT_SECONDS = 3.0


def _unit_file_path() -> Path:
    return Path.home() / ".config" / "systemd" / "user" / SERVICE_NAME


def _run_systemctl(args: list[str], timeout: float = _SERVICE_TIMEOUT_SECONDS):
    try:
        proc = subprocess.run(
            ["systemctl", "--user", *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        return True, proc
    except Exception:
        return False, None


def _service_state() -> dict[str, Any]:
    try:
        installed = _unit_file_path().is_file()
    except Exception:
        installed = False
    enabled_ok, enabled_proc = _run_systemctl(
        ["is-enabled", SERVICE_NAME], timeout=_SERVICE_TIMEOUT_SECONDS
    )
    active_ok, active_proc = _run_systemctl(
        ["is-active", SERVICE_NAME], timeout=_SERVICE_TIMEOUT_SECONDS
    )
    available = bool(enabled_ok or active_ok)

    def _output(proc: Any) -> str:
        if proc is None:
            return ""
        return str(getattr(proc, "stdout", "") or "").strip().lower()

    enabled_out = _output(enabled_proc)
    active_out = _output(active_proc)
    autostart_enabled = bool(
        enabled_ok
        and enabled_proc is not None
        and getattr(enabled_proc, "returncode", 1) == 0
        and enabled_out in {"enabled", "enabled-runtime"}
    )
    active = bool(
        active_ok
        and active_proc is not None
        and getattr(active_proc, "returncode", 1) == 0
        and active_out == "active"
    )
    return {
        "unit_name": SERVICE_NAME,
        "installed": installed,
        "active": active,
        "autostart_enabled": autostart_enabled,
        "available": available,
    }


@router.get("/api/system/service")
def system_service(
    _: AuthContext = Depends(require_api_auth),
) -> dict[str, Any]:
    try:
        return _service_state()
    except Exception:
        return {
            "unit_name": SERVICE_NAME,
            "installed": False,
            "active": False,
            "autostart_enabled": False,
            "available": False,
        }


@router.post("/api/system/autostart")
def system_autostart(
    payload: AutostartRequest,
    _: AuthContext = Depends(require_mutation_auth),
) -> dict[str, Any]:
    try:
        installed = _unit_file_path().is_file()
    except Exception:
        installed = False
    if not installed:
        raise HTTPException(
            status_code=409,
            detail=(
                f"Autostart unit {SERVICE_NAME} is not installed at "
                f"~/.config/systemd/user/{SERVICE_NAME}"
            ),
        )
    action = "enable" if payload.enabled else "disable"
    try:
        proc = subprocess.run(
            ["systemctl", "--user", action, SERVICE_NAME],
            capture_output=True,
            text=True,
            timeout=5.0,
            check=False,
        )
    except FileNotFoundError:
        raise HTTPException(
            status_code=500,
            detail="systemctl command is not available on this system.",
        )
    except subprocess.TimeoutExpired:
        raise HTTPException(
            status_code=500,
            detail="systemctl timed out while updating autostart.",
        )
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Failed to run systemctl: {redact_text(type(exc).__name__, limit=120)}",
        )
    if getattr(proc, "returncode", 1) != 0:
        raw_error = (getattr(proc, "stderr", "") or getattr(proc, "stdout", "") or "systemctl failed")
        detail_text = redact_text(str(raw_error).strip(), limit=240)
        raise HTTPException(
            status_code=500,
            detail=f"systemctl --user {action} failed: {detail_text}",
        )
    return _service_state()


# ---------------------------------------------------------------------------
# OpenAI-compatible gateway routes
# ---------------------------------------------------------------------------

def _openai_error(
    status_code: int,
    message: str,
    code: str,
    error_type: str = "invalid_request_error",
) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={
            "error": {
                "message": message,
                "type": error_type,
                "param": None,
                "code": code,
            }
        },
    )


@router.get("/v1/models")
def v1_models(
    _: Any = Depends(require_gateway_auth),
    state: Any = Depends(get_state),
) -> dict[str, Any]:
    active_rows = state.db.query_all(
        "SELECT provider, model FROM accounts WHERE is_active = 1 AND enabled = 1 ORDER BY id ASC"
    )
    created = int(state.started_at)
    data: list[dict[str, Any]] = []
    seen_models: set[str] = set()
    for active in active_rows:
        model = active.get("model")
        if model and model not in seen_models:
            seen_models.add(model)
            data.append(
                {
                    "id": model,
                    "object": "model",
                    "created": created,
                    "owned_by": active.get("provider") or "Local",
                }
            )
    return {"object": "list", "data": data}


@router.post("/v1/chat/completions")
async def v1_chat_completions(
    request: Request,
    _: Any = Depends(require_gateway_auth),
    state: Any = Depends(get_state),
) -> Response:
    try:
        body = await request.json()
    except Exception:
        return _openai_error(
            400,
            "Request body must be valid JSON.",
            "invalid_json",
        )
    from .client_info import client_label

    return await state.gateway.handle_chat(
        body, kind="gateway", client=client_label(request)
    )


