"""Retry/backoff, provider cooldown, upstream error mapping, account selection skips bad accounts."""
from __future__ import annotations

import time

import pytest

from conftest import (
    SECOND_UPSTREAM_BASE,
    SECOND_UPSTREAM_KEY,
    UPSTREAM_BASE,
    UPSTREAM_KEY,
    SequenceHandler,
    assert_openai_error,
    assert_retry_after,
    error_response,
    ok_chat_response,
)

RATE_LIMIT_GIVEUP_CODES = {"rate_limit_after_retries", "provider_rate_limited"}
UNAVAILABLE_GIVEUP_CODES = {
    "service_unavailable_after_retries",
    "provider_unavailable",
}


def _completed_rows(env, expected: int = 1):
    env.wait_until(
        lambda: env.count("requests", "status > 0") >= expected,
        message=f"expected {expected} completed request row(s)",
    )
    return env.request_rows("status > 0", order="id")


def _provider_row(env, provider: str = "TokenRouter"):
    return env.db.query_one(
        "SELECT * FROM provider_state WHERE provider = ?", (provider,)
    )


def _account_row(env, account_id: int):
    return env.db.query_one("SELECT * FROM accounts WHERE id = ?", (account_id,))


def _assert_cooldown_cleared(env, provider: str = "TokenRouter"):
    row = _provider_row(env, provider)
    assert (row["cooldown_until"] or 0) <= time.time() + 0.001
    assert not row["cooldown_reason"]
    cooldowns = env.state.gateway.status_snapshot().get("cooldowns", {})
    assert float(cooldowns.get(provider, 0) or 0) <= 0


# ---------------------------------------------------------------------------
# Successful retries
# ---------------------------------------------------------------------------


def test_429_waits_cooldown_and_retries_same_request(env):
    env.add_active_account("Cooldown Retry")
    env.transport.handler = SequenceHandler(
        [
            error_response(429, "rate limited"),
            ok_chat_response(content="after cooldown", prompt_tokens=2, completion_tokens=1),
        ]
    )

    started = time.monotonic()
    resp = env.chat()
    elapsed = time.monotonic() - started
    assert resp.status_code == 200, resp.text
    assert resp.json()["choices"][0]["message"]["content"] == "after cooldown"
    assert env.transport.call_count == 2
    assert elapsed >= 0.9, f"expected cooldown wait (1s), got {elapsed:.3f}s"
    row = _completed_rows(env)[0]
    assert row["status"] == 200 and row["ok"] == 1 and row["attempts"] == 2
    assert [a["status"] for a in env.attempt_rows()] == [429, 200]
    _assert_cooldown_cleared(env)


def test_429_retry_after_longer_than_cooldown_waits_and_retries(env):
    env.set_settings({"request_timeout_seconds": 8.0})
    env.add_active_account("Long Retry-After Retry")
    env.transport.handler = SequenceHandler(
        [
            error_response(429, "rate limited", headers={"Retry-After": "2"}),
            ok_chat_response(content="after header wait"),
        ]
    )

    started = time.monotonic()
    resp = env.chat()
    elapsed = time.monotonic() - started
    assert resp.status_code == 200, resp.text
    assert env.transport.call_count == 2
    assert elapsed >= 1.9, f"expected Retry-After wait (2s), got {elapsed:.3f}s"
    _assert_cooldown_cleared(env)


def test_429_sequence_retries_then_succeeds_and_clears_cooldown(env):
    acct = env.add_active_account("Retry 429")
    env.transport.handler = SequenceHandler(
        [
            error_response(429, "slow down"),
            error_response(429, "slow down"),
            ok_chat_response(content="recovered", prompt_tokens=3, completion_tokens=2),
        ]
    )

    resp = env.chat()
    assert resp.status_code == 200, resp.text
    assert resp.json()["choices"][0]["message"]["content"] == "recovered"
    assert env.transport.call_count == 3

    row = _completed_rows(env)[0]
    assert row["status"] == 200
    assert row["ok"] == 1
    assert row["attempts"] == 3
    assert row["error"] is None
    assert row["error_code"] is None
    assert row["input_tokens"] == 3
    assert row["output_tokens"] == 2
    assert env.pending_requests() == 0

    attempts = env.attempt_rows(order="id")
    assert [a["status"] for a in attempts] == [429, 429, 200]
    assert [a["attempt"] for a in attempts] == [1, 2, 3]
    assert all(a["request_id"] == row["id"] for a in attempts)
    assert all(a["finished_at"] is not None for a in attempts)

    _assert_cooldown_cleared(env)
    prov = _provider_row(env)
    assert prov["last_status"] == 200
    assert prov["last_success_at"] is not None
    acct_row = _account_row(env, acct["id"])
    assert acct_row["connection_status"] == "connected"
    assert acct_row["last_status"] == 200
    assert acct_row["last_success_at"] is not None
    snapshot = env.state.gateway.status_snapshot()
    assert snapshot["active_requests"] == 0
    assert snapshot["queued_requests"] == 0


