"""Monitoring endpoint: configured/published/observed limits, history, cooldowns."""
from __future__ import annotations

import asyncio
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from conftest import (
    GATEWAY_MODEL,
    SECOND_UPSTREAM_BASE,
    SECOND_UPSTREAM_KEY,
    UPSTREAM_BASE,
    UPSTREAM_KEY,
    UPSTREAM_MODEL,
    error_response,
    insert_attempt,
    insert_request,
    ok_chat_response,
)

PROVIDER_KEYS = {
    "provider",
    "status",
    "cooldown_until",
    "cooldown_remaining_seconds",
    "last_success_at",
    "last_failure_at",
    "last_status",
    "last_error",
    "last_latency_ms",
    "avg_latency_ms",
    "current_rpm",
    "current_tpm",
    "observed_max_rpm",
    "observed_max_tpm",
    "enabled_accounts",
    "total_accounts",
    "provider_published",
    "provider_reported_headers",
    "status_counts",
    "status_history",
    "recent_errors",
}

ACCOUNT_KEYS = {
    "id",
    "name",
    "provider",
    "enabled",
    "is_active",
    "connection_status",
    "last_success_at",
    "last_error",
    "last_error_at",
    "last_status",
    "last_latency_ms",
    "configured",
    "provider_published",
    "observed",
    "hard_stop",
    "provider_cooldown_remaining_seconds",
}

OBSERVED_KEYS = {
    "current_rpm",
    "current_tpm",
    "observed_max_rpm",
    "observed_max_tpm",
    "daily_tokens",
    "monthly_tokens",
    "total_tokens",
    "request_count",
    "error_count",
    "attempts",
}

HEALTH_KEYS = {
    "interval_seconds",
    "enabled",
    "scope",
    "last_run_at",
    "last_status",
    "last_error",
    "last_success_at",
}


def _monitoring(env) -> dict:
    resp = env.client.get("/api/monitoring", headers=env.gateway_headers)
    assert resp.status_code == 200, resp.text
    return resp.json()


def _assert_published_unset(value) -> None:
    if value is None:
        return
    assert isinstance(value, dict)
    assert value.get("rpm") is None and value.get("tpm") is None, (
        f"expected no provider-published limits, got {value!r}"
    )


# ---------------------------------------------------------------------------
# Structure, configured limits, user-published limits, no estimates
# ---------------------------------------------------------------------------


