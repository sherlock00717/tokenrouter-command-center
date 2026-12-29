"""Upstream timeout and network-failure handling (no retries)."""
from __future__ import annotations

import asyncio
import time

import httpx
import pytest

from conftest import UPSTREAM_KEY, assert_openai_error, ok_chat_response


def _completed_rows(env, expected: int = 1):
    env.wait_until(
        lambda: env.count("requests", "status > 0") >= expected,
        message=f"expected {expected} completed request row(s)",
    )
    return env.request_rows("status > 0", order="id")


def test_upstream_read_timeout_returns_504_not_retried(env_factory):
    with env_factory(
        settings={
            "request_timeout_seconds": 1.0,
            "queue_timeout_seconds": 2.0,
            "max_retries": 2,
        }
    ) as env:
        acct = env.add_active_account("Slow Upstream", api_key=UPSTREAM_KEY)

        async def slow_handler(rec):
            await asyncio.sleep(2.5)
            return ok_chat_response(content="too late")

        env.transport.handler = slow_handler

        started = time.monotonic()
        resp = env.chat()
        elapsed = time.monotonic() - started

        err = assert_openai_error(resp, status=504, code="upstream_timeout")
        assert UPSTREAM_KEY not in resp.text and env.gateway_key not in resp.text
        assert "timeout" in err["message"].lower() or "timed out" in err["message"].lower()
        assert 0.8 <= elapsed < 2.4, f"expected ~1s timeout, got {elapsed:.3f}s"
        assert env.transport.call_count == 1, "timeouts must not be retried"

        # The per-request httpx timeout follows request_timeout_seconds.
        req = env.transport.requests[0]
        assert req.timeout is not None, "gateway did not pass a timeout to httpx"
        assert req.timeout["read"] == pytest.approx(1.0)
        assert req.timeout["connect"] == pytest.approx(1.0)
        assert req.timeout["write"] == pytest.approx(1.0)
        assert req.timeout["pool"] == pytest.approx(1.0)

        row = _completed_rows(env)[0]
        assert row["status"] == 504
        assert row["ok"] == 0
        assert row["attempts"] == 1
        assert row["error_code"] == "upstream_timeout"
        assert row["error"]
        assert row["finished_at"] is not None
        assert env.pending_requests() == 0

        attempts = env.attempt_rows()
        assert len(attempts) == 1
        assert attempts[0]["request_id"] == row["id"]
        assert attempts[0]["status"] == 0  # network/timeout attempts record status 0
        assert attempts[0]["finished_at"] is not None
        assert attempts[0]["error"]

        acct_row = env.db.query_one(
            "SELECT * FROM accounts WHERE id = ?", (acct["id"],)
        )
        assert acct_row["connection_status"] == "error"
        assert acct_row["last_error"]
        assert acct_row["last_error_at"] is not None
        prov = env.db.query_one(
            "SELECT * FROM provider_state WHERE provider = ?", ("TokenRouter",)
        )
        assert prov["last_error"]
        assert (prov["cooldown_until"] or 0) <= time.time()

        snapshot = env.state.gateway.status_snapshot()
        assert snapshot["active_requests"] == 0
        assert snapshot["queued_requests"] == 0


def test_network_error_returns_502_unreachable_not_retried(env):
    acct = env.add_active_account("Unreachable Upstream", api_key=UPSTREAM_KEY)

    def handler(rec):
        return httpx.ConnectError("simulated connection refused")

    env.transport.handler = handler

    resp = env.chat()
    err = assert_openai_error(resp, status=502, code="upstream_unreachable")
    assert UPSTREAM_KEY not in resp.text and env.gateway_key not in resp.text
    assert "unreachable" in err["message"].lower() or "connect" in err["message"].lower()
    assert env.transport.call_count == 1, "transport errors must not be retried"

    row = _completed_rows(env)[0]
    assert row["status"] == 502
    assert row["ok"] == 0
    assert row["attempts"] == 1
    assert row["error_code"] == "upstream_unreachable"
    assert row["error"]
    assert env.pending_requests() == 0

    attempts = env.attempt_rows()
    assert len(attempts) == 1
    assert attempts[0]["request_id"] == row["id"]
    assert attempts[0]["status"] == 0
    assert attempts[0]["finished_at"] is not None
    assert attempts[0]["error"]

    acct_row = env.db.query_one(
        "SELECT * FROM accounts WHERE id = ?", (acct["id"],)
    )
    assert acct_row["connection_status"] == "error"
    assert acct_row["last_error"]
    prov = env.db.query_one(
        "SELECT * FROM provider_state WHERE provider = ?", ("TokenRouter",)
    )
    assert prov["last_error"]
    assert (prov["cooldown_until"] or 0) <= time.time()

    snapshot = env.state.gateway.status_snapshot()
    assert snapshot["active_requests"] == 0
    assert snapshot["queued_requests"] == 0
