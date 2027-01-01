"""Input validation for accounts (base_url, API key) and settings."""
from __future__ import annotations

import pytest

from conftest import UPSTREAM_MODEL


def _create(env, **overrides):
    payload = {
        "name": "Validation Account",
        "provider": "TokenRouter",
        "base_url": "http://127.0.0.1:9001/v1",
        "model": UPSTREAM_MODEL,
        "api_key": "sk-validation-key-123456",
    }
    payload.update(overrides)
    return env.client.post("/api/accounts", json=payload, headers=env.gateway_headers)


# ---------------------------------------------------------------------------
# Account validation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad_url",
    [
        "http://example.com/v1",
        "http://api.example.com/v1",
        "http://10.20.30.40:8000/v1",
        "https://user:pass@api.example.com/v1",
        "https://user@api.example.com/v1",
        "http://user:pass@127.0.0.1:4000/v1",
        "https://user:pass@127.0.0.1:4000/v1",
        "",
    ],
)
def test_invalid_base_url_rejected_without_leaking_secrets(env, bad_url):
    secret_key = "sk-must-not-leak-validation-999"
    resp = _create(env, base_url=bad_url, api_key=secret_key)
    assert resp.status_code == 400, f"{bad_url!r} -> {resp.status_code}: {resp.text}"
    assert "detail" in resp.json()
    assert secret_key not in resp.text
    assert "pass@" not in resp.text
    assert "secret" not in resp.text
    assert env.get_accounts() == []


@pytest.mark.parametrize(
    "good_url",
    [
        "https://api.example.com/v1",
        "https://api.example.com:8443/v1",
        "http://127.0.0.1:4000/v1",
        "http://localhost:4000/v1",
        "http://[::1]:4000/v1",
    ],
)
def test_valid_base_urls_accepted(env, good_url):
    resp = _create(env, name=f"URL {good_url}", base_url=good_url)
    assert resp.status_code == 201, f"{good_url!r} -> {resp.status_code}: {resp.text}"
    acct = resp.json()
    assert acct["base_url"].rstrip("/") == good_url.rstrip("/")


def test_create_account_requires_api_key(env):
    payload = {
        "name": "No Key",
        "provider": "TokenRouter",
        "base_url": "http://127.0.0.1:9001/v1",
        "model": UPSTREAM_MODEL,
    }
    resp = env.client.post("/api/accounts", json=payload, headers=env.gateway_headers)
    assert resp.status_code == 400, resp.text
    assert env.get_accounts() == []

    resp = env.client.post(
        "/api/accounts",
        json={**payload, "api_key": ""},
        headers=env.gateway_headers,
    )
    assert resp.status_code == 400, resp.text
    assert env.get_accounts() == []

    resp = env.client.post(
        "/api/accounts",
        json={**payload, "api_key": "   "},
        headers=env.gateway_headers,
    )
    assert resp.status_code == 400, resp.text
    assert env.get_accounts() == []


@pytest.mark.parametrize("missing_field", ["name", "base_url", "model"])
def test_create_account_requires_core_fields(env, missing_field):
    payload = {
        "name": "Missing Field",
        "provider": "TokenRouter",
        "base_url": "http://127.0.0.1:9001/v1",
        "model": UPSTREAM_MODEL,
        "api_key": "sk-validation-key-123456",
    }
    payload.pop(missing_field)
    resp = env.client.post("/api/accounts", json=payload, headers=env.gateway_headers)
    assert resp.status_code == 400, resp.text
    assert env.get_accounts() == []


def test_create_account_rejects_unknown_fields_without_echoing_key(env):
    secret_key = "sk-unknown-field-secret-123"
    resp = _create(env, api_key=secret_key, unexpected_field="boom")
    assert resp.status_code == 400
    assert secret_key not in resp.text
    assert "boom" not in resp.text


def test_update_account_validates_base_url_and_keeps_existing_on_failure(env):
    acct = env.add_active_account("Original")
    payload = {
        "name": "Changed",
        "provider": acct["provider"],
        "base_url": "http://remote.example.com/v1",
        "model": acct["model"],
        "api_key": "",
    }
    resp = env.client.put(
        f"/api/accounts/{acct['id']}", json=payload, headers=env.gateway_headers
    )
    assert resp.status_code == 400, resp.text
    fetched = env.client.get(
        f"/api/accounts/{acct['id']}", headers=env.gateway_headers
    ).json()
    assert fetched["name"] == "Original"
    assert fetched["base_url"] == acct["base_url"]