def test_monitoring_structure_configured_published_and_estimated_limits(env):
    a = env.add_active_account(
        "Mon A",
        provider="TokenRouter",
        base_url=UPSTREAM_BASE,
        model=UPSTREAM_MODEL,
        api_key=UPSTREAM_KEY,
        quota_rpm=10,
        quota_tpm=20000,
        daily_token_limit=100000,
        monthly_token_limit=2000000,
        provider_rpm_limit=60,
        provider_tpm_limit=500000,
        provider_limit_source="user",
    )
    b = env.add_account(
        "Mon B",
        provider="OtherProvider",
        base_url=SECOND_UPSTREAM_BASE,
        model="vendor/m2",
        api_key=SECOND_UPSTREAM_KEY,
    )

    data = _monitoring(env)
    assert set(data.keys()) >= {
        "generated_at",
        "gateway_limits",
        "estimated_limits",
        "limits_policy",
        "providers",
        "accounts",
        "health_checks",
    }
    assert abs(data["generated_at"] - time.time()) < 10
    assert data["estimated_limits"] is None, "limits must never be estimated"
    assert isinstance(data["limits_policy"], (dict, str)) and data["limits_policy"]

    settings = env.get_settings()
    gl = data["gateway_limits"]
    assert isinstance(gl, dict) and gl
    assert set(gl.keys()) <= set(settings.keys())
    for key in (
        "gateway_rpm_limit",
        "gateway_tpm_limit",
        "gateway_concurrency",
        "request_timeout_seconds",
        "queue_timeout_seconds",
        "max_retries",
    ):
        assert gl[key] == settings[key]

    hc = data["health_checks"]
    assert set(hc.keys()) == HEALTH_KEYS
    assert hc["interval_seconds"] == 0
    assert hc["enabled"] is False
    assert hc["scope"] == "active_account"
    assert hc["last_run_at"] is None
    assert hc["last_status"] is None
    assert hc["last_error"] is None
    assert hc["last_success_at"] is None

    providers = {p["provider"]: p for p in data["providers"]}
    assert set(providers.keys()) == {"TokenRouter", "OtherProvider"}

    tr = providers["TokenRouter"]
    assert PROVIDER_KEYS <= set(tr.keys()), PROVIDER_KEYS - set(tr.keys())
    assert tr["status"] in {"available", "degraded", "cooldown", "error", "unknown"}
    assert tr["status"] == "unknown"
    assert tr["cooldown_remaining_seconds"] <= 0
    assert tr["cooldown_until"] in (None, 0, 0.0)
    assert tr["last_success_at"] is None
    assert tr["last_failure_at"] is None
    assert tr["last_status"] is None
    assert tr["last_error"] is None
    assert tr["last_latency_ms"] is None
    assert tr["avg_latency_ms"] == 0
    assert tr["current_rpm"] == 0
    assert tr["current_tpm"] == 0
    assert tr["observed_max_rpm"] == 0
    assert tr["observed_max_tpm"] == 0
    assert tr["enabled_accounts"] == 1
    assert tr["total_accounts"] == 1
    assert tr["provider_published"] == {"rpm": 60, "tpm": 500000, "source": "user"}
    assert tr["provider_reported_headers"] == {}
    assert tr["status_counts"] == []
    assert tr["status_history"] == []
    assert tr["recent_errors"] == []

    other = providers["OtherProvider"]
    assert other["status"] == "unknown"
    assert other["enabled_accounts"] == 1
    assert other["total_accounts"] == 1
    _assert_published_unset(other["provider_published"])
    assert other["provider_reported_headers"] == {}
    assert other["observed_max_rpm"] == 0
    assert other["observed_max_tpm"] == 0

    accounts = {acc["id"]: acc for acc in data["accounts"]}
    assert set(accounts.keys()) == {a["id"], b["id"]}
    ma = accounts[a["id"]]
    assert ACCOUNT_KEYS <= set(ma.keys()), ACCOUNT_KEYS - set(ma.keys())
    assert ma["name"] == "Mon A"
    assert ma["provider"] == "TokenRouter"
    assert ma["enabled"] is True
    assert ma["is_active"] is True
    assert ma["connection_status"] == "unknown"
    assert ma["configured"] == {
        "rpm": 10,
        "tpm": 20000,
        "daily_tokens": 100000,
        "monthly_tokens": 2000000,
    }
    assert ma["provider_published"] == {"rpm": 60, "tpm": 500000, "source": "user"}
    assert OBSERVED_KEYS <= set(ma["observed"].keys())
    assert ma["observed"] == {
        "current_rpm": 0,
        "current_tpm": 0,
        "observed_max_rpm": 0,
        "observed_max_tpm": 0,
        "daily_tokens": 0,
        "monthly_tokens": 0,
        "total_tokens": 0,
        "request_count": 0,
        "error_count": 0,
        "attempts": 0,
    }
    assert ma["hard_stop"]["active"] is False
    assert ma["hard_stop"]["reason"] is None
    assert ma["hard_stop"]["resets_at"] is None
    assert ma["provider_cooldown_remaining_seconds"] <= 0

    mb = accounts[b["id"]]
    assert mb["provider"] == "OtherProvider"
    assert mb["is_active"] is True
    assert mb["configured"] == {
        "rpm": None,
        "tpm": None,
        "daily_tokens": None,
        "monthly_tokens": None,
    }
    _assert_published_unset(mb["provider_published"])
    assert mb["observed"]["request_count"] == 0
    assert mb["hard_stop"]["active"] is False


# ---------------------------------------------------------------------------
# Observed maxima, status counts, history, recent errors, hard-stop flags
# ---------------------------------------------------------------------------


