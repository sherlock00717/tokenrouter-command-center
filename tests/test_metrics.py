"""Dashboard state metrics, series bucketing and uptime calculations."""
from __future__ import annotations

import time

import pytest

from conftest import (
    SequenceHandler,
    error_response,
    insert_request,
    ok_chat_response,
)

STATS_KEYS = {
    "total_requests",
    "successful_requests",
    "failed_requests",
    "http_429_errors",
    "http_5xx_errors",
    "input_tokens",
    "output_tokens",
    "total_tokens",
    "avg_response_time_ms",
    "current_rpm",
    "current_tpm",
    "active_requests",
    "estimated_uptime_pct",
    "success_rate",
    "uptime_seconds",
    "gateway_requests",
    "test_requests",
    "health_requests",
    "hermes_test_requests",
    "queued_requests",
}

POINT_KEYS = {
    "ts",
    "requests",
    "successful",
    "failed",
    "http_429",
    "http_5xx",
    "input_tokens",
    "output_tokens",
    "total_tokens",
    "avg_latency_ms",
    "tokens_per_minute",
    "requests_per_minute",
}

DASHBOARD_KEYS = {
    "generated_at",
    "range_minutes",
    "bucket_seconds",
    "stats",
    "series",
    "accounts",
    "settings",
    "queue",
    "active_account",
    "runtime",
}

RANGE_SPECS = [
    (5, 60, 5),
    (15, 60, 15),
    (60, 60, 60),
    (1440, 96, 900),
    (10080, 84, 7200),
    (43200, 120, 21600),
]


def _get_state(env, minutes: int | None = None) -> dict:
    url = "/api/state" if minutes is None else f"/api/state?minutes={minutes}"
    resp = env.client.get(url, headers=env.gateway_headers)
    assert resp.status_code == 200, resp.text
    return resp.json()


def _check_series_invariants(series: list[dict], bucket_seconds: int) -> None:
    assert len(series) >= 1
    for i, point in enumerate(series):
        assert set(point.keys()) == POINT_KEYS, f"unexpected point keys: {set(point)}"
        assert point["requests"] >= 0
        assert point["failed"] >= 0
        assert point["avg_latency_ms"] == 0 or point["avg_latency_ms"] > 0
        if point["requests"] == 0:
            assert point["avg_latency_ms"] == 0
            assert point["total_tokens"] == 0
        assert point["tokens_per_minute"] == pytest.approx(
            point["total_tokens"] * 60 / bucket_seconds, abs=1e-6
        )
        assert point["requests_per_minute"] == pytest.approx(
            point["requests"] * 60 / bucket_seconds, abs=1e-6
        )
        if i > 0:
            assert point["ts"] > series[i - 1]["ts"]
            assert point["ts"] - series[i - 1]["ts"] == pytest.approx(
                bucket_seconds, abs=1e-6
            )


# ---------------------------------------------------------------------------
# Empty state + shape
# ---------------------------------------------------------------------------


def test_empty_state_metrics_and_exact_shapes(env):
    state = _get_state(env)
    assert set(state.keys()) == DASHBOARD_KEYS
    assert abs(state["generated_at"] - time.time()) < 10
    assert state["range_minutes"] == 60
    assert state["bucket_seconds"] == 60
    assert state["accounts"] == []
    assert state["active_account"] is None
    assert state["settings"] == env.get_settings()
    assert state["queue"] == {"active": 0, "queued": 0, "concurrency_limit": 4}
    assert set(state["runtime"].keys()) == {
        "uptime_seconds",
        "started_at",
        "active_requests",
        "queued_requests",
    }
    assert state["runtime"]["started_at"] == env.state.started_at
    assert state["runtime"]["uptime_seconds"] > 0
    assert state["runtime"]["active_requests"] == 0
    assert state["runtime"]["queued_requests"] == 0

    stats = state["stats"]
    assert set(stats.keys()) == STATS_KEYS
    assert stats["total_requests"] == 0
    assert stats["successful_requests"] == 0
    assert stats["failed_requests"] == 0
    assert stats["http_429_errors"] == 0
    assert stats["http_5xx_errors"] == 0
    assert stats["input_tokens"] == 0
    assert stats["output_tokens"] == 0
    assert stats["total_tokens"] == 0
    assert stats["avg_response_time_ms"] == 0
    assert stats["current_rpm"] == 0
    assert stats["current_tpm"] == 0
    assert stats["active_requests"] == 0
    assert stats["queued_requests"] == 0
    assert stats["gateway_requests"] == 0
    assert stats["test_requests"] == 0
    assert stats["health_requests"] == 0
    assert stats["hermes_test_requests"] == 0
    assert stats["success_rate"] is None
    assert stats["uptime_seconds"] > 0
    assert stats["uptime_seconds"] <= 100
    assert 0 < stats["estimated_uptime_pct"] <= 100

    series = state["series"]
    assert len(series) == 60
    _check_series_invariants(series, 60)
    assert all(point["requests"] == 0 for point in series)
    assert all(point["successful"] == 0 for point in series)
    assert all(point["failed"] == 0 for point in series)
    assert all(point["http_429"] == 0 for point in series)
    assert all(point["http_5xx"] == 0 for point in series)
    assert all(point["input_tokens"] == 0 for point in series)
    assert all(point["output_tokens"] == 0 for point in series)
    assert all(point["total_tokens"] == 0 for point in series)
    assert all(point["avg_latency_ms"] == 0 for point in series)
    assert all(point["tokens_per_minute"] == 0 for point in series)
    assert all(point["requests_per_minute"] == 0 for point in series)


