"""Quota hard stops (daily/monthly tokens), RPM/TPM admission and queueing."""
from __future__ import annotations

import asyncio
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from conftest import (
    SequenceHandler,
    assert_openai_error,
    assert_retry_after,
    ok_chat_response,
)


def _completed_rows(env, expected: int = 1):
    env.wait_until(
        lambda: env.count("requests", "status > 0") >= expected,
        message=f"expected {expected} completed request row(s)",
    )
    return env.request_rows("status > 0", order="id")


def _assert_no_pending(env) -> None:
    assert env.pending_requests() == 0


def _wait_queue_timeout_header(resp) -> int:
    raw = resp.headers.get("retry-after")
    assert raw is not None, f"429 response should include Retry-After: {dict(resp.headers)}"
    value = int(raw.strip())
    assert value >= 0
    return value


# ---------------------------------------------------------------------------
# Daily / monthly token hard stops
# ---------------------------------------------------------------------------


def test_daily_token_limit_allows_crossing_request_then_blocks(env):
    acct = env.add_active_account("Daily Limit", daily_token_limit=50)
    env.transport.handler = lambda rec: ok_chat_response(
        prompt_tokens=40, completion_tokens=20, content="crossed"
    )

    first = env.chat()
    assert first.status_code == 200, first.text
    assert env.transport.call_count == 1
    row1 = _completed_rows(env)[0]
    assert row1["status"] == 200
    assert row1["input_tokens"] == 40 and row1["output_tokens"] == 20

    second = env.chat()
    err = assert_openai_error(second, status=429, code="account_quota_exhausted")
    retry_after = assert_retry_after(second, minimum=1)
    assert retry_after <= 90000
    msg = err["message"]
    lower = msg.lower()
    assert "daily" in lower
    assert "50" in msg, f"limit should appear in message: {msg!r}"
    assert "60" in msg, f"usage should appear in message: {msg!r}"
    assert "reset" in lower
    assert env.transport.call_count == 1, "hard stop must happen before any upstream call"

    rows = _completed_rows(env, expected=2)
    blocked = rows[1]
    assert blocked["status"] == 429
    assert blocked["ok"] == 0
    assert blocked["attempts"] == 0
    assert blocked["error_code"] == "account_quota_exhausted"
    assert env.count("upstream_attempts") == 1
    _assert_no_pending(env)

    # Local hard stop does not mark the account/provider as failing upstream.
    acct_row = env.db.query_one("SELECT * FROM accounts WHERE id = ?", (acct["id"],))
    assert acct_row["connection_status"] == "connected"
    assert acct_row["last_status"] == 200
    prov = env.db.query_one(
        "SELECT * FROM provider_state WHERE provider = ?", ("TokenRouter",)
    )
    assert prov["last_status"] == 200
    assert (prov["cooldown_until"] or 0) <= time.time()


def test_monthly_token_limit_allows_crossing_request_then_blocks(env):
    acct = env.add_active_account("Monthly Limit", monthly_token_limit=50)
    env.transport.handler = lambda rec: ok_chat_response(
        prompt_tokens=35, completion_tokens=25
    )

    first = env.chat()
    assert first.status_code == 200, first.text
    assert env.transport.call_count == 1

    second = env.chat()
    err = assert_openai_error(second, status=429, code="account_quota_exhausted")
    assert_retry_after(second, minimum=1)
    msg = err["message"]
    lower = msg.lower()
    assert "monthly" in lower
    assert "50" in msg
    assert "60" in msg
    assert "reset" in lower
    assert env.transport.call_count == 1

    blocked = _completed_rows(env, expected=2)[1]
    assert blocked["status"] == 429
    assert blocked["attempts"] == 0
    assert blocked["error_code"] == "account_quota_exhausted"
    _assert_no_pending(env)
    acct_row = env.db.query_one("SELECT * FROM accounts WHERE id = ?", (acct["id"],))
    assert acct_row["connection_status"] == "connected"
    assert acct_row["last_status"] == 200


def test_hard_stop_counts_usage_from_all_request_kinds(env):
    acct = env.add_active_account("All Kinds Quota", daily_token_limit=60)
    env.transport.handler = lambda rec: ok_chat_response(
        prompt_tokens=50, completion_tokens=20
    )

    tested = env.client.post(
        f"/api/accounts/{acct['id']}/test", headers=env.gateway_headers
    )
    assert tested.status_code == 200, tested.text
    assert tested.json()["ok"] is True
    assert env.transport.call_count == 1

    blocked = env.chat()
    err = assert_openai_error(blocked, status=429, code="account_quota_exhausted")
    assert "daily" in err["message"].lower()
    assert "70" in err["message"]
    assert env.transport.call_count == 1, "gateway call must be blocked before upstream"
    rows = _completed_rows(env, expected=2)
    assert [r["kind"] for r in rows] == ["test", "gateway"]
    assert rows[1]["error_code"] == "account_quota_exhausted"
    _assert_no_pending(env)