def test_monitoring_observed_maxima_status_history_and_recent_errors(env):
    a = env.add_active_account(
        "Mon A", provider="TokenRouter", base_url=UPSTREAM_BASE, api_key=UPSTREAM_KEY
    )
    a2 = env.add_account(
        "Mon A2",
        provider="TokenRouter",
        base_url="http://127.0.0.1:9003/v1",
        model="vendor/other-model",
        api_key="sk-a2-key-0003",
        daily_token_limit=10,
        enabled=False,
    )
    b = env.add_account(
        "Mon B",
        provider="OtherProvider",
        base_url=SECOND_UPSTREAM_BASE,
        model="vendor/b-model",
        api_key=SECOND_UPSTREAM_KEY,
    )

    now = time.time()
    base = now - 7200.0

    # --- Provider TokenRouter account A: old cluster of 3 attempts / 300 tokens
    r1 = insert_request(
        env.db,
        ts=base,
        finished_at=base + 0.1,
        duration_ms=100.0,
        status=200,
        input_tokens=60,
        output_tokens=40,
        attempts=1,
        provider="TokenRouter",
        account_id=a["id"],
        account_name="Mon A",
    )
    insert_attempt(
        env.db, r1, ts=base, status=200, duration_ms=100.0,
        provider="TokenRouter", account_id=a["id"], attempt=1,
    )
    r2 = insert_request(
        env.db,
        ts=base + 10,
        finished_at=base + 10.2,
        duration_ms=200.0,
        status=200,
        input_tokens=100,
        output_tokens=100,
        attempts=1,
        provider="TokenRouter",
        account_id=a["id"],
        account_name="Mon A",
    )
    insert_attempt(
        env.db, r2, ts=base + 10, status=200, duration_ms=200.0,
        provider="TokenRouter", account_id=a["id"], attempt=1,
    )
    r3 = insert_request(
        env.db,
        ts=base + 20,
        finished_at=base + 20.15,
        duration_ms=150.0,
        status=429,
        ok=0,
        input_tokens=0,
        output_tokens=0,
        attempts=1,
        error="rate limited after 1 attempt",
        error_code="rate_limit_after_retries",
        provider="TokenRouter",
        account_id=a["id"],
        account_name="Mon A",
    )
    insert_attempt(
        env.db, r3, ts=base + 20, status=429, duration_ms=150.0,
        provider="TokenRouter", account_id=a["id"], attempt=1,
        error="rate limited",
    )

    # --- Provider TokenRouter account A: second cluster 3 min later, 2 attempts / 350 tokens
    r4 = insert_request(
        env.db,
        ts=base + 180,
        finished_at=base + 180.3,
        duration_ms=300.0,
        status=200,
        input_tokens=200,
        output_tokens=150,
        attempts=1,
        provider="TokenRouter",
        account_id=a["id"],
        account_name="Mon A",
    )
    insert_attempt(
        env.db, r4, ts=base + 180, status=200, duration_ms=300.0,
        provider="TokenRouter", account_id=a["id"], attempt=1,
    )
    r5 = insert_request(
        env.db,
        ts=base + 190,
        finished_at=base + 190.25,
        duration_ms=250.0,
        status=502,
        ok=0,
        input_tokens=0,
        output_tokens=0,
        attempts=1,
        error="connection failed",
        error_code="upstream_unreachable",
        provider="TokenRouter",
        account_id=a["id"],
        account_name="Mon A",
    )
    insert_attempt(
        env.db, r5, ts=base + 190, status=0, duration_ms=250.0,
        provider="TokenRouter", account_id=a["id"], attempt=1,
        error="connection failed",
    )

    # --- Account A: recent success (current 60s window)
    r_recent = insert_request(
        env.db,
        ts=now - 5,
        finished_at=now - 4.9,
        duration_ms=40.0,
        status=200,
        input_tokens=10,
        output_tokens=5,
        attempts=1,
        provider="TokenRouter",
        account_id=a["id"],
        account_name="Mon A",
    )
    insert_attempt(
        env.db, r_recent, ts=now - 5, status=200, duration_ms=40.0,
        provider="TokenRouter", account_id=a["id"], attempt=1,
    )

    # --- Account A2 (disabled, daily limit 10): recent 20 tokens -> hard stop active
    r_a2 = insert_request(
        env.db,
        ts=now - 2,
        finished_at=now - 1.9,
        duration_ms=30.0,
        status=200,
        input_tokens=15,
        output_tokens=5,
        attempts=1,
        provider="TokenRouter",
        account_id=a2["id"],
        account_name="Mon A2",
        model="vendor/other-model",
    )
    insert_attempt(
        env.db, r_a2, ts=now - 2, status=200, duration_ms=30.0,
        provider="TokenRouter", account_id=a2["id"], attempt=1,
    )

    # --- Provider OtherProvider account B: 2 attempts within 60s, 600 tokens total
    s1 = insert_request(
        env.db,
        ts=base + 5,
        finished_at=base + 5.1,
        duration_ms=400.0,
        status=200,
        input_tokens=400,
        output_tokens=100,
        attempts=1,
        provider="OtherProvider",
        account_id=b["id"],
        account_name="Mon B",
        upstream_model="vendor/b-model",
    )
    insert_attempt(
        env.db, s1, ts=base + 5, status=200, duration_ms=400.0,
        provider="OtherProvider", account_id=b["id"], attempt=1,
    )
    s2 = insert_request(
        env.db,
        ts=base + 15,
        finished_at=base + 15.1,
        duration_ms=400.0,
        status=200,
        input_tokens=80,
        output_tokens=20,
        attempts=1,
        provider="OtherProvider",
        account_id=b["id"],
        account_name="Mon B",
        upstream_model="vendor/b-model",
    )
    insert_attempt(
        env.db, s2, ts=base + 15, status=200, duration_ms=400.0,
        provider="OtherProvider", account_id=b["id"], attempt=1,
    )

    data = _monitoring(env)
    providers = {p["provider"]: p for p in data["providers"]}
    accounts = {acc["id"]: acc for acc in data["accounts"]}
    tr = providers["TokenRouter"]
    other = providers["OtherProvider"]

    # --- TokenRouter observed maxima
    assert tr["observed_max_rpm"] == 3, "max 3 attempts inside any 60s window"
    assert tr["observed_max_tpm"] == 350, "max 350 tokens inside any 60s window"
    assert tr["current_rpm"] == 2, "two attempts in the last 60s (recent + A2)"
    assert tr["current_tpm"] == 35, "15 + 20 tokens finished in the last 60s"
    # avg latency across 7 completed requests: (100+200+150+300+250+40+30)/7
    assert tr["avg_latency_ms"] == pytest.approx(1070.0 / 7.0, abs=1e-3)
    assert tr["enabled_accounts"] == 1
    assert tr["total_accounts"] == 2
    _assert_published_unset(tr["provider_published"])
    assert tr["provider_reported_headers"] == {}

    counts = {item["status"]: item["count"] for item in tr["status_counts"]}
    assert counts == {200: 5, 429: 1, 0: 1}
    for item in tr["status_counts"]:
        assert set(item.keys()) == {"status", "count"}

    history = tr["status_history"]
    assert len(history) == 7
    for item in history:
        assert {
            "ts",
            "status",
            "duration_ms",
            "attempt",
            "account_name",
            "model",
            "error",
        } <= set(item.keys())
    assert [item["ts"] for item in history] == sorted(
        [item["ts"] for item in history], reverse=True
    )
    assert history[0]["status"] == 200  # newest attempt: A2 at now-2
    assert history[0]["account_name"] == "Mon A2"
    assert any(item["status"] == 0 for item in history)
    assert any(item["status"] == 429 for item in history)

    errors = tr["recent_errors"]
    assert len(errors) == 2
    for item in errors:
        assert {
            "ts",
            "status",
            "error",
            "error_code",
            "kind",
            "account_name",
            "model",
            "request_id",
        } <= set(item.keys())
    assert [e["ts"] for e in errors] == sorted(
        [e["ts"] for e in errors], reverse=True
    )
    assert errors[0]["request_id"] == r5
    assert errors[0]["status"] == 502
    assert errors[0]["error_code"] == "upstream_unreachable"
    assert errors[0]["kind"] == "gateway"
    assert errors[0]["account_name"] == "Mon A"
    assert errors[0]["model"] == GATEWAY_MODEL
    assert errors[1]["request_id"] == r3
    assert errors[1]["status"] == 429
    assert errors[1]["error_code"] == "rate_limit_after_retries"

    # --- OtherProvider observed maxima
    assert other["observed_max_rpm"] == 2
    assert other["observed_max_tpm"] == 600
    assert other["current_rpm"] == 0
    assert other["current_tpm"] == 0
    assert other["avg_latency_ms"] == pytest.approx(400.0, abs=1e-3)
    assert other["enabled_accounts"] == 1
    assert other["total_accounts"] == 1
    assert {i["status"]: i["count"] for i in other["status_counts"]} == {200: 2}
    assert other["recent_errors"] == []
    assert len(other["status_history"]) == 2

    # --- Account A observed values and UTC daily/monthly sums
    from backend.app.database import utc_day_start, utc_month_start, utc_next_month_start

    day_start = utc_day_start(now)
    month_start = utc_month_start(now)
    next_month = utc_next_month_start(now)
    expected_daily_a = env.db.scalar(
        "SELECT COALESCE(SUM(input_tokens + output_tokens), 0) FROM requests "
        "WHERE status > 0 AND account_id = ? AND ts >= ?",
        (a["id"], day_start),
    )
    expected_monthly_a = env.db.scalar(
        "SELECT COALESCE(SUM(input_tokens + output_tokens), 0) FROM requests "
        "WHERE status > 0 AND account_id = ? AND ts >= ? AND ts < ?",
        (a["id"], month_start, next_month),
    )
    ma = accounts[a["id"]]
    obs = ma["observed"]
    assert obs["total_tokens"] == 100 + 200 + 350 + 15
    assert obs["request_count"] == 6
    assert obs["error_count"] == 2
    assert obs["attempts"] == 6
    assert obs["current_rpm"] == 1
    assert obs["current_tpm"] == 15
    assert obs["observed_max_rpm"] == 3
    assert obs["observed_max_tpm"] == 350
    assert obs["daily_tokens"] == expected_daily_a
    assert obs["monthly_tokens"] == expected_monthly_a
    assert ma["hard_stop"]["active"] is False
    assert ma["hard_stop"]["reason"] is None
    assert ma["hard_stop"]["resets_at"] is None
    assert ma["provider_cooldown_remaining_seconds"] <= 0

    # --- Account A2 hard stop active (daily limit 10, usage 20)
    ma2 = accounts[a2["id"]]
    assert ma2["enabled"] is False
    assert ma2["configured"]["daily_tokens"] == 10
    assert ma2["hard_stop"]["active"] is True
    reason = (ma2["hard_stop"]["reason"] or "").lower()
    assert "daily" in reason and ("10" in reason or "limit" in reason)
    resets_at = ma2["hard_stop"]["resets_at"]
    assert resets_at is not None
    assert abs(resets_at - (day_start + 86400.0)) < 2.0
    expected_daily_a2 = env.db.scalar(
        "SELECT COALESCE(SUM(input_tokens + output_tokens), 0) FROM requests "
        "WHERE status > 0 AND account_id = ? AND ts >= ?",
        (a2["id"], day_start),
    )
    assert ma2["observed"]["daily_tokens"] == expected_daily_a2
    assert ma2["observed"]["observed_max_rpm"] == 1
    assert ma2["observed"]["observed_max_tpm"] == 20
    assert ma2["observed"]["current_rpm"] == 1
    assert ma2["observed"]["current_tpm"] == 20

    # --- Account B observed values
    mb = accounts[b["id"]]
    assert mb["observed"]["observed_max_rpm"] == 2
    assert mb["observed"]["observed_max_tpm"] == 600
    assert mb["observed"]["total_tokens"] == 600
    assert mb["observed"]["request_count"] == 2
    assert mb["observed"]["attempts"] == 2
    assert mb["configured"] == {
        "rpm": None,
        "tpm": None,
        "daily_tokens": None,
        "monthly_tokens": None,
    }


