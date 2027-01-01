"""FastAPI application factory and entrypoint.

Run from the project root:
    .venv/bin/python -m uvicorn backend.app.main:app --host 127.0.0.1 --port 4000 --no-access-log
"""
from __future__ import annotations

import asyncio
import logging
import os
import secrets
import time
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from .config import (
    APP_NAME,
    APP_VERSION,
    HEARTBEAT_INTERVAL_SECONDS,
    AppPaths,
    gateway_url,
)
from . import network
from .database import Database
from .security import CryptoBox, load_or_create_secret, mask_secret
from .settings import SettingsStore
from .state import AppState

logger = logging.getLogger("trcc.main")

FRONTEND_DIST = Path(__file__).resolve().parents[2] / "frontend" / "dist"

CSP = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; "
    "font-src 'self' data:; "
    "connect-src 'self'; "
    "frame-ancestors 'none'; "
    "base-uri 'self'; "
    "form-action 'self'"
)


class LanAccessMiddleware:
    """Gate non-loopback clients and validate the Host header.

    The service listens on 0.0.0.0 so LAN access can be turned on without a
    restart. Requests from other devices are rejected with 403 until LAN
    access is enabled from Settings on this computer. The flag is held in
    memory only, so LAN access turns off after a service restart.
    """

    def __init__(self, app: ASGIApp, state: AppState):
        self.app = app
        self.state = state

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        client = scope.get("client") or ("", 0)
        client_host = str(client[0] or "")
        headers = {
            key.decode("latin-1").lower(): value.decode("latin-1")
            for key, value in (scope.get("headers") or [])
        }
        host = network.parse_host_header(headers.get("host", ""))
        local_client = network.is_loopback_client(client_host)
        if not local_client and not self.state.lan_access_enabled:
            response = JSONResponse(
                {
                    "detail": (
                        "LAN access is off. Turn it on from Settings on the computer "
                        "that runs TokenRouter Command Center."
                    )
                },
                status_code=403,
            )
            await response(scope, receive, send)
            return
        if local_client:
            allowed = network.loopback_hostnames()
        else:
            allowed = network.allowed_hostnames()
        if host and host not in allowed:
            response = JSONResponse({"detail": "Invalid Host header"}, status_code=400)
            await response(scope, receive, send)
            return
        await self.app(scope, receive, send)


class SecurityHeadersMiddleware:
    """Pure ASGI middleware so streaming responses are never buffered."""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                existing = {k.lower() for k, _ in headers}

                def add(name: str, value: str) -> None:
                    if name.lower().encode("latin-1") not in existing:
                        headers.append((name.lower().encode("latin-1"), value.encode("latin-1")))

                add("X-Content-Type-Options", "nosniff")
                add("X-Frame-Options", "DENY")
                add("Referrer-Policy", "no-referrer")
                add("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
                add("Content-Security-Policy", CSP)
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_with_headers)


def _record_heartbeat(state: AppState) -> None:
    now = time.time()
    state.db.execute("INSERT OR REPLACE INTO heartbeats(ts) VALUES(?)", (now,))
    state.db.execute("DELETE FROM heartbeats WHERE ts < ?", (now - 32 * 86400,))
    state.db.execute("DELETE FROM sessions WHERE expires_at <= ?", (now,))
    state.db.execute("DELETE FROM login_tickets WHERE expires_at <= ?", (now,))


async def _heartbeat_loop(state: AppState) -> None:
    while True:
        await asyncio.sleep(HEARTBEAT_INTERVAL_SECONDS)
        try:
            _record_heartbeat(state)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # pragma: no cover - defensive
            logger.warning("Heartbeat failed: %s", type(exc).__name__)


def _is_gateway_path(path: str) -> bool:
    return path.startswith("/v1") or path.startswith("/local/v1")


def _openai_error(status_code: int, message: str, code: str, err_type: str, headers: dict | None = None) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={"error": {"message": message, "type": err_type, "param": None, "code": code}},
        headers=headers,
    )


