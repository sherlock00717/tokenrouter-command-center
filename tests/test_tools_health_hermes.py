"""Account test endpoint, Hermes helpers and manual health checks."""
from __future__ import annotations

import time

from conftest import (
    GATEWAY_MODEL,
    MASK,
    SECOND_UPSTREAM_BASE,
    SECOND_UPSTREAM_KEY,
    UPSTREAM_KEY,
    UPSTREAM_MODEL,
    SequenceHandler,
    assert_json_response,
    error_response,
    ok_chat_response,
)

SUMMARY_KEYS = {
    "ok",
    "status",
    "latency_ms",
    "model",
    "upstream_model",
    "content",
    "usage",
    "error",
    "error_code",
    "attempts",
    "request_id",
    "account_id",
    "account_name",
    "provider",
}


def _completed_rows(env, expected: int = 1):
    env.wait_until(
        lambda: env.count("requests", "status > 0") >= expected,
        message=f"expected {expected} completed request row(s)",
    )
    return env.request_rows("status > 0", order="id")


def _assert_summary_shape(summary: dict) -> None:
    assert SUMMARY_KEYS <= set(summary.keys()), f"missing summary keys: {set(summary) ^ SUMMARY_KEYS}"
    assert set(summary["usage"].keys()) >= {
        "prompt_tokens",
        "completion_tokens",
        "total_tokens",
    }


# ---------------------------------------------------------------------------
# POST /api/accounts/{id}/test
# ---------------------------------------------------------------------------


def test_account_test_uses_target_account_even_if_disabled_and_records_usage(env):
    active = env.add_active_account("Active Account", api_key=UPSTREAM_KEY)
    target = env.add_account(
        "Disabled Target",
        provider="ProviderB",
        base_url=SECOND_UPSTREAM_BASE,
        model="vendor/other-model",
        api_key=SECOND_UPSTREAM_KEY,
        enabled=False,
    )
    assert target["enabled"] is False
    assert target["is_active"] is False
    assert active["is_active"] is True

    env.transport.handler = lambda rec: ok_chat_response(
        content="OK", prompt_tokens=5, completion_tokens=2
    )

    # Check mutation-auth rules first (cookie without CSRF is rejected).
    login = env.client.post("/api/auth/login", json={"key": env.gateway_key})
    assert login.status_code == 200
    denied = env.client.post(f"/api/accounts/{target['id']}/test")
    assert denied.status_code == 403
    assert env.transport.call_count == 0
    env.clear_cookies()

    resp = env.client.post(
        f"/api/accounts/{target['id']}/test", headers=env.gateway_headers
    )
    assert resp.status_code == 200, resp.text
    summary = resp.json()
    _assert_summary_shape(summary)
    assert summary["ok"] is True
    assert summary["status"] == 200
    assert summary["latency_ms"] >= 0
    assert summary["model"] == GATEWAY_MODEL
    assert summary["upstream_model"] == "vendor/other-model"
    assert summary["content"] == "OK"
    assert summary["usage"] == {
        "prompt_tokens": 5,
        "completion_tokens": 2,
        "total_tokens": 7,
    }
    assert summary["error"] in (None, "")
    assert summary["error_code"] in (None, "")
    assert summary["attempts"] == 1
    assert isinstance(summary["request_id"], int)
    assert summary["account_id"] == target["id"]
    assert summary["account_name"] == "Disabled Target"
    assert summary["provider"] == "ProviderB"
    assert SECOND_UPSTREAM_KEY not in resp.text

    # Upstream request went to the disabled target, not the active account.
    assert env.transport.call_count == 1
    req = env.transport.requests[0]
    assert req.origin == "http://127.0.0.1:9002"
    assert req.path == "/v1/chat/completions"
    assert req.authorization == f"Bearer {SECOND_UPSTREAM_KEY}"
    sent = req.json
    assert sent["model"] == "vendor/other-model"
    assert sent["max_tokens"] == 8
    assert not sent.get("stream", False)
    assert isinstance(sent.get("messages"), list) and sent["messages"]
    assert "OK" in " ".join(str(m.get("content", "")) for m in sent["messages"])

    rows = _completed_rows(env)
    row = rows[0]
    assert row["id"] == summary["request_id"]
    assert row["kind"] == "test"
    assert row["account_id"] == target["id"]
    assert row["account_name"] == "Disabled Target"
    assert row["provider"] == "ProviderB"
    assert row["model"] == GATEWAY_MODEL
    assert row["upstream_model"] == "vendor/other-model"
    assert row["status"] == 200
    assert row["ok"] == 1
    assert row["input_tokens"] == 5
    assert row["output_tokens"] == 2
    assert row["attempts"] == 1
    assert env.pending_requests() == 0
    attempts = env.attempt_rows()
    assert len(attempts) == 1
    assert attempts[0]["status"] == 200
    assert attempts[0]["account_id"] == target["id"]

    # Target stays disabled/inactive; active account remains the active one.
    accounts = {a["id"]: a for a in env.get_accounts()}
    assert accounts[target["id"]]["enabled"] is False
    assert accounts[target["id"]]["is_active"] is False
    assert accounts[active["id"]]["is_active"] is True
    assert accounts[active["id"]]["last_status"] is None
    assert accounts[active["id"]]["request_count"] == 0
    assert accounts[target["id"]]["request_count"] == 1
    assert accounts[target["id"]]["total_tokens"] == 7

    state = env.client.get("/api/state", headers=env.gateway_headers).json()
    stats = state["stats"]
    assert stats["total_requests"] == 1
    assert stats["test_requests"] == 1
    assert stats["gateway_requests"] == 0
    assert stats["hermes_test_requests"] == 0
    assert stats["health_requests"] == 0
    assert stats["total_tokens"] == 7

    # Missing account -> 404, nothing recorded.
    missing = env.client.post(
        "/api/accounts/999999/test", headers=env.gateway_headers
    )
    assert missing.status_code == 404
    assert env.count("requests") == 1


