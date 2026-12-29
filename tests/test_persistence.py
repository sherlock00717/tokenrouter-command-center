"""Restart persistence: keys, accounts, active state, settings, history, stats."""
from __future__ import annotations

from conftest import (
    MASK,
    UPSTREAM_KEY,
    UPSTREAM_MODEL,
    ok_chat_response,
)


def test_restart_keeps_keys_accounts_active_state_history_and_stats(
    env_factory, tmp_path
):
    home = tmp_path / "persistent-home"
    upstream_secret = "sk-persist-secret-0123456789"

    with env_factory(home=home) as env1:
        gateway_key = env1.gateway_key
        launcher_key = env1.launcher_key
        assert env1.paths.gateway_key.read_text().strip() == gateway_key
        assert env1.paths.launcher_key.read_text().strip() == launcher_key

        acct = env1.add_active_account(
            "Persisted Account", api_key=upstream_secret
        )
        ciphertext_before = bytes(
            env1.db.scalar(
                "SELECT api_key_encrypted FROM accounts WHERE id = ?", (acct["id"],)
            )
        )
        assert env1.state.crypto.decrypt(ciphertext_before) == upstream_secret

        env1.set_settings(
            {"gateway_rpm_limit": 777, "queue_timeout_seconds": 0.75}
        )
        env1.transport.handler = lambda rec: ok_chat_response(
            prompt_tokens=10, completion_tokens=5
        )
        resp = env1.chat()
        assert resp.status_code == 200, resp.text
        env1.wait_until(lambda: env1.count("requests", "status > 0") == 1)
        history_row = env1.request_rows()[0]
        assert env1.transport.call_count == 1

    # --- Restart against the same home with a brand new mock transport -----
    with env_factory(home=home, apply_default_settings=False) as env2:
        # Keys, paths and launcher credentials are unchanged.
        assert env2.gateway_key == gateway_key
        assert env2.launcher_key == launcher_key
        assert env2.paths.gateway_key.read_text().strip() == gateway_key
        assert env2.paths.launcher_key.read_text().strip() == launcher_key
        assert env2.transport is not None and env2.transport.call_count == 0
        assert env2.state.crypto.decrypt(ciphertext_before) == upstream_secret

        # Settings persisted (not overwritten by defaults).
        settings = env2.get_settings()
        assert settings["gateway_rpm_limit"] == 777
        assert settings["queue_timeout_seconds"] == 0.75
        assert settings["retry_base_delay_seconds"] == 0.01
        assert settings["retry_max_delay_seconds"] == 0.05
        assert settings["provider_cooldown_seconds"] == 1.0
        assert settings["health_check_interval_seconds"] == 0

        # Login works with the unchanged gateway key; cookie auth works.
        login = env2.client.post("/api/auth/login", json={"key": gateway_key})
        assert login.status_code == 200, login.text
        accounts_resp = env2.client.get("/api/accounts")
        assert accounts_resp.status_code == 200
        accounts = accounts_resp.json()["accounts"]
        assert len(accounts) == 1
        persisted = accounts[0]
        assert persisted["id"] == acct["id"]
        assert persisted["name"] == "Persisted Account"
        assert persisted["is_active"] is True
        assert persisted["enabled"] is True
        assert persisted["base_url"] == acct["base_url"]
        assert persisted["model"] == UPSTREAM_MODEL
        assert persisted["api_key_masked"] == MASK
        assert upstream_secret not in accounts_resp.text
        assert env2.db.scalar("SELECT SUM(is_active) FROM accounts") == 1

        # History and stats survived the restart.
        history = env2.client.get("/api/history", headers=env2.gateway_headers)
        assert history.status_code == 200, history.text
        hist_data = history.json()
        assert hist_data["total"] == 1
        item = hist_data["items"][0]
        assert item["id"] == history_row["id"]
        assert item["status"] == 200
        assert item["success"] is True
        assert item["account_id"] == acct["id"]
        assert item["account_name"] == "Persisted Account"
        assert item["input_tokens"] == 10
        assert item["output_tokens"] == 5

        state = env2.client.get("/api/state", headers=env2.gateway_headers).json()
        assert state["stats"]["total_requests"] == 1
        assert state["stats"]["successful_requests"] == 1
        assert state["stats"]["total_tokens"] == 15
        assert state["active_account"]["id"] == acct["id"]
        assert state["accounts"][0]["request_count"] == 1
        assert state["accounts"][0]["total_tokens"] == 15
        assert state["settings"]["gateway_rpm_limit"] == 777

        # Stored key is decryptable and usable through a real request on the
        # new transport (account test endpoint).
        env2.clear_cookies()
        env2.transport.handler = lambda rec: ok_chat_response(
            prompt_tokens=2, completion_tokens=1
        )
        tested = env2.client.post(
            f"/api/accounts/{acct['id']}/test", headers=env2.gateway_headers
        )
        assert tested.status_code == 200, tested.text
        summary = tested.json()
        assert summary["ok"] is True
        assert summary["status"] == 200
        assert env2.transport.call_count == 1
        req = env2.transport.requests[0]
        assert req.authorization == f"Bearer {upstream_secret}"
        assert req.json["model"] == UPSTREAM_MODEL

        # New request was recorded alongside persisted history.
        env2.wait_until(lambda: env2.count("requests", "status > 0") == 2)
        state = env2.client.get("/api/state", headers=env2.gateway_headers).json()
        assert state["stats"]["total_requests"] == 2
        assert state["stats"]["successful_requests"] == 2
        assert state["stats"]["total_tokens"] == 18

        # Launcher ticket still works with the same launcher key.
        ticket_resp = env2.client.post(
            "/api/auth/ticket", headers={"X-Launcher-Token": launcher_key}
        )
        assert ticket_resp.status_code == 200, ticket_resp.text
        assert UPSTREAM_KEY not in ticket_resp.text
