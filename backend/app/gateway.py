"""Gateway engine: validation, admission control, upstream relay, health checks.

Enabled active accounts share traffic in round-robin order. One request stays
on its selected account for all retries; the engine never switches accounts
mid-request. Accounts with a recorded error or rate limit are skipped during
selection until they recover. The engine never persists prompts, responses,
or secrets.
"""
from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import math
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import timezone
from email.utils import parsedate_to_datetime
from typing import Any, AsyncIterator
from urllib.parse import urlsplit, urlunsplit

import httpx
from starlette.responses import JSONResponse, Response, StreamingResponse

from .config import DEFAULT_MODEL_ALIAS, RATE_WINDOW_SECONDS, tor_proxy_url
from .database import utc_day_start, utc_month_start, utc_next_month_start
from .proxies import tor_available, tor_endpoint
from .security import redact_text
from .state import AppState

logger = logging.getLogger("trcc.gateway")

MODEL_ALIAS = DEFAULT_MODEL_ALIAS
MAX_RATE_HEADER_KEYS = 20
MAX_ERROR_MESSAGE_CHARS = 400
MAX_PROXY_ATTEMPTS = 6
# Tor circuits are slow to build and exit nodes vary in latency; give the
# SOCKS/TLS connect phase much more room than a direct connection.
TOR_CONNECT_TIMEOUT = 30.0
# A failed Tor circuit is retried on the same circuit before giving up.
MAX_TOR_ATTEMPTS = 3
# Tor isolates circuits per SOCKS username by default (IsolateSOCKSAuth), so
# a fixed set of credentials spreads requests and retries across several
# circuits/exits without growing clients unboundedly.
TOR_ISOLATION_SLOTS = 8
# Each Tor circuit slot is held for this long before it rotates.
TOR_CIRCUIT_INTERVAL_SECONDS = 7200.0


