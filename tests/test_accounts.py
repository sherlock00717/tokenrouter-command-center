"""Accounts CRUD, encryption at rest, activation rules and permissions."""
from __future__ import annotations

import os
import stat
import time
from pathlib import Path

import pytest

from conftest import (
    MASK,
    SECOND_UPSTREAM_BASE,
    SECOND_UPSTREAM_KEY,
    UPSTREAM_BASE,
    UPSTREAM_KEY,
    UPSTREAM_MODEL,
    assert_json_response,
)

PUBLIC_ACCOUNT_KEYS = {
    "id",
    "name",
    "provider",
    "base_url",
    "model",
    "enabled",
    "is_active",
    "connection_status",
    "last_status",
    "last_error",
    "last_error_at",
    "last_success_at",
    "last_latency_ms",
    "quota_rpm",
    "quota_tpm",
    "daily_token_limit",
    "monthly_token_limit",
    "provider_rpm_limit",
    "provider_tpm_limit",
    "provider_limit_source",
    "proxy_enabled",
    "proxy_mode",
    "proxy_configured",
    "proxy_display",
    "api_key_masked",
    "created_at",
    "updated_at",
}


def _update_payload(account: dict, **overrides) -> dict:
    payload = {
        "name": account["name"],
        "provider": account["provider"],
        "base_url": account["base_url"],
        "model": account["model"],
    }
    payload.update(overrides)
    return payload


def _assert_no_secret_fields(account: dict) -> None:
    assert "api_key" not in account
    assert "api_key_encrypted" not in account
    assert account["api_key_masked"] == MASK


# ---------------------------------------------------------------------------
# Create / read / encryption at rest
# ---------------------------------------------------------------------------


def test_create_account_persists_and_returns_public_shape(env):
    secret = "sk-very-secret-create-key-9f8e7d6c"
    resp = env.client.post(
        "/api/accounts",
        json={
            "name": "Main Account",
            "provider": "TokenRouter",
            "base_url": UPSTREAM_BASE,
            "model": UPSTREAM_MODEL,
            "api_key": secret,
        },
        headers=env.gateway_headers,
    )
    assert resp.status_code == 201, resp.text
    acct = resp.json()
    assert PUBLIC_ACCOUNT_KEYS <= set(acct.keys())
    _assert_no_secret_fields(acct)
    assert secret not in resp.text
    assert acct["name"] == "Main Account"
    assert acct["provider"] == "TokenRouter"
    assert acct["base_url"] == UPSTREAM_BASE
    assert acct["model"] == UPSTREAM_MODEL
    assert acct["enabled"] is True
    assert acct["is_active"] is True  # first account auto-activates
    assert acct["connection_status"] == "unknown"
    assert acct["quota_rpm"] is None
    assert acct["proxy_enabled"] is False
    assert acct["proxy_mode"] == "direct"
    assert acct["proxy_configured"] is False
    assert acct["proxy_display"] == ""
    assert acct["last_status"] is None
    assert isinstance(acct["created_at"], float)
    assert isinstance(acct["updated_at"], float)

    # Persisted and readable.
    fetched = env.client.get(
        f"/api/accounts/{acct['id']}", headers=env.gateway_headers
    )
    assert fetched.status_code == 200
    assert fetched.json()["id"] == acct["id"]
    assert secret not in fetched.text

    listed = env.get_accounts()
    assert [a["id"] for a in listed] == [acct["id"]]
    assert listed[0]["is_active"] is True

    # Provider state row is initialised on account creation.
    assert env.db.scalar(
        "SELECT COUNT(*) FROM provider_state WHERE provider = ?", ("TokenRouter",)
    ) == 1

    # Database stores ciphertext, decryptable only with the app's master key.
    row = env.db.query_one(
        "SELECT api_key_encrypted FROM accounts WHERE id = ?", (acct["id"],)
    )
    ciphertext = bytes(row["api_key_encrypted"])
    assert isinstance(row["api_key_encrypted"], (bytes, bytearray, memoryview))
    assert secret.encode() not in ciphertext
    assert ciphertext != secret.encode()
    assert ciphertext.startswith(b"gAAAA")  # Fernet token marker
    assert env.state.crypto.decrypt(ciphertext) == secret

    from backend.app.security import CryptoBox

    other = CryptoBox(env.home / "other-master.key")
    with pytest.raises(Exception):
        other.decrypt(ciphertext)


