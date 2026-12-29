"""Shared pytest infrastructure for TokenRouter Command Center backend tests.

Scope
-----
These are backend integration tests built on ``fastapi.testclient.TestClient``
with an injected mock upstream HTTP transport (``MockUpstream``). They never
touch the real network, the real user data directory, or real systemd state.

Design notes
------------
* ``TRCC_HOME`` is pointed at a throwaway directory *before* ``backend.app.main``
  is imported, because importing that module creates the module-level ``app``
  (and its default home) as a side effect.
* Every test gets its own app instance created with
  ``create_app(tmp_path / "home", upstream_transport=...)`` so databases,
  encryption keys, cooldown state and rolling windows are fully isolated.
* The ``env`` fixture applies small retry/queue settings through the public
  settings API (bearer auth). Use ``env_factory`` when settings or a custom
  upstream handler are needed before the app is used, or multiple apps must
  share one home directory (restart/persistence tests).
* Mock upstream handlers receive a ``RecordedRequest`` and may be sync or
  async. They return an ``httpx.Response`` (or raise / return an exception
  instance to simulate transport errors).
* All tests are synchronous; concurrency tests use real threads against the
  same ``TestClient`` (which runs the ASGI app on a single event loop).
"""
from __future__ import annotations

import asyncio
import atexit
import contextlib
import inspect
import itertools
import json
import os
import shutil
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator, Sequence
from urllib.parse import urlparse

import httpx
import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

# IMPORTANT: must happen before importing backend.app.main.
_IMPORT_HOME = Path(tempfile.mkdtemp(prefix="trcc-import-home-"))
os.environ["TRCC_HOME"] = str(_IMPORT_HOME)
os.environ.pop("TRCC_GATEWAY_URL", None)
# Keep tests hermetic: the local LLM launch refresh is covered by its own tests.
os.environ["TRCC_LOCAL_LLM_REFRESH_ON_START"] = "0"
atexit.register(shutil.rmtree, _IMPORT_HOME, ignore_errors=True)

# Constants shared across tests.
GATEWAY_MODEL = "deepseek-free"
UPSTREAM_MODEL = "deepseek/deepseek-v4.1-flash-1214-free"
UPSTREAM_BASE = "http://127.0.0.1:9001/v1"
UPSTREAM_KEY = "sk-upstream-test-key-0001"
SECOND_UPSTREAM_BASE = "http://127.0.0.1:9002/v1"
SECOND_UPSTREAM_KEY = "sk-upstream-test-key-0002"
MASK = "••••••••••••"

# Small, fast timings for tests. provider_cooldown_seconds=1.0 is short enough
# not to slow the suite while still always yielding Retry-After >= 1.
DEFAULT_TEST_SETTINGS: dict[str, Any] = {
    "gateway_rpm_limit": 1000,
    "gateway_tpm_limit": 0,
    "gateway_concurrency": 4,
    "request_timeout_seconds": 5.0,
    "queue_timeout_seconds": 0.5,
    "max_retries": 2,
    "retry_base_delay_seconds": 0.01,
    "retry_max_delay_seconds": 0.05,
    "retry_after_max_wait_seconds": 0.2,
    "provider_cooldown_seconds": 1.0,
    "health_check_interval_seconds": 0,
}

SENTINEL = object()


# ---------------------------------------------------------------------------
# Recorded upstream request + mock transport
# ---------------------------------------------------------------------------


@dataclass
class RecordedRequest:
    """A snapshot of one HTTP request sent to the mock upstream."""

    method: str
    url: str
    headers: dict[str, str]
    json: Any
    content: bytes
    ts: float
    number: int = 0  # 1-based global call index on the transport
    timeout: dict[str, Any] | None = None  # httpx request timeout extension

    @property
    def url_obj(self):
        return urlparse(self.url)

    @property
    def host(self) -> str:
        return self.url_obj.hostname or ""

    @property
    def port(self) -> int | None:
        return self.url_obj.port

    @property
    def path(self) -> str:
        return self.url_obj.path

    def header(self, name: str, default: str | None = None) -> str | None:
        return self.headers.get(name.lower(), default)

    @property
    def authorization(self) -> str | None:
        return self.headers.get("authorization")

    @property
    def origin(self) -> str:
        u = self.url_obj
        if u.port is None:
            return f"{u.scheme}://{u.hostname}"
        return f"{u.scheme}://{u.hostname}:{u.port}"