def _tor_slot_for_now() -> int:
    """Return the Tor circuit slot for the current 2-hour window."""
    return int(time.time() // TOR_CIRCUIT_INTERVAL_SECONDS) % TOR_ISOLATION_SLOTS


def _tor_proxy_url_for_slot(base_url: str, slot: int) -> str:
    """Return a Tor SOCKS URL carrying per-slot isolation credentials.

    Returns the URL unchanged when it is not a SOCKS URL or already contains
    credentials (explicitly configured proxies are left alone).
    """
    parsed = urlsplit(base_url)
    if parsed.scheme.lower() not in ("socks5", "socks5h"):
        return base_url
    if parsed.username or parsed.password:
        return base_url
    host = parsed.hostname or "127.0.0.1"
    if ":" in host:
        host = f"[{host}]"
    port = parsed.port if parsed.port is not None else 1080
    userinfo = f"trcc{int(slot) % TOR_ISOLATION_SLOTS}:trcc"
    return urlunsplit(
        (parsed.scheme, f"{userinfo}@{host}:{port}", parsed.path, parsed.query, parsed.fragment)
    )


class _ValidationError(Exception):
    def __init__(self, status: int, message: str, code: str = "invalid_request"):
        super().__init__(message)
        self.status = status
        self.message = message
        self.code = code


class _QueueTimeout(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class _ShuttingDown(Exception):
    pass


class _ProxyConfigError(Exception):
    pass


class _ProxyPoolProblem(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


@dataclass
class _RequestContext:
    request_id: int
    ts: float
    kind: str
    model: str
    upstream_model: str
    account: dict[str, Any]
    account_id: int | None
    account_name: str
    provider: str
    base_url: str
    stream: bool
    body: dict[str, Any]
    client: str = ""
    active: bool = False
    attempts: int = 0
    pending_attempt_id: int | None = None
    pending_attempt_ts: float = 0.0
    finished: bool = False
    handed_off: bool = False
    queue_timeout_at: float = 0.0
    last_status: int = 0
    last_error: str | None = None
    last_error_code: str | None = None


@dataclass
class _AttemptResult:
    status: int = 0
    duration_ms: float = 0.0
    retry_after: float | None = None
    error: str | None = None
    upstream_json: dict[str, Any] | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    content: str = ""
    stream_ctx: Any = None
    stream_response: Any = None


@dataclass
class _Outcome:
    ok: bool
    status: int
    latency_ms: float
    model: str
    upstream_model: str
    content: str = ""
    prompt_tokens: int = 0
    completion_tokens: int = 0
    error: str | None = None
    error_code: str | None = None
    attempts: int = 0
    request_id: int | None = None
    account_id: int | None = None
    account_name: str = ""
    provider: str = ""
    upstream_json: dict[str, Any] | None = None
    retry_after: float | None = None
    stream_ctx: Any = None
    stream_response: Any = None

    @property
    def total_tokens(self) -> int:
        return int(self.prompt_tokens) + int(self.completion_tokens)

    def to_dict(self) -> dict[str, Any]:
        usage = {
            "prompt_tokens": int(self.prompt_tokens),
            "completion_tokens": int(self.completion_tokens),
            "total_tokens": self.total_tokens,
        }
        return {
            "ok": bool(self.ok),
            "status": int(self.status),
            "latency_ms": round(float(self.latency_ms), 3),
            "model": self.model,
            "upstream_model": self.upstream_model,
            "content": self.content,
            "usage": usage,
            "error": self.error,
            "error_code": self.error_code,
            "attempts": int(self.attempts),
            "request_id": self.request_id,
            "account_id": self.account_id,
            "account_name": self.account_name,
            "provider": self.provider,
        }


def _error_type_for(status: int, code: str) -> str:
    if status == 401:
        return "authentication_error"
    if status == 403:
        return "permission_error"
    if status == 429:
        return "rate_limit_error"
    if status == 404:
        return "invalid_request_error"
    if 400 <= status < 500:
        return "invalid_request_error"
    if status == 503:
        return "service_unavailable"
    return "server_error"


class GatewayEngine:
    def __init__(
        self,
        state: AppState,
        upstream_transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.state = state
        self._transport = upstream_transport
        self._client: httpx.AsyncClient | None = None
        self._proxy_clients: dict[str, httpx.AsyncClient] = {}
        self._cond = asyncio.Condition()
        self._active = 0
        self._queued = 0
        self._active_by_account: dict[int, int] = {}
        self._active_contexts: dict[int, _RequestContext] = {}
        self._queued_contexts: dict[int, tuple[_RequestContext, str, float]] = {}
        self._active_lock = threading.Lock()
        self._stopping = False
        self._started = False
        self._global_starts: deque[float] = deque()
        self._account_starts: dict[int, deque[float]] = {}
        self._global_tokens: deque[tuple[float, int]] = deque()
        self._account_tokens: dict[int, deque[tuple[float, int]]] = {}
        # provider -> (cooldown_until, http_status, reason)
        self._cooldowns: dict[str, tuple[float, int, str]] = {}
        self._rr_lock = threading.Lock()
        self._last_selected_account_id: int | None = None
        self._health_event = asyncio.Event()
        self._health_task: asyncio.Task[None] | None = None

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------
    async def start(self) -> None:
        if self._client is None:
            limits = httpx.Limits(max_connections=100, max_keepalive_connections=20)
            self._client = httpx.AsyncClient(
                transport=self._transport,
                follow_redirects=False,
                limits=limits,
                timeout=httpx.Timeout(120.0, connect=10.0),
                trust_env=False,
            )
        self._stopping = False
        self._started = True
        self._recover_pending()
        self._load_runtime_state()
        if self._health_task is None or self._health_task.done():
            self._health_event.clear()
            self._health_task = asyncio.create_task(
                self._health_scheduler_loop(), name="trcc-health-scheduler"
            )

    async def stop(self) -> None:
        self._stopping = True
        self._started = False
        self._health_event.set()
        async with self._cond:
            self._cond.notify_all()
        task = self._health_task
        self._health_task = None
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        client = self._client
        self._client = None
        proxy_clients = list(self._proxy_clients.values())
        self._proxy_clients.clear()
        if client is not None:
            with contextlib.suppress(Exception):
                await client.aclose()
        for proxy_client in proxy_clients:
            with contextlib.suppress(Exception):
                await proxy_client.aclose()

    @property
    def active_requests(self) -> int:
        with self._active_lock:
            return self._active

    @property
    def queued_requests(self) -> int:
        return self._queued

    @property
    def active_by_account(self) -> dict[int, int]:
        with self._active_lock:
            return dict(self._active_by_account)

    @staticmethod
    def _format_active_request_details(
        contexts: list[_RequestContext], now: float
    ) -> list[dict[str, Any]]:
        details: list[dict[str, Any]] = []
        for ctx in contexts:
            details.append(
                {
                    "request_id": int(ctx.request_id),
                    "account_id": int(ctx.account_id) if ctx.account_id is not None else None,
                    "account_name": ctx.account_name,
                    "provider": ctx.provider,
                    "model": ctx.model,
                    "upstream_model": ctx.upstream_model,
                    "kind": ctx.kind,
                    "stream": bool(ctx.stream),
                    "client": ctx.client,
                    "started_at": round(float(ctx.ts), 3),
                    "elapsed_ms": round(max(0.0, (now - ctx.ts) * 1000.0), 3),
                    "attempts": max(1, int(ctx.attempts)),
                }
            )
        details.sort(key=lambda item: item["started_at"])
        return details

    @staticmethod
    def _format_queued_request_details(
        entries: list[tuple[_RequestContext, str, float]], now: float
    ) -> list[dict[str, Any]]:
        details: list[dict[str, Any]] = []
        for ctx, reason, queued_at in entries:
            details.append(
                {
                    "request_id": int(ctx.request_id),
                    "account_id": int(ctx.account_id) if ctx.account_id is not None else None,
                    "account_name": ctx.account_name,
                    "provider": ctx.provider,
                    "model": ctx.model,
                    "upstream_model": ctx.upstream_model,
                    "kind": ctx.kind,
                    "stream": bool(ctx.stream),
                    "client": ctx.client,
                    "started_at": round(float(ctx.ts), 3),
                    "queued_at": round(float(queued_at), 3),
                    "waited_ms": round(max(0.0, (now - queued_at) * 1000.0), 3),
                    "reason": reason,
                }
            )
        details.sort(key=lambda item: item["queued_at"])
        return details

    @property
    def active_request_details(self) -> list[dict[str, Any]]:
        with self._active_lock:
            contexts = list(self._active_contexts.values())
        return self._format_active_request_details(contexts, time.time())

    @property
    def queued_request_details(self) -> list[dict[str, Any]]:
        with self._active_lock:
            entries = list(self._queued_contexts.values())
        return self._format_queued_request_details(entries, time.time())

    def status_snapshot(self) -> dict[str, Any]:
        now = time.time()
        with self._active_lock:
            active_requests = self._active
            active_by_account = {
                str(aid): count for aid, count in self._active_by_account.items() if count > 0
            }
            contexts = list(self._active_contexts.values())
            queued_entries = list(self._queued_contexts.values())
        active_request_details = self._format_active_request_details(contexts, now)
        queued_request_details = self._format_queued_request_details(queued_entries, now)
        cooldowns: dict[str, float] = {}
        for provider, (until, _status, _reason) in list(self._cooldowns.items()):
            remaining = until - now
            if remaining > 0:
                cooldowns[provider] = round(remaining, 3)
            else:
                self._cooldowns.pop(provider, None)
        return {
            "active_requests": active_requests,
            "queued_requests": self._queued,
            "active_by_account": active_by_account,
            "active_request_details": active_request_details,
            "queued_request_details": queued_request_details,
            "cooldowns": cooldowns,
        }

    async def clear_cooldown(self, provider: str | None = None) -> None:
        if provider is None:
            self._cooldowns.clear()
            self.state.db.execute(
                "UPDATE provider_state SET cooldown_until = 0, cooldown_reason = NULL"
            )
            self.state.db.execute("UPDATE accounts SET cooldown_until = 0 WHERE cooldown_until > 0")
        else:
            prefix = f"{provider} (account "
            for key in [k for k in self._cooldowns if k == provider or k.startswith(prefix)]:
                self._cooldowns.pop(key, None)
            self.state.db.execute(
                "UPDATE provider_state SET cooldown_until = 0, cooldown_reason = NULL WHERE provider = ?",
                (provider,),
            )
            self.state.db.execute(
                "UPDATE accounts SET cooldown_until = 0 WHERE provider = ? AND cooldown_until > 0",
                (provider,),
            )
        async with self._cond:
            self._cond.notify_all()

    def notify_settings_changed(self) -> None:
        self._health_event.set()

    # ------------------------------------------------------------------
    # Startup recovery / windows
    # ------------------------------------------------------------------
    def _recover_pending(self) -> None:
        now = time.time()
        db = self.state.db
        db.execute(
            "UPDATE requests SET status = 502, ok = 0, finished_at = ?, "
            "duration_ms = MAX(0, (? - ts) * 1000), "
            "error = COALESCE(NULLIF(error, ''), 'Gateway restarted before the request completed (interrupted).'), "
            "error_code = COALESCE(NULLIF(error_code, ''), 'interrupted') "
            "WHERE status = 0 OR finished_at IS NULL",
            (now, now),
        )
        db.execute(
            "UPDATE upstream_attempts SET finished_at = ?, "
            "duration_ms = MAX(0, (? - ts) * 1000), "
            "error = COALESCE(NULLIF(error, ''), 'interrupted') "
            "WHERE finished_at IS NULL",
            (now, now),
        )

    def _load_runtime_state(self) -> None:
        now = time.time()
        cutoff = now - RATE_WINDOW_SECONDS
        db = self.state.db
        self._global_starts.clear()
        self._account_starts.clear()
        self._global_tokens.clear()
        self._account_tokens.clear()
        for row in db.query_all(
            "SELECT ts, account_id FROM upstream_attempts WHERE ts > ? ORDER BY ts ASC",
            (cutoff,),
        ):
            ts = float(row["ts"])
            self._global_starts.append(ts)
            aid = row.get("account_id")
            if aid is not None:
                self._account_starts.setdefault(int(aid), deque()).append(ts)
        for row in db.query_all(
            "SELECT finished_at, account_id, input_tokens, output_tokens FROM requests "
            "WHERE status > 0 AND finished_at IS NOT NULL AND finished_at > ? ORDER BY finished_at ASC",
            (cutoff,),
        ):
            ts = float(row["finished_at"])
            tokens = int(row.get("input_tokens") or 0) + int(row.get("output_tokens") or 0)
            self._global_tokens.append((ts, tokens))
            aid = row.get("account_id")
            if aid is not None:
                self._account_tokens.setdefault(int(aid), deque()).append((ts, tokens))
        self._cooldowns.clear()
        multi_account_providers = {
            str(row["provider"])
            for row in db.query_all(
                "SELECT provider FROM accounts WHERE enabled = 1 AND is_active = 1 "
                "GROUP BY provider HAVING COUNT(*) > 1"
            )
        }
        for row in db.query_all(
            "SELECT provider, cooldown_until, cooldown_reason, last_status FROM provider_state "
            "WHERE cooldown_until > ?",
            (now,),
        ):
            provider = str(row["provider"])
            until = float(row["cooldown_until"] or 0.0)
            reason = str(row.get("cooldown_reason") or "")
            status = 429 if "429" in reason else (503 if "503" in reason else int(row.get("last_status") or 429))
            if until > now and provider not in multi_account_providers:
                self._cooldowns[provider] = (until, status, reason)

    # ------------------------------------------------------------------
    # Error helpers / validation / routing
    # ------------------------------------------------------------------
    @staticmethod
    def _error_response(
        status: int,
        message: str,
        code: str,
        *,
        err_type: str | None = None,
        retry_after: float | None = None,
        headers: dict[str, str] | None = None,
    ) -> JSONResponse:
        out_headers: dict[str, str] = dict(headers or {})
        if status in (429, 503):
            if retry_after is None:
                out_headers.setdefault("Retry-After", "1")
            else:
                out_headers["Retry-After"] = str(max(0, int(math.ceil(float(retry_after)))))
        return JSONResponse(
            status_code=status,
            content={
                "error": {
                    "message": message,
                    "type": err_type or _error_type_for(status, code),
                    "param": None,
                    "code": code,
                }
            },
            headers=out_headers,
        )

    @staticmethod
    def _validate_chat_body(body: Any) -> tuple[str, bool]:
        if not isinstance(body, dict):
            raise _ValidationError(400, "Request body must be a JSON object.")
        model = body.get("model")
        if not isinstance(model, str) or not model.strip():
            raise _ValidationError(400, "Field 'model' must be a non-empty string.")
        messages = body.get("messages")
        if not isinstance(messages, list) or len(messages) == 0:
            raise _ValidationError(400, "Field 'messages' must be a non-empty list.")
        stream = body.get("stream", False)
        if not isinstance(stream, bool):
            raise _ValidationError(400, "Field 'stream' must be a boolean.")
        return model.strip(), stream

    def _active_accounts(self) -> list[dict[str, Any]]:
        return self.state.db.query_all(
            "SELECT * FROM accounts WHERE is_active = 1 AND enabled = 1 ORDER BY id ASC"
        )

    def _active_account(self) -> dict[str, Any] | None:
        accounts = self._active_accounts()
        return accounts[0] if accounts else None

    def _cooldown_scope(self, provider: str, account_id: int | None) -> str:
        """Return the cooldown key for a provider/account pair.

        A provider label with several active accounts means several independent
        API keys. Rate limiting applies per key, so the cooldown must apply to the
        limited account only. With a single active account, keep the provider label
        as the key so provider monitoring and manual clearing stay the same.
        """
        if account_id is None:
            return provider
        count = int(
            self.state.db.scalar(
                "SELECT COUNT(*) FROM accounts WHERE provider = ? AND enabled = 1 AND is_active = 1",
                (provider,),
                0,
            )
            or 0
        )
        if count <= 1:
            return provider
        return f"{provider} (account {int(account_id)})"

    def _within_hard_stops(self, account: dict[str, Any], now: float) -> bool:
        aid = int(account["id"])
        daily_limit = account.get("daily_token_limit")
        if daily_limit is not None:
            used = int(
                self.state.db.scalar(
                    "SELECT COALESCE(SUM(input_tokens + output_tokens), 0) FROM requests "
                    "WHERE account_id = ? AND status > 0 AND COALESCE(finished_at, ts) >= ?",
                    (aid, utc_day_start(now)),
                    default=0,
                )
                or 0
            )
            if used >= int(daily_limit):
                return False
        monthly_limit = account.get("monthly_token_limit")
        if monthly_limit is not None:
            used = int(
                self.state.db.scalar(
                    "SELECT COALESCE(SUM(input_tokens + output_tokens), 0) FROM requests "
                    "WHERE account_id = ? AND status > 0 AND COALESCE(finished_at, ts) >= ?",
                    (aid, utc_month_start(now)),
                    default=0,
                )
                or 0
            )
            if used >= int(monthly_limit):
                return False
        return True

    @staticmethod
    def _account_cooldown_active(account: dict[str, Any], now: float) -> bool:
        status = str(account.get("connection_status") or "unknown")
        if status not in ("error", "rate_limited"):
            return False
        until = float(account.get("cooldown_until") or 0.0)
        return until > now

    def _select_account(self, model: str | None = None) -> tuple[dict[str, Any] | None, str | None]:
        """Pick the next enabled active account (round-robin).

        Accounts over a daily or monthly hard stop are skipped. Accounts with
        a recorded error or rate limit are skipped while their account cooldown
        is active. After the cooldown ends they rejoin the rotation so the next
        request retries the connection. If every active account is over a hard
        stop or in cooldown, one is returned so the normal checks can report
        the clear limit or cooldown error.
        """
        accounts = self._active_accounts()
        if not accounts:
            return None, None
        if model is None or model == MODEL_ALIAS:
            candidates = accounts
        else:
            candidates = [a for a in accounts if str(a["model"]) == model]
            if not candidates:
                safe = redact_text(model, limit=100)
                available = redact_text(str(accounts[0]["model"]), limit=120)
                raise _ValidationError(
                    404,
                    f"The model '{safe}' is not available. Use '{MODEL_ALIAS}' or '{available}'.",
                    "model_not_found",
                )
        ordered = sorted(candidates, key=lambda a: int(a["id"]))
        now = time.time()
        with self._rr_lock:
            start = 0
            last = self._last_selected_account_id
            if last is not None:
                for index, account in enumerate(ordered):
                    if int(account["id"]) > last:
                        start = index
                        break
            chosen: dict[str, Any] | None = None
            fallback: dict[str, Any] | None = None
            for offset in range(len(ordered)):
                account = ordered[(start + offset) % len(ordered)]
                if not self._within_hard_stops(account, now):
                    continue
                if fallback is None:
                    fallback = account
                if self._account_cooldown_active(account, now):
                    continue
                scope = self._cooldown_scope(str(account["provider"]), int(account["id"]))
                if self._cooldown_active(scope) is None:
                    chosen = account
                    break
            if chosen is None:
                chosen = fallback if fallback is not None else ordered[start]
            self._last_selected_account_id = int(chosen["id"])
            return chosen, str(chosen["model"])

    def _account_by_id(self, account_id: int) -> dict[str, Any] | None:
        return self.state.db.query_one("SELECT * FROM accounts WHERE id = ?", (account_id,))

    def _resolve_alias(self, model: str, account: dict[str, Any]) -> str:
        upstream_model = str(account["model"])
        if model == MODEL_ALIAS or model == upstream_model:
            return upstream_model
        safe = redact_text(model, limit=100)
        raise _ValidationError(
            404,
            f"The model '{safe}' is not available. Use '{MODEL_ALIAS}' or '{redact_text(upstream_model, limit=120)}'.",
            "model_not_found",
        )

    def _insert_pending_request(
        self,
        ts: float,
        kind: str,
        model: str,
        upstream_model: str,
        account: dict[str, Any],
        client: str = "",
    ) -> int:
        cur = self.state.db.execute(
            "INSERT INTO requests(ts, kind, model, upstream_model, provider, account_id, account_name, "
            "client, duration_ms, status, ok, input_tokens, output_tokens, attempts, client_disconnected) "
            "VALUES(?, ?, ?, ?, ?, ?, ?, ?, 0, 0, 0, 0, 0, 0, 0)",
            (
                ts,
                kind,
                model,
                upstream_model,
                str(account["provider"]),
                int(account["id"]),
                str(account["name"]),
                str(client or ""),
            ),
        )
        return int(cur.lastrowid)

    def _finalize_request(
        self,
        ctx: _RequestContext,
        *,
        status: int,
        ok: bool,
        input_tokens: int = 0,
        output_tokens: int = 0,
        error: str | None = None,
        error_code: str | None = None,
        client_disconnected: bool = False,
    ) -> float:
        if ctx.finished:
            return 0.0
        ctx.finished = True
        now = time.time()
        duration_ms = max(0.0, (now - ctx.ts) * 1000.0)
        clean_error: str | None = None
        if error:
            clean_error = redact_text(error, limit=MAX_ERROR_MESSAGE_CHARS)
        try:
            self.state.db.execute(
                "UPDATE requests SET finished_at = ?, duration_ms = ?, status = ?, ok = ?, "
                "input_tokens = ?, output_tokens = ?, attempts = ?, error = ?, error_code = ?, "
                "client_disconnected = ? WHERE id = ?",
                (
                    now,
                    duration_ms,
                    int(status),
                    1 if ok else 0,
                    max(0, int(input_tokens)),
                    max(0, int(output_tokens)),
                    int(ctx.attempts),
                    clean_error,
                    error_code,
                    1 if client_disconnected else 0,
                    ctx.request_id,
                ),
            )
        except Exception:
            logger.warning("Failed to update request row %s", ctx.request_id)
        if ok and (input_tokens or output_tokens):
            self._add_completed_tokens(ctx.account_id, now, int(input_tokens) + int(output_tokens))
        return duration_ms

    def _add_completed_tokens(self, account_id: int | None, ts: float, tokens: int) -> None:
        if tokens <= 0:
            return
        self._global_tokens.append((ts, tokens))
        if account_id is not None:
            self._account_tokens.setdefault(int(account_id), deque()).append((ts, tokens))

    def _outcome_from_context(
        self,
        ctx: _RequestContext,
        *,
        ok: bool,
        status: int,
        content: str = "",
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        error: str | None = None,
        error_code: str | None = None,
        retry_after: float | None = None,
        upstream_json: dict[str, Any] | None = None,
    ) -> _Outcome:
        latency_ms = max(0.0, (time.time() - ctx.ts) * 1000.0)
        return _Outcome(
            ok=ok,
            status=status,
            latency_ms=latency_ms,
            model=ctx.model,
            upstream_model=ctx.upstream_model,
            content=content,
            prompt_tokens=max(0, int(prompt_tokens)),
            completion_tokens=max(0, int(completion_tokens)),
            error=redact_text(error, limit=MAX_ERROR_MESSAGE_CHARS) if error else None,
            error_code=error_code,
            attempts=ctx.attempts,
            request_id=ctx.request_id,
            account_id=ctx.account_id,
            account_name=ctx.account_name,
            provider=ctx.provider,
            upstream_json=upstream_json,
            retry_after=retry_after,
        )

    def _fail_local(
        self,
        ctx: _RequestContext,
        *,
        status: int,
        code: str,
        message: str,
        retry_after: float | None = None,
    ) -> _Outcome:
        clean = redact_text(message, limit=MAX_ERROR_MESSAGE_CHARS)
        self._finalize_request(ctx, status=status, ok=False, error=clean, error_code=code)
        return self._outcome_from_context(
            ctx, ok=False, status=status, error=clean, error_code=code, retry_after=retry_after
        )

    # ------------------------------------------------------------------
    # Provider / account state updates
    # ------------------------------------------------------------------
    def _ensure_provider(self, provider: str) -> None:
        self.state.db.execute(
            "INSERT OR IGNORE INTO provider_state(provider) VALUES(?)", (provider,)
        )

    def _update_provider(self, provider: str, fields: dict[str, Any]) -> None:
        allowed = {
            "cooldown_until",
            "cooldown_reason",
            "last_status",
            "last_error",
            "last_error_at",
            "last_success_at",
            "last_latency_ms",
            "last_attempt_at",
            "last_health_ok_at",
            "rate_limit_headers",
        }
        self._ensure_provider(provider)
        sets: list[str] = []
        params: list[Any] = []
        for key, value in fields.items():
            if key not in allowed:
                continue
            sets.append(f"{key} = ?")
            params.append(value)
        if not sets:
            return
        params.append(provider)
        self.state.db.execute(
            f"UPDATE provider_state SET {', '.join(sets)} WHERE provider = ?", params
        )

    def _increment_health_failures(self, provider: str) -> None:
        self._ensure_provider(provider)
        self.state.db.execute(
            "UPDATE provider_state SET health_failures = health_failures + 1 WHERE provider = ?",
            (provider,),
        )

    def _update_account_success(
        self, account_id: int | None, *, status: int, latency_ms: float
    ) -> None:
        if account_id is None:
            return
        now = time.time()
        self.state.db.execute(
            "UPDATE accounts SET connection_status = 'connected', cooldown_until = 0, "
            "last_success_at = ?, last_status = ?, last_latency_ms = ?, updated_at = ? WHERE id = ?",
            (now, int(status), float(latency_ms), now, int(account_id)),
        )

    def _update_account_failure(
        self,
        account_id: int | None,
        *,
        status: int,
        error: str,
        latency_ms: float,
        rate_limited: bool,
        cooldown_until: float,
    ) -> None:
        if account_id is None:
            return
        now = time.time()
        clean = redact_text(error, limit=MAX_ERROR_MESSAGE_CHARS)
        conn = "rate_limited" if rate_limited else "error"
        self.state.db.execute(
            "UPDATE accounts SET connection_status = ?, cooldown_until = ?, last_status = ?, "
            "last_error = ?, last_error_at = ?, last_latency_ms = ?, updated_at = ? WHERE id = ?",
            (conn, float(cooldown_until), int(status), clean, now, float(latency_ms), now, int(account_id)),
        )

    def _record_provider_success(
        self,
        ctx: _RequestContext,
        *,
        status: int,
        latency_ms: float,
        headers: dict[str, str] | None = None,
    ) -> None:
        now = time.time()
        fields: dict[str, Any] = {
            "last_attempt_at": now,
            "last_status": int(status),
            "last_success_at": now,
            "last_latency_ms": float(latency_ms),
            "cooldown_until": 0.0,
            "cooldown_reason": None,
        }
        if headers:
            fields["rate_limit_headers"] = self._serialize_rate_headers(headers)
        if ctx.kind == "health":
            fields["last_health_ok_at"] = now
        self._update_provider(ctx.provider, fields)
        self._cooldowns.pop(ctx.provider, None)
        self._cooldowns.pop(self._cooldown_scope(ctx.provider, ctx.account_id), None)
        self._update_account_success(ctx.account_id, status=status, latency_ms=latency_ms)

    def _record_provider_failure(
        self,
        ctx: _RequestContext,
        *,
        status: int,
        error: str,
        latency_ms: float,
        headers: dict[str, str] | None = None,
        rate_limited: bool = False,
        touch_account: bool = True,
        cooldown_until: float | None = None,
    ) -> None:
        now = time.time()
        clean = redact_text(error, limit=MAX_ERROR_MESSAGE_CHARS)
        fields: dict[str, Any] = {
            "last_attempt_at": now,
            "last_status": int(status),
            "last_error": clean,
            "last_error_at": now,
        }
        if headers:
            fields["rate_limit_headers"] = self._serialize_rate_headers(headers)
        if ctx.kind == "health" and touch_account:
            self._increment_health_failures(ctx.provider)
        self._update_provider(ctx.provider, fields)
        if touch_account:
            retry_until = cooldown_until
            if retry_until is None:
                try:
                    base_cooldown = float(
                        self.state.settings.get_all().get("provider_cooldown_seconds", 30.0)
                    )
                except Exception:
                    base_cooldown = 30.0
                retry_until = now + max(1.0, base_cooldown)
            self._update_account_failure(
                ctx.account_id,
                status=int(status),
                error=clean,
                latency_ms=latency_ms,
                rate_limited=rate_limited,
                cooldown_until=retry_until,
            )

    @staticmethod
    def _serialize_rate_headers(headers: Any) -> str:
        out: dict[str, str] = {}
        try:
            items = headers.items()
        except Exception:
            return "{}"
        for key, value in items:
            lk = str(key).lower()
            if lk.startswith("x-ratelimit-") or lk.startswith("ratelimit-") or lk == "retry-after":
                if len(out) >= MAX_RATE_HEADER_KEYS:
                    break
                out[lk] = redact_text(value, limit=300)
        return json.dumps(out, ensure_ascii=False)

    @staticmethod
    def _capture_rate_headers(headers: Any) -> dict[str, str]:
        out: dict[str, str] = {}
        try:
            items = headers.items()
        except Exception:
            return out
        for key, value in items:
            lk = str(key).lower()
            if lk.startswith("x-ratelimit-") or lk.startswith("ratelimit-") or lk == "retry-after":
                if len(out) >= MAX_RATE_HEADER_KEYS:
                    break
                raw = str(value)
                out[lk] = raw[:300]
        return out

    def _cooldown_active(self, provider: str) -> tuple[float, int, str] | None:
        entry = self._cooldowns.get(provider)
        now = time.time()
        if entry is None:
            return None
        until, status, reason = entry
        if until <= now:
            self._cooldowns.pop(provider, None)
            return None
        return entry

    def _check_cooldown(self, ctx: _RequestContext) -> _Outcome | None:
        scope = self._cooldown_scope(ctx.provider, ctx.account_id)
        entry = self._cooldown_active(scope)
        if entry is None:
            return None
        until, status, reason = entry
        remaining = max(0.0, until - time.time())
        secs = int(math.ceil(remaining))
        code_status = status if status in (429, 503) else 429
        if scope == ctx.provider:
            message = (
                f"Provider {ctx.provider} is cooling down for {secs}s after HTTP {code_status}; "
                "not retrying on another account."
            )
        else:
            message = (
                f"Account '{ctx.account_name}' on provider {ctx.provider} is cooling down for "
                f"{secs}s after HTTP {code_status}; not retrying on another account."
            )
        return self._fail_local(
            ctx, status=status if status in (429, 503) else 429, code="provider_cooldown",
            message=message, retry_after=float(max(1, secs)),
        )

    def _check_account_cooldown(self, ctx: _RequestContext) -> _Outcome | None:
        now = time.time()
        if not self._account_cooldown_active(ctx.account, now):
            return None
        until = float(ctx.account.get("cooldown_until") or 0.0)
        secs = int(math.ceil(max(0.0, until - now)))
        message = (
            f"Account '{ctx.account_name}' on provider {ctx.provider} is cooling down for "
            f"{secs}s after a connection error. It will retry the connection after cooldown; "
            "not retrying on another account."
        )
        return self._fail_local(
            ctx,
            status=429,
            code="provider_cooldown",
            message=message,
            retry_after=float(max(1, secs)),
        )

    # ------------------------------------------------------------------
    # Hard stops and admission control
    # ------------------------------------------------------------------
    def _check_account_quota(self, ctx: _RequestContext) -> _Outcome | None:
        account = ctx.account
        now = time.time()
        aid = int(account["id"])
        daily_limit = account.get("daily_token_limit")
        monthly_limit = account.get("monthly_token_limit")
        if daily_limit is None and monthly_limit is None:
            return None
        day_start = utc_day_start(now)
        month_start = utc_month_start(now)
        if daily_limit is not None:
            used = int(
                self.state.db.scalar(
                    "SELECT COALESCE(SUM(input_tokens + output_tokens), 0) FROM requests "
                    "WHERE account_id = ? AND status > 0 AND COALESCE(finished_at, ts) >= ?",
                    (aid, day_start),
                    default=0,
                )
                or 0
            )
            limit = int(daily_limit)
            if used >= limit:
                reset_at = day_start + 86400.0
                retry = max(1.0, reset_at - now)
                reset_txt = self._format_reset(reset_at)
                return self._fail_local(
                    ctx,
                    status=429,
                    code="account_quota_exhausted",
                    message=(
                        f"Account '{account['name']}' reached its daily token limit: "
                        f"{used}/{limit} tokens used today (UTC). Resets at {reset_txt}. "
                        "No other account was tried."
                    ),
                    retry_after=retry,
                )
        if monthly_limit is not None:
            used = int(
                self.state.db.scalar(
                    "SELECT COALESCE(SUM(input_tokens + output_tokens), 0) FROM requests "
                    "WHERE account_id = ? AND status > 0 AND COALESCE(finished_at, ts) >= ?",
                    (aid, month_start),
                    default=0,
                )
                or 0
            )
            limit = int(monthly_limit)
            if used >= limit:
                reset_at = utc_next_month_start(now)
                retry = max(1.0, reset_at - now)
                reset_txt = self._format_reset(reset_at)
                return self._fail_local(
                    ctx,
                    status=429,
                    code="account_quota_exhausted",
                    message=(
                        f"Account '{account['name']}' reached its monthly token limit: "
                        f"{used}/{limit} tokens used this month (UTC). Resets at {reset_txt}. "
                        "No other account was tried."
                    ),
                    retry_after=retry,
                )
        return None

    @staticmethod
    def _format_reset(ts: float) -> str:
        from datetime import datetime

        return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    @staticmethod
    def _prune(token_window: deque[Any], cutoff: float) -> None:
        while token_window and float(token_window[0][0] if isinstance(token_window[0], tuple) else token_window[0]) <= cutoff:
            token_window.popleft()

    def _prune_all(self, now: float) -> None:
        cutoff = now - RATE_WINDOW_SECONDS
        self._prune(self._global_starts, cutoff)
        self._prune(self._global_tokens, cutoff)
        for win in self._account_starts.values():
            self._prune(win, cutoff)
        for win in self._account_tokens.values():
            self._prune(win, cutoff)

    def _window_earliest(self, win: deque[Any]) -> float | None:
        if not win:
            return None
        first = win[0]
        ts = float(first[0] if isinstance(first, tuple) else first)
        return ts + RATE_WINDOW_SECONDS

    def _capacity_status(
        self, ctx: _RequestContext, settings: dict[str, int | float], now: float, include_concurrency: bool
    ) -> tuple[str | None, float | None]:
        """Return (blocking reason, next possible release time) under self._cond."""
        self._prune_all(now)
        if include_concurrency:
            concurrency = int(settings["gateway_concurrency"])
            if self._active >= concurrency:
                return f"gateway concurrency limit {concurrency} reached", None
        rpm_limit = int(settings["gateway_rpm_limit"])
        global_starts = len(self._global_starts)
        if global_starts >= rpm_limit:
            return (
                f"gateway RPM limit {rpm_limit}/min reached",
                self._window_earliest(self._global_starts),
            )
        tpm_limit = int(settings.get("gateway_tpm_limit", 0) or 0)
        if tpm_limit > 0:
            global_tokens = sum(int(item[1]) for item in self._global_tokens)
            if global_tokens >= tpm_limit:
                return (
                    f"gateway TPM limit {tpm_limit}/min reached",
                    self._window_earliest(self._global_tokens),
                )
        aid = int(ctx.account["id"])
        quota_rpm = ctx.account.get("quota_rpm")
        if quota_rpm is not None:
            account_starts = self._account_starts.get(aid)
            count = len(account_starts) if account_starts else 0
            limit = int(quota_rpm)
            if count >= limit:
                return (
                    f"account RPM limit {limit}/min reached",
                    self._window_earliest(account_starts) if account_starts else None,
                )
        quota_tpm = ctx.account.get("quota_tpm")
        if quota_tpm is not None:
            account_tokens_win = self._account_tokens.get(aid)
            tokens = sum(int(item[1]) for item in account_tokens_win) if account_tokens_win else 0
            limit = int(quota_tpm)
            if tokens >= limit:
                return (
                    f"account TPM limit {limit}/min reached",
                    self._window_earliest(account_tokens_win) if account_tokens_win else None,
                )
        return None, None

    def _record_start_locked(self, ctx: _RequestContext, now: float) -> None:
        self._global_starts.append(now)
        if ctx.account_id is not None:
            self._account_starts.setdefault(int(ctx.account_id), deque()).append(now)

    async def _admit(
        self, ctx: _RequestContext, deadline: float, *, include_concurrency: bool
    ) -> None:
        """Wait for capacity under asyncio.Condition; raises on timeout/shutdown."""
        async with self._cond:
            self._queued += 1
            last_reason = "gateway capacity unavailable"
            try:
                while True:
                    if self._stopping:
                        raise _ShuttingDown()
                    now = time.time()
                    settings = self.state.settings.get_all()
                    reason, next_release = self._capacity_status(
                        ctx, settings, now, include_concurrency
                    )
                    if reason is None:
                        if include_concurrency:
                            with self._active_lock:
                                self._active += 1
                                ctx.active = True
                                if ctx.account_id is not None:
                                    aid = int(ctx.account_id)
                                    self._active_by_account[aid] = self._active_by_account.get(aid, 0) + 1
                                self._active_contexts[ctx.request_id] = ctx
                                self._queued_contexts.pop(ctx.request_id, None)
                        self._record_start_locked(ctx, now)
                        return
                    last_reason = reason
                    if include_concurrency:
                        with self._active_lock:
                            existing = self._queued_contexts.get(ctx.request_id)
                            queued_at = existing[2] if existing is not None else now
                            self._queued_contexts[ctx.request_id] = (ctx, reason, queued_at)
                    remaining = deadline - now
                    if remaining <= 0:
                        raise _QueueTimeout(reason)
                    wait_for = remaining
                    if next_release is not None:
                        wait_for = min(wait_for, max(0.01, next_release - now))
                    try:
                        async with asyncio.timeout(wait_for):
                            await self._cond.wait()
                    except TimeoutError:
                        pass
            finally:
                self._queued = max(0, self._queued - 1)
                if include_concurrency:
                    with self._active_lock:
                        self._queued_contexts.pop(ctx.request_id, None)

    async def _release_active(self, ctx: _RequestContext) -> None:
        if not ctx.active:
            return
        ctx.active = False
        async with self._cond:
            with self._active_lock:
                self._active = max(0, self._active - 1)
                if ctx.account_id is not None:
                    aid = int(ctx.account_id)
                    remaining = self._active_by_account.get(aid, 0) - 1
                    if remaining > 0:
                        self._active_by_account[aid] = remaining
                    else:
                        self._active_by_account.pop(aid, None)
                self._active_contexts.pop(ctx.request_id, None)
            self._cond.notify_all()

    async def _wake_waiters(self) -> None:
        async with self._cond:
            self._cond.notify_all()

    # ------------------------------------------------------------------
    # Upstream parsing helpers
    # ------------------------------------------------------------------
    @staticmethod
    def _parse_retry_after(value: str | None) -> float | None:
        if value is None:
            return None
        raw = str(value).strip()
        if not raw:
            return None
        try:
            seconds = float(raw)
            if math.isfinite(seconds):
                return max(0.0, seconds)
            return None
        except ValueError:
            pass
        try:
            dt = parsedate_to_datetime(raw)
        except (TypeError, ValueError, IndexError):
            return None
        if dt is None:
            return None
        if dt.tzinfo is None:
            from datetime import timezone as _tz

            dt = dt.replace(tzinfo=_tz.utc)
        return max(0.0, dt.timestamp() - time.time())

    @staticmethod
    def _extract_usage(data: Any) -> tuple[int, int]:
        if not isinstance(data, dict):
            return 0, 0
        usage = data.get("usage")
        if not isinstance(usage, dict):
            return 0, 0
        prompt = usage.get("prompt_tokens")
        if prompt is None:
            prompt = usage.get("input_tokens")
        completion = usage.get("completion_tokens")
        if completion is None:
            completion = usage.get("output_tokens")
        return GatewayEngine._safe_int(prompt), GatewayEngine._safe_int(completion)

    @staticmethod
    def _safe_int(value: Any) -> int:
        if isinstance(value, bool) or value is None:
            return 0
        try:
            parsed = int(value)
        except (TypeError, ValueError):
            return 0
        return max(0, parsed)

    @staticmethod
    def _extract_content(data: Any) -> str:
        if not isinstance(data, dict):
            return ""
        choices = data.get("choices")
        if not isinstance(choices, list) or not choices:
            return ""
        first = choices[0]
        if not isinstance(first, dict):
            return ""
        message = first.get("message")
        if isinstance(message, dict):
            content = message.get("content")
            if isinstance(content, str):
                return content
            if isinstance(content, list):
                parts: list[str] = []
                for part in content:
                    if isinstance(part, dict) and isinstance(part.get("text"), str):
                        parts.append(part["text"])
                return "".join(parts)
            if content is None:
                return ""
            return str(content)
        if isinstance(first.get("text"), str):
            return first["text"]
        return ""

    @classmethod
    def _extract_upstream_error(
        cls, response: httpx.Response, secret: str
    ) -> str:
        message = ""
        try:
            raw = response.content
        except Exception:
            raw = b""
        if raw:
            text = raw.decode("utf-8", errors="replace")[:4000]
            try:
                parsed = json.loads(text)
                if isinstance(parsed, dict):
                    err = parsed.get("error")
                    if isinstance(err, dict) and err.get("message") is not None:
                        message = str(err.get("message"))
                    elif isinstance(err, str):
                        message = err
                    elif parsed.get("message") is not None:
                        message = str(parsed.get("message"))
                    elif parsed.get("detail") is not None:
                        message = str(parsed.get("detail"))
            except (ValueError, TypeError):
                message = text.strip()
        if not message:
            message = f"Provider returned HTTP {response.status_code}."
        return redact_text(message, extra_secrets=(secret,), limit=MAX_ERROR_MESSAGE_CHARS)

    def _finish_attempt(
        self,
        attempt_id: int,
        *,
        ts: float,
        status: int,
        retry_after: float | None = None,
        error: str | None = None,
    ) -> float:
        now = time.time()
        duration_ms = max(0.0, (now - ts) * 1000.0)
        clean = redact_text(error, limit=MAX_ERROR_MESSAGE_CHARS) if error else None
        try:
            self.state.db.execute(
                "UPDATE upstream_attempts SET finished_at = ?, status = ?, duration_ms = ?, "
                "retry_after = ?, error = ? WHERE id = ?",
                (now, int(status), duration_ms, retry_after, clean, int(attempt_id)),
            )
        except Exception:
            logger.warning("Failed to update upstream attempt %s", attempt_id)
        return duration_ms

    def _set_cooldown(
        self,
        provider: str,
        until: float,
        status: int,
        reason: str,
        account_id: int | None = None,
    ) -> None:
        now = time.time()
        clean_reason = redact_text(reason, limit=200)
        scope = self._cooldown_scope(provider, account_id)
        if until > now:
            self._cooldowns[scope] = (float(until), int(status), clean_reason)
        if scope == provider:
            self._update_provider(
                provider,
                {
                    "cooldown_until": float(until),
                    "cooldown_reason": clean_reason,
                },
            )

    @staticmethod
    def _merge_stream_options(body: dict[str, Any]) -> dict[str, Any]:
        payload = dict(body)
        existing = body.get("stream_options")
        if isinstance(existing, dict):
            options = dict(existing)
        else:
            options = {}
        options["include_usage"] = True
        payload["stream_options"] = options
        payload["stream"] = True
        return payload

    def _build_payload(self, body: dict[str, Any], upstream_model: str, stream: bool) -> dict[str, Any]:
        if stream:
            payload = self._merge_stream_options(body)
        else:
            payload = dict(body)
            payload["stream"] = False
        payload["model"] = upstream_model
        return payload

    def _ensure_client(self) -> httpx.AsyncClient:
        if self._client is None:
            limits = httpx.Limits(max_connections=100, max_keepalive_connections=20)
            self._client = httpx.AsyncClient(
                transport=self._transport,
                follow_redirects=False,
                limits=limits,
                timeout=httpx.Timeout(120.0, connect=10.0),
                trust_env=False,
            )
        return self._client

    @staticmethod
    def _proxy_mode(account: dict[str, Any]) -> str:
        mode = str(account.get("proxy_mode") or "").strip().lower()
        if mode in ("direct", "manual", "pool", "tor"):
            return mode
        return "manual" if bool(account.get("proxy_enabled")) else "direct"

    def _proxy_url_for_account(self, account: dict[str, Any]) -> str | None:
        mode = self._proxy_mode(account)
        if mode == "direct":
            return None
        if mode == "tor":
            return tor_proxy_url()
        blob = account.get("proxy_url_encrypted")
        if not blob:
            raise _ProxyConfigError(
                "Proxy mode is 'Manual proxy', but no proxy URL is stored. Add a proxy URL in Accounts."
            )
        try:
            proxy_url = self.state.crypto.decrypt(bytes(blob)).strip()
        except Exception as exc:
            raise _ProxyConfigError(
                "Stored proxy URL could not be decrypted with the current master key. Re-enter the proxy URL in Accounts."
            ) from exc
        if not proxy_url:
            raise _ProxyConfigError(
                "Proxy mode is 'Manual proxy', but the stored proxy URL is empty. Update it in Accounts."
            )
        return proxy_url

    def _ensure_proxy_client(self, proxy_url: str) -> httpx.AsyncClient:
        fingerprint = hashlib.sha256(proxy_url.encode("utf-8")).hexdigest()
        client = self._proxy_clients.get(fingerprint)
        if client is None:
            limits = httpx.Limits(max_connections=100, max_keepalive_connections=20)
            try:
                client = httpx.AsyncClient(
                    proxy=proxy_url,
                    follow_redirects=False,
                    limits=limits,
                    timeout=httpx.Timeout(120.0, connect=10.0),
                    trust_env=False,
                )
            except Exception as exc:
                raise _ProxyConfigError(
                    "The stored proxy URL is invalid. Update it in Accounts."
                ) from exc
            self._proxy_clients[fingerprint] = client
        return client

    # --- proxy pool ---------------------------------------------------
    @staticmethod
    def _proxy_pick_key(row: dict[str, Any]) -> tuple[int, int, float, int]:
        """Smart ordering for the request distributor.

        Healthy proxies (no consecutive failures) come first. Among those,
        the most proven proxies (highest success count) come next. The
        least recently used proxy is picked last so traffic spreads out.
        """
        consecutive = int(row.get("consecutive_failures") or 0)
        success = int(row.get("success_count") or 0)
        used = float(row.get("last_used_at") or 0.0)
        return (1 if consecutive else 0, -success, used, int(row["id"]))

    def _pick_pool_proxy(self, tried: set[int]) -> dict[str, Any] | None:
        now = time.time()
        rows = self.state.db.query_all("SELECT * FROM proxy_pool WHERE enabled = 1")
        available = [
            row
            for row in rows
            if int(row["id"]) not in tried
            and float(row.get("cooldown_until") or 0.0) <= now
        ]
        if available:
            available.sort(key=self._proxy_pick_key)
            return available[0]
        remaining = [row for row in rows if int(row["id"]) not in tried]
        if not remaining:
            return None
        remaining.sort(
            key=lambda row: (
                float(row.get("cooldown_until") or 0.0),
                int(row.get("consecutive_failures") or 0),
                int(row["id"]),
            )
        )
        return remaining[0]

    def _record_pool_success(self, proxy_id: int | None) -> None:
        if proxy_id is None:
            return
        now = time.time()
        try:
            self.state.db.execute(
                "UPDATE proxy_pool SET success_count = success_count + 1, "
                "consecutive_failures = 0, last_used_at = ?, last_success_at = ?, "
                "last_error = NULL, cooldown_until = 0 WHERE id = ?",
                (now, now, int(proxy_id)),
            )
        except Exception:
            logger.warning("Failed to record proxy success for %s", proxy_id)

    def _record_pool_failure(self, proxy_id: int | None, error: str) -> None:
        if proxy_id is None:
            return
        now = time.time()
        clean = redact_text(error, limit=200)
        try:
            row = self.state.db.query_one(
                "SELECT consecutive_failures FROM proxy_pool WHERE id = ?",
                (int(proxy_id),),
            )
            previous = int(row.get("consecutive_failures") or 0) if row else 0
            cooldown = min(600.0, 15.0 * (2 ** min(previous, 5)))
            self.state.db.execute(
                "UPDATE proxy_pool SET failure_count = failure_count + 1, "
                "consecutive_failures = consecutive_failures + 1, last_used_at = ?, "
                "last_failure_at = ?, last_error = ?, cooldown_until = ? WHERE id = ?",
                (now, now, clean, now + cooldown, int(proxy_id)),
            )
        except Exception:
            logger.warning("Failed to record proxy failure for %s", proxy_id)

    async def _client_for_attempt(
        self, account: dict[str, Any], tried: set[int]
    ) -> tuple[httpx.AsyncClient, str, int | None]:
        mode = self._proxy_mode(account)
        if mode == "direct":
            return self._ensure_client(), "direct", None
        if mode == "tor":
            slot = _tor_slot_for_now()
            proxy_url = _tor_proxy_url_for_slot(tor_proxy_url(), slot)
            try:
                return self._ensure_proxy_client(proxy_url), "tor", None
            except _ProxyConfigError as exc:
                raise _ProxyConfigError(
                    "The Tor proxy address is invalid. Check TRCC_TOR_PROXY_URL."
                ) from exc
        if mode == "manual":
            proxy_url = self._proxy_url_for_account(account)
            assert proxy_url is not None
            return self._ensure_proxy_client(proxy_url), "manual", None
        row = self._pick_pool_proxy(tried)
        if row is None:
            enabled_count = int(
                self.state.db.scalar(
                    "SELECT COUNT(*) FROM proxy_pool WHERE enabled = 1", default=0
                )
                or 0
            )
            if enabled_count == 0:
                raise _ProxyPoolProblem(
                    503,
                    "proxy_pool_empty",
                    "Proxy mode is 'Auto pool', but the proxy pool is empty. "
                    "Import a proxy list on the Proxy Pool page or choose another mode in Accounts.",
                )
            raise _ProxyPoolProblem(
                502,
                "proxy_pool_exhausted",
                "Every proxy in the pool failed for this request. Try again later or import new proxies on the Proxy Pool page.",
            )
        proxy_id = int(row["id"])
        tried.add(proxy_id)
        try:
            proxy_url = self.state.crypto.decrypt(bytes(row["url_encrypted"])).strip()
        except Exception as exc:
            self._record_pool_failure(proxy_id, "stored proxy URL could not be decrypted")
            raise _ProxyPoolProblem(
                502,
                "proxy_config_error",
                "A pool proxy URL could not be decrypted with the current master key. Re-import the proxy list.",
            ) from exc
        if not proxy_url:
            self._record_pool_failure(proxy_id, "stored proxy URL is empty")
            raise _ProxyPoolProblem(
                502,
                "proxy_config_error",
                "A pool proxy URL is empty. Re-import the proxy list.",
            )
        try:
            client = self._ensure_proxy_client(proxy_url)
        except _ProxyConfigError as exc:
            self._record_pool_failure(proxy_id, "invalid proxy URL")
            raise _ProxyPoolProblem(502, "proxy_config_error", str(exc)) from exc
        now = time.time()
        try:
            self.state.db.execute(
                "UPDATE proxy_pool SET last_used_at = ? WHERE id = ?", (now, proxy_id)
            )
        except Exception:
            pass
        return client, "pool", proxy_id

    def _handle_pool_failure(
        self,
        ctx: _RequestContext,
        attempt_id: int,
        attempt_ts: float,
        proxy_id: int | None,
        error: str,
        request_deadline: float,
        proxy_failures: int,
    ) -> tuple[bool, _Outcome | None, int]:
        duration_ms = self._finish_attempt(attempt_id, ts=attempt_ts, status=0, error=error)
        ctx.pending_attempt_id = None
        ctx.pending_attempt_ts = 0.0
        self._record_pool_failure(proxy_id, error)
        proxy_failures += 1
        if proxy_failures < MAX_PROXY_ATTEMPTS and time.time() < request_deadline:
            ctx.last_status = 0
            ctx.last_error = "Pool proxy connection failed; rotating to the next proxy."
            return False, None, proxy_failures
        message = (
            f"All {proxy_failures} proxy attempts failed. "
            "The proxy pool may have no working proxies right now."
        )
        ctx.last_status = 0
        ctx.last_error = message
        self._record_provider_failure(
            ctx, status=0, error=message, latency_ms=duration_ms, touch_account=True
        )
        self._finalize_request(
            ctx, status=502, ok=False, error=message, error_code="proxy_pool_exhausted"
        )
        outcome = self._outcome_from_context(
            ctx, ok=False, status=502, error=message, error_code="proxy_pool_exhausted"
        )
        return True, outcome, proxy_failures

    def _handle_tor_failure(
        self,
        ctx: _RequestContext,
        attempt_id: int,
        attempt_ts: float,
        *,
        timed_out: bool,
        request_deadline: float,
        tor_failures: int,
    ) -> tuple[bool, _Outcome | None, int]:
        """Classify a failed Tor-mode attempt and decide whether to retry.

        A stopped Tor service (the SOCKS endpoint refuses connections) is
        reported as ``tor_unreachable`` at once. When Tor is listening but a
        circuit/exit fails or is too slow, the attempt is retried on a fresh
        circuit; only after the last attempt is ``tor_route_failed`` returned.
        """
        duration_ms = self._finish_attempt(
            attempt_id,
            ts=attempt_ts,
            status=0,
            error="tor connection timed out" if timed_out else "tor connection failed",
        )
        ctx.pending_attempt_id = None
        ctx.pending_attempt_ts = 0.0
        _tor_url, _host, tor_port, tor_scheme, tor_host_display = tor_endpoint()
        tor_display = f"{tor_scheme}://{tor_host_display}:{tor_port}"
        if not tor_available():
            message = (
                "Tor is not reachable: nothing is accepting SOCKS connections at "
                f"{tor_display}. Start the Tor service or check TRCC_TOR_PROXY_URL."
            )
            ctx.last_status = 0
            ctx.last_error = message
            self._record_provider_failure(
                ctx, status=0, error=message, latency_ms=duration_ms, touch_account=True
            )
            self._finalize_request(
                ctx, status=502, ok=False, error=message, error_code="tor_unreachable"
            )
            return (
                True,
                self._outcome_from_context(
                    ctx, ok=False, status=502, error=message, error_code="tor_unreachable"
                ),
                tor_failures,
            )
        tor_failures += 1
        if tor_failures < MAX_TOR_ATTEMPTS and time.time() < request_deadline:
            ctx.last_status = 0
            ctx.last_error = (
                "Tor circuit failed; retrying on the same circuit "
                f"(attempt {tor_failures + 1}/{MAX_TOR_ATTEMPTS})."
            )
            return False, None, tor_failures
        attempt_word = "attempt" if tor_failures == 1 else "attempts"
        message = (
            f"Tor is running, but no circuit reached the provider after {tor_failures} "
            f"{attempt_word}. A slow or blocked Tor exit is the likely cause; "
            "try again shortly."
        )
        ctx.last_status = 0
        ctx.last_error = message
        self._record_provider_failure(
            ctx, status=0, error=message, latency_ms=duration_ms, touch_account=True
        )
        self._finalize_request(
            ctx, status=502, ok=False, error=message, error_code="tor_route_failed"
        )
        return (
            True,
            self._outcome_from_context(
                ctx, ok=False, status=502, error=message, error_code="tor_route_failed"
            ),
            tor_failures,
        )

    # ------------------------------------------------------------------
    # Core execution with retry/backoff
    # ------------------------------------------------------------------
    @staticmethod
    def _fmt_seconds(value: float) -> str:
        value = float(value)
        if value.is_integer():
            return str(int(value))
        return f"{value:.2f}".rstrip("0").rstrip(".")

    def _queue_timeout_outcome(self, ctx: _RequestContext, reason: str, queue_timeout: float) -> _Outcome:
        message = f"Queued {self._fmt_seconds(queue_timeout)}s: {reason}. No upstream request was made."
        return self._fail_local(
            ctx,
            status=429,
            code="queue_timeout",
            message=message,
            retry_after=max(1.0, float(int(math.ceil(queue_timeout)))),
        )

    async def _execute_request(
        self, ctx: _RequestContext, body: dict[str, Any]
    ) -> _Outcome:
        settings = self.state.settings.get_all()
        queue_timeout = float(settings["queue_timeout_seconds"])
        request_timeout = float(settings["request_timeout_seconds"])
        max_retries = int(settings["max_retries"])
        retry_base = float(settings["retry_base_delay_seconds"])
        retry_max = float(settings["retry_max_delay_seconds"])
        retry_after_max_wait = float(settings["retry_after_max_wait_seconds"])
        provider_cooldown = float(settings["provider_cooldown_seconds"])
        request_deadline = ctx.ts + request_timeout
        queue_deadline = ctx.ts + queue_timeout
        ctx.queue_timeout_at = queue_deadline
        stream = ctx.stream
        proxy_kind = "direct"
        proxy_id: int | None = None
        tried_proxies: set[int] = set()
        proxy_failures = 0
        tor_failures = 0
        try:
            quota_outcome = self._check_account_quota(ctx)
            if quota_outcome is not None:
                return quota_outcome
            cooldown_outcome = self._check_cooldown(ctx)
            if cooldown_outcome is not None:
                return cooldown_outcome
            account_cooldown_outcome = self._check_account_cooldown(ctx)
            if account_cooldown_outcome is not None:
                return account_cooldown_outcome
            try:
                await self._admit(ctx, queue_deadline, include_concurrency=True)
            except _QueueTimeout as exc:
                return self._queue_timeout_outcome(ctx, exc.reason, queue_timeout)
            except _ShuttingDown:
                return self._fail_local(
                    ctx,
                    status=503,
                    code="shutting_down",
                    message="Gateway is shutting down; no upstream request was made.",
                    retry_after=1.0,
                )

            attempt_num = 0
            while True:
                attempt_num += 1
                if attempt_num > 1:
                    try:
                        await self._admit(
                            ctx,
                            min(queue_deadline, request_deadline),
                            include_concurrency=False,
                        )
                    except _QueueTimeout as exc:
                        return self._queue_timeout_outcome(ctx, exc.reason, queue_timeout)
                    except _ShuttingDown:
                        return self._fail_local(
                            ctx,
                            status=503,
                            code="shutting_down",
                            message="Gateway is shutting down; no upstream request was made.",
                            retry_after=1.0,
                        )

                try:
                    client, proxy_kind, proxy_id = await self._client_for_attempt(
                        ctx.account, tried_proxies
                    )
                except _ProxyConfigError as exc:
                    return self._fail_local(
                        ctx, status=502, code="proxy_config_error", message=str(exc)
                    )
                except _ProxyPoolProblem as exc:
                    return self._fail_local(
                        ctx, status=exc.status, code=exc.code, message=exc.message
                    )

                try:
                    api_key = self.state.crypto.decrypt(ctx.account["api_key_encrypted"])
                except Exception:
                    return self._fail_local(
                        ctx,
                        status=502,
                        code="key_decryption_failed",
                        message=(
                            "Stored API key could not be decrypted with the current master key. "
                            "Re-enter the API key in Accounts."
                        ),
                    )

                payload = self._build_payload(body, ctx.upstream_model, stream)
                headers = {
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                    "Accept": "text/event-stream" if stream else "application/json",
                }
                attempt_ts = time.time()
                cur = self.state.db.execute(
                    "INSERT INTO upstream_attempts(request_id, ts, provider, account_id, attempt, status, duration_ms) "
                    "VALUES(?, ?, ?, ?, ?, 0, 0)",
                    (
                        ctx.request_id,
                        attempt_ts,
                        ctx.provider,
                        ctx.account_id,
                        attempt_num,
                    ),
                )
                attempt_id = int(cur.lastrowid)
                ctx.attempts += 1
                ctx.pending_attempt_id = attempt_id
                ctx.pending_attempt_ts = attempt_ts
                stream_cm = None
                resp: httpx.Response | None = None
                timeout = httpx.Timeout(
                    request_timeout,
                    connect=min(
                        TOR_CONNECT_TIMEOUT
                        if proxy_kind == "tor"
                        else 4.0 if proxy_kind == "pool" else 10.0,
                        request_timeout,
                    ),
                    read=request_timeout,
                    write=request_timeout,
                    pool=request_timeout,
                )
                try:
                    url = ctx.base_url.rstrip("/") + "/chat/completions"
                    if stream:
                        stream_cm = client.stream(
                            "POST", url, headers=headers, json=payload, timeout=timeout
                        )
                        resp = await stream_cm.__aenter__()
                        if resp.status_code >= 400 or resp.status_code < 200:
                            await resp.aread()
                    else:
                        resp = await client.post(
                            url, headers=headers, json=payload, timeout=timeout
                        )
                except httpx.TimeoutException as exc:
                    if proxy_kind == "pool" and isinstance(exc, httpx.ConnectTimeout):
                        finalized, out, proxy_failures = self._handle_pool_failure(
                            ctx,
                            attempt_id,
                            attempt_ts,
                            proxy_id,
                            "proxy connect timeout",
                            request_deadline,
                            proxy_failures,
                        )
                        if not finalized:
                            continue
                        return out
                    if proxy_kind == "tor" and isinstance(exc, httpx.ConnectTimeout):
                        finalized, out, tor_failures = self._handle_tor_failure(
                            ctx,
                            attempt_id,
                            attempt_ts,
                            timed_out=True,
                            request_deadline=request_deadline,
                            tor_failures=tor_failures,
                        )
                        if not finalized:
                            continue
                        return out
                    duration_ms = self._finish_attempt(
                        attempt_id, ts=attempt_ts, status=0, error="upstream timeout"
                    )
                    ctx.pending_attempt_id = None
                    ctx.pending_attempt_ts = 0.0
                    message = (
                        f"Upstream provider timed out after {self._fmt_seconds(request_timeout)}s."
                    )
                    ctx.last_status = 0
                    ctx.last_error = message
                    self._record_provider_failure(
                        ctx, status=0, error=message, latency_ms=duration_ms, touch_account=True
                    )
                    self._finalize_request(
                        ctx, status=504, ok=False, error=message, error_code="upstream_timeout"
                    )
                    return self._outcome_from_context(
                        ctx, ok=False, status=504, error=message, error_code="upstream_timeout"
                    )
                except (httpx.ProxyError, httpx.RequestError):
                    if proxy_kind == "pool":
                        finalized, out, proxy_failures = self._handle_pool_failure(
                            ctx,
                            attempt_id,
                            attempt_ts,
                            proxy_id,
                            "proxy connection failed",
                            request_deadline,
                            proxy_failures,
                        )
                        if not finalized:
                            continue
                        return out
                    if proxy_kind == "tor":
                        finalized, out, tor_failures = self._handle_tor_failure(
                            ctx,
                            attempt_id,
                            attempt_ts,
                            timed_out=False,
                            request_deadline=request_deadline,
                            tor_failures=tor_failures,
                        )
                        if not finalized:
                            continue
                        return out
                    if proxy_kind == "manual":
                        attempt_error = "proxy connection failed"
                        message = "Proxy connection failed. Check the proxy URL and server in Accounts."
                        error_code = "proxy_unreachable"
                    else:
                        attempt_error = "upstream unreachable"
                        message = "Upstream provider is unreachable."
                        error_code = "upstream_unreachable"
                    duration_ms = self._finish_attempt(
                        attempt_id, ts=attempt_ts, status=0, error=attempt_error
                    )
                    ctx.pending_attempt_id = None
                    ctx.pending_attempt_ts = 0.0
                    ctx.last_status = 0
                    ctx.last_error = message
                    self._record_provider_failure(
                        ctx, status=0, error=message, latency_ms=duration_ms, touch_account=True
                    )
                    self._finalize_request(
                        ctx, status=502, ok=False, error=message, error_code=error_code
                    )
                    return self._outcome_from_context(
                        ctx, ok=False, status=502, error=message, error_code=error_code
                    )
                except asyncio.CancelledError:
                    self._finish_attempt(
                        attempt_id,
                        ts=attempt_ts,
                        status=0,
                        error="client disconnected",
                    )
                    ctx.pending_attempt_id = None
                    ctx.pending_attempt_ts = 0.0
                    if stream_cm is not None:
                        with contextlib.suppress(Exception):
                            await stream_cm.__aexit__(None, None, None)
                    raise
                except Exception:
                    logger.warning("Upstream call failed with %s", "internal_error")
                    duration_ms = self._finish_attempt(
                        attempt_id, ts=attempt_ts, status=0, error="upstream request failed"
                    )
                    ctx.pending_attempt_id = None
                    ctx.pending_attempt_ts = 0.0
                    if stream_cm is not None:
                        with contextlib.suppress(Exception):
                            await stream_cm.__aexit__(None, None, None)
                    message = "Upstream request failed."
                    self._record_provider_failure(
                        ctx, status=0, error=message, latency_ms=duration_ms, touch_account=True
                    )
                    self._finalize_request(
                        ctx, status=502, ok=False, error=message, error_code="upstream_error"
                    )
                    return self._outcome_from_context(
                        ctx, ok=False, status=502, error=message, error_code="upstream_error"
                    )

                assert resp is not None
                if proxy_kind == "pool":
                    self._record_pool_success(proxy_id)
                status = int(resp.status_code)
                captured_headers = self._capture_rate_headers(resp.headers)
                header_arg = captured_headers or None

                if 200 <= status < 300:
                    duration_ms = self._finish_attempt(
                        attempt_id, ts=attempt_ts, status=status, error=None
                    )
                    ctx.pending_attempt_id = None
                    ctx.pending_attempt_ts = 0.0
                    ctx.last_status = status
                    if stream:
                        ctx.handed_off = True
                        now = time.time()
                        return _Outcome(
                            ok=True,
                            status=200,
                            latency_ms=max(0.0, (now - ctx.ts) * 1000.0),
                            model=ctx.model,
                            upstream_model=ctx.upstream_model,
                            attempts=ctx.attempts,
                            request_id=ctx.request_id,
                            account_id=ctx.account_id,
                            account_name=ctx.account_name,
                            provider=ctx.provider,
                            stream_ctx=stream_cm,
                            stream_response=resp,
                        )
                    raw = resp.content
                    data: Any = None
                    try:
                        data = json.loads(raw.decode("utf-8")) if raw else None
                    except Exception:
                        data = None
                    if not isinstance(data, dict):
                        message = "Upstream provider returned a malformed JSON response."
                        self._record_provider_failure(
                            ctx,
                            status=status,
                            error=message,
                            latency_ms=duration_ms,
                            headers=header_arg,
                            touch_account=True,
                        )
                        self._finalize_request(
                            ctx,
                            status=502,
                            ok=False,
                            error=message,
                            error_code="upstream_invalid_response",
                        )
                        return self._outcome_from_context(
                            ctx,
                            ok=False,
                            status=502,
                            error=message,
                            error_code="upstream_invalid_response",
                        )
                    prompt_tokens, completion_tokens = self._extract_usage(data)
                    content = self._extract_content(data)
                    self._record_provider_success(
                        ctx, status=status, latency_ms=duration_ms, headers=header_arg
                    )
                    self._finalize_request(
                        ctx,
                        status=200,
                        ok=True,
                        input_tokens=prompt_tokens,
                        output_tokens=completion_tokens,
                    )
                    return self._outcome_from_context(
                        ctx,
                        ok=True,
                        status=200,
                        content=content,
                        prompt_tokens=prompt_tokens,
                        completion_tokens=completion_tokens,
                        upstream_json=data,
                    )

                error_text = self._extract_upstream_error(resp, api_key)
                if stream_cm is not None:
                    with contextlib.suppress(Exception):
                        await stream_cm.__aexit__(None, None, None)
                    stream_cm = None
                retry_after = self._parse_retry_after(resp.headers.get("retry-after"))
                attempt_error = (
                    f"HTTP {status}: {error_text}"
                    if not error_text.startswith("Provider returned HTTP")
                    else f"HTTP {status}"
                )
                duration_ms = self._finish_attempt(
                    attempt_id,
                    ts=attempt_ts,
                    status=status,
                    retry_after=retry_after,
                    error=attempt_error,
                )
                ctx.pending_attempt_id = None
                ctx.pending_attempt_ts = 0.0
                ctx.last_status = status

                if status in (429, 503):
                    ctx.last_error = error_text
                    self._record_provider_failure(
                        ctx,
                        status=status,
                        error=attempt_error,
                        latency_ms=duration_ms,
                        headers=header_arg,
                        touch_account=False,
                    )
                    now = time.time()
                    retryable = attempt_num <= max_retries
                    delay: float | None = None
                    if status == 429:
                        # A rate-limited request waits for the full provider
                        # cooldown, then retries inside the same request.
                        candidate = max(float(retry_after or 0.0), provider_cooldown)
                        if retryable and now + candidate <= request_deadline:
                            delay = candidate
                    elif retryable:
                        if retry_after is not None:
                            if (
                                retry_after <= retry_after_max_wait
                                and now + retry_after <= request_deadline
                            ):
                                delay = retry_after
                        else:
                            candidate = min(
                                retry_max, retry_base * (2 ** (attempt_num - 1))
                            )
                            if now + candidate <= request_deadline:
                                delay = candidate
                    if delay is not None:
                        reason = (
                            f"HTTP {status} from provider; retrying in "
                            f"{self._fmt_seconds(delay)}s"
                        )
                        self._set_cooldown(
                            ctx.provider, now + delay, status, reason, account_id=ctx.account_id
                        )
                        logger.info(
                            "Provider %s returned HTTP %s on attempt %s/%s; retrying in %.2fs",
                            ctx.provider,
                            status,
                            attempt_num,
                            max_retries + 1,
                            delay,
                        )
                        if delay > 0:
                            await asyncio.sleep(delay)
                        continue

                    cooldown_secs = max(float(retry_after or 0.0), provider_cooldown)
                    until = time.time() + cooldown_secs
                    remaining_secs = max(1, int(math.ceil(max(0.0, until - time.time()))))
                    reason = (
                        f"HTTP {status} from provider; cooling down for {remaining_secs}s"
                    )
                    if retry_after is not None:
                        retry_part = (
                            f"Upstream Retry-After was {self._fmt_seconds(retry_after)}s. "
                        )
                    else:
                        retry_part = ""
                    if ctx.attempts > 1:
                        final_code = (
                            "rate_limit_after_retries"
                            if status == 429
                            else "service_unavailable_after_retries"
                        )
                    else:
                        final_code = (
                            "provider_rate_limited" if status == 429 else "provider_unavailable"
                        )
                    attempt_word = "attempt" if ctx.attempts == 1 else "attempts"
                    message = (
                        f"Provider {ctx.provider} returned HTTP {status} after {ctx.attempts} "
                        f"{attempt_word}. {retry_part}Provider is cooling down for "
                        f"{remaining_secs}s. No other account was tried."
                    )
                    message = redact_text(
                        message, extra_secrets=(api_key,), limit=MAX_ERROR_MESSAGE_CHARS
                    )
                    ctx.last_error = message
                    ctx.last_error_code = final_code
                    self._set_cooldown(
                        ctx.provider, until, status, reason, account_id=ctx.account_id
                    )
                    self._record_provider_failure(
                        ctx,
                        status=status,
                        error=message,
                        latency_ms=max(0.0, (time.time() - ctx.ts) * 1000.0),
                        headers=header_arg,
                        rate_limited=True,
                        touch_account=True,
                        cooldown_until=until,
                    )
                    self._finalize_request(
                        ctx,
                        status=status,
                        ok=False,
                        error=message,
                        error_code=final_code,
                    )
                    return self._outcome_from_context(
                        ctx,
                        ok=False,
                        status=status,
                        error=message,
                        error_code=final_code,
                        retry_after=max(float(cooldown_secs), float(retry_after or 0.0)),
                    )

                if status in (401, 403):
                    message = (
                        f"Upstream provider rejected the API key (HTTP {status}). "
                        "Update the API key in Accounts."
                    )
                    ctx.last_error = message
                    ctx.last_error_code = "upstream_auth_failed"
                    self._record_provider_failure(
                        ctx,
                        status=status,
                        error=message,
                        latency_ms=duration_ms,
                        headers=header_arg,
                        touch_account=True,
                    )
                    self._finalize_request(
                        ctx, status=502, ok=False, error=message, error_code="upstream_auth_failed"
                    )
                    return self._outcome_from_context(
                        ctx,
                        ok=False,
                        status=502,
                        error=message,
                        error_code="upstream_auth_failed",
                    )

                if 400 <= status < 500:
                    if error_text and not error_text.startswith("Provider returned HTTP"):
                        message = redact_text(
                            error_text, extra_secrets=(api_key,), limit=MAX_ERROR_MESSAGE_CHARS
                        )
                    else:
                        message = f"Provider returned HTTP {status}."
                    code = f"upstream_{status}"
                    ctx.last_error = message
                    ctx.last_error_code = code
                    self._record_provider_failure(
                        ctx,
                        status=status,
                        error=message,
                        latency_ms=duration_ms,
                        headers=header_arg,
                        touch_account=True,
                    )
                    self._finalize_request(
                        ctx, status=status, ok=False, error=message, error_code=code
                    )
                    return self._outcome_from_context(
                        ctx, ok=False, status=status, error=message, error_code=code
                    )

                if error_text and not error_text.startswith("Provider returned HTTP"):
                    message = f"Provider returned HTTP {status}: {error_text}"
                else:
                    message = f"Provider returned HTTP {status}."
                message = redact_text(
                    message, extra_secrets=(api_key,), limit=MAX_ERROR_MESSAGE_CHARS
                )
                ctx.last_error = message
                ctx.last_error_code = "upstream_error"
                self._record_provider_failure(
                    ctx,
                    status=status,
                    error=message,
                    latency_ms=duration_ms,
                    headers=header_arg,
                    touch_account=True,
                )
                self._finalize_request(
                    ctx, status=502, ok=False, error=message, error_code="upstream_error"
                )
                return self._outcome_from_context(
                    ctx, ok=False, status=502, error=message, error_code="upstream_error"
                )
        except asyncio.CancelledError:
            if ctx.pending_attempt_id is not None:
                self._finish_attempt(
                    ctx.pending_attempt_id,
                    ts=ctx.pending_attempt_ts or ctx.ts,
                    status=0,
                    error="client disconnected",
                )
                ctx.pending_attempt_id = None
                ctx.pending_attempt_ts = 0.0
            self._finalize_request(
                ctx,
                status=499,
                ok=False,
                error="Client disconnected before the response completed.",
                error_code="client_disconnected",
                client_disconnected=True,
            )
            raise
        except Exception as exc:
            logger.warning("Gateway request failed with %s", type(exc).__name__)
            if ctx.pending_attempt_id is not None:
                self._finish_attempt(
                    ctx.pending_attempt_id,
                    ts=ctx.pending_attempt_ts or ctx.ts,
                    status=0,
                    error="internal error",
                )
                ctx.pending_attempt_id = None
                ctx.pending_attempt_ts = 0.0
            message = "Internal gateway error."
            self._finalize_request(
                ctx, status=500, ok=False, error=message, error_code="internal_error"
            )
            return self._outcome_from_context(
                ctx, ok=False, status=500, error=message, error_code="internal_error"
            )
        finally:
            if ctx.active and not ctx.handed_off:
                try:
                    await asyncio.shield(self._release_active(ctx))
                except asyncio.CancelledError:
                    pass

    # ------------------------------------------------------------------
    # Streaming relay
    # ------------------------------------------------------------------
    @classmethod
    def _apply_sse_payload(
        cls, payload: str, done: bool, prompt_tokens: int, completion_tokens: int
    ) -> tuple[bool, int, int]:
        text = payload.strip()
        if not text:
            return done, prompt_tokens, completion_tokens
        if text == "[DONE]":
            return True, prompt_tokens, completion_tokens
        try:
            data = json.loads(text)
        except (ValueError, TypeError):
            return done, prompt_tokens, completion_tokens
        if isinstance(data, dict):
            usage = data.get("usage")
            if isinstance(usage, dict):
                p, c = cls._extract_usage({"usage": usage})
                if p or c:
                    prompt_tokens = p
                    completion_tokens = c
                elif "prompt_tokens" in usage or "completion_tokens" in usage or "input_tokens" in usage or "output_tokens" in usage:
                    prompt_tokens = p
                    completion_tokens = c
        return done, prompt_tokens, completion_tokens

    async def _stream_relay(self, ctx: _RequestContext, outcome: _Outcome) -> AsyncIterator[bytes]:
        resp: httpx.Response = outcome.stream_response
        cm = outcome.stream_ctx
        done = False
        prompt_tokens = 0
        completion_tokens = 0
        buffer = ""
        captured_headers = self._capture_rate_headers(resp.headers)
        header_arg = captured_headers or None
        upstream_status = int(resp.status_code)
        stream_started = time.time()
        try:
            try:
                async for chunk in resp.aiter_bytes():
                    if not chunk:
                        continue
                    buffer += chunk.decode("utf-8", errors="replace")
                    while "\n" in buffer:
                        line, buffer = buffer.split("\n", 1)
                        line = line.rstrip("\r")
                        if line.startswith("data:"):
                            payload = line[5:]
                            if payload.startswith(" "):
                                payload = payload[1:]
                            done, prompt_tokens, completion_tokens = self._apply_sse_payload(
                                payload, done, prompt_tokens, completion_tokens
                            )
                    yield chunk
                if buffer.strip():
                    line = buffer.strip()
                    if line.startswith("data:"):
                        payload = line[5:]
                        if payload.startswith(" "):
                            payload = payload[1:]
                        done, prompt_tokens, completion_tokens = self._apply_sse_payload(
                            payload, done, prompt_tokens, completion_tokens
                        )
                stream_latency_ms = max(0.0, (time.time() - stream_started) * 1000.0)
                if done:
                    self._record_provider_success(
                        ctx,
                        status=upstream_status,
                        latency_ms=stream_latency_ms,
                        headers=header_arg,
                    )
                    self._finalize_request(
                        ctx,
                        status=200,
                        ok=True,
                        input_tokens=prompt_tokens,
                        output_tokens=completion_tokens,
                    )
                    outcome.ok = True
                    outcome.status = 200
                    outcome.prompt_tokens = prompt_tokens
                    outcome.completion_tokens = completion_tokens
                else:
                    message = "Upstream stream ended before [DONE] (incomplete response)."
                    self._record_provider_failure(
                        ctx,
                        status=502,
                        error=message,
                        latency_ms=stream_latency_ms,
                        headers=header_arg,
                        touch_account=True,
                    )
                    self._finalize_request(
                        ctx,
                        status=502,
                        ok=False,
                        error=message,
                        error_code="stream_incomplete",
                        input_tokens=prompt_tokens,
                        output_tokens=completion_tokens,
                    )
                    outcome.ok = False
                    outcome.status = 502
                    outcome.error = message
                    outcome.error_code = "stream_incomplete"
            except asyncio.CancelledError:
                self._finalize_request(
                    ctx,
                    status=499,
                    ok=False,
                    error="Client disconnected while streaming.",
                    error_code="client_disconnected",
                    client_disconnected=True,
                )
                raise
            except GeneratorExit:
                self._finalize_request(
                    ctx,
                    status=499,
                    ok=False,
                    error="Client disconnected while streaming.",
                    error_code="client_disconnected",
                    client_disconnected=True,
                )
                raise
            except Exception as exc:
                logger.warning("Streaming relay failed with %s", type(exc).__name__)
                message = "Upstream stream failed unexpectedly."
                self._record_provider_failure(
                    ctx,
                    status=502,
                    error=message,
                    latency_ms=max(0.0, (time.time() - stream_started) * 1000.0),
                    headers=header_arg,
                    touch_account=True,
                )
                self._finalize_request(
                    ctx,
                    status=502,
                    ok=False,
                    error=message,
                    error_code="upstream_error",
                )
                outcome.ok = False
                outcome.status = 502
                outcome.error = message
                outcome.error_code = "upstream_error"
            finally:
                if not ctx.finished:
                    self._finalize_request(
                        ctx,
                        status=499,
                        ok=False,
                        error="Client disconnected while streaming.",
                        error_code="client_disconnected",
                        client_disconnected=True,
                    )
        finally:
            try:
                if cm is not None:
                    with contextlib.suppress(Exception):
                        await cm.__aexit__(None, None, None)
            finally:
                try:
                    try:
                        await asyncio.shield(self._release_active(ctx))
                    except asyncio.CancelledError:
                        pass
                finally:
                    ctx.handed_off = False

    def _build_streaming_response(self, ctx: _RequestContext, outcome: _Outcome) -> Response:
        headers = {
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        }
        return StreamingResponse(
            self._stream_relay(ctx, outcome),
            media_type="text/event-stream",
            headers=headers,
        )

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------
    async def handle_chat(
        self, body: Any, kind: str = "gateway", client: str = ""
    ) -> Response:
        try:
            model, stream = self._validate_chat_body(body)
        except _ValidationError as exc:
            return self._error_response(exc.status, exc.message, exc.code)

        try:
            account, upstream_model = self._select_account(model)
        except _ValidationError as exc:
            return self._error_response(exc.status, exc.message, exc.code)
        if account is None:
            return self._error_response(
                503,
                "No active account is configured. Enable and activate an account in the dashboard.",
                "no_active_account",
                retry_after=1.0,
            )
        assert upstream_model is not None

        now = time.time()
        request_id = self._insert_pending_request(
            now, kind, model, upstream_model, account, client=client
        )
        body_copy = dict(body)
        ctx = _RequestContext(
            request_id=request_id,
            ts=now,
            kind=kind,
            model=model,
            upstream_model=upstream_model,
            account=account,
            account_id=int(account["id"]),
            account_name=str(account["name"]),
            provider=str(account["provider"]),
            base_url=str(account["base_url"]),
            stream=stream,
            body=body_copy,
            client=client,
        )
        outcome = await self._execute_request(ctx, body_copy)
        if outcome.stream_response is not None and outcome.ok:
            try:
                return self._build_streaming_response(ctx, outcome)
            except Exception:
                logger.warning("Failed to construct streaming response")
                ctx.handed_off = False
                with contextlib.suppress(Exception):
                    await outcome.stream_ctx.__aexit__(None, None, None)
                self._finalize_request(
                    ctx, status=500, ok=False, error="Internal gateway error.", error_code="internal_error"
                )
                try:
                    await asyncio.shield(self._release_active(ctx))
                except asyncio.CancelledError:
                    pass
                return self._error_response(500, "Internal gateway error.", "internal_error")
        if outcome.ok:
            return JSONResponse(
                content=outcome.upstream_json if isinstance(outcome.upstream_json, dict) else {},
                status_code=200,
            )
        return self._error_response(
            outcome.status,
            outcome.error or "Gateway request failed.",
            outcome.error_code or "gateway_error",
            retry_after=outcome.retry_after,
        )

    @staticmethod
    def _empty_result(
        *,
        status: int,
        error: str,
        error_code: str,
        model: str = "",
        account_id: int | None = None,
        account_name: str = "",
        provider: str = "",
    ) -> dict[str, Any]:
        return {
            "ok": False,
            "status": int(status),
            "latency_ms": 0.0,
            "model": model,
            "upstream_model": "",
            "content": "",
            "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
            "error": error,
            "error_code": error_code,
            "attempts": 0,
            "request_id": None,
            "account_id": account_id,
            "account_name": account_name,
            "provider": provider,
        }

    async def collect_chat(
        self, body: Any, kind: str, account_id: int | None = None
    ) -> dict[str, Any]:
        try:
            model, _stream = self._validate_chat_body(body)
        except _ValidationError as exc:
            return self._empty_result(
                status=exc.status,
                error=exc.message,
                error_code=exc.code,
            )
        account: dict[str, Any] | None
        if account_id is not None:
            account = self._account_by_id(int(account_id))
            if account is None:
                return self._empty_result(
                    status=404,
                    error="Account not found",
                    error_code="account_not_found",
                    model=model,
                    account_id=None,
                )
            upstream_model = str(account["model"])
        else:
            try:
                account, upstream_model = self._select_account(model)
            except _ValidationError as exc:
                return self._empty_result(
                    status=exc.status,
                    error=exc.message,
                    error_code=exc.code,
                    model=model,
                )
            if account is None:
                return self._empty_result(
                    status=503,
                    error="No active account is configured. Enable and activate an account in the dashboard.",
                    error_code="no_active_account",
                    model=model,
                )
            assert upstream_model is not None
        body_copy = dict(body)
        body_copy["stream"] = False
        body_copy.pop("stream_options", None)
        now = time.time()
        request_id = self._insert_pending_request(
            now, kind, model, upstream_model, account, client=kind
        )
        ctx = _RequestContext(
            request_id=request_id,
            ts=now,
            kind=kind,
            model=model,
            upstream_model=upstream_model,
            account=account,
            account_id=int(account["id"]),
            account_name=str(account["name"]),
            provider=str(account["provider"]),
            base_url=str(account["base_url"]),
            stream=False,
            body=body_copy,
            client=kind,
        )
        outcome = await self._execute_request(ctx, body_copy)
        return outcome.to_dict()

    async def test_account(self, account_id: int) -> dict[str, Any]:
        account = self._account_by_id(int(account_id))
        if account is None:
            return self._empty_result(
                status=404,
                error="Account not found",
                error_code="account_not_found",
                account_id=None,
            )
        body = {
            "model": MODEL_ALIAS,
            "messages": [{"role": "user", "content": "Reply with OK."}],
            "max_tokens": 8,
            "temperature": 0,
            "stream": False,
        }
        return await self.collect_chat(body, "test", account_id=int(account_id))

    async def hermes_test(self) -> dict[str, Any]:
        body = {
            "model": MODEL_ALIAS,
            "messages": [{"role": "user", "content": "Reply with OK."}],
            "max_tokens": 16,
            "temperature": 0,
            "stream": False,
        }
        return await self.collect_chat(body, "hermes_test")

    async def run_health_check(self) -> dict[str, Any] | None:
        try:
            if not self._active_accounts():
                return None
            body = {
                "model": MODEL_ALIAS,
                "messages": [{"role": "user", "content": "ping"}],
                "max_tokens": 1,
                "temperature": 0,
                "stream": False,
            }
            return await self.collect_chat(body, "health")
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Health check failed with %s", type(exc).__name__)
            return self._empty_result(
                status=500,
                error="Health check failed.",
                error_code="health_check_failed",
            )

    # ------------------------------------------------------------------
    # Health-check scheduler
    # ------------------------------------------------------------------
    async def _health_scheduler_loop(self) -> None:
        while not self._stopping:
            self._health_event.clear()
            try:
                raw = self.state.settings.get_all().get("health_check_interval_seconds", 0)
                interval = int(raw or 0)
            except Exception:
                interval = 0
            if interval <= 0:
                try:
                    await self._health_event.wait()
                except asyncio.CancelledError:
                    raise
                continue
            try:
                await asyncio.wait_for(self._health_event.wait(), timeout=float(interval))
                continue
            except asyncio.TimeoutError:
                pass
            except asyncio.CancelledError:
                raise
            if self._stopping:
                break
            try:
                if self._active_accounts():
                    await self.run_health_check()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("Health scheduler iteration failed with %s", type(exc).__name__)
