"""Authentication, session cookie, CSRF and launcher ticket tests."""
from __future__ import annotations

import hashlib
import stat
import time

import pytest

from backend.app.config import APP_VERSION
from backend.app.security import create_session, validate_session
from conftest import (
    MASK,
    UPSTREAM_BASE,
    UPSTREAM_KEY,
    UPSTREAM_MODEL,
    assert_openai_error,
    find_set_cookie,
)


# ---------------------------------------------------------------------------
# Public / unauthenticated endpoints
# ---------------------------------------------------------------------------


def test_healthz_is_public_and_has_expected_shape(env):
    resp = env.client.get("/healthz")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "ok"
    assert data["service"] == "tokenrouter-command-center"
    assert data["version"] == APP_VERSION
    assert isinstance(data["time"], (int, float))
    assert abs(data["time"] - time.time()) < 10


@pytest.mark.parametrize(
    "method,path,kwargs",
    [
        ("GET", "/api/accounts", {}),
        ("GET", "/api/accounts/1", {}),
        ("POST", "/api/accounts", {"json": {}}),
        ("PUT", "/api/accounts/1", {"json": {}}),
        ("DELETE", "/api/accounts/1", {}),
        ("POST", "/api/accounts/1/activate", {}),
        ("POST", "/api/accounts/1/deactivate", {}),
        ("POST", "/api/accounts/1/toggle", {}),
        ("POST", "/api/accounts/1/test", {}),
        ("GET", "/api/settings", {}),
        ("PUT", "/api/settings", {"json": {}}),
        ("GET", "/api/state", {}),
        ("GET", "/api/monitoring", {}),
        ("POST", "/api/monitoring/health-check", {}),
        ("POST", "/api/monitoring/providers/TokenRouter/clear-cooldown", {}),
        ("GET", "/api/history", {}),
        ("GET", "/api/history/facets", {}),
        ("GET", "/api/hermes", {}),
        ("POST", "/api/hermes/key", {}),
        ("POST", "/api/hermes/test", {}),
        ("GET", "/api/auth/me", {}),
        ("POST", "/api/auth/logout", {}),
        ("POST", "/api/auth/rotate-key", {"json": {}}),
        ("GET", "/api/system/service", {}),
        ("POST", "/api/system/autostart", {"json": {"enabled": True}}),
    ],
)
def test_api_endpoints_require_auth(env, method, path, kwargs):
    resp = env.client.request(method, path, **kwargs)
    assert resp.status_code == 401, f"{method} {path} -> {resp.status_code}: {resp.text}"
    body = resp.json()
    assert "detail" in body
    assert env.gateway_key not in resp.text
    assert env.launcher_key not in resp.text


@pytest.mark.parametrize(
    "method,path,kwargs",
    [
        ("GET", "/v1/models", {}),
        (
            "POST",
            "/v1/chat/completions",
            {
                "json": {
                    "model": "deepseek-free",
                    "messages": [{"role": "user", "content": "hi"}],
                }
            },
        ),
    ],
)
def test_v1_requires_bearer_gateway_key_with_openai_error(env, method, path, kwargs):
    # No credentials at all.
    resp = env.client.request(method, path, **kwargs)
    err = assert_openai_error(resp, status=401)
    assert env.gateway_key not in resp.text
    assert "www-authenticate" in {k.lower() for k in resp.headers}

    # Wrong gateway key; the rejected value must never be echoed.
    wrong = "trcc_wrong_gateway_key_abcdef123456"
    resp = env.client.request(
        method, path, headers={"Authorization": f"Bearer {wrong}"}, **kwargs
    )
    assert_openai_error(resp, status=401)
    assert wrong not in resp.text
    assert env.gateway_key not in resp.text
    assert env.transport.call_count == 0


def test_v1_rejects_session_cookie_without_bearer(env):
    login = env.client.post("/api/auth/login", json={"key": env.gateway_key})
    assert login.status_code == 200
    resp = env.client.get("/v1/models")
    assert_openai_error(resp, status=401)
    assert env.transport.call_count == 0


# ---------------------------------------------------------------------------
# Login / sessions / cookies
# ---------------------------------------------------------------------------


