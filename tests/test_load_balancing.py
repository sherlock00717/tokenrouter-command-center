"""Multiple active accounts: round-robin spreading, skipping, additive activation."""
from __future__ import annotations

import sqlite3
import time

from conftest import (
    GATEWAY_MODEL,
    SECOND_UPSTREAM_BASE,
    SECOND_UPSTREAM_KEY,
    UPSTREAM_BASE,
    UPSTREAM_KEY,
    UPSTREAM_MODEL,
    assert_openai_error,
    ok_chat_response,
)

from backend.app.database import Database, SCHEMA_VERSION


def _account_names_for_requests(env, count: int) -> list[str]:
    env.wait_until(
        lambda: env.count("requests", "status > 0") >= count,
        message=f"expected {count} completed request rows",
    )
    rows = env.request_rows("status > 0", order="id")
    return [row["account_name"] for row in rows[-count:]]


def test_round_robin_spreads_requests_across_all_active_accounts(env):
    a = env.add_account(
        "A", provider="ProviderA", base_url=UPSTREAM_BASE, api_key=UPSTREAM_KEY
    )
    b = env.add_account(
        "B",
        provider="ProviderB",
        base_url=SECOND_UPSTREAM_BASE,
        api_key=SECOND_UPSTREAM_KEY,
    )
    c = env.add_account(
        "C",
        provider="ProviderC",
        base_url=SECOND_UPSTREAM_BASE,
        api_key="sk-third-account-key",
    )
    assert all(acct["is_active"] is True for acct in (a, b, c))
    assert env.db.scalar("SELECT SUM(is_active) FROM accounts") == 3

    env.transport.handler = lambda rec: ok_chat_response(content="ok")

    for _ in range(6):
        resp = env.chat()
        assert resp.status_code == 200, resp.text

    names = _account_names_for_requests(env, 6)
    assert names == ["A", "B", "C", "A", "B", "C"]

    auths = [r.authorization for r in env.transport.requests]
    assert auths == [
        f"Bearer {UPSTREAM_KEY}",
        f"Bearer {SECOND_UPSTREAM_KEY}",
        "Bearer sk-third-account-key",
        f"Bearer {UPSTREAM_KEY}",
        f"Bearer {SECOND_UPSTREAM_KEY}",
        "Bearer sk-third-account-key",
    ]
    for acct in (a, b, c):
        row = env.db.query_one("SELECT * FROM accounts WHERE id = ?", (acct["id"],))
        assert row["connection_status"] == "connected"
        assert row["last_status"] == 200


def test_deactivated_and_disabled_accounts_are_skipped(env):
    a = env.add_active_account("A")
    b = env.add_account("B")
    assert b["is_active"] is True

    env.transport.handler = lambda rec: ok_chat_response(content="ok")

    # Deactivate B: only A serves requests.
    resp = env.client.post(
        f"/api/accounts/{b['id']}/deactivate", headers=env.gateway_headers
    )
    assert resp.status_code == 200, resp.text
    for _ in range(3):
        assert env.chat().status_code == 200
    assert _account_names_for_requests(env, 3) == ["A", "A", "A"]

    # Re-activate B: both accounts share the next requests again.
    resp = env.client.post(
        f"/api/accounts/{b['id']}/activate", headers=env.gateway_headers
    )
    assert resp.status_code == 200, resp.text
    for _ in range(4):
        assert env.chat().status_code == 200
    names = _account_names_for_requests(env, 7)
    assert names[3:] == ["B", "A", "B", "A"]

    # Disabling B removes it from the rotation.
    resp = env.client.post(
        f"/api/accounts/{b['id']}/toggle", headers=env.gateway_headers
    )
    assert resp.status_code == 200, resp.text
    for _ in range(2):
        assert env.chat().status_code == 200
    assert _account_names_for_requests(env, 2) == ["A", "A"]


def test_account_over_daily_hard_stop_is_skipped_until_reset(env):
    a = env.add_account("Limited", daily_token_limit=5)
    b = env.add_account("Backup")
    assert a["is_active"] is True and b["is_active"] is True

    env.transport.handler = lambda rec: ok_chat_response(
        content="ok", prompt_tokens=3, completion_tokens=3
    )

    # Request 1 goes to A and uses 6 tokens, above its hard stop of 5.
    for _ in range(4):
        resp = env.chat()
        assert resp.status_code == 200, resp.text

    names = _account_names_for_requests(env, 4)
    assert names == ["Limited", "Backup", "Backup", "Backup"]
    # A was never sent another upstream call after it reached the hard stop.
    assert env.db.scalar("SELECT COUNT(*) FROM requests WHERE account_id = ? AND status > 0", (a["id"],)) == 1
    assert env.db.scalar("SELECT COUNT(*) FROM requests WHERE account_id = ? AND status > 0", (b["id"],)) == 3

    # When the only active account is over its hard stop, the error is explicit.
    resp = env.client.post(
        f"/api/accounts/{b['id']}/deactivate", headers=env.gateway_headers
    )
    assert resp.status_code == 200, resp.text
    limited = env.chat()
    err = assert_openai_error(limited, status=429, code="account_quota_exhausted")
    assert "daily token limit" in err["message"].lower()
    assert "No other account was tried" in err["message"]