def test_plaintext_api_key_absent_from_storage_and_all_api_responses(env):
    secret = "sk-super-secret-material-abc123456789"
    acct = env.add_account("Encrypted", api_key=secret)
    # Give the account a small history so exports/stats have data.
    chat = env.chat()
    assert chat.status_code == 200

    # SQLite files plus every other file under the private home directory.
    for suffix in ("", "-wal", "-shm"):
        db_file = Path(f"{env.paths.database}{suffix}")
        if db_file.exists():
            assert secret.encode() not in db_file.read_bytes(), (
                f"plaintext API key found in {db_file.name}"
            )
    assert env.files_containing(secret) == [], (
        "plaintext API key found on disk: "
        f"{[str(p) for p in env.files_containing(secret)]}"
    )

    endpoints = [
        "/api/accounts",
        f"/api/accounts/{acct['id']}",
        "/api/state",
        "/api/monitoring",
        "/api/settings",
        "/api/hermes",
        "/api/history",
        "/api/history?format=json",
        "/api/history?format=csv",
        "/api/history/facets",
    ]
    for url in endpoints:
        resp = env.client.get(url, headers=env.gateway_headers)
        assert resp.status_code == 200, f"{url} -> {resp.status_code}: {resp.text[:300]}"
        assert secret not in resp.text, f"API key leaked by {url}"
        assert env.gateway_key not in resp.text, f"gateway key leaked by {url}"

    # Account JSON never carries raw/encrypted key fields.
    for account in env.get_accounts():
        _assert_no_secret_fields(account)
    detail = env.client.get(
        f"/api/accounts/{acct['id']}", headers=env.gateway_headers
    ).json()
    _assert_no_secret_fields(detail)


def test_private_directory_and_file_permissions(env):
    acct = env.add_account("Perms")
    assert env.chat().status_code == 200
    _ = acct

    def mode(path: Path) -> int:
        return stat.S_IMODE(os.stat(path).st_mode)

    assert mode(env.paths.home) == 0o700
    assert mode(env.paths.backups_dir) == 0o700
    for path in (
        env.paths.database,
        env.paths.master_key,
        env.paths.gateway_key,
        env.paths.launcher_key,
    ):
        assert path.exists(), f"missing {path}"
        assert mode(path) == 0o600, f"{path.name} mode {oct(mode(path))}"
    for db_file in env.sqlite_files():
        assert mode(db_file) == 0o600, f"{db_file.name} mode {oct(mode(db_file))}"

    # The gateway key is only in its file, never in SQLite or other secrets.
    assert env.files_containing(env.gateway_key) == [env.paths.gateway_key]
    assert env.files_containing(env.launcher_key) == [env.paths.launcher_key]


# ---------------------------------------------------------------------------
# Edit semantics
# ---------------------------------------------------------------------------


