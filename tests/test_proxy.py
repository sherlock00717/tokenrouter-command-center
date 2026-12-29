"""Per-account outbound proxy settings, encryption, and real proxy routing."""
from __future__ import annotations

import base64
import json
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Iterator

import pytest

from conftest import (
    UPSTREAM_BASE,
    UPSTREAM_KEY,
    UPSTREAM_MODEL,
    assert_json_response,
    assert_openai_error,
)


class RecordingProxy:
    """Tiny real HTTP proxy that records requests and returns a chat completion."""

    def __init__(self, *, username: str = "proxyuser", password: str = "supersecretproxy") -> None:
        self.requests: list[dict[str, Any]] = []
        self.username = username
        self.password = password
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, fmt: str, *args: Any) -> None:  # noqa: A003
                return

            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length) if length else b""
                headers = {k.lower(): v for k, v in self.headers.items()}
                outer.requests.append(
                    {
                        "method": "POST",
                        "path": self.path,
                        "headers": headers,
                        "body": body,
                    }
                )
                payload = {
                    "id": "chatcmpl-proxy",
                    "object": "chat.completion",
                    "created": int(time.time()),
                    "model": "proxy-model",
                    "choices": [
                        {
                            "index": 0,
                            "message": {"role": "assistant", "content": "proxied"},
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {"prompt_tokens": 3, "completion_tokens": 2, "total_tokens": 5},
                }
                data = json.dumps(payload).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = int(self.server.server_address[1])
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @property
    def url(self) -> str:
        return f"http://{self.username}:{self.password}@127.0.0.1:{self.port}"

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)


@pytest.fixture
def recording_proxy() -> Iterator[RecordingProxy]:
    proxy = RecordingProxy()
    try:
        yield proxy
    finally:
        proxy.close()


def _closed_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _account_payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "name": "Account",
        "provider": "TokenRouter",
        "base_url": UPSTREAM_BASE,
        "model": UPSTREAM_MODEL,
        "api_key": UPSTREAM_KEY,
    }
    payload.update(overrides)
    return payload


def _update_payload(account: dict[str, Any], **overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "name": account["name"],
        "provider": account["provider"],
        "base_url": account["base_url"],
        "model": account["model"],
        "enabled": account["enabled"],
        "proxy_enabled": account["proxy_enabled"],
    }
    payload.update(overrides)
    return payload


def test_proxy_is_disabled_by_default_and_direct_connection_is_kept(env):
    acct = env.add_account("Direct")
    assert acct["proxy_enabled"] is False
    assert acct["proxy_configured"] is False
    assert acct["proxy_display"] == ""

    row = env.db.query_one(
        "SELECT proxy_enabled, proxy_url_encrypted, proxy_display FROM accounts WHERE id = ?",
        (acct["id"],),
    )
    assert row == {"proxy_enabled": 0, "proxy_url_encrypted": None, "proxy_display": ""}

    resp = env.chat()
    assert resp.status_code == 200, resp.text
    assert env.transport.call_count == 1
    assert env.transport.requests[0].origin == "http://127.0.0.1:9001"