# ---------------------------------------------------------------------------
# Provider-reported headers, live cooldown and manual clear-cooldown
# ---------------------------------------------------------------------------


def test_monitoring_reported_headers_cooldown_and_clear(env):
    acct = env.add_active_account(
        "Header Account", provider="TokenRouter", api_key=UPSTREAM_KEY
    )

    class HeaderHandler:
        def __init__(self, response):
            self.response = response
            self.calls = 0

        def __call__(self, rec):
            self.calls += 1
            return self.response

    ok_response = ok_chat_response(
        content="with headers",
        headers={
            "x-ratelimit-limit-requests": "100",
            "x-ratelimit-remaining-requests": "99",
            "x-ratelimit-reset-requests": "2s",
            "ratelimit-limit-tokens": "10000",
            "retry-after": "0",
        },
    )
    no_headers_response = ok_chat_response(content="plain")
    handler = HeaderHandler(ok_response)
    env.transport.handler = handler

    first = env.chat()
    assert first.status_code == 200, first.text

    data = _monitoring(env)
    providers = {p["provider"]: p for p in data["providers"]}
    tr = providers["TokenRouter"]
    assert tr["status"] == "available"
    assert tr["last_success_at"] is not None
    assert tr["last_failure_at"] is None
    assert tr["last_status"] == 200
    assert tr["last_error"] in (None, "")
    assert tr["last_latency_ms"] is not None
    assert tr["avg_latency_ms"] >= 0
    assert tr["current_rpm"] == 1
    assert tr["current_tpm"] == 15
    assert tr["observed_max_rpm"] == 1
    assert tr["observed_max_tpm"] == 15
    reported = {str(k).lower(): str(v) for k, v in tr["provider_reported_headers"].items()}
    assert reported.get("x-ratelimit-limit-requests") == "100"
    assert reported.get("x-ratelimit-remaining-requests") == "99"
    assert reported.get("x-ratelimit-reset-requests") == "2s"
    assert reported.get("ratelimit-limit-tokens") == "10000"
    assert reported.get("retry-after") == "0"
    assert len(reported) <= 20

    acct_row = {acc["id"]: acc for acc in data["accounts"]}[acct["id"]]
    assert acct_row["last_success_at"] is not None
    assert acct_row["last_status"] == 200
    assert acct_row["connection_status"] == "connected"
    assert acct_row["observed"]["current_rpm"] == 1
    assert acct_row["observed"]["current_tpm"] == 15
    assert acct_row["observed"]["total_tokens"] == 15
    assert acct_row["observed"]["request_count"] == 1
    assert acct_row["observed"]["attempts"] == 1

    # Trigger a 429 cooldown (Retry-After 60 => no retry, 60s cooldown).
    env.transport.handler = lambda rec: error_response(
        429, "rate limited", headers={"Retry-After": "60"}
    )
    failed = env.chat()
    assert failed.status_code == 429
    cooldown_until = env.db.scalar(
        "SELECT cooldown_until FROM provider_state WHERE provider = ?", ("TokenRouter",)
    )
    assert cooldown_until > time.time() + 50

    data = _monitoring(env)
    tr = {p["provider"]: p for p in data["providers"]}["TokenRouter"]
    assert tr["status"] == "cooldown"
    assert tr["cooldown_until"] == pytest.approx(cooldown_until, abs=0.01)
    assert tr["cooldown_remaining_seconds"] > 0
    assert tr["cooldown_remaining_seconds"] <= 60
    assert tr["last_failure_at"] is not None
    assert tr["last_error"]
    assert tr["last_status"] == 429
    counts = {i["status"]: i["count"] for i in tr["status_counts"]}
    assert counts.get(200) == 1 and counts.get(429) == 1
    assert tr["status_history"] and tr["status_history"][0]["status"] == 429
    assert tr["recent_errors"]
    newest = tr["recent_errors"][0]
    assert newest["status"] == 429
    assert newest["error_code"] in {
        "rate_limit_after_retries",
        "provider_rate_limited",
    }
    assert newest["kind"] == "gateway"
    assert newest["account_name"] == "Header Account"
    assert newest["model"] == GATEWAY_MODEL
    assert isinstance(newest["request_id"], int)

    acct_row = {acc["id"]: acc for acc in data["accounts"]}[acct["id"]]
    assert acct_row["provider_cooldown_remaining_seconds"] > 0
    assert acct_row["connection_status"] == "rate_limited"

    # clear-cooldown requires mutation auth when using a cookie.
    login = env.client.post("/api/auth/login", json={"key": env.gateway_key})
    assert login.status_code == 200
    denied = env.client.post("/api/monitoring/providers/TokenRouter/clear-cooldown")
    assert denied.status_code == 403
    env.clear_cookies()

    cleared = env.client.post(
        "/api/monitoring/providers/TokenRouter/clear-cooldown",
        headers=env.gateway_headers,
    )
    assert cleared.status_code == 200, cleared.text
    assert "cooldowns" in cleared.json()

    data = _monitoring(env)
    tr = {p["provider"]: p for p in data["providers"]}["TokenRouter"]
    assert tr["status"] != "cooldown"
    assert tr["cooldown_remaining_seconds"] <= 0
    assert tr["cooldown_until"] in (None, 0, 0.0) or tr["cooldown_until"] <= time.time()
    acct_row = {acc["id"]: acc for acc in data["accounts"]}[acct["id"]]
    assert acct_row["provider_cooldown_remaining_seconds"] <= 0
    prov_row = env.db.query_one(
        "SELECT * FROM provider_state WHERE provider = ?", ("TokenRouter",)
    )
    assert (prov_row["cooldown_until"] or 0) <= time.time()
    assert not prov_row["cooldown_reason"]
    assert env.state.gateway.status_snapshot()["cooldowns"].get("TokenRouter", 0) <= 0

    # Gateway calls route upstream again after the cooldown is cleared.
    env.transport.handler = lambda rec: no_headers_response
    after = env.chat()
    assert after.status_code == 200, after.text
    data = _monitoring(env)
    tr = {p["provider"]: p for p in data["providers"]}["TokenRouter"]
    assert tr["status"] == "available"
    assert tr["cooldown_remaining_seconds"] <= 0