def chat_completion(
    content: str = "Hello from upstream",
    *,
    prompt_tokens: int = 10,
    completion_tokens: int = 5,
    model: str = UPSTREAM_MODEL,
    finish_reason: str = "stop",
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "id": "chatcmpl-mock",
        "object": "chat.completion",
        "created": int(time.time()),
        "model": model,
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": content},
                "finish_reason": finish_reason,
            }
        ],
        "usage": {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": prompt_tokens + completion_tokens,
        },
    }
    if extra:
        payload.update(extra)
    return payload


def ok_chat_response(
    *,
    content: str = "Hello from upstream",
    prompt_tokens: int = 10,
    completion_tokens: int = 5,
    status: int = 200,
    headers: dict[str, str] | None = None,
    model: str = UPSTREAM_MODEL,
    extra: dict[str, Any] | None = None,
) -> httpx.Response:
    return httpx.Response(
        status,
        json=chat_completion(
            content,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            model=model,
            extra=extra,
        ),
        headers=headers,
    )


def error_response(
    status: int,
    message: str = "Upstream error",
    *,
    headers: dict[str, str] | None = None,
    body: Any = None,
    code: str | None = None,
    err_type: str = "upstream_error",
) -> httpx.Response:
    if body is None:
        body = {
            "error": {
                "message": message,
                "type": err_type,
                "param": None,
                "code": code or f"upstream_error_{status}",
            }
        }
    return httpx.Response(status, json=body, headers=headers)


def sse_event(payload: Any) -> bytes:
    if isinstance(payload, bytes):
        return b"data: " + payload + b"\n\n"
    if isinstance(payload, str):
        return f"data: {payload}\n\n".encode("utf-8")
    return b"data: " + json.dumps(payload).encode("utf-8") + b"\n\n"


def sse_body(
    *,
    chunks: Sequence[str] = ("Hel", "lo"),
    prompt_tokens: int = 7,
    completion_tokens: int = 5,
    usage: dict[str, Any] | None = None,
    include_usage: bool = True,
    done: bool = True,
    model: str = UPSTREAM_MODEL,
    role_on_first: bool = True,
) -> bytes:
    parts: list[bytes] = []
    for i, text in enumerate(chunks):
        delta: dict[str, Any] = {}
        if i == 0 and role_on_first:
            delta["role"] = "assistant"
        delta["content"] = text
        chunk = {
            "id": "chatcmpl-stream",
            "object": "chat.completion.chunk",
            "created": int(time.time()),
            "model": model,
            "choices": [{"index": 0, "delta": delta, "finish_reason": None}],
        }
        parts.append(sse_event(chunk))
    if include_usage:
        u = usage or {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": prompt_tokens + completion_tokens,
        }
        parts.append(
            sse_event(
                {
                    "id": "chatcmpl-stream",
                    "object": "chat.completion.chunk",
                    "created": int(time.time()),
                    "model": model,
                    "choices": [],
                    "usage": u,
                }
            )
        )
    if done:
        parts.append(sse_event("[DONE]"))
    return b"".join(parts)


def sse_response(
    body: bytes | None = None,
    *,
    status: int = 200,
    headers: dict[str, str] | None = None,
    **kwargs: Any,
) -> httpx.Response:
    if body is None:
        body = sse_body(**kwargs)
    hdrs = {"content-type": "text/event-stream; charset=utf-8"}
    if headers:
        hdrs.update(headers)
    return httpx.Response(status, content=body, headers=hdrs)


def default_handler(recorded: RecordedRequest) -> httpx.Response:
    return ok_chat_response()