def test_503_sequence_retries_then_succeeds(env):
    env.add_active_account("Retry 503")
    env.transport.handler = SequenceHandler(
        [error_response(503, "unavailable"), ok_chat_response(prompt_tokens=4, completion_tokens=1)]
    )

    resp = env.chat()
    assert resp.status_code == 200, resp.text
    assert env.transport.call_count == 2
    row = _completed_rows(env)[0]
    assert row["status"] == 200
    assert row["ok"] == 1
    assert row["attempts"] == 2
    assert [a["status"] for a in env.attempt_rows()] == [503, 200]
    _assert_cooldown_cleared(env)
    assert _provider_row(env)["last_status"] == 200


def test_429_small_float_retry_after_is_honoured_then_succeeds(env):
    env.add_active_account("Short Retry-After")
    env.transport.handler = SequenceHandler(
        [
            error_response(429, "wait a moment", headers={"Retry-After": "0.05"}),
            ok_chat_response(),
        ]
    )
    started = time.monotonic()
    resp = env.chat()
    elapsed = time.monotonic() - started
    assert resp.status_code == 200, resp.text
    assert env.transport.call_count == 2
    assert elapsed >= 0.04, f"expected Retry-After delay >= 0.05s, got {elapsed:.3f}s"
    row = _completed_rows(env)[0]
    assert row["status"] == 200 and row["attempts"] == 2
    assert [a["status"] for a in env.attempt_rows()] == [429, 200]
    _assert_cooldown_cleared(env)


# ---------------------------------------------------------------------------
# Exhausted 429 / 503 and cooldown enforcement
# ---------------------------------------------------------------------------


def test_429_exhausted_without_retry_after_sets_cooldown_and_blocks_next(env):
    acct = env.add_active_account("Exhaust 429")
    env.transport.handler = lambda rec: error_response(429, "rate limited")

    resp = env.chat()
    err = assert_openai_error(resp, status=429, code=RATE_LIMIT_GIVEUP_CODES)
    retry_after = assert_retry_after(resp, minimum=1)
    assert retry_after <= 5
    msg = err["message"].lower()
    assert "attempt" in msg and "3" in msg, f"message should state attempts: {err['message']!r}"
    assert "other account" in msg, f"message should say no other account tried: {err['message']!r}"
    assert any(word in msg for word in ("cooldown", "cooling down", "retry-after", "retry after")), (
        f"message should mention cooldown/Retry-After: {err['message']!r}"
    )
    assert UPSTREAM_KEY not in resp.text and env.gateway_key not in resp.text

    assert env.transport.call_count == 3
    attempts = env.attempt_rows()
    assert [a["status"] for a in attempts] == [429, 429, 429]
    assert [a["attempt"] for a in attempts] == [1, 2, 3]

    rows = _completed_rows(env)
    row = rows[0]
    assert row["status"] == 429
    assert row["ok"] == 0
    assert row["attempts"] == 3
    assert row["error_code"] == err["code"]
    assert row["error"]
    assert row["finished_at"] is not None
    assert env.pending_requests() == 0

    now = time.time()
    prov = _provider_row(env)
    assert prov["cooldown_until"] > now
    assert prov["cooldown_until"] <= now + 3.0
    assert prov["cooldown_reason"]
    assert prov["last_status"] == 429
    assert prov["last_error"]

    acct_row = _account_row(env, acct["id"])
    assert acct_row["connection_status"] == "rate_limited"
    assert acct_row["last_status"] == 429
    assert acct_row["last_error"]
    assert acct_row["last_error_at"] is not None
    assert acct_row["last_latency_ms"] is not None
    snapshot = env.state.gateway.status_snapshot()
    assert snapshot["cooldowns"].get("TokenRouter", 0) > 0
    assert snapshot["active_requests"] == 0 and snapshot["queued_requests"] == 0

    # Immediate next request is blocked locally with no upstream call.
    acct_before = _account_row(env, acct["id"])
    prov_before = _provider_row(env)
    calls_before = env.transport.call_count
    resp2 = env.chat()
    err2 = assert_openai_error(resp2, status=429, code="provider_cooldown")
    assert_retry_after(resp2, minimum=1)
    msg2 = err2["message"]
    assert "TokenRouter" in msg2
    assert "cooling down" in msg2.lower()
    assert "not retrying on another account" in msg2.lower()
    assert "429" in msg2
    assert env.transport.call_count == calls_before, "cooldown block must not call upstream"

    acct_after = _account_row(env, acct["id"])
    prov_after = _provider_row(env)
    assert acct_after["last_status"] == acct_before["last_status"]
    assert acct_after["last_error"] == acct_before["last_error"]
    assert acct_after["last_error_at"] == acct_before["last_error_at"]
    assert acct_after["last_latency_ms"] == acct_before["last_latency_ms"]
    assert acct_after["connection_status"] == acct_before["connection_status"]
    assert prov_after["last_attempt_at"] == prov_before["last_attempt_at"]
    assert prov_after["cooldown_until"] == prov_before["cooldown_until"]

    rows = _completed_rows(env, expected=2)
    local = rows[1]
    assert local["status"] == 429
    assert local["ok"] == 0
    assert local["attempts"] == 0
    assert local["error_code"] == "provider_cooldown"
    assert env.count("upstream_attempts") == 3