def test_monitoring_active_request_details_while_active_and_after_finish(env):
    acct = env.add_active_account(
        "Active Detail",
        provider="TokenRouter",
        base_url=UPSTREAM_BASE,
        model=UPSTREAM_MODEL,
        api_key=UPSTREAM_KEY,
    )
    release = threading.Event()

    async def blocking_handler(rec):
        while not release.is_set():
            await asyncio.sleep(0.01)
        return ok_chat_response(content="finished")

    env.transport.handler = blocking_handler

    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(env.chat, env.chat_body(stream=False))
        env.wait_until(
            lambda: env.transport.active_concurrent == 1,
            timeout=2.0,
            message="request never became active upstream",
        )

        rows = env.request_rows("finished_at IS NULL", order="id")
        assert len(rows) == 1
        row = rows[0]

        data = _monitoring(env)
        details = data["active_request_details"]
        assert len(details) == 1
        detail = details[0]
        assert detail["request_id"] == row["id"]
        assert detail["account_id"] == acct["id"]
        assert detail["account_name"] == "Active Detail"
        assert detail["provider"] == "TokenRouter"
        assert detail["model"] == GATEWAY_MODEL
        assert detail["upstream_model"] == UPSTREAM_MODEL
        assert detail["kind"] == "gateway"
        assert detail["stream"] is False
        assert detail["started_at"] == pytest.approx(row["ts"], abs=0.01)
        assert detail["elapsed_ms"] >= 0

        acct_row = {acc["id"]: acc for acc in data["accounts"]}[acct["id"]]
        assert acct_row["active_requests"] == 1

        snapshot = env.state.gateway.status_snapshot()
        snap_details = snapshot["active_request_details"]
        assert len(snap_details) == 1
        assert snap_details[0]["request_id"] == row["id"]
        assert snap_details[0]["account_id"] == acct["id"]
        assert snapshot["active_by_account"] == {str(acct["id"]): 1}

        release.set()
        response = future.result(timeout=5)

    assert response.status_code == 200, response.text
    env.wait_until(
        lambda: env.pending_requests() == 0,
        timeout=2.0,
        message="request did not finish",
    )

    finished = _monitoring(env)
    assert finished["active_request_details"] == []
    acct_row = {acc["id"]: acc for acc in finished["accounts"]}[acct["id"]]
    assert acct_row["active_requests"] == 0

    snapshot = env.state.gateway.status_snapshot()
    assert snapshot["active_request_details"] == []
    assert snapshot["active_requests"] == 0
    assert snapshot["active_by_account"] == {}