class MockUpstream(httpx.AsyncBaseTransport):
    """In-memory httpx async transport standing in for the provider.

    Tracks every request (URL, headers, JSON body, attempt index, timing) and
    the peak number of in-flight calls. Handlers may be synchronous or async
    and are passed a ``RecordedRequest``.
    """

    def __init__(self, handler: Any = None):
        self.handler = handler if handler is not None else default_handler
        self.requests: list[RecordedRequest] = []
        self.call_count = 0
        self.max_concurrent = 0
        self._active = 0
        self._lock = threading.Lock()

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        body = await request.aread()
        try:
            payload = json.loads(body.decode("utf-8")) if body else None
        except Exception:
            payload = None
        headers = {k.lower(): v for k, v in request.headers.items()}
        timeout_ext = request.extensions.get("timeout")
        if isinstance(timeout_ext, dict):
            timeout_ext = dict(timeout_ext)
        else:
            timeout_ext = None
        with self._lock:
            self.call_count += 1
            recorded = RecordedRequest(
                method=request.method,
                url=str(request.url),
                headers=headers,
                json=payload,
                content=body,
                ts=time.time(),
                number=self.call_count,
                timeout=timeout_ext,
            )
            self.requests.append(recorded)
            self._active += 1
            self.max_concurrent = max(self.max_concurrent, self._active)
        try:
            handler = self.handler
            result = handler(recorded) if callable(handler) else handler
            if inspect.isawaitable(result):
                read_timeout = (
                    timeout_ext.get("read") if isinstance(timeout_ext, dict) else None
                )
                if read_timeout is not None:
                    # httpx delegates timeout enforcement to the transport; a
                    # custom in-memory transport must simulate it so timeout
                    # handling in the gateway is exercised for real.
                    try:
                        result = await asyncio.wait_for(
                            result, timeout=float(read_timeout)
                        )
                    except TimeoutError as exc:
                        raise httpx.ReadTimeout(
                            "simulated upstream read timeout", request=request
                        ) from exc
                else:
                    result = await result
            if isinstance(result, BaseException):
                raise result
            if result is None:
                result = default_handler(recorded)
            if not isinstance(result, httpx.Response):
                raise TypeError(
                    f"MockUpstream handler returned unsupported type: {type(result)!r}"
                )
            return result
        finally:
            with self._lock:
                self._active -= 1

    @property
    def active_concurrent(self) -> int:
        with self._lock:
            return self._active

    def clear(self) -> None:
        with self._lock:
            self.requests.clear()
            self.call_count = 0
            self.max_concurrent = 0


class SequenceHandler:
    """Return responses (or raise exceptions) in order; one per call."""

    def __init__(self, items: Iterable[Any]):
        self.items = list(items)
        self.index = 0
        self._lock = threading.Lock()

    def __call__(self, recorded: RecordedRequest) -> Any:
        with self._lock:
            if self.index >= len(self.items):
                raise AssertionError(
                    f"MockUpstream sequence exhausted after {len(self.items)} calls "
                    f"(unexpected call #{recorded.number} to {recorded.url})"
                )
            item = self.items[self.index]
            self.index += 1
        if callable(item) and not isinstance(item, (httpx.Response, BaseException)):
            item = item(recorded)
        if isinstance(item, BaseException):
            raise item
        return item

    @property
    def remaining(self) -> int:
        with self._lock:
            return len(self.items) - self.index


# ---------------------------------------------------------------------------
# Response assertion helpers
# ---------------------------------------------------------------------------


def assert_openai_error(
    response: httpx.Response,
    *,
    status: int | None = None,
    code: str | Sequence[str] | None = None,
) -> dict[str, Any]:
    """Assert the OpenAI-compatible error envelope and return ``error``."""
    if status is not None:
        assert response.status_code == status, (
            f"expected HTTP {status}, got {response.status_code}: {response.text[:500]}"
        )
    data = response.json()
    assert isinstance(data, dict) and set(data.keys()) == {"error"}, (
        f"unexpected error body shape: {data!r}"
    )
    err = data["error"]
    assert isinstance(err, dict)
    for key in ("message", "type", "param", "code"):
        assert key in err, f"missing {key!r} in OpenAI error: {err!r}"
    assert err["param"] is None
    assert isinstance(err["message"], str) and err["message"].strip()
    assert isinstance(err["type"], str) and err["type"].strip()
    assert isinstance(err["code"], str) and err["code"].strip()
    if code is not None:
        allowed = {code} if isinstance(code, str) else set(code)
        assert err["code"] in allowed, (
            f"expected error code in {sorted(allowed)}, got {err['code']!r} "
            f"(message: {err['message']!r})"
        )
    return err