def create_app(
    home: str | os.PathLike[str] | None = None,
    upstream_transport: httpx.AsyncBaseTransport | None = None,
) -> FastAPI:
    """Create an isolated application instance backed by ``home``.

    ``upstream_transport`` exists for tests: it lets the suite inject an
    httpx.MockTransport instead of making real provider calls.
    """
    os.umask(0o077)

    paths = AppPaths.resolve(home).ensure()
    db = Database(paths.database)
    crypto = CryptoBox(paths.master_key)
    settings = SettingsStore(db)
    gateway_key = load_or_create_secret(paths.gateway_key, lambda: secrets.token_urlsafe(32), prefix="trcc_")
    launcher_key = load_or_create_secret(paths.launcher_key, lambda: secrets.token_urlsafe(32), prefix="trl_")
    state = AppState(
        paths=paths,
        db=db,
        crypto=crypto,
        settings=settings,
        gateway_key=gateway_key,
        launcher_key=launcher_key,
        gateway_url=gateway_url(),
    )

    # Imported here to keep the module importable while tooling inspects config.
    from .gateway import GatewayEngine
    from .api import router as api_router
    from .device_api import router as device_router
    from .fans import router as fans_router
    from .local_llm import (
        launch_refresh as local_llm_launch_refresh,
        refresh_on_start_enabled,
        router as local_llm_router,
    )
    from .proxy_recheck import recheck_loop
    from .updater import auto_update_loop, router as update_router

    state.gateway = GatewayEngine(state, upstream_transport=upstream_transport)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        await state.gateway.start()
        _record_heartbeat(state)
        state.heartbeat_task = asyncio.create_task(_heartbeat_loop(state), name="trcc-heartbeat")
        state.proxy_recheck_task = asyncio.create_task(recheck_loop(state), name="trcc-proxy-recheck")
        state.auto_update_task = asyncio.create_task(auto_update_loop(state), name="trcc-auto-update")
        if refresh_on_start_enabled():
            state.local_llm_task = asyncio.create_task(
                local_llm_launch_refresh(state), name="trcc-local-llm-refresh"
            )
        try:
            yield
        finally:
            job_task = state.proxy_check_task
            if job_task is not None and not job_task.done():
                job_task.cancel()
                try:
                    await job_task
                except (asyncio.CancelledError, Exception):
                    pass
            task = state.heartbeat_task
            if task is not None:
                task.cancel()
                try:
                    await task
                except (asyncio.CancelledError, Exception):
                    pass
            task = state.proxy_recheck_task
            if task is not None:
                task.cancel()
                try:
                    await task
                except (asyncio.CancelledError, Exception):
                    pass
            task = state.local_llm_task
            if task is not None:
                task.cancel()
                try:
                    await task
                except (asyncio.CancelledError, Exception):
                    pass
            task = state.auto_update_task
            if task is not None:
                task.cancel()
                try:
                    await task
                except (asyncio.CancelledError, Exception):
                    pass
            try:
                await state.gateway.stop()
            finally:
                db.close()

    app = FastAPI(
        title=APP_NAME,
        version=APP_VERSION,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )
    app.state.trcc = state

    # LAN gate + DNS-rebinding protection (see LanAccessMiddleware).
    app.add_middleware(LanAccessMiddleware, state=state)
    app.add_middleware(SecurityHeadersMiddleware)

    @app.exception_handler(StarletteHTTPException)
    async def http_exception_handler(request: Request, exc: StarletteHTTPException):
        headers = dict(getattr(exc, "headers", None) or {})
        if _is_gateway_path(request.url.path):
            status = exc.status_code
            if status == 401:
                err_type, code = "authentication_error", "invalid_api_key"
            elif status == 404:
                err_type, code = "invalid_request_error", "not_found"
            elif status == 429:
                err_type, code = "rate_limit_error", "rate_limited"
            else:
                err_type, code = "invalid_request_error", "http_error"
            return _openai_error(status, str(exc.detail), code, err_type, headers=headers or None)
        return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail}, headers=headers or None)

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(request: Request, exc: RequestValidationError):
        # Deliberately omit submitted input values (they may include secrets).
        errors = [
            {"loc": list(err.get("loc", [])), "msg": err.get("msg", "Invalid value"), "type": err.get("type", "value_error")}
            for err in exc.errors()
        ]
        first = errors[0] if errors else {"msg": "Invalid request"}
        loc = ".".join(str(p) for p in first.get("loc", []) if p not in ("body", "query", "path"))
        message = f"{loc}: {first.get('msg')}" if loc else str(first.get("msg"))
        if _is_gateway_path(request.url.path):
            return _openai_error(400, message, "invalid_request", "invalid_request_error")
        return JSONResponse(status_code=400, content={"detail": message, "errors": errors})

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(request: Request, exc: Exception):
        logger.error("Unhandled %s on %s", type(exc).__name__, request.url.path)
        if _is_gateway_path(request.url.path):
            return _openai_error(500, "Internal gateway error.", "internal_error", "server_error")
        return JSONResponse(status_code=500, content={"detail": "Internal server error"})

    app.include_router(api_router)
    app.include_router(update_router)
    app.include_router(device_router)
    app.include_router(local_llm_router)
    app.include_router(fans_router)

    dist = FRONTEND_DIST
    if (dist / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=str(dist / "assets")), name="assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    async def spa_fallback(full_path: str):
        if (
            full_path == "api"
            or full_path.startswith("api/")
            or full_path == "v1"
            or full_path.startswith("v1/")
            or full_path == "local"
            or full_path.startswith("local/")
        ):
            raise HTTPException(status_code=404, detail="Not found")
        dist_resolved = dist.resolve() if dist.is_dir() else None
        if dist_resolved is not None:
            if full_path:
                candidate = (dist_resolved / full_path).resolve()
                try:
                    candidate.relative_to(dist_resolved)
                except ValueError:
                    raise HTTPException(status_code=404, detail="Not found")
                if candidate.is_file():
                    return FileResponse(candidate)
            index = dist_resolved / "index.html"
            if index.is_file():
                return FileResponse(index, headers={"Cache-Control": "no-store"})
        return JSONResponse(
            {"detail": "Frontend is not built yet. Run 'npm run build' in frontend/."},
            status_code=503,
        )

    return app


app = create_app()