def test_429_retry_after_60_is_not_retried_and_locally_blocks_next(env):
    acct = env.add_active_account("Long Retry-After")
    env.transport.handler = lambda rec: error_response(
        429, "rate limited", headers={"Retry-After": "60"}
    )

    started = time.monotonic()
    resp = env.chat()
    elapsed = time.monotonic() - started
    err = assert_openai_error(resp, status=429, code=RATE_LIMIT_GIVEUP_CODES)
    retry_after = assert_retry_after(resp, minimum=60)
    assert retry_after <= 61
    assert elapsed < 5.0, "must not sleep for Retry-After=60 inside the request"
    assert env.transport.call_count == 1, "Retry-After above max wait must not be retried"
    row = _completed_rows(env)[0]
    assert row["status"] == 429 and row["ok"] == 0 and row["attempts"] == 1
    assert [a["status"] for a in env.attempt_rows()] == [429]
    assert "other account" in err["message"].lower()

    now = time.time()
    prov = _provider_row(env)
    assert prov["cooldown_until"] >= now + 55
    assert prov["cooldown_until"] <= now + 65
    assert _account_row(env, acct["id"])["connection_status"] == "rate_limited"

    resp2 = env.chat()
    err2 = assert_openai_error(resp2, status=429, code="provider_cooldown")
    assert_retry_after(resp2, minimum=50)
    assert "cooling down" in err2["message"].lower()
    assert "not retrying on another account" in err2["message"].lower()
    assert env.transport.call_count == 1


def test_503_exhausted_sets_cooldown_and_blocks_next_with_503(env):
    acct = env.add_active_account("Exhaust 503")
    env.transport.handler = lambda rec: error_response(503, "overloaded")

    resp = env.chat()
    err = assert_openai_error(resp, status=503, code=UNAVAILABLE_GIVEUP_CODES)
    assert_retry_after(resp, minimum=1)
    msg = err["message"].lower()
    assert "attempt" in msg and "3" in msg
    assert "other account" in msg
    assert any(word in msg for word in ("cooldown", "cooling down", "retry-after", "retry after")), (
        f"message should mention cooldown/Retry-After: {err['message']!r}"
    )
    assert env.transport.call_count == 3
    assert [a["status"] for a in env.attempt_rows()] == [503, 503, 503]

    row = _completed_rows(env)[0]
    assert row["status"] == 503
    assert row["ok"] == 0
    assert row["attempts"] == 3
    assert row["error_code"] == err["code"]
    assert row["error"]

    prov = _provider_row(env)
    assert prov["cooldown_until"] > time.time()
    assert prov["cooldown_reason"]
    assert prov["last_status"] == 503
    acct_row = _account_row(env, acct["id"])
    assert acct_row["connection_status"] == "rate_limited"
    assert acct_row["last_status"] == 503
    assert env.state.gateway.status_snapshot()["cooldowns"].get("TokenRouter", 0) > 0

    resp2 = env.chat()
    err2 = assert_openai_error(resp2, status=503, code="provider_cooldown")
    assert_retry_after(resp2, minimum=1)
    assert "cooling down" in err2["message"].lower()
    assert "not retrying on another account" in err2["message"].lower()
    assert "503" in err2["message"]
    assert env.transport.call_count == 3
    local = _completed_rows(env, expected=2)[1]
    assert local["status"] == 503
    assert local["attempts"] == 0
    assert local["error_code"] == "provider_cooldown"
    assert local["ok"] == 0