def assert_retry_after(response: httpx.Response, minimum: int = 0) -> int:
    raw = response.headers.get("retry-after")
    assert raw is not None, f"missing Retry-After header: {dict(response.headers)}"
    try:
        value = int(raw.strip())
    except ValueError:
        raise AssertionError(f"Retry-After is not an integer number of seconds: {raw!r}")
    assert value >= minimum, f"Retry-After {value} < expected minimum {minimum}"
    return value


def assert_json_response(response: httpx.Response, status: int = 200) -> Any:
    assert response.status_code == status, (
        f"expected HTTP {status}, got {response.status_code}: {response.text[:1000]}"
    )
    return response.json()


def set_cookie_headers(response: httpx.Response) -> list[str]:
    return list(response.headers.get_list("set-cookie"))


def find_set_cookie(response: httpx.Response, name: str = "trcc_session") -> str:
    for header in set_cookie_headers(response):
        if header.split("=", 1)[0].strip() == name:
            return header
    raise AssertionError(f"no Set-Cookie for {name!r} in {set_cookie_headers(response)!r}")


# ---------------------------------------------------------------------------
# Database seeding helpers for metrics/history/monitoring tests
# ---------------------------------------------------------------------------


def insert_request(
    db: Any,
    *,
    ts: float,
    finished_at: float | None | object = SENTINEL,
    kind: str = "gateway",
    model: str = GATEWAY_MODEL,
    upstream_model: str = UPSTREAM_MODEL,
    provider: str = "TokenRouter",
    account_id: int | None = None,
    account_name: str = "Seed Account",
    duration_ms: float = 100.0,
    status: int = 200,
    ok: int | bool | None = None,
    input_tokens: int = 10,
    output_tokens: int = 5,
    attempts: int = 1,
    error: str | None = None,
    error_code: str | None = None,
    client_disconnected: int = 0,
) -> int:
    if finished_at is SENTINEL:
        finished_at = None if status == 0 else ts + duration_ms / 1000.0
    if ok is None:
        ok = 1 if 200 <= status < 300 else 0
    cur = db.execute(
        "INSERT INTO requests(ts, finished_at, kind, model, upstream_model, provider, "
        "account_id, account_name, duration_ms, status, ok, input_tokens, output_tokens, "
        "attempts, error, error_code, client_disconnected) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            ts,
            finished_at,
            kind,
            model,
            upstream_model,
            provider,
            account_id,
            account_name,
            duration_ms,
            status,
            int(bool(ok)),
            input_tokens,
            output_tokens,
            attempts,
            error,
            error_code,
            client_disconnected,
        ),
    )
    return int(cur.lastrowid)


def insert_attempt(
    db: Any,
    request_id: int,
    *,
    ts: float,
    finished_at: float | None | object = SENTINEL,
    provider: str = "TokenRouter",
    account_id: int | None = None,
    attempt: int = 1,
    status: int = 200,
    duration_ms: float = 50.0,
    retry_after: float | None = None,
    error: str | None = None,
) -> int:
    if finished_at is SENTINEL:
        finished_at = ts + duration_ms / 1000.0
    cur = db.execute(
        "INSERT INTO upstream_attempts(request_id, ts, finished_at, provider, account_id, "
        "attempt, status, duration_ms, retry_after, error) VALUES(?,?,?,?,?,?,?,?,?,?)",
        (
            request_id,
            ts,
            finished_at,
            provider,
            account_id,
            attempt,
            status,
            duration_ms,
            retry_after,
            error,
        ),
    )
    return int(cur.lastrowid)


# ---------------------------------------------------------------------------
# Test environment wrapper
# ---------------------------------------------------------------------------


@dataclass
class StreamResult:
    status: int
    headers: dict[str, str]
    body: bytes

    @property
    def text(self) -> str:
        return self.body.decode("utf-8", errors="replace")