def test_monitoring_queued_request_details_and_account_health(env_factory):
    with env_factory(
        settings={
            "gateway_concurrency": 1,
            "queue_timeout_seconds": 2.0,
            "gateway_rpm_limit": 1000,
        }
    ) as env:
        acct = env.add_active_account(
            "Queued Detail",
            provider="TokenRouter",
            base_url=UPSTREAM_BASE,
            model=UPSTREAM_MODEL,
            api_key=UPSTREAM_KEY,
        )
        release = threading.Event()

        async def blocking_handler(rec):
            while not release.is_set():
                await asyncio.sleep(0.01)
            return ok_chat_response(content="finished")

        env.transport.handler = blocking_handler

        with ThreadPoolExecutor(max_workers=2) as pool:
            first_future = pool.submit(env.chat, env.chat_body(stream=False))
            env.wait_until(
                lambda: env.transport.active_concurrent == 1,
                timeout=2.0,
                message="first request never reached upstream",
            )
            second_future = pool.submit(env.chat, env.chat_body(stream=False))
            env.wait_until(
                lambda: len(env.state.gateway.status_snapshot().get("queued_request_details", [])) == 1,
                timeout=2.0,
                message="second request never appeared as queued",
            )

            data = _monitoring(env)
            queued = data["queued_request_details"]
            assert len(queued) == 1
            assert queued[0]["account_id"] == acct["id"]
            assert queued[0]["account_name"] == "Queued Detail"
            assert queued[0]["model"] == GATEWAY_MODEL
            assert "concurrency limit 1 reached" in queued[0]["reason"]
            assert queued[0]["waited_ms"] >= 0

            active = data["active_request_details"]
            assert len(active) == 1
            assert active[0]["attempts"] == 1
            assert data["accounts"][0]["health"]["window_seconds"] == 300

            release.set()
            first = first_future.result(timeout=5)
            second = second_future.result(timeout=5)

        assert first.status_code == 200, first.text
        assert second.status_code == 200, second.text
        env.wait_until(
            lambda: env.pending_requests() == 0,
            timeout=2.0,
            message="queued request did not finish",
        )
        finished = _monitoring(env)
        assert finished["queued_request_details"] == []
        acct_row = {acc["id"]: acc for acc in finished["accounts"]}[acct["id"]]
        health = acct_row["health"]
        assert health["requests"] >= 2
        assert health["successful_requests"] >= 2
        assert health["success_rate"] == 100.0
        assert health["slow_latency_ms"] is not None