def test_max_retries_zero_allows_only_one_attempt(env):
    env.set_settings({"max_retries": 0})
    env.add_active_account("No Retries")
    env.transport.handler = lambda rec: error_response(429, "limited")
    resp = env.chat()
    assert_openai_error(resp, status=429, code=RATE_LIMIT_GIVEUP_CODES)
    assert env.transport.call_count == 1
    row = _completed_rows(env)[0]
    assert row["attempts"] == 1
    assert len(env.attempt_rows()) == 1


# ---------------------------------------------------------------------------
# Non-retryable upstream failures
# ---------------------------------------------------------------------------


def test_500_is_not_retried_and_maps_to_502_upstream_error(env):
    acct = env.add_active_account("Upstream 500")
    env.transport.handler = lambda rec: error_response(500, "internal provider error")

    resp = env.chat()
    err = assert_openai_error(resp, status=502, code="upstream_error")
    assert env.transport.call_count == 1
    assert [a["status"] for a in env.attempt_rows()] == [500]
    row = _completed_rows(env)[0]
    assert row["status"] == 502
    assert row["ok"] == 0
    assert row["attempts"] == 1
    assert row["error_code"] == "upstream_error"
    assert row["error"]
    assert UPSTREAM_KEY not in resp.text and env.gateway_key not in resp.text
    assert _account_row(env, acct["id"])["connection_status"] == "error"
    prov = _provider_row(env)
    assert prov["last_status"] == 500
    assert prov["cooldown_until"] <= time.time()


@pytest.mark.parametrize("upstream_status", [401, 403])
def test_upstream_auth_errors_map_to_502_without_leaking_keys(env, upstream_status):
    secret_key = "sk-upstream-auth-leak-test-9876543210"
    env.add_active_account("Auth Fail", api_key=secret_key)

    def handler(rec):
        return error_response(
            upstream_status,
            f"Invalid API key provided: {secret_key} (Authorization: Bearer {secret_key})",
        )

    env.transport.handler = handler
    resp = env.chat()
    err = assert_openai_error(resp, status=502, code="upstream_auth_failed")
    assert "account" in err["message"].lower()
    assert secret_key not in resp.text
    assert env.gateway_key not in resp.text
    assert "Bearer " not in err["message"]
    assert env.transport.call_count == 1
    row = _completed_rows(env)[0]
    assert row["status"] == 502
    assert row["ok"] == 0
    assert row["attempts"] == 1
    assert row["error_code"] == "upstream_auth_failed"
    assert secret_key not in (row["error"] or "")
    assert [a["status"] for a in env.attempt_rows()] == [upstream_status]
    acct = env.get_accounts()[0]
    assert acct["connection_status"] == "error"
    assert _provider_row(env)["cooldown_until"] <= time.time()


def test_upstream_400_is_propagated_with_sanitized_message(env):
    env.add_active_account("Upstream 400")

    def handler(rec):
        return error_response(
            400,
            f"Bad request: invalid parameter foo. Key={UPSTREAM_KEY} "
            "Authorization: Bearer sk-another-secret-token",
        )

    env.transport.handler = handler
    resp = env.chat()
    err = assert_openai_error(resp, status=400, code="upstream_400")
    assert "Bad request" in err["message"]
    assert UPSTREAM_KEY not in resp.text
    assert "sk-another-secret-token" not in resp.text
    assert "sk-another-secret-token" not in err["message"]
    assert UPSTREAM_KEY not in err["message"]
    assert "[REDACTED]" in err["message"]
    assert env.gateway_key not in resp.text
    assert env.transport.call_count == 1
    row = _completed_rows(env)[0]
    assert row["status"] == 400
    assert row["ok"] == 0
    assert row["attempts"] == 1
    assert row["error_code"] == "upstream_400"
    assert [a["status"] for a in env.attempt_rows()] == [400]
    assert env.get_accounts()[0]["connection_status"] == "error"