class TestEnv:
    """Convenience wrapper around one isolated app + TestClient + mock upstream."""

    def __init__(self, home: Path, app: Any, client: Any, transport: MockUpstream):
        self.home = Path(home)
        self.app = app
        self.client = client
        self.transport = transport
        self.state = app.state.trcc
        self.db = self.state.db
        self.paths = self.state.paths
        self.gateway_key: str = self.state.gateway_key
        self.launcher_key: str = self.state.launcher_key

    # --- auth headers / cookies ------------------------------------------
    @property
    def gateway_headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.gateway_key}"}

    @property
    def launcher_headers(self) -> dict[str, str]:
        return {"X-Launcher-Token": self.launcher_key}

    @property
    def csrf_headers(self) -> dict[str, str]:
        return {"X-TRCC-CSRF": "1"}

    def clear_cookies(self) -> None:
        self.client.cookies.clear()

    # --- settings ---------------------------------------------------------
    def apply_default_settings(
        self, overrides: dict[str, Any] | None = None, *, expect: int = 200
    ) -> dict[str, Any]:
        payload = dict(DEFAULT_TEST_SETTINGS)
        if overrides:
            payload.update(overrides)
        resp = self.client.put("/api/settings", json=payload, headers=self.gateway_headers)
        assert resp.status_code == expect, (
            f"failed to apply test settings: {resp.status_code} {resp.text[:500]}"
        )
        return resp.json() if expect == 200 else {}

    def set_settings(self, payload: dict[str, Any], *, expect: int = 200) -> Any:
        resp = self.client.put("/api/settings", json=payload, headers=self.gateway_headers)
        assert resp.status_code == expect, (
            f"PUT /api/settings -> {resp.status_code}: {resp.text[:500]}"
        )
        return resp.json()

    def get_settings(self) -> dict[str, Any]:
        resp = self.client.get("/api/settings", headers=self.gateway_headers)
        assert resp.status_code == 200, resp.text
        return resp.json()

    # --- accounts ---------------------------------------------------------
    def add_account(
        self,
        name: str = "Primary",
        *,
        provider: str = "TokenRouter",
        base_url: str = UPSTREAM_BASE,
        model: str = UPSTREAM_MODEL,
        api_key: str | None = UPSTREAM_KEY,
        **extra: Any,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "name": name,
            "provider": provider,
            "base_url": base_url,
            "model": model,
        }
        if api_key is not None:
            payload["api_key"] = api_key
        payload.update(extra)
        resp = self.client.post(
            "/api/accounts", json=payload, headers=self.gateway_headers
        )
        assert resp.status_code == 201, (
            f"create account failed: {resp.status_code} {resp.text[:500]}"
        )
        return resp.json()

    def add_active_account(self, name: str = "Primary", **kwargs: Any) -> dict[str, Any]:
        acct = self.add_account(name, **kwargs)
        if not acct.get("is_active"):
            resp = self.client.post(
                f"/api/accounts/{acct['id']}/activate",
                headers=self.gateway_headers,
            )
            assert resp.status_code == 200, resp.text
            acct = resp.json()
        assert acct["is_active"] is True
        return acct

    def get_accounts(self) -> list[dict[str, Any]]:
        resp = self.client.get("/api/accounts", headers=self.gateway_headers)
        assert resp.status_code == 200, resp.text
        return resp.json()["accounts"]

    # --- gateway ----------------------------------------------------------
    def chat_body(
        self,
        *,
        model: str = GATEWAY_MODEL,
        messages: list[dict[str, Any]] | None = None,
        stream: bool | None = None,
        **extra: Any,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "model": model,
            "messages": messages or [{"role": "user", "content": "Say hello"}],
        }
        if stream is not None:
            body["stream"] = stream
        body.update(extra)
        return body

    def chat(
        self,
        body: dict[str, Any] | None = None,
        *,
        headers: dict[str, str] | None = None,
        **extra: Any,
    ) -> httpx.Response:
        if body is None:
            body = self.chat_body(**extra)
        return self.client.post(
            "/v1/chat/completions",
            json=body,
            headers=headers if headers is not None else self.gateway_headers,
        )

    def chat_stream(
        self,
        body: dict[str, Any] | None = None,
        *,
        headers: dict[str, str] | None = None,
        **extra: Any,
    ) -> StreamResult:
        if body is None:
            body = self.chat_body(stream=True, **extra)
        with self.client.stream(
            "POST",
            "/v1/chat/completions",
            json=body,
            headers=headers if headers is not None else self.gateway_headers,
        ) as resp:
            raw = b"".join(resp.iter_bytes())
            return StreamResult(
                status=resp.status_code,
                headers={k.lower(): v for k, v in resp.headers.items()},
                body=raw,
            )

    # --- DB / filesystem helpers -----------------------------------------
    def scalar(self, sql: str, params: Sequence[Any] = ()) -> Any:
        return self.db.scalar(sql, params)

    def count(self, table: str, where: str = "", params: Sequence[Any] = ()) -> int:
        sql = f"SELECT COUNT(*) FROM {table}"
        if where:
            sql += f" WHERE {where}"
        return int(self.db.scalar(sql, params, default=0))

    def request_rows(self, where: str = "", params: Sequence[Any] = (), order: str = "id") -> list[dict[str, Any]]:
        sql = "SELECT * FROM requests"
        if where:
            sql += f" WHERE {where}"
        sql += f" ORDER BY {order}"
        return self.db.query_all(sql, params)

    def attempt_rows(self, where: str = "", params: Sequence[Any] = (), order: str = "id") -> list[dict[str, Any]]:
        sql = "SELECT * FROM upstream_attempts"
        if where:
            sql += f" WHERE {where}"
        sql += f" ORDER BY {order}"
        return self.db.query_all(sql, params)

    def pending_requests(self) -> int:
        return self.count("requests", "status = 0 OR finished_at IS NULL")

    def wait_until(
        self,
        predicate: Callable[[], Any],
        *,
        timeout: float = 3.0,
        interval: float = 0.01,
        message: str = "condition not met before timeout",
    ) -> Any:
        deadline = time.monotonic() + timeout
        last_exc: Exception | None = None
        while time.monotonic() < deadline:
            try:
                value = predicate()
            except Exception as exc:  # database may be mid-write
                last_exc = exc
                value = None
            if value:
                return value
            time.sleep(interval)
        if last_exc is not None:
            raise AssertionError(f"{message} (last error: {last_exc!r})")
        raise AssertionError(message)

    def home_files(self) -> list[Path]:
        return sorted(p for p in self.home.rglob("*") if p.is_file())

    def files_containing(self, needle: str | bytes) -> list[Path]:
        data = needle.encode("utf-8") if isinstance(needle, str) else needle
        hits: list[Path] = []
        for path in self.home_files():
            try:
                raw = path.read_bytes()
            except OSError:
                continue
            if data in raw:
                hits.append(path)
        return hits

    def file_contains(self, path: Path | str, needle: str | bytes) -> bool:
        data = needle.encode("utf-8") if isinstance(needle, str) else needle
        return data in Path(path).read_bytes()

    def sqlite_files(self) -> list[Path]:
        files = []
        for suffix in ("", "-wal", "-shm"):
            p = Path(f"{self.paths.database}{suffix}")
            if p.exists():
                files.append(p)
        return files


