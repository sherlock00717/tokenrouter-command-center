"""System service inspection / autostart endpoints without touching systemd."""
from __future__ import annotations

from pathlib import Path

import pytest

UNIT_NAME = "tokenrouter-command-center.service"


def test_get_system_service_returns_shape_and_never_500s(env, monkeypatch, tmp_path):
    # Point HOME at an empty directory so no user unit can be discovered.
    fake_home = tmp_path / "fake-home"
    fake_home.mkdir()
    monkeypatch.setenv("HOME", str(fake_home))

    resp = env.client.get("/api/system/service", headers=env.gateway_headers)
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert set(data.keys()) >= {
        "unit_name",
        "installed",
        "active",
        "autostart_enabled",
        "available",
    }
    assert data["unit_name"] == UNIT_NAME
    assert isinstance(data["installed"], bool)
    assert isinstance(data["active"], bool)
    assert isinstance(data["autostart_enabled"], bool)
    assert isinstance(data["available"], bool)
    assert data["installed"] is False


def test_post_autostart_when_unit_absent_returns_409(env, monkeypatch, tmp_path):
    real_unit = Path.home() / ".config" / "systemd" / "user" / UNIT_NAME
    if real_unit.exists():
        pytest.skip(
            "refusing to exercise autostart endpoint because a real user unit exists"
        )

    fake_home = tmp_path / "empty-home"
    fake_home.mkdir()
    monkeypatch.setenv("HOME", str(fake_home))
    # Double-check the fake home really has no unit file.
    assert not (fake_home / ".config" / "systemd" / "user" / UNIT_NAME).exists()

    # Mutation auth: cookie without CSRF is rejected before any action.
    login = env.client.post("/api/auth/login", json={"key": env.gateway_key})
    assert login.status_code == 200
    denied = env.client.post(
        "/api/system/autostart", json={"enabled": True}
    )
    assert denied.status_code == 403
    env.clear_cookies()

    resp = env.client.post(
        "/api/system/autostart",
        json={"enabled": True},
        headers=env.gateway_headers,
    )
    assert resp.status_code == 409, f"{resp.status_code}: {resp.text}"
    detail = resp.json().get("detail", "")
    assert "unit" in detail.lower() or "not installed" in detail.lower()

    resp = env.client.post(
        "/api/system/autostart",
        json={"enabled": False},
        headers=env.gateway_headers,
    )
    assert resp.status_code == 409

    # Invalid payload is a 400 client error, not a 500.
    bad = env.client.post(
        "/api/system/autostart", json={}, headers=env.gateway_headers
    )
    assert bad.status_code == 400