# ---------------------------------------------------------------------------
# Series ranges, zero-fill, sums and scaling
# ---------------------------------------------------------------------------


def test_series_range_shapes_zero_filled_and_sums(env):
    # 1. Fresh/empty app: every supported range has the documented shape and
    #    all-zero buckets.
    for minutes, count, bucket in RANGE_SPECS:
        state = _get_state(env, minutes)
        assert state["range_minutes"] == minutes
        assert state["bucket_seconds"] == bucket
        series = state["series"]
        assert len(series) == count, f"range {minutes}m expected {count} points"
        _check_series_invariants(series, bucket)
        assert sum(p["requests"] for p in series) == 0
        assert sum(p["total_tokens"] for p in series) == 0

    # 2. Seed four completed requests with known timestamps/tokens/latencies.
    now = time.time()
    t_old = now - 420.0
    t_mid = now - 180.0
    t_fail = now - 60.0
    t_recent = now - 10.0
    insert_request(
        env.db,
        ts=t_old,
        finished_at=t_old + 0.5,
        duration_ms=500.0,
        status=200,
        input_tokens=30,
        output_tokens=15,
        provider="SeedProvider",
        account_name="Seed",
    )
    insert_request(
        env.db,
        ts=t_mid,
        finished_at=t_mid + 0.3,
        duration_ms=300.0,
        status=200,
        input_tokens=20,
        output_tokens=10,
        provider="SeedProvider",
        account_name="Seed",
    )
    insert_request(
        env.db,
        ts=t_fail,
        finished_at=t_fail + 0.05,
        duration_ms=50.0,
        status=429,
        ok=0,
        input_tokens=0,
        output_tokens=0,
        error="rate limited",
        error_code="rate_limit_after_retries",
        provider="SeedProvider",
        account_name="Seed",
    )
    insert_request(
        env.db,
        ts=t_recent,
        finished_at=t_recent + 0.1,
        duration_ms=100.0,
        status=200,
        input_tokens=10,
        output_tokens=5,
        provider="SeedProvider",
        account_name="Seed",
    )

    for minutes, count, bucket in RANGE_SPECS:
        state = _get_state(env, minutes)
        assert state["range_minutes"] == minutes
        assert state["bucket_seconds"] == bucket
        series = state["series"]
        assert len(series) == count
        _check_series_invariants(series, bucket)

        expected_requests = 3 if minutes == 5 else 4
        expected_successful = 2 if minutes == 5 else 3
        expected_tokens = 45 if minutes == 5 else 90
        expected_input = 30 if minutes == 5 else 60
        expected_output = 15 if minutes == 5 else 30

        assert sum(p["requests"] for p in series) == expected_requests, minutes
        assert sum(p["successful"] for p in series) == expected_successful, minutes
        assert sum(p["failed"] for p in series) == 1, minutes
        assert sum(p["http_429"] for p in series) == 1, minutes
        assert sum(p["http_5xx"] for p in series) == 0, minutes
        assert sum(p["input_tokens"] for p in series) == expected_input, minutes
        assert sum(p["output_tokens"] for p in series) == expected_output, minutes
        assert sum(p["total_tokens"] for p in series) == expected_tokens, minutes
        assert sum(p["tokens_per_minute"] for p in series) == pytest.approx(
            expected_tokens * 60 / bucket, abs=1e-6
        )
        assert sum(p["requests_per_minute"] for p in series) == pytest.approx(
            expected_requests * 60 / bucket, abs=1e-6
        )

        if minutes in (5, 15):
            # Gaps between rows exceed the 5s/15s bucket width, so each seeded
            # row lands in its own bucket.
            nonzero_latencies = {
                round(p["avg_latency_ms"], 3)
                for p in series
                if p["requests"] > 0
            }
            if minutes == 5:
                assert nonzero_latencies == {50.0, 100.0, 300.0}
                assert sum(p["requests"] for p in series) == 3
            else:
                assert nonzero_latencies == {50.0, 100.0, 300.0, 500.0}
                assert sum(p["requests"] for p in series) == 4
            for point in series:
                if point["requests"] > 1:
                    pytest.fail(f"unexpected multiple requests in one bucket: {point}")