def test_login_sets_httponly_samesite_strict_cookie(env):
    resp = env.client.post("/api/auth/login", json={"key": env.gateway_key})
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["ok"] is True
    assert isinstance(data["expires_at"], float)
    assert data["expires_at"] > time.time()
    assert env.gateway_key not in resp.text

    header = find_set_cookie(resp, "trcc_session")
    lower = header.lower()
    assert "httponly" in lower
    assert "samesite=strict" in lower
    assert "path=/" in lower
    assert "max-age=86400" in lower

    cookie_value = env.client.cookies.get("trcc_session")
    assert cookie_value
    assert cookie_value != env.gateway_key
    assert env.gateway_key not in cookie_value

    # Sessions are stored as hashes, never as the raw cookie token.
    rows = env.db.query_all("SELECT token_hash FROM sessions")
    assert len(rows) == 1
    assert rows[0]["token_hash"] == hashlib.sha256(cookie_value.encode()).hexdigest()
    assert rows[0]["token_hash"] != cookie_value
    assert env.gateway_key not in str(rows)


def test_login_wrong_key_returns_401_without_echoing_secret(env):
    wrong = "trcc_definitely_wrong_key_123456789"
    resp = env.client.post("/api/auth/login", json={"key": wrong})
    assert resp.status_code == 401
    assert "invalid" in resp.json()["detail"].lower()
    assert wrong not in resp.text
    assert env.gateway_key not in resp.text
    assert env.client.cookies.get("trcc_session") is None

    # Malformed payloads are rejected without server errors.
    assert env.client.post("/api/auth/login", json={}).status_code == 400
    assert env.client.post("/api/auth/login", content=b"not-json").status_code == 400


def test_cookie_authenticates_get_and_bearer_works_without_csrf(env):
    login = env.client.post("/api/auth/login", json={"key": env.gateway_key})
    assert login.status_code == 200

    me = env.client.get("/api/auth/me")
    assert me.status_code == 200
    me_data = me.json()
    assert me_data["authenticated"] is True
    assert me_data["method"] == "session"
    assert isinstance(me_data["expires_at"], float)
    assert me_data["key_file"].endswith("gateway.key")

    accounts = env.client.get("/api/accounts")
    assert accounts.status_code == 200
    assert accounts.json() == {"accounts": []}

    # Bearer auth works without any cookie or CSRF header.
    env.clear_cookies()
    me = env.client.get("/api/auth/me", headers=env.gateway_headers)
    assert me.status_code == 200
    assert me.json()["method"] == "bearer"
    assert me.json()["expires_at"] is None

    payload = {
        "name": "Bearer Account",
        "provider": "TokenRouter",
        "base_url": UPSTREAM_BASE,
        "model": UPSTREAM_MODEL,
        "api_key": UPSTREAM_KEY,
    }
    created = env.client.post("/api/accounts", json=payload, headers=env.gateway_headers)
    assert created.status_code == 201, created.text