def test_monitoring_client_label_and_local_llm_details(env):
    acct = env.add_active_account(
        "Client Label",
        provider="TokenRouter",
        base_url=UPSTREAM_BASE,
        model=UPSTREAM_MODEL,
        api_key=UPSTREAM_KEY,
    )
    env.transport.handler = lambda rec: ok_chat_response(content="ok")
    headers = dict(env.gateway_headers)
    headers["x-client-name"] = "Hermes"
    resp = env.client.post(
        "/v1/chat/completions",
        json=env.chat_body(stream=False),
        headers=headers,
    )
    assert resp.status_code == 200, resp.text

    history = env.client.get("/api/history", headers=env.gateway_headers).json()
    assert history["items"][0]["client"] == "Hermes"

    env.db.execute(
        "INSERT OR REPLACE INTO local_llm_models(name, capabilities, efforts, available) "
        "VALUES('llama3.2:latest', '[]', '[\"off\"]', 1)"
    )
    now = time.time()
    env.state.local_llm_active["llama3.2:latest"] = 1
    env.state.local_llm_active_details[7] = {
        "id": 7,
        "model": "llama3.2:latest",
        "client": "Hermes local",
        "stream": False,
        "started_at": now - 0.5,
    }
    try:
        data = _monitoring(env)
        local = data["local_llm"]
        assert local["gateway_url"] == "/local/v1"
        assert local["active_requests"] == 1
        assert local["active_request_details"][0]["id"] == 7
        assert local["active_request_details"][0]["client"] == "Hermes local"
        model = {item["name"]: item for item in local["models"]}["llama3.2:latest"]
        assert model["active_requests"] == 1
        assert "connections" in local
        assert "via_token_router" in local["connections"]
    finally:
        env.state.local_llm_active.pop("llama3.2:latest", None)
        env.state.local_llm_active_details.pop(7, None)