def test_account_test_upstream_failure_returns_http_200_summary(env):
    acct = env.add_active_account("Failing Test")
    env.transport.handler = lambda rec: error_response(500, "provider exploded")

    resp = env.client.post(
        f"/api/accounts/{acct['id']}/test", headers=env.gateway_headers
    )
    assert resp.status_code == 200, resp.text
    summary = resp.json()
    _assert_summary_shape(summary)
    assert summary["ok"] is False
    assert summary["status"] == 502
    assert summary["error_code"] == "upstream_error"
    assert summary["error"]
    assert summary["attempts"] == 1
    assert UPSTREAM_KEY not in resp.text
    row = _completed_rows(env)[0]
    assert row["id"] == summary["request_id"]
    assert row["kind"] == "test"
    assert row["status"] == 502
    assert row["ok"] == 0
    assert row["error_code"] == "upstream_error"
    assert env.pending_requests() == 0


# ---------------------------------------------------------------------------
# Hermes info / key / test
# ---------------------------------------------------------------------------


def test_hermes_info_never_exposes_raw_gateway_key(env):
    resp = env.client.get("/api/hermes", headers=env.gateway_headers)
    info = assert_json_response(resp)
    assert info["base_url"] == "http://127.0.0.1:4000/v1"
    assert info["model"] == ""
    assert info["gateway_key_masked"] == MASK
    assert env.gateway_key not in resp.text
    assert env.launcher_key not in resp.text
    assert info["key_file"] == str(env.paths.gateway_key)
    assert info["active_account"] is None
    assert info["upstream_model"] == ""
    assert info["provider"] == "Local"
    assert isinstance(info["notes"], list) and all(isinstance(n, str) for n in info["notes"])

    acct = env.add_active_account("Hermes Account", provider="Acme", model="vendor/model-x")
    resp = env.client.get("/api/hermes", headers=env.gateway_headers)
    info = assert_json_response(resp)
    assert env.gateway_key not in resp.text
    assert "api_key_encrypted" not in resp.text
    assert info["gateway_key_masked"] == MASK
    assert info["upstream_model"] == "vendor/model-x"
    assert info["provider"] == "Acme"
    assert info["active_account"]["id"] == acct["id"]
    assert info["active_account"]["is_active"] is True
    assert "api_key" not in info["active_account"]
    assert info["base_url"] == "http://127.0.0.1:4000/v1"
    assert info["model"] == "vendor/model-x"