def test_cookie_mutations_require_csrf_header_and_same_origin(env):
    login = env.client.post("/api/auth/login", json={"key": env.gateway_key})
    assert login.status_code == 200

    payload = {
        "name": "Cookie Account",
        "provider": "TokenRouter",
        "base_url": UPSTREAM_BASE,
        "model": UPSTREAM_MODEL,
        "api_key": UPSTREAM_KEY,
    }

    # Cookie auth without X-TRCC-CSRF is rejected.
    resp = env.client.post("/api/accounts", json=payload)
    assert resp.status_code == 403
    assert "csrf" in resp.json()["detail"].lower()

    # Cross-origin Origin header is rejected even with CSRF header.
    resp = env.client.post(
        "/api/accounts",
        json=payload,
        headers={"X-TRCC-CSRF": "1", "Origin": "http://evil.example"},
    )
    assert resp.status_code == 403

    # Correct CSRF header succeeds with cookie auth.
    resp = env.client.post(
        "/api/accounts", json=payload, headers={"X-TRCC-CSRF": "1"}
    )
    assert resp.status_code == 201, resp.text
    assert env.client.cookies.get("trcc_session")

    # Settings mutation follows the same rule.
    resp = env.client.put("/api/settings", json={"gateway_rpm_limit": 123})
    assert resp.status_code == 403
    resp = env.client.put(
        "/api/settings",
        json={"gateway_rpm_limit": 123},
        headers={"X-TRCC-CSRF": "1"},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["gateway_rpm_limit"] == 123


def test_logout_revokes_session_and_clears_cookie(env):
    login = env.client.post("/api/auth/login", json={"key": env.gateway_key})
    assert login.status_code == 200
    old_cookie = env.client.cookies.get("trcc_session")
    assert old_cookie
    assert env.db.scalar("SELECT COUNT(*) FROM sessions") == 1

    # Cookie logout without CSRF header is rejected.
    resp = env.client.post("/api/auth/logout")
    assert resp.status_code == 403
    assert env.db.scalar("SELECT COUNT(*) FROM sessions") == 1

    resp = env.client.post("/api/auth/logout", headers={"X-TRCC-CSRF": "1"})
    assert resp.status_code == 200
    assert resp.json() == {"ok": True}
    cookie_header = find_set_cookie(resp, "trcc_session").lower()
    assert "max-age=0" in cookie_header or "expires=" in cookie_header
    assert env.db.scalar("SELECT COUNT(*) FROM sessions") == 0

    # Old cookie token no longer works even if replayed manually.
    env.clear_cookies()
    replay = env.client.get(
        "/api/accounts", headers={"Cookie": f"trcc_session={old_cookie}"}
    )
    assert replay.status_code == 401

    # Bearer logout does not require CSRF and returns ok.
    resp = env.client.post("/api/auth/logout", headers=env.gateway_headers)
    assert resp.status_code == 200
    assert resp.json() == {"ok": True}


def test_expired_session_is_rejected_and_cleaned_up(env):
    login = env.client.post("/api/auth/login", json={"key": env.gateway_key})
    assert login.status_code == 200
    token = env.client.cookies.get("trcc_session")
    env.db.execute("UPDATE sessions SET expires_at = ?", (time.time() - 5,))

    resp = env.client.get(
        "/api/accounts", headers={"Cookie": f"trcc_session={token}"}
    )
    assert resp.status_code == 401
    assert env.db.scalar("SELECT COUNT(*) FROM sessions") == 0


# ---------------------------------------------------------------------------
# Launcher tickets
# ---------------------------------------------------------------------------


def test_ticket_endpoint_rejects_bad_launcher_token(env):
    resp = env.client.post("/api/auth/ticket")
    assert resp.status_code == 401
    bad = "trl_wrong_launcher_token_123456"
    resp = env.client.post(
        "/api/auth/ticket", headers={"X-Launcher-Token": bad}
    )
    assert resp.status_code == 401
    assert bad not in resp.text
    assert env.launcher_key not in resp.text
    assert env.gateway_key not in resp.text


def test_ticket_issue_exchange_sets_cookie_and_is_single_use(env):
    issued = env.client.post("/api/auth/ticket", headers=env.launcher_headers)
    assert issued.status_code == 200, issued.text
    assert "no-store" in issued.headers.get("cache-control", "").lower()
    data = issued.json()
    assert isinstance(data["ticket"], str) and len(data["ticket"]) >= 16
    assert data["expires_in"] == 120
    assert env.launcher_key not in issued.text
    assert env.gateway_key not in issued.text
    ticket = data["ticket"]
    assert ticket != env.launcher_key

    exchanged = env.client.post("/api/auth/exchange", json={"ticket": ticket})
    assert exchanged.status_code == 200, exchanged.text
    ex_data = exchanged.json()
    assert ex_data["ok"] is True
    assert isinstance(ex_data["expires_at"], float) and ex_data["expires_at"] > time.time()
    header = find_set_cookie(exchanged, "trcc_session")
    lower = header.lower()
    assert "httponly" in lower
    assert "samesite=strict" in lower
    assert "path=/" in lower
    assert "max-age=86400" in lower

    me = env.client.get("/api/auth/me")
    assert me.status_code == 200
    assert me.json()["method"] == "session"
    accounts = env.client.get("/api/accounts")
    assert accounts.status_code == 200

    # Ticket is consumed: a second exchange fails.
    env.clear_cookies()
    replay = env.client.post("/api/auth/exchange", json={"ticket": ticket})
    assert replay.status_code == 401
    assert ticket not in replay.text
    assert env.gateway_key not in replay.text


def test_exchange_rejects_invalid_and_expired_tickets(env):
    resp = env.client.post("/api/auth/exchange", json={"ticket": "nonexistent-ticket"})
    assert resp.status_code == 401
    assert "nonexistent-ticket" not in resp.text

    # Missing/empty ticket is a client error, not a 500.
    assert env.client.post("/api/auth/exchange", json={}).status_code == 400
    assert env.client.post("/api/auth/exchange", json={"ticket": ""}).status_code == 400

    issued = env.client.post("/api/auth/ticket", headers=env.launcher_headers)
    assert issued.status_code == 200
    ticket = issued.json()["ticket"]
    env.db.execute("UPDATE login_tickets SET expires_at = ?", (time.time() - 10,))
    expired = env.client.post("/api/auth/exchange", json={"ticket": ticket})
    assert expired.status_code == 401
    assert ticket not in expired.text
    assert env.client.cookies.get("trcc_session") is None


# ---------------------------------------------------------------------------
# Gateway key rotation
# ---------------------------------------------------------------------------

def _login(env, key: str | None = None):
    return env.client.post("/api/auth/login", json={"key": key or env.gateway_key})


def test_rotate_key_requires_current_key_and_csrf(env):
    login = _login(env)
    assert login.status_code == 200
    old_key = env.gateway_key
    new_key = "new_rotated_key_123456"

    # Missing CSRF header.
    resp = env.client.post(
        "/api/auth/rotate-key",
        json={"current_key": old_key, "new_key": new_key},
    )
    assert resp.status_code == 403

    # Wrong current key.
    resp = env.client.post(
        "/api/auth/rotate-key",
        json={"current_key": "wrong-current-key", "new_key": new_key},
        headers=env.csrf_headers,
    )
    assert resp.status_code == 403
    assert new_key not in resp.text
    assert env.state.gateway_key == old_key
    assert env.paths.gateway_key.read_text(encoding="utf-8") == old_key


def test_rotate_key_validates_new_key(env):
    assert _login(env).status_code == 200
    old_key = env.gateway_key
    for bad in ("abc", old_key, "has space key"):
        resp = env.client.post(
            "/api/auth/rotate-key",
            json={"current_key": old_key, "new_key": bad},
            headers=env.csrf_headers,
        )
        assert resp.status_code in (400, 422), f"{bad!r} -> {resp.status_code}"
        assert old_key not in resp.text
        assert env.paths.gateway_key.read_text(encoding="utf-8") == old_key


def test_rotate_key_updates_file_gateway_and_logins(env):
    assert _login(env).status_code == 200
    old_key = env.gateway_key
    new_key = "trcc_rotated_test_key_0123456789"
    other_session = create_session(env.db)[0]

    resp = env.client.post(
        "/api/auth/rotate-key",
        json={"current_key": old_key, "new_key": new_key},
        headers=env.csrf_headers,
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert "must use the new key" in body["message"].lower()
    assert body["sessions_revoked"] == 1
    assert old_key not in resp.text
    assert new_key not in resp.text
    assert env.state.gateway_key == new_key
    key_file = env.paths.gateway_key
    assert key_file.read_text(encoding="utf-8") == new_key
    assert stat.S_IMODE(key_file.stat().st_mode) == 0o600

    # Current browser session stays valid; other sessions are signed out.
    current_session = env.client.cookies.get("trcc_session")
    assert validate_session(env.db, current_session) is not None
    assert validate_session(env.db, other_session) is None

    env.client.cookies.clear()
    assert _login(env, old_key).status_code == 401
    assert _login(env, new_key).status_code == 200

    old_bearer = {"Authorization": f"Bearer {old_key}"}
    new_bearer = {"Authorization": f"Bearer {new_key}"}
    assert env.client.get("/v1/models", headers=old_bearer).status_code == 401
    assert env.client.get("/v1/models", headers=new_bearer).status_code == 200