def test_monitoring_active_request_snapshot_stays_consistent_under_concurrency(env):
    acct_a = env.add_active_account("Concurrent A")
    acct_b = env.add_active_account("Concurrent B")
    active_ids = {acct_a["id"], acct_b["id"]}

    async def slow_handler(rec):
        await asyncio.sleep(0.03)
        return ok_chat_response(content=f"ok-{rec.number}")

    env.transport.handler = slow_handler

    request_count = 24
    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = [
            pool.submit(env.chat, env.chat_body(stream=False))
            for _ in range(request_count)
        ]
        env.wait_until(
            lambda: env.transport.active_concurrent >= 1,
            timeout=2.0,
            message="no concurrent request became active",
        )
        polls = 0
        peak = 0
        while not all(future.done() for future in futures):
            data = _monitoring(env)
            details = data["active_request_details"]
            counts = {
                acc["id"]: acc["active_requests"]
                for acc in data["accounts"]
                if acc["id"] in active_ids
            }
            ids = [detail["request_id"] for detail in details]
            assert len(ids) == len(set(ids))
            assert sum(counts.values()) == len(details)
            assert all(detail["account_id"] in active_ids for detail in details)
            for account_id in active_ids:
                detail_count = sum(
                    1 for detail in details if detail["account_id"] == account_id
                )
                assert detail_count == counts[account_id]

            snapshot = env.state.gateway.status_snapshot()
            snap_details = snapshot["active_request_details"]
            assert snapshot["active_requests"] == len(snap_details)
            assert sum(snapshot["active_by_account"].values()) == snapshot["active_requests"]
            assert len({detail["request_id"] for detail in snap_details}) == len(snap_details)

            peak = max(peak, len(details))
            polls += 1
            time.sleep(0.002)
        responses = [future.result(timeout=5) for future in futures]

    assert all(resp.status_code == 200 for resp in responses)
    env.wait_until(
        lambda: env.pending_requests() == 0,
        timeout=2.0,
        message="requests did not finish",
    )
    finished = _monitoring(env)
    assert finished["active_request_details"] == []
    assert all(
        acc["active_requests"] == 0
        for acc in finished["accounts"]
        if acc["id"] in active_ids
    )
    assert polls > 0
    assert peak > 0