# ---------------------------------------------------------------------------
# No mid-request failover; round-robin picks the next account per request
# ---------------------------------------------------------------------------


def test_no_switch_mid_request_and_next_request_uses_next_account(env):
    a = env.add_active_account(
        "Account A", provider="ProviderA", base_url=UPSTREAM_BASE, api_key=UPSTREAM_KEY
    )
    b = env.add_account(
        "Account B",
        provider="ProviderB",
        base_url=SECOND_UPSTREAM_BASE,
        api_key=SECOND_UPSTREAM_KEY,
    )
    assert a["is_active"] is True
    assert b["is_active"] is True

    def handler(rec):
        if rec.origin == "http://127.0.0.1:9001":
            return error_response(429, "A is rate limited")
        if rec.origin == "http://127.0.0.1:9002":
            return ok_chat_response(content="served by B")
        return error_response(500, f"unexpected origin {rec.origin}")

    env.transport.handler = handler

    resp = env.chat()
    assert_openai_error(resp, status=429, code=RATE_LIMIT_GIVEUP_CODES)
    assert "other account" in resp.json()["error"]["message"].lower()
    # Every attempt for this request went to A; B was never tried mid-request.
    assert env.transport.call_count == 3
    assert all(r.origin == "http://127.0.0.1:9001" for r in env.transport.requests)
    assert env.transport.requests[0].authorization == f"Bearer {UPSTREAM_KEY}"
    assert env.db.scalar("SELECT is_active FROM accounts WHERE id = ?", (a["id"],)) == 1
    assert env.db.scalar("SELECT is_active FROM accounts WHERE id = ?", (b["id"],)) == 1
    assert _account_row(env, b["id"])["last_status"] is None
    assert _account_row(env, b["id"])["last_success_at"] is None
    assert _provider_row(env, "ProviderB")["cooldown_until"] in (0, None)
    assert _provider_row(env, "ProviderA")["cooldown_until"] > time.time()

    # The next request rotates to B and succeeds despite A's cooldown.
    resp2 = env.chat()
    assert resp2.status_code == 200, resp2.text
    assert resp2.json()["choices"][0]["message"]["content"] == "served by B"
    assert env.transport.call_count == 4
    assert env.transport.requests[-1].origin == "http://127.0.0.1:9002"
    assert env.transport.requests[-1].authorization == f"Bearer {SECOND_UPSTREAM_KEY}"
    rows = _completed_rows(env, expected=2)
    assert rows[-1]["account_id"] == b["id"]
    assert rows[-1]["account_name"] == "Account B"
    assert rows[-1]["status"] == 200
    assert _account_row(env, a["id"])["connection_status"] == "rate_limited"
    assert _account_row(env, b["id"])["connection_status"] == "connected"


def test_select_account_skips_bad_accounts_only_during_cooldown(env):
    a = env.add_active_account(
        "Account A", provider="ProviderA", base_url=UPSTREAM_BASE, api_key=UPSTREAM_KEY
    )
    b = env.add_account(
        "Account B", provider="ProviderB", base_url=SECOND_UPSTREAM_BASE, api_key=SECOND_UPSTREAM_KEY
    )
    future = time.time() + 60

    # An errored account is skipped while its cooldown is active.
    env.db.execute(
        "UPDATE accounts SET connection_status = 'error', cooldown_until = ? WHERE id = ?",
        (future, a["id"]),
    )
    account, model = env.state.gateway._select_account()
    assert account is not None
    assert account["id"] == b["id"]

    # A rate-limited account is also skipped while its cooldown is active.
    env.db.execute(
        "UPDATE accounts SET connection_status = 'connected', cooldown_until = 0 WHERE id = ?",
        (a["id"],),
    )
    env.db.execute(
        "UPDATE accounts SET connection_status = 'rate_limited', cooldown_until = ? WHERE id = ?",
        (future, b["id"]),
    )
    account, model = env.state.gateway._select_account()
    assert account is not None
    assert account["id"] == a["id"]

    # After the cooldown ends, the bad account is eligible for a retry again.
    env.db.execute(
        "UPDATE accounts SET cooldown_until = ? WHERE id = ?",
        (time.time() - 1, b["id"]),
    )
    account, model = env.state.gateway._select_account()
    assert account is not None
    assert account["id"] == b["id"]