def test_proxied_account_uses_real_proxy_and_direct_account_stays_direct(env, recording_proxy):
    proxied = env.add_account(
        "Proxied",
        proxy_enabled=True,
        proxy_url=recording_proxy.url,
    )
    direct = env.add_account("Direct")
    assert proxied["proxy_enabled"] is True
    assert proxied["proxy_configured"] is True
    assert proxied["proxy_display"] == f"http://127.0.0.1:{recording_proxy.port}"
    assert "supersecretproxy" not in json.dumps(proxied)
    assert "proxyuser" not in json.dumps(proxied)

    # Round-robin request 1 goes to the proxied account and through the real proxy.
    resp = env.chat()
    assert resp.status_code == 200, resp.text
    assert resp.json()["choices"][0]["message"]["content"] == "proxied"
    assert env.transport.call_count == 0
    assert len(recording_proxy.requests) == 1
    recorded = recording_proxy.requests[0]
    assert recorded["method"] == "POST"
    assert recorded["path"] == f"{UPSTREAM_BASE.rstrip('/')}/chat/completions"
    assert recorded["headers"]["authorization"] == f"Bearer {UPSTREAM_KEY}"
    token = base64.b64encode(b"proxyuser:supersecretproxy").decode("ascii")
    assert recorded["headers"]["proxy-authorization"] == f"Basic {token}"
    assert json.loads(recorded["body"].decode("utf-8"))["model"] == UPSTREAM_MODEL

    # Round-robin request 2 goes to the direct account through the normal client.
    resp = env.chat()
    assert resp.status_code == 200, resp.text
    assert env.transport.call_count == 1
    assert len(recording_proxy.requests) == 1

    rows = env.db.query_all(
        "SELECT account_name, ok FROM requests WHERE kind = 'gateway' ORDER BY id ASC"
    )
    assert [row["account_name"] for row in rows] == ["Proxied", "Direct"]
    assert all(row["ok"] == 1 for row in rows)

    # The account Test button also uses the configured proxy.
    test_resp = env.client.post(
        f"/api/accounts/{proxied['id']}/test", headers=env.gateway_headers
    )
    result = assert_json_response(test_resp)
    assert result["ok"] is True
    assert len(recording_proxy.requests) == 2
    _ = direct


def test_proxy_url_is_encrypted_and_never_returned(env, recording_proxy):
    secret = "supersecretproxy"
    proxy_url = recording_proxy.url
    acct = env.add_account("Encrypted Proxy", proxy_enabled=True, proxy_url=proxy_url)

    row = env.db.query_one(
        "SELECT proxy_url_encrypted, proxy_enabled, proxy_display FROM accounts WHERE id = ?",
        (acct["id"],),
    )
    cipher_text = bytes(row["proxy_url_encrypted"])
    assert cipher_text.startswith(b"gAAAA")
    assert secret.encode() not in cipher_text
    assert b"proxyuser" not in cipher_text
    assert env.state.crypto.decrypt(cipher_text) == proxy_url
    assert row["proxy_enabled"] == 1
    assert row["proxy_display"] == f"http://127.0.0.1:{recording_proxy.port}"
    assert env.files_containing(secret) == []
    assert env.files_containing("proxyuser") == []

    endpoints = [
        "/api/accounts",
        f"/api/accounts/{acct['id']}",
        "/api/state",
        "/api/monitoring",
        "/api/hermes",
    ]
    for url in endpoints:
        resp = env.client.get(url, headers=env.gateway_headers)
        assert resp.status_code == 200, f"{url} -> {resp.status_code}"
        assert secret not in resp.text, f"proxy password leaked by {url}"
        assert "proxyuser" not in resp.text, f"proxy username leaked by {url}"
        assert "proxy_url_encrypted" not in resp.text, f"ciphertext leaked by {url}"

    # Replacing the proxy URL re-encrypts the new value; the old secret stays absent.
    replacement = f"http://newuser:newproxysecret@127.0.0.1:{recording_proxy.port}"
    updated = env.client.put(
        f"/api/accounts/{acct['id']}",
        json=_update_payload(acct, proxy_url=replacement),
        headers=env.gateway_headers,
    )
    assert updated.status_code == 200, updated.text
    assert "newproxysecret" not in updated.text
    row = env.db.query_one(
        "SELECT proxy_url_encrypted, proxy_display FROM accounts WHERE id = ?",
        (acct["id"],),
    )
    assert env.state.crypto.decrypt(bytes(row["proxy_url_encrypted"])) == replacement
    assert env.files_containing("newproxysecret") == []
    assert env.files_containing("newuser") == []