# ---------------------------------------------------------------------------
# App / environment factories
# ---------------------------------------------------------------------------


def create_test_app(home: Path, transport: httpx.AsyncBaseTransport | None = None):
    """Import backend lazily (after TRCC_HOME is set) and construct an app."""
    from backend.app.main import create_app

    return create_app(home, upstream_transport=transport)


@contextlib.contextmanager
def open_env(
    home: Path,
    *,
    handler: Any = None,
    transport: MockUpstream | None = None,
    apply_default_settings: bool = True,
    settings: dict[str, Any] | None = None,
) -> Iterator[TestEnv]:
    from fastapi.testclient import TestClient

    tr = transport if transport is not None else MockUpstream(handler)
    app = create_test_app(Path(home), transport=tr)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        env = TestEnv(Path(home), app, client, tr)
        if apply_default_settings:
            env.apply_default_settings(settings)
        yield env


# ---------------------------------------------------------------------------
# Pytest fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def env(tmp_path: Path) -> Iterator[TestEnv]:
    """Default isolated app with small fast settings and a mock upstream."""
    with open_env(tmp_path / "home") as test_env:
        yield test_env


@pytest.fixture
def env_factory(tmp_path: Path):
    """Factory for isolated apps with custom settings/handlers or shared homes."""
    counter = itertools.count()

    @contextlib.contextmanager
    def _make(
        *,
        handler: Any = None,
        transport: MockUpstream | None = None,
        settings: dict[str, Any] | None = None,
        apply_default_settings: bool = True,
        home: Path | str | None = None,
    ) -> Iterator[TestEnv]:
        target = Path(home) if home is not None else tmp_path / f"home-{next(counter)}"
        with open_env(
            target,
            handler=handler,
            transport=transport,
            apply_default_settings=apply_default_settings,
            settings=settings,
        ) as test_env:
            yield test_env

    return _make