def test_cooldown_is_scoped_per_account_when_provider_has_multiple_accounts(env):
    shared_a = env.add_active_account(
        "Shared A", provider="SharedProvider", base_url=UPSTREAM_BASE, api_key=UPSTREAM_KEY
    )
    shared_d = env.add_account(
        "Shared D",
        provider="SharedProvider",
        base_url="http://127.0.0.1:9003/v1",
        api_key="sk-shared-d-key",
    )
    other = env.add_account(
        "Other Provider",
        provider="OtherProvider",
        base_url=SECOND_UPSTREAM_BASE,
        api_key=SECOND_UPSTREAM_KEY,
    )

    def handler(rec):
        if rec.origin == "http://127.0.0.1:9001":
            return error_response(429, "shared provider limited")
        if rec.origin == "http://127.0.0.1:9003":
            return ok_chat_response(content="shared D served")
        if rec.origin == "http://127.0.0.1:9002":
            return ok_chat_response(content="other provider ok")
        return error_response(500, "unexpected")

    env.transport.handler = handler

    resp = env.chat()
    assert_openai_error(resp, status=429, code=RATE_LIMIT_GIVEUP_CODES)
    assert env.transport.call_count == 3
    assert all(r.origin == "http://127.0.0.1:9001" for r in env.transport.requests)
    # The limited account is cooling down; the provider is not blocked as a whole.
    scope = f"SharedProvider (account {shared_a['id']})"
    assert env.state.gateway.status_snapshot()["cooldowns"].get(scope, 0) > 0
    assert _provider_row(env, "SharedProvider")["cooldown_until"] <= time.time()

    # The next request skips the cooling account and uses the other account
    # with the same provider label. No upstream call goes to the cooling one.
    resp2 = env.chat()
    assert resp2.status_code == 200, resp2.text
    assert resp2.json()["choices"][0]["message"]["content"] == "shared D served"
    assert env.transport.call_count == 4
    assert env.transport.requests[-1].origin == "http://127.0.0.1:9003"
    assert _account_row(env, shared_a["id"])["connection_status"] == "rate_limited"
    assert _account_row(env, shared_d["id"])["connection_status"] == "connected"

    # A provider with a single active account keeps the provider-wide cooldown.
    resp3 = env.chat()
    assert resp3.status_code == 200, resp3.text
    assert env.transport.requests[-1].origin == "http://127.0.0.1:9002"
    assert _provider_row(env, "OtherProvider")["cooldown_until"] <= time.time()


def test_runtime_reload_ignores_provider_wide_cooldown_for_multiple_accounts(env):
    env.add_active_account(
        "Multi A", provider="MultiProvider", base_url=UPSTREAM_BASE, api_key=UPSTREAM_KEY
    )
    env.add_active_account(
        "Multi B", provider="MultiProvider", base_url=SECOND_UPSTREAM_BASE, api_key=SECOND_UPSTREAM_KEY
    )
    env.db.execute(
        "INSERT INTO provider_state (provider, cooldown_until, cooldown_reason) VALUES (?, ?, ?) "
        "ON CONFLICT(provider) DO UPDATE SET cooldown_until = excluded.cooldown_until, "
        "cooldown_reason = excluded.cooldown_reason",
        ("MultiProvider", time.time() + 60, "HTTP 429"),
    )

    env.state.gateway._load_runtime_state()

    assert "MultiProvider" not in env.state.gateway.status_snapshot()["cooldowns"]