def test_hermes_key_endpoint_requires_mutation_auth_and_returns_gateway_key(env):
    # Unauthenticated and cookie-without-CSRF are rejected.
    assert env.client.post("/api/hermes/key").status_code == 401
    login = env.client.post("/api/auth/login", json={"key": env.gateway_key})
    assert login.status_code == 200
    assert env.client.post("/api/hermes/key").status_code == 403

    resp = env.client.post("/api/hermes/key", headers={"X-TRCC-CSRF": "1"})
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"gateway_key": env.gateway_key}
    assert "no-store" in resp.headers.get("cache-control", "").lower()

    env.clear_cookies()
    resp = env.client.post("/api/hermes/key", headers=env.gateway_headers)
    assert resp.status_code == 200
    assert resp.json() == {"gateway_key": env.state.gateway_key}
    assert "no-store" in resp.headers.get("cache-control", "").lower()
    assert UPSTREAM_KEY not in resp.text

    # Confirming the info endpoint never carries the raw key.
    info = env.client.get("/api/hermes", headers=env.gateway_headers)
    assert env.gateway_key not in info.text
    assert info.json()["gateway_key_masked"] == MASK


def test_hermes_test_routes_through_active_account_and_records_kind(env):
    acct = env.add_active_account("Hermes Route")
    env.transport.handler = lambda rec: ok_chat_response(
        content="OK", prompt_tokens=6, completion_tokens=3
    )

    # Requires mutation auth.
    assert env.client.post("/api/hermes/test").status_code == 401
    login = env.client.post("/api/auth/login", json={"key": env.gateway_key})
    assert login.status_code == 200
    assert env.client.post("/api/hermes/test").status_code == 403
    assert env.transport.call_count == 0
    env.clear_cookies()

    resp = env.client.post("/api/hermes/test", headers=env.gateway_headers)
    assert resp.status_code == 200, resp.text
    summary = resp.json()
    _assert_summary_shape(summary)
    assert summary["ok"] is True
    assert summary["status"] == 200
    assert summary["model"] == GATEWAY_MODEL
    assert summary["upstream_model"] == UPSTREAM_MODEL
    assert summary["content"] == "OK"
    assert summary["usage"] == {
        "prompt_tokens": 6,
        "completion_tokens": 3,
        "total_tokens": 9,
    }
    assert summary["attempts"] == 1
    assert summary["account_id"] == acct["id"]
    assert summary["account_name"] == "Hermes Route"
    assert summary["provider"] == "TokenRouter"

    assert env.transport.call_count == 1
    req = env.transport.requests[0]
    assert req.url == "http://127.0.0.1:9001/v1/chat/completions"
    assert req.authorization == f"Bearer {UPSTREAM_KEY}"
    sent = req.json
    assert sent["model"] == UPSTREAM_MODEL
    assert sent["max_tokens"] == 16
    assert not sent.get("stream", False)
    assert sent["messages"]

    row = _completed_rows(env)[0]
    assert row["id"] == summary["request_id"]
    assert row["kind"] == "hermes_test"
    assert row["model"] == GATEWAY_MODEL
    assert row["upstream_model"] == UPSTREAM_MODEL
    assert row["account_id"] == acct["id"]
    assert row["status"] == 200
    assert row["ok"] == 1
    assert row["input_tokens"] == 6
    assert row["output_tokens"] == 3
    assert row["attempts"] == 1
    assert env.pending_requests() == 0

    state = env.client.get("/api/state", headers=env.gateway_headers).json()
    assert state["stats"]["hermes_test_requests"] == 1
    assert state["stats"]["total_requests"] == 1
    assert state["stats"]["total_tokens"] == 9


# ---------------------------------------------------------------------------
# Manual health check + all-kinds stats
# ---------------------------------------------------------------------------