# ---------------------------------------------------------------------------
# Stats formulas with real requests of every kind
# ---------------------------------------------------------------------------


def test_stats_all_fields_success_rate_and_kind_counts(env):
    env.set_settings({"max_retries": 0})
    acct = env.add_active_account("Metrics Account")
    env.transport.handler = SequenceHandler(
        [
            ok_chat_response(prompt_tokens=10, completion_tokens=5),  # gateway
            ok_chat_response(prompt_tokens=20, completion_tokens=10),  # gateway
            ok_chat_response(prompt_tokens=4, completion_tokens=2),  # account test
            ok_chat_response(prompt_tokens=6, completion_tokens=3),  # hermes test
            ok_chat_response(prompt_tokens=1, completion_tokens=1),  # health
            error_response(500, "boom"),  # gateway -> 502
            error_response(429, "limited", headers={"Retry-After": "60"}),  # gateway -> 429
        ]
    )

    assert env.chat().status_code == 200
    assert env.chat().status_code == 200
    assert env.client.post(
        f"/api/accounts/{acct['id']}/test", headers=env.gateway_headers
    ).status_code == 200
    assert env.client.post(
        "/api/hermes/test", headers=env.gateway_headers
    ).status_code == 200
    health = env.client.post(
        "/api/monitoring/health-check", headers=env.gateway_headers
    )
    assert health.status_code == 200 and health.json()["ran"] is True
    assert env.chat().status_code == 502
    assert env.chat().status_code == 429

    env.wait_until(
        lambda: env.count("requests", "status > 0") == 7,
        message="expected 7 completed requests",
    )
    assert env.pending_requests() == 0

    state = _get_state(env)
    stats = state["stats"]
    assert set(stats.keys()) == STATS_KEYS

    expected_total = 7
    expected_successful = 5
    expected_failed = 2
    assert stats["total_requests"] == expected_total
    assert stats["successful_requests"] == expected_successful
    assert stats["failed_requests"] == expected_failed
    assert stats["http_429_errors"] == 1
    assert stats["http_5xx_errors"] == 1
    assert stats["input_tokens"] == 10 + 20 + 4 + 6 + 1
    assert stats["output_tokens"] == 5 + 10 + 2 + 3 + 1
    assert stats["total_tokens"] == 62
    assert stats["success_rate"] == pytest.approx(
        expected_successful / expected_total * 100, abs=1e-6
    )
    assert stats["current_rpm"] == 7
    assert stats["current_tpm"] == 62
    assert stats["active_requests"] == 0
    assert stats["queued_requests"] == 0
    assert 0 < stats["uptime_seconds"] <= 100
    assert 0 < stats["estimated_uptime_pct"] <= 100
    assert stats["gateway_requests"] == 4
    assert stats["test_requests"] == 1
    assert stats["hermes_test_requests"] == 1
    assert stats["health_requests"] == 1

    avg_db = env.db.scalar(
        "SELECT AVG(duration_ms) FROM requests WHERE status > 0"
    )
    assert stats["avg_response_time_ms"] == pytest.approx(float(avg_db), abs=1e-6)
    assert stats["avg_response_time_ms"] > 0

    assert state["range_minutes"] == 60
    assert state["bucket_seconds"] == 60
    assert len(state["series"]) == 60
    _check_series_invariants(state["series"], 60)
    assert sum(p["requests"] for p in state["series"]) == 7
    assert sum(p["successful"] for p in state["series"]) == 5
    assert sum(p["failed"] for p in state["series"]) == 2
    assert sum(p["http_429"] for p in state["series"]) == 1
    assert sum(p["http_5xx"] for p in state["series"]) == 1
    assert sum(p["total_tokens"] for p in state["series"]) == 62

    runtime = state["runtime"]
    assert runtime["started_at"] == env.state.started_at
    assert runtime["uptime_seconds"] > 0
    assert runtime["active_requests"] == 0
    assert runtime["queued_requests"] == 0
    assert state["queue"] == {"active": 0, "queued": 0, "concurrency_limit": 4}
    assert state["settings"] == env.get_settings()

    assert state["active_account"]["id"] == acct["id"]
    assert len(state["accounts"]) == 1
    acct_state = state["accounts"][0]
    assert acct_state["id"] == acct["id"]
    assert acct_state["request_count"] == 7
    assert acct_state["input_tokens"] == 41
    assert acct_state["output_tokens"] == 21
    assert acct_state["total_tokens"] == 62
    assert acct_state["error_count"] == 2