def test_rate_limited_account_retries_after_cooldown_and_reconnects(env):
    a = env.add_active_account(
        "Rate A", provider="ProviderA", base_url=UPSTREAM_BASE, api_key=UPSTREAM_KEY
    )
    b = env.add_account(
        "Rate B", provider="ProviderB", base_url=SECOND_UPSTREAM_BASE, api_key=SECOND_UPSTREAM_KEY
    )

    def handler(rec):
        if rec.origin == "http://127.0.0.1:9001":
            return error_response(429, "limited", headers={"Retry-After": "60"})
        return ok_chat_response(content="from B")

    env.transport.handler = handler
    first = env.chat()
    assert_openai_error(first, status=429, code=RATE_LIMIT_GIVEUP_CODES)
    row_a = _account_row(env, a["id"])
    assert row_a["connection_status"] == "rate_limited"
    assert row_a["cooldown_until"] > time.time() + 50
    calls = env.transport.call_count

    # While A cools down, traffic goes to B.
    second = env.chat()
    assert second.status_code == 200, second.text
    assert second.json()["choices"][0]["message"]["content"] == "from B"
    assert env.transport.call_count == calls + 1
    assert env.transport.requests[-1].origin == "http://127.0.0.1:9002"

    # Finish A's cooldown and make the upstream healthy again.
    env.db.execute("UPDATE accounts SET cooldown_until = 0 WHERE id = ?", (a["id"],))
    env.db.execute(
        "UPDATE provider_state SET cooldown_until = 0, cooldown_reason = NULL WHERE provider = ?",
        ("ProviderA",),
    )
    env.state.gateway._cooldowns.clear()
    env.transport.handler = lambda rec: ok_chat_response(
        content="from A" if rec.origin == "http://127.0.0.1:9001" else "from B"
    )

    third = env.chat()
    assert third.status_code == 200, third.text
    assert third.json()["choices"][0]["message"]["content"] == "from A"
    assert env.transport.requests[-1].origin == "http://127.0.0.1:9001"
    recovered = _account_row(env, a["id"])
    assert recovered["connection_status"] == "connected"
    assert (recovered["cooldown_until"] or 0) <= time.time()
    _ = b


def test_errored_account_retries_after_cooldown_and_reconnects(env):
    a = env.add_active_account(
        "Error A", provider="ProviderA", base_url=UPSTREAM_BASE, api_key=UPSTREAM_KEY
    )
    env.add_account(
        "Error B", provider="ProviderB", base_url=SECOND_UPSTREAM_BASE, api_key=SECOND_UPSTREAM_KEY
    )

    def failing(rec):
        if rec.origin == "http://127.0.0.1:9001":
            return error_response(500, "provider failure")
        return ok_chat_response(content="from B")

    env.transport.handler = failing
    first = env.chat()
    assert_openai_error(first, status=502, code="upstream_error")
    row_a = _account_row(env, a["id"])
    assert row_a["connection_status"] == "error"
    assert row_a["cooldown_until"] > time.time()
    calls = env.transport.call_count

    # The errored account is skipped during its cooldown.
    second = env.chat()
    assert second.status_code == 200, second.text
    assert env.transport.call_count == calls + 1
    assert all(rec.origin == "http://127.0.0.1:9002" for rec in env.transport.requests[calls:])

    # After its cooldown, the next round-robin turn retries it and connects it again.
    env.db.execute("UPDATE accounts SET cooldown_until = 0 WHERE id = ?", (a["id"],))
    env.transport.handler = lambda rec: ok_chat_response(
        content="from A" if rec.origin == "http://127.0.0.1:9001" else "from B"
    )
    third = env.chat()
    assert third.status_code == 200, third.text
    assert third.json()["choices"][0]["message"]["content"] == "from A"
    recovered = _account_row(env, a["id"])
    assert recovered["connection_status"] == "connected"
    assert (recovered["cooldown_until"] or 0) <= time.time()


def test_single_errored_account_waits_for_cooldown_before_retrying(env):
    a = env.add_active_account(
        "Solo Error", provider="ProviderA", base_url=UPSTREAM_BASE, api_key=UPSTREAM_KEY
    )
    healthy = {"value": False}
    env.transport.handler = lambda rec: (
        ok_chat_response(content="back online")
        if healthy["value"]
        else error_response(500, "provider failure")
    )

    first = env.chat()
    assert_openai_error(first, status=502, code="upstream_error")
    calls = env.transport.call_count

    # A new request during cooldown is blocked locally; upstream is not called.
    second = env.chat()
    err = assert_openai_error(second, status=429, code="provider_cooldown")
    assert_retry_after(second, minimum=1)
    assert "cooling down" in err["message"].lower()
    assert "retry" in err["message"].lower()
    assert env.transport.call_count == calls

    # After the cooldown ends, the account is retried and returns to connected.
    env.db.execute("UPDATE accounts SET cooldown_until = 0 WHERE id = ?", (a["id"],))
    healthy["value"] = True
    third = env.chat()
    assert third.status_code == 200, third.text
    assert third.json()["choices"][0]["message"]["content"] == "back online"
    assert env.transport.call_count == calls + 1
    recovered = _account_row(env, a["id"])
    assert recovered["connection_status"] == "connected"
    assert (recovered["cooldown_until"] or 0) <= time.time()
