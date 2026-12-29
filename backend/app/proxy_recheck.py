"""Automatic proxy re-check after cooldown.

A proxy row that fails during requests gets a cooldown (exponential
backoff). Once the cooldown ends, this module probes the proxy again
through the neutral check URL. A passing probe clears the failure marks
and the cooldown, so the proxy joins the rotation again. A failing probe
starts a new cooldown with a longer backoff.
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from .config import proxy_check_timeout, proxy_check_url, proxy_recheck_interval
from .proxy_check import PROXY_CHECK_CONCURRENCY, ProxyCheckTargetUnavailable, _check_target, _probe
from .security import redact_text

logger = logging.getLogger("trcc.proxy_recheck")


def collect_due_rows(state: Any) -> list[dict[str, Any]]:
    """Return enabled pool rows whose cooldown ended but that still carry failure marks."""
    now = time.time()
    return state.db.query_all(
        "SELECT * FROM proxy_pool WHERE enabled = 1 AND cooldown_until <= ? "
        "AND (consecutive_failures > 0 OR last_error IS NOT NULL) ORDER BY id",
        (now,),
    )


def _row_proxy_url(state: Any, row: dict[str, Any]) -> str | None:
    try:
        url = state.crypto.decrypt(bytes(row["url_encrypted"])).strip()
    except Exception:
        return None
    if not url:
        return None
    return url


async def _probe_row(
    state: Any,
    row: dict[str, Any],
    check_url: str,
    timeout: float,
    sem: asyncio.Semaphore,
) -> dict[str, Any]:
    proxy_id = int(row["id"])
    display = str(row.get("display") or "")
    url = _row_proxy_url(state, row)
    if not url:
        return {"id": proxy_id, "display": display, "ok": False, "error": "Stored proxy URL could not be decrypted."}
    async with sem:
        ok, error = await _probe(url, check_url, timeout)
    return {"id": proxy_id, "display": display, "ok": ok, "error": error}


def _apply_result(conn: Any, row: dict[str, Any], ok: bool, error: str | None, now: float) -> None:
    proxy_id = int(row["id"])
    if ok:
        conn.execute(
            "UPDATE proxy_pool SET success_count = success_count + 1, "
            "consecutive_failures = 0, last_error = NULL, cooldown_until = 0, "
            "last_success_at = ?, last_used_at = ? WHERE id = ?",
            (now, now, proxy_id),
        )
        return
    previous = int(row.get("consecutive_failures") or 0)
    cooldown = min(600.0, 15.0 * (2 ** min(previous, 5)))
    clean = redact_text(error or "Proxy re-check failed.", limit=200)
    conn.execute(
        "UPDATE proxy_pool SET failure_count = failure_count + 1, "
        "consecutive_failures = consecutive_failures + 1, last_used_at = ?, "
        "last_failure_at = ?, last_error = ?, cooldown_until = ? WHERE id = ?",
        (now, now, clean, now + cooldown, proxy_id),
    )


async def run_recheck_pass(state: Any) -> dict[str, Any]:
    """Probe every due proxy once and apply the results atomically."""
    rows = collect_due_rows(state)
    if not rows:
        return {"ok": True, "tested": 0, "working": 0, "failed": 0, "results": []}
    check_url = proxy_check_url()
    timeout = proxy_check_timeout()
    await _check_target(check_url, timeout)
    sem = asyncio.Semaphore(PROXY_CHECK_CONCURRENCY)
    results = await asyncio.gather(
        *(_probe_row(state, row, check_url, timeout, sem) for row in rows)
    )
    now = time.time()
    by_id = {int(row["id"]): row for row in rows}
    with state.db.transaction() as conn:
        for item in results:
            row = by_id[int(item["id"])]
            _apply_result(conn, row, bool(item["ok"]), item.get("error"), now)
    working = sum(1 for item in results if item["ok"])
    return {
        "ok": True,
        "tested": len(results),
        "working": working,
        "failed": len(results) - working,
        "results": [
            {
                "id": int(item["id"]),
                "display": str(item.get("display") or ""),
                "ok": bool(item["ok"]),
                "error": item.get("error"),
            }
            for item in results
        ],
    }


async def recheck_loop(state: Any) -> None:
    """Run one pass, then sleep and repeat. Stops on cancellation."""
    while True:
        try:
            await run_recheck_pass(state)
        except asyncio.CancelledError:
            raise
        except ProxyCheckTargetUnavailable:
            pass
        except Exception as exc:
            logger.warning("Proxy re-check pass failed: %s", exc)
        try:
            await asyncio.sleep(proxy_recheck_interval())
        except asyncio.CancelledError:
            raise