def test_edit_keeps_saved_proxy_and_toggle_switches_between_proxy_and_direct(env, recording_proxy):
    acct = env.add_account("Toggle Proxy", proxy_enabled=True, proxy_url=recording_proxy.url)

    # Omitting proxy_url keeps the stored URL.
    kept = env.client.put(
        f"/api/accounts/{acct['id']}",
        json=_update_payload(acct, name="Toggle Proxy Renamed"),
        headers=env.gateway_headers,
    )
    assert kept.status_code == 200, kept.text
    kept_data = kept.json()
    assert kept_data["proxy_enabled"] is True
    assert kept_data["proxy_configured"] is True
    assert kept_data["proxy_display"] == f"http://127.0.0.1:{recording_proxy.port}"

    resp = env.chat()
    assert resp.status_code == 200, resp.text
    assert len(recording_proxy.requests) == 1
    assert env.transport.call_count == 0

    # Turning the proxy off keeps the saved URL but uses the direct connection.
    off = env.client.put(
        f"/api/accounts/{acct['id']}",
        json=_update_payload(kept_data, proxy_enabled=False),
        headers=env.gateway_headers,
    )
    assert off.status_code == 200, off.text
    off_data = off.json()
    assert off_data["proxy_enabled"] is False
    assert off_data["proxy_configured"] is True
    assert env.chat().status_code == 200
    assert len(recording_proxy.requests) == 1
    assert env.transport.call_count == 1

    # Turning it back on without a new URL reuses the saved proxy.
    on = env.client.put(
        f"/api/accounts/{acct['id']}",
        json=_update_payload(off_data, proxy_enabled=True),
        headers=env.gateway_headers,
    )
    assert on.status_code == 200, on.text
    assert on.json()["proxy_enabled"] is True
    assert env.chat().status_code == 200
    assert len(recording_proxy.requests) == 2
    assert env.transport.call_count == 1


def test_proxy_url_can_be_saved_while_disabled(env):
    acct = env.add_account(
        "Saved Off",
        proxy_enabled=False,
        proxy_url="http://127.0.0.1:8080",
    )
    assert acct["proxy_enabled"] is False
    assert acct["proxy_configured"] is True
    assert acct["proxy_display"] == "http://127.0.0.1:8080"
    assert env.chat().status_code == 200
    assert env.transport.call_count == 1


def test_proxy_validation_rules(env):
    # Enabling without a URL is rejected.
    resp = env.client.post(
        "/api/accounts",
        json=_account_payload(proxy_enabled=True),
        headers=env.gateway_headers,
    )
    assert resp.status_code == 400
    assert "proxy_url" in resp.json()["detail"]

    bad_urls = [
        "ftp://proxy.example.com:21",
        "http://",
        "http://proxy.example.com:8080/path",
        "http://proxy.example.com:8080/?x=1",
        "http://proxy.example.com:8080/#frag",
        "http://proxy.example.com:99999",
        "http://user:secret pass@proxy.example.com:8080",
        "socks4://proxy.example.com:1080",
    ]
    for bad in bad_urls:
        resp = env.client.post(
            "/api/accounts",
            json=_account_payload(proxy_enabled=True, proxy_url=bad),
            headers=env.gateway_headers,
        )
        assert resp.status_code == 400, f"{bad!r} -> {resp.status_code}: {resp.text}"
        assert "secret pass" not in resp.text

    # A stored URL is required before an account can enable its proxy.
    acct = env.add_account("No Proxy")
    resp = env.client.put(
        f"/api/accounts/{acct['id']}",
        json=_update_payload(acct, proxy_enabled=True),
        headers=env.gateway_headers,
    )
    assert resp.status_code == 400
    assert "proxy_url" in resp.json()["detail"]


def test_unreachable_proxy_returns_clear_error_without_leaking_url(env):
    port = _closed_port()
    proxy_url = f"http://user:topsecretproxy@127.0.0.1:{port}"
    acct = env.add_account("Bad Proxy", proxy_enabled=True, proxy_url=proxy_url)
    resp = env.chat()
    assert resp.status_code == 502
    err = assert_openai_error(resp, status=502, code="proxy_unreachable")
    assert "topsecretproxy" not in resp.text
    assert proxy_url not in resp.text
    assert "proxy" in err["message"].lower()
    assert env.transport.call_count == 0

    row = env.db.query_one(
        "SELECT error, error_code FROM requests ORDER BY id DESC LIMIT 1"
    )
    assert row["error_code"] == "proxy_unreachable"
    assert "topsecretproxy" not in (row["error"] or "")
    detail = env.client.get(
        f"/api/accounts/{acct['id']}", headers=env.gateway_headers
    ).json()
    assert "topsecretproxy" not in (detail.get("last_error") or "")