def test_edit_with_blank_or_missing_api_key_preserves_existing_key(env):
    acct = env.add_active_account("Editable", api_key=UPSTREAM_KEY)

    new_base = SECOND_UPSTREAM_BASE
    new_model = "deepseek/edited-model-v2"
    payload = _update_payload(
        acct,
        name="Edited Name",
        base_url=new_base,
        model=new_model,
        api_key="",
        quota_rpm=12,
        quota_tpm=3400,
        daily_token_limit=56000,
        monthly_token_limit=780000,
        provider_rpm_limit=60,
        provider_tpm_limit=100000,
        provider_limit_source="user",
    )
    resp = env.client.put(
        f"/api/accounts/{acct['id']}", json=payload, headers=env.gateway_headers
    )
    assert resp.status_code == 200, resp.text
    updated = resp.json()
    _assert_no_secret_fields(updated)
    assert updated["name"] == "Edited Name"
    assert updated["base_url"] == new_base
    assert updated["model"] == new_model
    assert updated["quota_rpm"] == 12
    assert updated["quota_tpm"] == 3400
    assert updated["daily_token_limit"] == 56000
    assert updated["monthly_token_limit"] == 780000
    assert updated["provider_rpm_limit"] == 60
    assert updated["provider_tpm_limit"] == 100000
    assert updated["provider_limit_source"] == "user"
    assert UPSTREAM_KEY not in resp.text

    row = env.db.query_one(
        "SELECT api_key_encrypted FROM accounts WHERE id = ?", (acct["id"],)
    )
    assert env.state.crypto.decrypt(bytes(row["api_key_encrypted"])) == UPSTREAM_KEY

    # Omitted api_key (None) also preserves the key.
    payload2 = _update_payload(updated, name="Edited Again")
    resp = env.client.put(
        f"/api/accounts/{acct['id']}", json=payload2, headers=env.gateway_headers
    )
    assert resp.status_code == 200, resp.text
    row = env.db.query_one(
        "SELECT api_key_encrypted FROM accounts WHERE id = ?", (acct["id"],)
    )
    assert env.state.crypto.decrypt(bytes(row["api_key_encrypted"])) == UPSTREAM_KEY

    # Gateway call now uses the edited base URL, model and the preserved key.
    resp = env.chat()
    assert resp.status_code == 200, resp.text
    assert env.transport.call_count == 1
    req = env.transport.requests[0]
    assert req.origin == "http://127.0.0.1:9002"
    assert req.path == "/v1/chat/completions"
    assert req.authorization == f"Bearer {UPSTREAM_KEY}"
    assert req.json["model"] == new_model


def test_edit_with_new_api_key_replaces_key(env):
    acct = env.add_active_account("Rotating", api_key=UPSTREAM_KEY)
    new_secret = "sk-replacement-key-1122334455"
    resp = env.client.put(
        f"/api/accounts/{acct['id']}",
        json=_update_payload(acct, api_key=new_secret),
        headers=env.gateway_headers,
    )
    assert resp.status_code == 200, resp.text
    assert new_secret not in resp.text
    assert UPSTREAM_KEY not in resp.text
    assert resp.json()["api_key_masked"] == MASK

    row = env.db.query_one(
        "SELECT api_key_encrypted FROM accounts WHERE id = ?", (acct["id"],)
    )
    ciphertext = bytes(row["api_key_encrypted"])
    assert env.state.crypto.decrypt(ciphertext) == new_secret
    assert new_secret.encode() not in ciphertext
    assert env.files_containing(new_secret) == []
    assert env.files_containing(UPSTREAM_KEY) == []

    assert env.chat().status_code == 200
    assert env.transport.requests[0].authorization == f"Bearer {new_secret}"


# ---------------------------------------------------------------------------
# Many accounts, delete, activation rules
# ---------------------------------------------------------------------------