# ---------------------------------------------------------------------------
# Rolling 60s current windows
# ---------------------------------------------------------------------------


def test_current_rpm_and_tpm_only_count_last_60_seconds(env):
    now = time.time()
    insert_request(
        env.db,
        ts=now - 120,
        finished_at=now - 120,
        duration_ms=10.0,
        status=200,
        input_tokens=400,
        output_tokens=100,
        provider="SeedProvider",
        account_name="Seed",
    )
    insert_request(
        env.db,
        ts=now - 10,
        finished_at=now - 10,
        duration_ms=20.0,
        status=200,
        input_tokens=30,
        output_tokens=10,
        provider="SeedProvider",
        account_name="Seed",
    )

    state = _get_state(env)
    stats = state["stats"]
    assert stats["total_requests"] == 2
    assert stats["successful_requests"] == 2
    assert stats["failed_requests"] == 0
    assert stats["input_tokens"] == 430
    assert stats["output_tokens"] == 110
    assert stats["total_tokens"] == 540
    assert stats["avg_response_time_ms"] == pytest.approx(15.0)
    assert stats["current_rpm"] == 1, "only the completion within 60s counts"
    assert stats["current_tpm"] == 40, "only tokens finished within 60s count"

    # A real request finishing now extends the current windows.
    env.add_active_account("Current Window")
    resp = env.chat()
    assert resp.status_code == 200, resp.text
    env.wait_until(lambda: env.count("requests", "status > 0") == 3)
    state = _get_state(env)
    stats = state["stats"]
    assert stats["total_requests"] == 3
    assert stats["current_rpm"] == 2
    assert stats["current_tpm"] == 40 + 15


# ---------------------------------------------------------------------------
# Uptime estimation from heartbeats
# ---------------------------------------------------------------------------


def test_estimated_uptime_percentage_from_heartbeats(env):
    base = time.time()
    # No heartbeats -> 100% by contract.
    env.db.execute("DELETE FROM heartbeats")
    state = _get_state(env)
    assert state["stats"]["estimated_uptime_pct"] == 100.0

    # One heartbeat 60s ago over a 60s window expects 3 samples -> ~33.3%.
    env.db.execute("INSERT OR REPLACE INTO heartbeats(ts) VALUES(?)", (base - 60.0,))
    state = _get_state(env)
    pct = state["stats"]["estimated_uptime_pct"]
    assert 25.0 <= pct <= 40.0, f"expected ~33.3% uptime, got {pct}"

    # Complete the 30s sampling cadence -> 3/3 -> 100%.
    env.db.execute("INSERT OR REPLACE INTO heartbeats(ts) VALUES(?)", (base - 30.0,))
    env.db.execute("INSERT OR REPLACE INTO heartbeats(ts) VALUES(?)", (base,))
    state = _get_state(env)
    pct = state["stats"]["estimated_uptime_pct"]
    assert pct == pytest.approx(100.0, abs=0.01)
    assert 0 < pct <= 100
