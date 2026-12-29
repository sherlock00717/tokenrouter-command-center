"""Isolated proxy pool probe ("sandbox" test).

No account, gateway request, attempt row, metric, or cooldown is touched here.
The probe sends one plain GET to a neutral check URL through each proxy, updates
the pool row on success, and removes rows that fail. It runs as one background
job in memory; results are applied atomically only if the check URL is reachable
both before and after probing.
"""
from __future__ import annotations

import asyncio
import re
import secrets
import time
from typing import Any

import httpx

from .config import proxy_check_timeout, proxy_check_url
from .security import redact_text

PROXY_CHECK_CONCURRENCY = 24


class ProxyCheckTargetUnavailable(Exception):
    """The check URL is not reachable without a proxy; the pool is unchanged."""


class ProxyCheckAlreadyRunning(Exception):
    """A proxy test job is already running."""


def _safe_error(exc: BaseException) -> str:
    text = str(exc) or type(exc).__name__
    text = re.sub(r"((?:https?|socks5h?)://)[^/@\s]+@", r"\1[REDACTED]@", text)
    return redact_text(text, limit=200) or "Proxy request failed"


async def _probe(proxy_url: str | None, check_url: str, timeout: float) -> tuple[bool, str | None]:
    try:
        kwargs: dict[str, Any] = {
            "follow_redirects": False,
            "trust_env": False,
            "timeout": httpx.Timeout(timeout, connect=min(timeout, 4.0)),
        }
        if proxy_url is not None:
            kwargs["proxy"] = proxy_url
        async with httpx.AsyncClient(**kwargs) as client:
            response = await client.get(check_url)
            if 200 <= response.status_code < 400:
                return True, None
            return False, f"Proxy returned HTTP {response.status_code}"
    except Exception as exc:
        return False, _safe_error(exc)


async def _check_target(check_url: str, timeout: float) -> None:
    ok, error = await _probe(None, check_url, timeout)
    if not ok:
        raise ProxyCheckTargetUnavailable(
            f"Check URL is not reachable without a proxy ({error}). The pool was not changed."
        )


def _new_job(total: int, check_url: str, now: float) -> dict[str, Any]:
    return {
        "ok": True,
        "job_id": secrets.token_urlsafe(8),
        "running": True,
        "total": total,
        "done": 0,
        "working": 0,
        "removed": 0,
        "tested": 0,
        "results": [],
        "check_url": check_url,
        "generated_at": now,
        "started_at": now,
        "finished_at": None,
        "error": None,
    }


def _snapshot(job: dict[str, Any]) -> dict[str, Any]:
    out = dict(job)
    out["results"] = list(job["results"]) if not job["running"] else []
    return out


def get_proxy_check_status(state: Any) -> dict[str, Any] | None:
    job = getattr(state, "proxy_check_job", None)
    return _snapshot(job) if isinstance(job, dict) else None


def start_test_and_clean(state: Any) -> dict[str, Any]:
    """Start one background sandbox probe job and return its status snapshot."""
    existing = getattr(state, "proxy_check_job", None)
    if isinstance(existing, dict) and existing.get("running"):
        raise ProxyCheckAlreadyRunning("A proxy test is already running.")
    now = time.time()
    total = int(state.db.scalar("SELECT COUNT(*) FROM proxy_pool", default=0) or 0)
    check_url = proxy_check_url()
    job = _new_job(total, check_url, now)
    state.proxy_check_job = job
    if total == 0:
        job["running"] = False
        job["finished_at"] = now
        job["generated_at"] = now
        state.proxy_check_task = None
        return _snapshot(job)
    state.proxy_check_task = asyncio.create_task(_run_job(state, job), name="trcc-proxy-check")
    return _snapshot(job)


async def _run_job(state: Any, job: dict[str, Any]) -> None:
    timeout = proxy_check_timeout()
    check_url = str(job["check_url"])
    try:
        rows = state.db.query_all("SELECT * FROM proxy_pool ORDER BY id")
        job["total"] = len(rows)
        await _check_target(check_url, timeout)
        sem = asyncio.Semaphore(PROXY_CHECK_CONCURRENCY)

        async def probe_row(row: dict[str, Any]) -> dict[str, Any]:
            proxy_id = int(row["id"])
            display = str(row.get("display") or "")
            try:
                proxy_url = state.crypto.decrypt(bytes(row["url_encrypted"])).strip()
            except Exception:
                item = {
                    "id": proxy_id,
                    "display": display,
                    "ok": False,
                    "error": "Stored proxy URL could not be decrypted.",
                    "removed": True,
                }
            else:
                if not proxy_url:
                    item = {
                        "id": proxy_id,
                        "display": display,
                        "ok": False,
                        "error": "Stored proxy URL is empty.",
                        "removed": True,
                    }
                else:
                    async with sem:
                        ok, error = await _probe(proxy_url, check_url, timeout)
                    item = {
                        "id": proxy_id,
                        "display": display,
                        "ok": ok,
                        "error": error,
                        "removed": not ok,
                    }
            job["done"] += 1
            if item["ok"]:
                job["working"] += 1
            else:
                job["removed"] += 1
            return item

        results = await asyncio.gather(*(probe_row(row) for row in rows))
        # Safety re-check before deleting rows: a target outage must not wipe the pool.
        await _check_target(check_url, timeout)
        finished = time.time()
        working = sum(1 for item in results if item["ok"])
        removed = sum(1 for item in results if item["removed"])
        with state.db.transaction() as conn:
            for item in results:
                if item["ok"]:
                    conn.execute(
                        "UPDATE proxy_pool SET success_count = success_count + 1, "
                        "consecutive_failures = 0, cooldown_until = 0, "
                        "last_success_at = ?, last_used_at = ?, last_error = NULL "
                        "WHERE id = ?",
                        (finished, finished, item["id"]),
                    )
                else:
                    conn.execute("DELETE FROM proxy_pool WHERE id = ?", (item["id"],))
        job["results"] = results
        job["tested"] = len(results)
        job["working"] = working
        job["removed"] = removed
        job["ok"] = True
    except ProxyCheckTargetUnavailable as exc:
        job["ok"] = False
        job["error"] = str(exc)
        job["results"] = []
        job["tested"] = 0
        job["working"] = 0
        job["removed"] = 0
    except asyncio.CancelledError:
        job["ok"] = False
        job["error"] = "Proxy test was cancelled. The pool was not changed."
        raise
    except Exception as exc:
        job["ok"] = False
        job["error"] = _safe_error(exc) + " The pool was not changed."
        job["results"] = []
        job["tested"] = 0
        job["working"] = 0
        job["removed"] = 0
    finally:
        job["running"] = False
        job["finished_at"] = time.time()
        job["generated_at"] = job["finished_at"]