# ---------------------------------------------------------------------------
# Settings validation
# ---------------------------------------------------------------------------


def test_settings_defaults_on_fresh_app(env_factory):
    with env_factory(apply_default_settings=False) as env:
        resp = env.client.get("/api/settings", headers=env.gateway_headers)
        assert resp.status_code == 200
        data = resp.json()
        assert data == {
            "gateway_rpm_limit": 20,
            "gateway_tpm_limit": 0,
            "gateway_concurrency": 2,
            "request_timeout_seconds": 120.0,
            "queue_timeout_seconds": 30.0,
            "max_retries": 2,
            "retry_base_delay_seconds": 1.0,
            "retry_max_delay_seconds": 30.0,
            "retry_after_max_wait_seconds": 10.0,
            "provider_cooldown_seconds": 30.0,
            "health_check_interval_seconds": 0,
            "auto_update_from_git": 0,
        }


def test_settings_partial_update_and_bad_values_preserve_existing(env_factory):
    with env_factory(apply_default_settings=False) as env:
        updated = env.client.put(
            "/api/settings",
            json={"gateway_rpm_limit": 77, "queue_timeout_seconds": 0.75},
            headers=env.gateway_headers,
        )
        assert updated.status_code == 200, updated.text
        body = updated.json()
        assert body["gateway_rpm_limit"] == 77
        assert body["queue_timeout_seconds"] == 0.75
        # Unspecified keys remain at defaults.
        assert body["gateway_concurrency"] == 2
        assert body["max_retries"] == 2
        assert body["request_timeout_seconds"] == 120.0
        baseline = env.get_settings()
        assert baseline == body

        bad_payloads = [
            {"gateway_rpm_limit": 0},
            {"gateway_rpm_limit": 100001},
            {"gateway_rpm_limit": "abc"},
            {"gateway_rpm_limit": 2.5},
            {"gateway_concurrency": 65},
            {"gateway_concurrency": True},
            {"gateway_tpm_limit": -1},
            {"max_retries": 6},
            {"max_retries": True},
            {"request_timeout_seconds": 0.5},
            {"queue_timeout_seconds": 0.05},
            {"retry_base_delay_seconds": 0.001},
            {"retry_max_delay_seconds": 0.01},
            {"retry_after_max_wait_seconds": -1},
            {"provider_cooldown_seconds": 0.5},
            {"health_check_interval_seconds": 29},
            {"health_check_interval_seconds": 10},
            {"unknown_setting": 5},
            {"retry_base_delay_seconds": 5.0, "retry_max_delay_seconds": 1.0},
            {"gateway_rpm_limit": None},
        ]
        for payload in bad_payloads:
            resp = env.client.put(
                "/api/settings", json=payload, headers=env.gateway_headers
            )
            assert resp.status_code == 400, (
                f"{payload!r} -> {resp.status_code}: {resp.text}"
            )
            assert resp.json().get("detail")
            assert env.get_settings() == baseline, f"bad payload mutated settings: {payload!r}"

        # Non-object payload rejected.
        resp = env.client.put(
            "/api/settings", json=[1, 2, 3], headers=env.gateway_headers
        )
        assert resp.status_code == 400
        assert env.get_settings() == baseline

        # Valid boundary values are accepted.
        resp = env.client.put(
            "/api/settings",
            json={
                "health_check_interval_seconds": 30,
                "max_retries": 0,
                "retry_after_max_wait_seconds": 0,
                "gateway_tpm_limit": 0,
            },
            headers=env.gateway_headers,
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["health_check_interval_seconds"] == 30
        assert resp.json()["max_retries"] == 0
        assert resp.json()["retry_after_max_wait_seconds"] == 0.0

        resp = env.client.put(
            "/api/settings",
            json={"health_check_interval_seconds": 0, "max_retries": 5},
            headers=env.gateway_headers,
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["health_check_interval_seconds"] == 0
        assert resp.json()["max_retries"] == 5
        # Earlier valid values remain intact.
        assert resp.json()["gateway_rpm_limit"] == 77