def test_health_checks_rotate_across_active_accounts(env):
    a = env.add_active_account("Health A")
    b = env.add_account("Health B")
    env.transport.handler = lambda rec: ok_chat_response(
        content="OK", prompt_tokens=1, completion_tokens=1
    )

    first = env.client.post(
        "/api/monitoring/health-check", headers=env.gateway_headers
    )
    second = env.client.post(
        "/api/monitoring/health-check", headers=env.gateway_headers
    )
    assert first.status_code == 200 and second.status_code == 200
    assert first.json()["ran"] is True and second.json()["ran"] is True
    assert first.json()["result"]["account_id"] == a["id"]
    assert second.json()["result"]["account_id"] == b["id"]


def test_v1_models_lists_all_active_upstream_models(env):
    a = env.add_account(
        "Model A", provider="ProviderA", model="vendor/model-a", base_url=UPSTREAM_BASE
    )
    b = env.add_account(
        "Model B",
        provider="ProviderB",
        model="vendor/model-b",
        base_url=SECOND_UPSTREAM_BASE,
        api_key=SECOND_UPSTREAM_KEY,
    )
    env.transport.handler = lambda rec: ok_chat_response(content="ok")

    resp = env.client.get("/v1/models", headers=env.gateway_headers)
    assert resp.status_code == 200, resp.text
    items = {item["id"]: item for item in resp.json()["data"]}
    assert set(items) == {"vendor/model-a", "vendor/model-b"}
    assert items["vendor/model-a"]["owned_by"] == "ProviderA"
    assert items["vendor/model-b"]["owned_by"] == "ProviderB"

    # An explicit upstream model only goes to accounts with that model.
    resp = env.chat(model="vendor/model-b")
    assert resp.status_code == 200, resp.text
    assert env.request_rows("status > 0", order="id")[-1]["account_id"] == b["id"]
    assert env.transport.requests[-1].json["model"] == "vendor/model-b"

    # Deactivating B removes its model from /v1/models.
    env.client.post(f"/api/accounts/{b['id']}/deactivate", headers=env.gateway_headers)
    resp = env.client.get("/v1/models", headers=env.gateway_headers)
    assert {item["id"] for item in resp.json()["data"]} == {"vendor/model-a"}
    _ = a


def test_schema_v2_removes_single_active_index_and_allows_many_active_rows(tmp_path):
    db_path = tmp_path / "legacy.db"
    conn = sqlite3.connect(str(db_path))
    conn.execute("CREATE TABLE accounts(id INTEGER PRIMARY KEY, is_active INTEGER NOT NULL DEFAULT 0)")
    conn.execute(
        "CREATE UNIQUE INDEX idx_accounts_single_active ON accounts(is_active) WHERE is_active = 1"
    )
    conn.execute("INSERT INTO accounts(id, is_active) VALUES (1, 1)")
    conn.execute("PRAGMA user_version = 1")
    conn.commit()
    conn.close()

    db = Database(db_path)
    try:
        assert db.scalar("PRAGMA user_version") == SCHEMA_VERSION
        assert db.scalar(
            "SELECT COUNT(*) FROM sqlite_master WHERE type = 'index' AND name = 'idx_accounts_single_active'"
        ) == 0
        columns = {row["name"] for row in db.query_all("PRAGMA table_info(accounts)")}
        assert {"proxy_enabled", "proxy_url_encrypted", "proxy_display", "proxy_mode", "cooldown_until"} <= columns
        row = db.query_one(
            "SELECT proxy_enabled, proxy_url_encrypted, proxy_display FROM accounts WHERE id = 1"
        )
        assert row == {"proxy_enabled": 0, "proxy_url_encrypted": None, "proxy_display": ""}
        assert db.scalar(
            "SELECT COUNT(*) FROM sqlite_master WHERE type = 'table' AND name = 'proxy_pool'"
        ) == 1
        db.execute("INSERT INTO accounts(id, is_active) VALUES (2, 1)")
        assert db.scalar("SELECT SUM(is_active) FROM accounts") == 2
    finally:
        db.close()
