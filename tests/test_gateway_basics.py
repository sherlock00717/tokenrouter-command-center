"""Gateway basics: /v1/models, non-streaming chat routing, recording, errors.

Streaming behavior lives in ``test_streaming.py``.
"""
from __future__ import annotations

import time

import httpx
import pytest

from conftest import (
    GATEWAY_MODEL,
    UPSTREAM_BASE,
    UPSTREAM_KEY,
    UPSTREAM_MODEL,
    assert_openai_error,
    ok_chat_response,
)


def _completed(env, expected: int = 1) -> list[dict]:
    env.wait_until(
        lambda: env.count("requests", "status > 0 AND finished_at IS NOT NULL") >= expected,
        message=f"expected {expected} completed request row(s)",
    )
    rows = env.request_rows("status > 0", order="id")
    assert len(rows) == expected
    return rows


# ---------------------------------------------------------------------------
# /v1/models
# ---------------------------------------------------------------------------


def test_v1_models_lists_active_upstream_models_only(env):
    # No active account yet: no synthetic alias is advertised.
    resp = env.client.get("/v1/models", headers=env.gateway_headers)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["object"] == "list"
    assert body["data"] == []
    assert env.transport.call_count == 0

    acct = env.add_active_account(
        "Models Account", provider="MyProvider", model=UPSTREAM_MODEL
    )
    resp = env.client.get("/v1/models", headers=env.gateway_headers)
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    ids = [item["id"] for item in data]
    assert ids == [UPSTREAM_MODEL]
    assert data[0]["owned_by"] == "MyProvider"
    assert all(item["object"] == "model" for item in data)
    assert all(isinstance(item["created"], int) for item in data)
    assert env.transport.call_count == 0
    _ = acct


# ---------------------------------------------------------------------------
# Non-streaming chat completions
# ---------------------------------------------------------------------------


def test_chat_routes_alias_to_upstream_and_records_everything(env):
    acct = env.add_active_account("Primary", api_key=UPSTREAM_KEY)
    mock_payload = ok_chat_response(
        content="Hi there!", prompt_tokens=11, completion_tokens=6
    ).json()
    env.transport.handler = lambda rec: httpx.Response(200, json=mock_payload)

    messages = [
        {"role": "system", "content": "You are terse."},
        {"role": "user", "content": "Hello?"},
    ]
    body = env.chat_body(
        model=GATEWAY_MODEL,
        messages=messages,
        temperature=0.25,
        top_p=0.9,
        max_tokens=17,
        user="tester-1",
        custom_extra={"nested": True},
    )
    resp = env.chat(body)
    assert resp.status_code == 200, resp.text
    assert resp.json() == mock_payload

    assert env.transport.call_count == 1
    req = env.transport.requests[0]
    assert req.method == "POST"
    assert req.url == f"{UPSTREAM_BASE}/chat/completions"
    assert req.path == "/v1/chat/completions"
    assert req.authorization == f"Bearer {UPSTREAM_KEY}"
    assert req.authorization != f"Bearer {env.gateway_key}"
    assert env.gateway_key not in req.headers.values()
    assert req.headers.get("content-type", "").startswith("application/json")
    sent = req.json
    assert sent["model"] == UPSTREAM_MODEL
    assert sent["messages"] == messages
    assert sent["temperature"] == 0.25
    assert sent["top_p"] == 0.9
    assert sent["max_tokens"] == 17
    assert sent["user"] == "tester-1"
    assert sent["custom_extra"] == {"nested": True}
    assert not sent.get("stream", False)

    rows = _completed(env)
    row = rows[0]
    assert row["kind"] == "gateway"
    assert row["model"] == GATEWAY_MODEL
    assert row["upstream_model"] == UPSTREAM_MODEL
    assert row["provider"] == "TokenRouter"
    assert row["account_id"] == acct["id"]
    assert row["account_name"] == "Primary"
    assert row["status"] == 200
    assert row["ok"] == 1
    assert row["input_tokens"] == 11
    assert row["output_tokens"] == 6
    assert row["attempts"] == 1
    assert row["error"] is None
    assert row["error_code"] is None
    assert row["client_disconnected"] == 0
    assert row["duration_ms"] is not None and row["duration_ms"] > 0
    assert row["duration_ms"] < 10_000
    assert row["finished_at"] is not None and row["finished_at"] >= row["ts"]
    assert env.pending_requests() == 0

    attempts = env.attempt_rows()
    assert len(attempts) == 1
    att = attempts[0]
    assert att["request_id"] == row["id"]
    assert att["attempt"] == 1
    assert att["status"] == 200
    assert att["provider"] == "TokenRouter"
    assert att["account_id"] == acct["id"]
    assert att["error"] is None
    assert att["finished_at"] is not None
    assert att["duration_ms"] >= 0

    acct_row = env.db.query_one("SELECT * FROM accounts WHERE id = ?", (acct["id"],))
    assert acct_row["connection_status"] == "connected"
    assert acct_row["last_status"] == 200
    assert acct_row["last_success_at"] is not None
    assert acct_row["last_error"] is None
    assert acct_row["last_latency_ms"] is not None
    assert acct_row["is_active"] == 1

    prov = env.db.query_one(
        "SELECT * FROM provider_state WHERE provider = ?", ("TokenRouter",)
    )
    assert prov is not None
    assert prov["last_status"] == 200
    assert prov["last_success_at"] is not None
    assert prov["last_attempt_at"] is not None
    assert prov["last_error"] is None
    assert (prov["cooldown_until"] or 0) <= time.time()

    # Public account usage and dashboard stats reflect the successful call.
    accounts = env.get_accounts()
    assert accounts[0]["request_count"] == 1
    assert accounts[0]["input_tokens"] == 11
    assert accounts[0]["output_tokens"] == 6
    assert accounts[0]["total_tokens"] == 17
    assert accounts[0]["error_count"] == 0
    state = env.client.get("/api/state", headers=env.gateway_headers).json()
    assert state["stats"]["total_requests"] == 1
    assert state["stats"]["successful_requests"] == 1
    assert state["stats"]["failed_requests"] == 0
    assert state["stats"]["total_tokens"] == 17
    assert state["accounts"][0]["request_count"] == 1