def test_many_accounts_no_low_hard_limit_and_delete(env):
    ids = []
    for i in range(10):
        acct = env.add_account(
            f"Account {i:02d}",
            api_key=f"sk-load-test-key-{i:04d}",
            base_url=f"http://127.0.0.1:{9100 + i}/v1",
        )
        assert acct["enabled"] is True
        ids.append(acct["id"])

    accounts = env.get_accounts()
    assert len(accounts) == 10
    # Active accounts first, then by id ascending.
    assert accounts[0]["id"] == ids[0]
    assert [a["id"] for a in accounts[1:]] == ids[1:]
    assert all(a["is_active"] for a in accounts)
    assert env.db.scalar("SELECT SUM(is_active) FROM accounts") == 10

    victim = ids[5]
    deleted = env.client.delete(
        f"/api/accounts/{victim}", headers=env.gateway_headers
    )
    assert deleted.status_code == 200
    assert deleted.json() == {"ok": True}
    remaining = env.get_accounts()
    assert len(remaining) == 9
    assert victim not in {a["id"] for a in remaining}

    # Missing accounts return 404 for every account-scoped operation.
    assert env.client.get(
        f"/api/accounts/{victim}", headers=env.gateway_headers
    ).status_code == 404
    assert env.client.put(
        f"/api/accounts/{victim}",
        json=_update_payload(accounts[0]),
        headers=env.gateway_headers,
    ).status_code == 404
    assert env.client.delete(
        f"/api/accounts/{victim}", headers=env.gateway_headers
    ).status_code == 404
    assert env.client.post(
        f"/api/accounts/{victim}/activate", headers=env.gateway_headers
    ).status_code == 404
    assert env.client.post(
        f"/api/accounts/{victim}/deactivate", headers=env.gateway_headers
    ).status_code == 404
    assert env.client.post(
        f"/api/accounts/{victim}/toggle", headers=env.gateway_headers
    ).status_code == 404
    assert env.client.post(
        f"/api/accounts/{victim}/test", headers=env.gateway_headers
    ).status_code == 404