# ---------------------------------------------------------------------------
# RPM / TPM admission gates
# ---------------------------------------------------------------------------


def test_account_quota_rpm_one_second_request_times_out_in_queue(env):
    env.set_settings({"queue_timeout_seconds": 0.15, "gateway_rpm_limit": 1000})
    acct = env.add_active_account("RPM One", quota_rpm=1)

    first = env.chat()
    assert first.status_code == 200, first.text
    assert env.transport.call_count == 1

    started = time.monotonic()
    second = env.chat()
    elapsed = time.monotonic() - started
    err = assert_openai_error(second, status=429, code="queue_timeout")
    _wait_queue_timeout_header(second)
    lower = err["message"].lower()
    assert "queue" in lower, f"message should explain queue timeout: {err['message']!r}"
    assert "rpm" in lower or "account" in lower
    assert "limit" in lower or "reached" in lower
    assert elapsed >= 0.1, f"should have waited for queue timeout, elapsed={elapsed:.3f}s"
    assert elapsed < 2.0
    assert env.transport.call_count == 1, "queued-out request must not call upstream"

    rows = _completed_rows(env, expected=2)
    blocked = rows[1]
    assert blocked["status"] == 429
    assert blocked["ok"] == 0
    assert blocked["attempts"] == 0
    assert blocked["error_code"] == "queue_timeout"
    assert blocked["account_id"] == acct["id"]
    _assert_no_pending(env)

    acct_row = env.db.query_one("SELECT * FROM accounts WHERE id = ?", (acct["id"],))
    assert acct_row["connection_status"] == "connected"
    assert acct_row["last_status"] == 200
    snapshot = env.state.gateway.status_snapshot()
    assert snapshot["active_requests"] == 0
    assert snapshot["queued_requests"] == 0


def test_gateway_tpm_limit_blocks_until_increased_or_cleared(env):
    env.set_settings(
        {
            "gateway_tpm_limit": 100,
            "gateway_rpm_limit": 1000,
            "queue_timeout_seconds": 0.15,
        }
    )
    env.add_active_account("TPM Limited")
    env.transport.handler = SequenceHandler(
        [
            ok_chat_response(prompt_tokens=80, completion_tokens=40),
            ok_chat_response(prompt_tokens=5, completion_tokens=5),
            ok_chat_response(prompt_tokens=5, completion_tokens=5),
        ]
    )

    first = env.chat()
    assert first.status_code == 200, first.text
    assert env.transport.call_count == 1
    row1 = _completed_rows(env)[0]
    assert row1["input_tokens"] == 80 and row1["output_tokens"] == 40

    # 120 completed tokens in the rolling window >= limit 100 -> wait & time out.
    started = time.monotonic()
    second = env.chat()
    elapsed = time.monotonic() - started
    err = assert_openai_error(second, status=429, code="queue_timeout")
    _wait_queue_timeout_header(second)
    lower = err["message"].lower()
    assert "queue" in lower
    assert "tpm" in lower or "token" in lower
    assert "limit" in lower or "reached" in lower
    assert elapsed >= 0.1
    assert env.transport.call_count == 1
    rows = _completed_rows(env, expected=2)
    assert rows[1]["error_code"] == "queue_timeout"
    assert rows[1]["attempts"] == 0

    # Increasing the limit admits requests again.
    env.set_settings({"gateway_tpm_limit": 1000})
    third = env.chat()
    assert third.status_code == 200, third.text
    assert env.transport.call_count == 2

    # Clearing the limit (0 = unlimited) also admits immediately.
    env.set_settings({"gateway_tpm_limit": 0})
    fourth = env.chat()
    assert fourth.status_code == 200, fourth.text
    assert env.transport.call_count == 3

    rows = _completed_rows(env, expected=4)
    assert [r["status"] for r in rows] == [200, 429, 200, 200]
    _assert_no_pending(env)
    snapshot = env.state.gateway.status_snapshot()
    assert snapshot["active_requests"] == 0
    assert snapshot["queued_requests"] == 0


# ---------------------------------------------------------------------------
# Concurrency + queue
# ---------------------------------------------------------------------------