def test_chat_accepts_exact_upstream_model_and_updates_last_status(env):
    acct = env.add_active_account("Exact Model")
    # Change last_status away from 200 to verify it is refreshed on success.
    env.db.execute("UPDATE accounts SET last_status = 418 WHERE id = ?", (acct["id"],))

    resp = env.chat(model=UPSTREAM_MODEL)
    assert resp.status_code == 200, resp.text
    assert env.transport.requests[0].json["model"] == UPSTREAM_MODEL
    row = _completed(env)[0]
    assert row["model"] == UPSTREAM_MODEL
    assert row["upstream_model"] == UPSTREAM_MODEL
    acct_row = env.db.query_one("SELECT * FROM accounts WHERE id = ?", (acct["id"],))
    assert acct_row["last_status"] == 200
    assert acct_row["connection_status"] == "connected"
    assert env.pending_requests() == 0


def test_unknown_model_returns_404_without_upstream_call_or_record(env):
    env.add_active_account("Primary")
    resp = env.chat(model="gpt-4o-mini")
    err = assert_openai_error(resp, status=404, code="model_not_found")
    assert "model" in err["message"].lower()
    assert env.transport.call_count == 0
    assert env.count("requests") == 0
    assert env.count("upstream_attempts") == 0
    assert env.pending_requests() == 0


def test_no_active_account_returns_503_without_upstream_call_or_record(env):
    resp = env.chat()
    err = assert_openai_error(resp, status=503, code="no_active_account")
    assert "active" in err["message"].lower() or "account" in err["message"].lower()
    assert env.transport.call_count == 0
    assert env.count("requests") == 0

    # An active flag on a disabled account must not be routable either.
    acct = env.add_active_account("Broken Active")
    env.db.execute(
        "UPDATE accounts SET enabled = 0, is_active = 1 WHERE id = ?", (acct["id"],)
    )
    resp = env.chat()
    assert_openai_error(resp, status=503, code="no_active_account")
    assert env.transport.call_count == 0
    assert env.count("requests") == 0


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"model": "", "messages": [{"role": "user", "content": "hi"}]},
        {"model": 123, "messages": [{"role": "user", "content": "hi"}]},
        {"model": "deepseek-free"},
        {"model": "deepseek-free", "messages": []},
        {"model": "deepseek-free", "messages": "not-a-list"},
        {"model": "deepseek-free", "messages": [{"role": "user", "content": "hi"}], "stream": "yes"},
        {"model": "deepseek-free", "messages": [{"role": "user", "content": "hi"}], "stream": 1},
    ],
)
def test_invalid_chat_body_returns_400_without_upstream_call_or_record(env, body):
    env.add_active_account("Primary")
    resp = env.chat(body)
    err = assert_openai_error(resp, status=400)
    assert err["code"]
    assert env.transport.call_count == 0
    assert env.count("requests") == 0
    assert env.pending_requests() == 0


@pytest.mark.parametrize("raw", [b"not-json", b"[1, 2, 3]", b'"a string"', b"null"])
def test_invalid_json_or_non_object_body_returns_400(env, raw):
    env.add_active_account("Primary")
    resp = env.client.post(
        "/v1/chat/completions",
        content=raw,
        headers={**env.gateway_headers, "Content-Type": "application/json"},
    )
    assert_openai_error(resp, status=400)
    assert env.transport.call_count == 0
    assert env.count("requests") == 0