def test_manual_health_check_without_active_account_returns_ran_false(env):
    # Cookie mutation auth also applies here.
    login = env.client.post("/api/auth/login", json={"key": env.gateway_key})
    assert login.status_code == 200
    assert env.client.post("/api/monitoring/health-check").status_code == 403
    env.clear_cookies()

    resp = env.client.post(
        "/api/monitoring/health-check", headers=env.gateway_headers
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["ran"] is False
    assert data["result"] is None
    assert "active" in data["message"].lower()
    assert env.transport.call_count == 0
    assert env.count("requests") == 0


def test_health_check_runs_active_account_and_all_kinds_counted_in_stats(env):
    acct = env.add_active_account("All Kinds")
    env.transport.handler = SequenceHandler(
        [
            ok_chat_response(prompt_tokens=4, completion_tokens=2),  # account test
            ok_chat_response(prompt_tokens=6, completion_tokens=3),  # hermes test
            ok_chat_response(prompt_tokens=1, completion_tokens=1),  # health check
            ok_chat_response(prompt_tokens=10, completion_tokens=5),  # gateway
        ]
    )

    # Health scheduler is disabled by default: no background calls.
    time.sleep(0.15)
    assert env.transport.call_count == 0

    test_resp = env.client.post(
        f"/api/accounts/{acct['id']}/test", headers=env.gateway_headers
    )
    assert test_resp.status_code == 200 and test_resp.json()["ok"] is True

    hermes_resp = env.client.post("/api/hermes/test", headers=env.gateway_headers)
    assert hermes_resp.status_code == 200 and hermes_resp.json()["ok"] is True

    health_resp = env.client.post(
        "/api/monitoring/health-check", headers=env.gateway_headers
    )
    assert health_resp.status_code == 200, health_resp.text
    health = health_resp.json()
    assert health["ran"] is True
    result = health["result"]
    _assert_summary_shape(result)
    assert result["ok"] is True
    assert result["status"] == 200
    assert result["usage"] == {
        "prompt_tokens": 1,
        "completion_tokens": 1,
        "total_tokens": 2,
    }

    # 3rd upstream call is the health check.
    health_req = env.transport.requests[2]
    assert health_req.json["max_tokens"] == 1
    assert health_req.json["model"] == UPSTREAM_MODEL
    assert not health_req.json.get("stream", False)

    gateway_resp = env.chat()
    assert gateway_resp.status_code == 200, gateway_resp.text

    rows = _completed_rows(env, expected=4)
    assert [r["kind"] for r in rows] == ["test", "hermes_test", "health", "gateway"]
    assert [r["status"] for r in rows] == [200, 200, 200, 200]
    assert [r["ok"] for r in rows] == [1, 1, 1, 1]
    assert rows[2]["id"] == result["request_id"]
    assert rows[2]["input_tokens"] == 1 and rows[2]["output_tokens"] == 1
    assert env.pending_requests() == 0

    prov = env.db.query_one(
        "SELECT * FROM provider_state WHERE provider = ?", ("TokenRouter",)
    )
    assert prov["last_health_ok_at"] is not None
    assert prov["health_failures"] == 0

    state = env.client.get("/api/state", headers=env.gateway_headers).json()
    stats = state["stats"]
    assert stats["total_requests"] == 4
    assert stats["successful_requests"] == 4
    assert stats["failed_requests"] == 0
    assert stats["gateway_requests"] == 1
    assert stats["test_requests"] == 1
    assert stats["hermes_test_requests"] == 1
    assert stats["health_requests"] == 1
    assert stats["input_tokens"] == 4 + 6 + 1 + 10
    assert stats["output_tokens"] == 2 + 3 + 1 + 5
    assert stats["total_tokens"] == 6 + 9 + 2 + 15
    account = state["accounts"][0]
    assert account["request_count"] == 4
    assert account["total_tokens"] == 32
    assert account["error_count"] == 0


def test_health_check_failure_records_kind_and_increments_failures(env):
    acct = env.add_active_account("Health Fail")
    env.transport.handler = lambda rec: error_response(500, "down")

    resp = env.client.post(
        "/api/monitoring/health-check", headers=env.gateway_headers
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["ran"] is True
    result = data["result"]
    _assert_summary_shape(result)
    assert result["ok"] is False
    assert result["status"] == 502
    assert result["error_code"] == "upstream_error"
    assert result["error"]
    assert UPSTREAM_KEY not in resp.text

    row = _completed_rows(env)[0]
    assert row["id"] == result["request_id"]
    assert row["kind"] == "health"
    assert row["status"] == 502
    assert row["ok"] == 0
    assert row["account_id"] == acct["id"]
    assert env.pending_requests() == 0

    prov = env.db.query_one(
        "SELECT * FROM provider_state WHERE provider = ?", ("TokenRouter",)
    )
    assert prov["health_failures"] >= 1
    assert prov["last_health_ok_at"] is None

    state = env.client.get("/api/state", headers=env.gateway_headers).json()
    assert state["stats"]["health_requests"] == 1
    assert state["stats"]["failed_requests"] == 1