def test_enabled_accounts_auto_active_and_activation_adds_to_rotation(env):
    first = env.add_account("First")
    second = env.add_account("Second")
    assert first["is_active"] is True
    assert second["is_active"] is True

    listed = env.get_accounts()
    assert [a["id"] for a in listed] == [first["id"], second["id"]]
    assert [a["is_active"] for a in listed] == [True, True]
    assert env.db.scalar("SELECT SUM(is_active) FROM accounts") == 2

    # Deactivating removes only that account from the rotation.
    resp = env.client.post(
        f"/api/accounts/{first['id']}/deactivate", headers=env.gateway_headers
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["is_active"] is False
    accounts = {a["id"]: a for a in env.get_accounts()}
    assert accounts[first["id"]]["is_active"] is False
    assert accounts[second["id"]]["is_active"] is True
    assert env.db.scalar("SELECT SUM(is_active) FROM accounts") == 1

    # Activating adds it back without clearing other active accounts.
    resp = env.client.post(
        f"/api/accounts/{first['id']}/activate", headers=env.gateway_headers
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["is_active"] is True
    accounts = {a["id"]: a for a in env.get_accounts()}
    assert accounts[first["id"]]["is_active"] is True
    assert accounts[second["id"]]["is_active"] is True
    assert env.db.scalar("SELECT SUM(is_active) FROM accounts") == 2

    # Activating an already active account is a no-op for the others.
    resp = env.client.post(
        f"/api/accounts/{second['id']}/activate", headers=env.gateway_headers
    )
    assert resp.status_code == 200
    accounts = {a["id"]: a for a in env.get_accounts()}
    assert accounts[first["id"]]["is_active"] is True
    assert accounts[second["id"]]["is_active"] is True


def test_cannot_activate_disabled_account(env):
    active = env.add_active_account("Active")
    disabled = env.add_account("Disabled", enabled=False)
    assert disabled["enabled"] is False
    assert disabled["is_active"] is False

    resp = env.client.post(
        f"/api/accounts/{disabled['id']}/activate", headers=env.gateway_headers
    )
    assert resp.status_code == 409
    assert "enable" in resp.json()["detail"].lower()

    accounts = {a["id"]: a for a in env.get_accounts()}
    assert accounts[active["id"]]["is_active"] is True
    assert accounts[disabled["id"]]["is_active"] is False


def test_toggle_clears_active_and_does_not_auto_reactivate(env):
    acct = env.add_active_account("Toggle Me")
    assert acct["is_active"] is True

    # Disabling the active account must clear active state.
    resp = env.client.post(
        f"/api/accounts/{acct['id']}/toggle", headers=env.gateway_headers
    )
    assert resp.status_code == 200, resp.text
    toggled = resp.json()
    assert toggled["enabled"] is False
    assert toggled["is_active"] is False
    assert env.db.scalar("SELECT SUM(is_active) FROM accounts") == 0

    # Gateway has no active account now.
    no_active = env.chat()
    assert no_active.status_code == 503
    assert no_active.json()["error"]["code"] == "no_active_account"
    assert env.transport.call_count == 0

    # Re-enabling does not silently reactivate.
    resp = env.client.post(
        f"/api/accounts/{acct['id']}/toggle", headers=env.gateway_headers
    )
    assert resp.status_code == 200
    toggled = resp.json()
    assert toggled["enabled"] is True
    assert toggled["is_active"] is False

    # Manual activate then deactivate endpoint clears active.
    resp = env.client.post(
        f"/api/accounts/{acct['id']}/activate", headers=env.gateway_headers
    )
    assert resp.status_code == 200
    assert resp.json()["is_active"] is True
    resp = env.client.post(
        f"/api/accounts/{acct['id']}/deactivate", headers=env.gateway_headers
    )
    assert resp.status_code == 200
    assert resp.json()["is_active"] is False
    assert env.db.scalar("SELECT SUM(is_active) FROM accounts") == 0


def test_put_disabling_active_account_clears_active(env):
    acct = env.add_active_account("Will Disable")
    resp = env.client.put(
        f"/api/accounts/{acct['id']}",
        json=_update_payload(acct, enabled=False),
        headers=env.gateway_headers,
    )
    assert resp.status_code == 200, resp.text
    updated = resp.json()
    assert updated["enabled"] is False
    assert updated["is_active"] is False
    assert env.db.scalar("SELECT SUM(is_active) FROM accounts") == 0


def test_first_enabled_account_activates_when_none_active(env):
    rc = env.add_account("RC", enabled=False)
    assert rc["is_active"] is False
    acct = env.add_account("Fresh")
    assert acct["is_active"] is True


def test_delete_active_clears_active_and_history_survives(env):
    acct = env.add_active_account("History Owner", api_key=UPSTREAM_KEY)
    resp = env.chat()
    assert resp.status_code == 200, resp.text
    env.wait_until(lambda: env.count("requests", "status > 0") == 1)
    req_row = env.request_rows()[0]
    assert req_row["account_id"] == acct["id"]
    assert req_row["account_name"] == "History Owner"

    deleted = env.client.delete(
        f"/api/accounts/{acct['id']}", headers=env.gateway_headers
    )
    assert deleted.status_code == 200
    assert env.get_accounts() == []
    assert env.db.scalar("SELECT COALESCE(SUM(is_active), 0) FROM accounts") == 0

    # History row keeps the snapshot name but the FK is nulled.
    after = env.request_rows()[0]
    assert after["id"] == req_row["id"]
    assert after["account_id"] is None
    assert after["account_name"] == "History Owner"
    assert after["status"] == 200
    assert after["ok"] == 1

    history = env.client.get("/api/history", headers=env.gateway_headers)
    assert history.status_code == 200, history.text
    data = history.json()
    assert data["total"] == 1
    item = data["items"][0]
    assert item["account_id"] is None
    assert item["account_name"] == "History Owner"
    assert item["account_identifier"] == "deleted"
    assert item["status"] == 200
    assert item["success"] is True

    # Upstream attempts cascaded nowhere (request still exists) and are intact.
    assert env.count("upstream_attempts") == 1

    # No active account remains -> 503, no upstream call.
    env.transport.clear()
    resp = env.chat()
    assert resp.status_code == 503
    assert resp.json()["error"]["code"] == "no_active_account"
    assert env.transport.call_count == 0

    # Stats/history remain available after deletion.
    state = env.client.get("/api/state", headers=env.gateway_headers).json()
    assert state["stats"]["total_requests"] == 1
    assert state["stats"]["successful_requests"] == 1
    assert state["active_account"] is None