def test_concurrency_one_serializes_two_requests_and_peaks_at_one(env_factory):
    with env_factory(
        settings={
            "gateway_concurrency": 1,
            "queue_timeout_seconds": 2.0,
            "gateway_rpm_limit": 1000,
        }
    ) as env:
        env.add_active_account("Serialized")

        async def slow_handler(rec):
            await asyncio.sleep(0.3)
            return ok_chat_response(content=f"done-{rec.number}")

        env.transport.handler = slow_handler

        started = time.monotonic()
        with ThreadPoolExecutor(max_workers=2) as pool:
            first_future = pool.submit(env.chat)
            env.wait_until(
                lambda: env.transport.active_concurrent == 1,
                timeout=2.0,
                message="first request never reached upstream",
            )
            second_future = pool.submit(env.chat)
            first = first_future.result(timeout=5)
            second = second_future.result(timeout=5)
        elapsed = time.monotonic() - started

        assert first.status_code == 200, first.text
        assert second.status_code == 200, second.text
        assert env.transport.call_count == 2
        assert env.transport.max_concurrent == 1, (
            f"concurrency limit violated: peak upstream calls "
            f"{env.transport.max_concurrent}"
        )
        assert elapsed >= 0.5, (
            f"two 0.3s requests under concurrency=1 should serialize (~0.6s), got {elapsed:.3f}s"
        )
        contents = {
            first.json()["choices"][0]["message"]["content"],
            second.json()["choices"][0]["message"]["content"],
        }
        assert contents == {"done-1", "done-2"}

        rows = _completed_rows(env, expected=2)
        assert [r["status"] for r in rows] == [200, 200]
        assert [r["ok"] for r in rows] == [1, 1]
        assert all(r["attempts"] == 1 for r in rows)
        _assert_no_pending(env)
        snapshot = env.state.gateway.status_snapshot()
        assert snapshot["active_requests"] == 0
        assert snapshot["queued_requests"] == 0
        state = env.client.get("/api/state", headers=env.gateway_headers).json()
        assert state["queue"] == {"active": 0, "queued": 0, "concurrency_limit": 1}
        assert state["stats"]["total_requests"] == 2
        assert state["stats"]["successful_requests"] == 2
        assert state["stats"]["active_requests"] == 0
        assert state["stats"]["queued_requests"] == 0


def test_queue_timeout_with_slow_upstream_returns_429_and_calls_upstream_once(env_factory):
    with env_factory(
        settings={
            "gateway_concurrency": 1,
            "queue_timeout_seconds": 0.1,
            "gateway_rpm_limit": 1000,
        }
    ) as env:
        env.add_active_account("Queue Timeout")

        async def slow_handler(rec):
            await asyncio.sleep(0.5)
            return ok_chat_response(content="slow-done")

        env.transport.handler = slow_handler

        with ThreadPoolExecutor(max_workers=2) as pool:
            first_future = pool.submit(env.chat)
            env.wait_until(
                lambda: env.transport.active_concurrent == 1,
                timeout=2.0,
                message="first request never reached upstream",
            )
            second_started = time.monotonic()
            second_future = pool.submit(env.chat)
            second = second_future.result(timeout=3)
            second_elapsed = time.monotonic() - second_started
            first = first_future.result(timeout=5)

        assert first.status_code == 200, first.text
        err = assert_openai_error(second, status=429, code="queue_timeout")
        _wait_queue_timeout_header(second)
        lower = err["message"].lower()
        assert "queue" in lower, f"message should explain queue timeout: {err['message']!r}"
        assert (
            "concurrency" in lower or "limit" in lower or "reached" in lower
        ), f"message should explain the limiting constraint: {err['message']!r}"
        assert second_elapsed >= 0.08, (
            f"queued request should have waited ~0.1s, got {second_elapsed:.3f}s"
        )
        assert second_elapsed < 0.45

        assert env.transport.call_count == 1, "timed-out queued request must not reach upstream"
        assert env.transport.max_concurrent == 1

        rows = _completed_rows(env, expected=2)
        by_status = {r["status"]: r for r in rows}
        assert set(by_status) == {200, 429}
        assert by_status[429]["ok"] == 0
        assert by_status[429]["attempts"] == 0
        assert by_status[429]["error_code"] == "queue_timeout"
        assert by_status[200]["ok"] == 1
        assert by_status[200]["attempts"] == 1
        _assert_no_pending(env)
        snapshot = env.state.gateway.status_snapshot()
        assert snapshot["active_requests"] == 0
        assert snapshot["queued_requests"] == 0
