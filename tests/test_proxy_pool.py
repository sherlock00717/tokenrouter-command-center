"""Automatic proxy pool, rotation on failure, and Tor routing."""
from __future__ import annotations

import contextlib
import json
import socket
import threading
import time
from typing import Any

import pytest

from conftest import UPSTREAM_BASE, UPSTREAM_MODEL, assert_openai_error
from test_proxy import RecordingProxy, _update_payload


@pytest.fixture
def recording_proxy():
    proxy = RecordingProxy()
    try:
        yield proxy
    finally:
        proxy.close()


def _closed_port() -> int:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = int(sock.getsockname()[1])
    sock.close()
    return port


def _import(env, text: str) -> dict[str, Any]:
    resp = env.client.post(
        "/api/proxies/import", json={"text": text}, headers=env.gateway_headers
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_import_parses_list_encrypts_urls_and_hides_secrets(env, recording_proxy):
    secret = "supersecretproxy"
    proxy_url = recording_proxy.url
    text = "\n".join(
        [
            "# comment line",
            "",
            proxy_url,
            "socks5://198.51.100.10:1080",
            proxy_url,  # duplicate
            "socks4://198.51.100.20:1080",  # unsupported by httpx
            "not-a-proxy",
            "http://user:anothersecret@198.51.100.30:8080",
        ]
    )
    result = _import(env, text)
    assert result["added"] == 3
    assert result["duplicate"] == 1
    assert result["unsupported"] == 1
    assert result["invalid"] == 1
    assert result["total"] == 3

    rows = env.db.query_all("SELECT * FROM proxy_pool ORDER BY id")
    assert len(rows) == 3
    blob = bytes(rows[0]["url_encrypted"])
    assert blob.startswith(b"gAAAA")
    assert secret.encode() not in blob
    assert env.state.crypto.decrypt(blob) == proxy_url
    assert rows[0]["display"] == f"http://127.0.0.1:{recording_proxy.port}"
    assert env.files_containing(secret) == []
    assert env.files_containing("anothersecret") == []

    resp = env.client.get("/api/proxies", headers=env.gateway_headers)
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["total"] == 3
    assert data["enabled"] == 3
    assert data["untried"] == 3
    assert secret not in resp.text
    assert "anothersecret" not in resp.text
    assert "url_encrypted" not in resp.text
    assert "url_hash" not in resp.text
    assert {row["display"] for row in data["proxies"]} == {
        f"http://127.0.0.1:{recording_proxy.port}",
        "socks5://198.51.100.10:1080",
        "http://198.51.100.30:8080",
    }
    assert data["tor"]["display"] == "socks5h://127.0.0.1:9050"
    assert isinstance(data["tor"]["available"], bool)

    # Delete one proxy and clear the pool.
    proxy_id = data["proxies"][0]["id"]
    deleted = env.client.delete(f"/api/proxies/{proxy_id}", headers=env.gateway_headers)
    assert deleted.status_code == 200, deleted.text
    cleared = env.client.post("/api/proxies/clear", headers=env.gateway_headers)
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["removed"] == 2
    assert env.count("proxy_pool") == 0


def test_pool_selects_working_proxy_and_rotates_after_failure(env, recording_proxy):
    dead_port = _closed_port()
    dead_url = f"http://user:deadsecret@127.0.0.1:{dead_port}"
    live_url = recording_proxy.url
    _import(env, f"{dead_url}\n{live_url}\n")

    acct = env.add_account("Pool Account", proxy_mode="pool")
    assert acct["proxy_mode"] == "pool"
    assert acct["proxy_enabled"] is True
    detail = env.client.get(
        f"/api/accounts/{acct['id']}", headers=env.gateway_headers
    ).json()
    assert detail["proxy_mode"] == "pool"

    resp = env.chat()
    assert resp.status_code == 200, resp.text
    assert resp.json()["choices"][0]["message"]["content"] == "proxied"
    assert env.transport.call_count == 0
    assert len(recording_proxy.requests) == 1

    rows = {
        row["display"]: row
        for row in env.db.query_all("SELECT * FROM proxy_pool ORDER BY id")
    }
    dead = rows[f"http://127.0.0.1:{dead_port}"]
    live = rows[f"http://127.0.0.1:{recording_proxy.port}"]
    assert dead["failure_count"] == 1
    assert dead["consecutive_failures"] == 1
    assert dead["success_count"] == 0
    assert dead["cooldown_until"] > 0
    assert "deadsecret" not in (dead["last_error"] or "")
    assert live["success_count"] == 1
    assert live["consecutive_failures"] == 0

    attempts = env.attempt_rows(order="id")
    assert len(attempts) == 2
    assert attempts[0]["status"] == 0
    assert attempts[1]["status"] == 200

    # Next request reuses the healthy proxy without retrying the dead one.
    resp = env.chat()
    assert resp.status_code == 200, resp.text
    assert len(recording_proxy.requests) == 2
    live = env.db.query_one(
        "SELECT success_count FROM proxy_pool WHERE display = ?",
        (f"http://127.0.0.1:{recording_proxy.port}",),
    )
    assert live["success_count"] == 2
    dead = env.db.query_one(
        "SELECT failure_count FROM proxy_pool WHERE display = ?",
        (f"http://127.0.0.1:{dead_port}",),
    )
    assert dead["failure_count"] == 1


def test_pool_exhausted_reports_clear_error(env):
    port = _closed_port()
    _import(env, f"http://127.0.0.1:{port}\n")
    env.add_account("Pool Dead", proxy_mode="pool")
    resp = env.chat()
    assert resp.status_code == 502
    err = assert_openai_error(resp, status=502, code="proxy_pool_exhausted")
    assert "proxy" in err["message"].lower()
    row = env.db.query_one("SELECT error_code FROM requests ORDER BY id DESC LIMIT 1")
    assert row["error_code"] == "proxy_pool_exhausted"


def test_pool_mode_with_empty_pool_returns_clear_error(env):
    env.add_account("Pool Empty", proxy_mode="pool")
    resp = env.chat()
    assert resp.status_code == 503
    err = assert_openai_error(resp, status=503, code="proxy_pool_empty")
    assert "pool" in err["message"].lower()
    assert env.transport.call_count == 0


def test_tor_mode_routes_through_tor_endpoint_and_reports_unreachable(env, monkeypatch):
    port = _closed_port()
    monkeypatch.setenv("TRCC_TOR_PROXY_URL", f"socks5h://127.0.0.1:{port}")
    acct = env.add_account("Tor Account", proxy_mode="tor")
    assert acct["proxy_mode"] == "tor"
    assert acct["proxy_enabled"] is True

    resp = env.chat()
    assert resp.status_code == 502
    err = assert_openai_error(resp, status=502, code="tor_unreachable")
    assert "tor" in err["message"].lower()
    assert env.transport.call_count == 0
    row = env.db.query_one("SELECT error_code FROM requests ORDER BY id DESC LIMIT 1")
    assert row["error_code"] == "tor_unreachable"

    data = env.client.get("/api/proxies", headers=env.gateway_headers).json()
    assert data["tor"]["display"] == f"socks5h://127.0.0.1:{port}"
    assert data["tor"]["available"] is False


class _TorSocksStub:
    """Minimal SOCKS5 server: negotiates credentials, records them, rejects CONNECT.

    Supports exactly what httpcore's SOCKS5 client sends: method negotiation,
    RFC 1929 username/password (Tor uses the username for stream isolation),
    and an IPv4/domain CONNECT request answered with a configurable failure.
    """

    def __init__(self, reply_code: int = 0x04) -> None:
        self.reply_code = reply_code
        self.usernames: list[str] = []
        self.targets: list[tuple[str, int]] = []
        self._lock = threading.Lock()
        self._closed = False
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind(("127.0.0.1", 0))
        self._sock.listen(16)
        self.port = int(self._sock.getsockname()[1])
        self._thread = threading.Thread(target=self._accept_loop, daemon=True)
        self._thread.start()

    @property
    def url(self) -> str:
        return f"socks5h://127.0.0.1:{self.port}"

    def _accept_loop(self) -> None:
        while not self._closed:
            try:
                conn, _ = self._sock.accept()
            except OSError:
                return
            threading.Thread(target=self._handle, args=(conn,), daemon=True).start()

    @staticmethod
    def _recv_exact(conn: socket.socket, n: int) -> bytes | None:
        data = b""
        while len(data) < n:
            chunk = conn.recv(n - len(data))
            if not chunk:
                return None
            data += chunk
        return data

    def _handle(self, conn: socket.socket) -> None:
        try:
            conn.settimeout(5)
            head = self._recv_exact(conn, 2)
            if head is None:
                return  # TCP reachability probe (tor_available) closed without data
            methods = self._recv_exact(conn, head[1])
            if methods is None:
                return
            if 0x02 not in methods:
                conn.sendall(b"\x05\xff")
                return
            conn.sendall(b"\x05\x02")
            ver_ulen = self._recv_exact(conn, 2)
            if ver_ulen is None:
                return
            username = self._recv_exact(conn, ver_ulen[1])
            plen = self._recv_exact(conn, 1)
            if username is None or plen is None:
                return
            password = self._recv_exact(conn, plen[0])
            if password is None:
                return
            with self._lock:
                self.usernames.append(username.decode("utf-8", "replace"))
            conn.sendall(b"\x01\x00")
            req = self._recv_exact(conn, 4)
            if req is None:
                return
            atyp = req[3]
            if atyp == 0x03:
                ln = self._recv_exact(conn, 1)
                if ln is None:
                    return
                raw_host = self._recv_exact(conn, ln[0])
                if raw_host is None:
                    return
                host = raw_host.decode("utf-8", "replace")
            elif atyp == 0x01:
                raw_host = self._recv_exact(conn, 4)
                if raw_host is None:
                    return
                host = socket.inet_ntoa(raw_host)
            else:
                return
            raw_port = self._recv_exact(conn, 2)
            if raw_port is None:
                return
            port = int.from_bytes(raw_port, "big")
            with self._lock:
                self.targets.append((host, port))
            conn.sendall(bytes([0x05, self.reply_code, 0x00, 0x01, 0, 0, 0, 0, 0, 0]))
        except OSError:
            pass
        finally:
            with contextlib.suppress(OSError):
                conn.close()

    def close(self) -> None:
        self._closed = True
        with contextlib.suppress(OSError):
            self._sock.close()
        self._thread.join(timeout=2)


def test_tor_circuit_failures_retry_on_fresh_circuits_then_report_route_failure(env, monkeypatch):
    stub = _TorSocksStub()
    try:
        monkeypatch.setenv("TRCC_TOR_PROXY_URL", stub.url)
        acct = env.add_account("Tor Account", proxy_mode="tor")
        assert acct["proxy_mode"] == "tor"

        resp = env.chat()
        assert resp.status_code == 502
        err = assert_openai_error(resp, status=502, code="tor_route_failed")
        assert "tor" in err["message"].lower()
        assert "not reachable" not in err["message"].lower()
        assert env.transport.call_count == 0

        attempts = env.attempt_rows(order="id")
        assert len(attempts) == 3
        assert all(row["status"] == 0 for row in attempts)
        assert all("tor connection failed" in (row["error"] or "") for row in attempts)

        row = env.db.query_one(
            "SELECT error_code, attempts, error FROM requests ORDER BY id DESC LIMIT 1"
        )
        assert row["error_code"] == "tor_route_failed"
        assert row["attempts"] == 3
        assert "Tor is running" in row["error"]

        # Tor was listening the whole time; the message must not claim otherwise.
        data = env.client.get("/api/proxies", headers=env.gateway_headers).json()
        assert data["tor"]["available"] is True

        # Every retry used a different SOCKS username, so Tor isolates it on a
        # fresh circuit instead of reusing the circuit that just failed.
        assert len(stub.usernames) == 3
        assert len(set(stub.usernames)) == 3
        assert all(name.startswith("trcc") for name in stub.usernames)
        assert stub.targets == [("127.0.0.1", 9001)] * 3
    finally:
        stub.close()


def test_tor_proxy_url_slots_isolate_circuits_but_keep_explicit_credentials():
    from backend.app.gateway import TOR_ISOLATION_SLOTS, _tor_proxy_url_for_slot

    assert _tor_proxy_url_for_slot("socks5h://127.0.0.1:9050", 0) == (
        "socks5h://trcc0:trcc@127.0.0.1:9050"
    )
    assert _tor_proxy_url_for_slot("socks5h://127.0.0.1:9050", TOR_ISOLATION_SLOTS + 2) == (
        "socks5h://trcc2:trcc@127.0.0.1:9050"
    )
    # Explicitly configured credentials and non-SOCKS URLs are left alone.
    assert _tor_proxy_url_for_slot("socks5h://user:pass@127.0.0.1:9050", 3) == (
        "socks5h://user:pass@127.0.0.1:9050"
    )
    assert _tor_proxy_url_for_slot("http://127.0.0.1:8118", 1) == "http://127.0.0.1:8118"


def test_proxy_mode_validation_and_fallback_for_old_clients(env, recording_proxy):
    payload = {
        "name": "Bad Mode",
        "provider": "TokenRouter",
        "base_url": UPSTREAM_BASE,
        "model": UPSTREAM_MODEL,
        "api_key": "sk-mode-test",
        "proxy_mode": "carrier-pigeon",
    }
    resp = env.client.post("/api/accounts", json=payload, headers=env.gateway_headers)
    assert resp.status_code == 400
    assert "proxy_mode" in resp.json()["detail"]

    payload["proxy_mode"] = "manual"
    resp = env.client.post("/api/accounts", json=payload, headers=env.gateway_headers)
    assert resp.status_code == 400
    assert "proxy_url" in resp.json()["detail"]

    # Old client: proxy_enabled=true still means a manual proxy.
    acct = env.add_account("Legacy Manual", proxy_enabled=True, proxy_url=recording_proxy.url)
    assert acct["proxy_mode"] == "manual"

    # Switching the same account to pool mode needs no manual URL.
    updated = env.client.put(
        f"/api/accounts/{acct['id']}",
        json=_update_payload(acct, proxy_mode="pool", proxy_enabled=True),
        headers=env.gateway_headers,
    )
    assert updated.status_code == 200, updated.text
    body = updated.json()
    assert body["proxy_mode"] == "pool"
    assert body["proxy_enabled"] is True
    assert "supersecretproxy" not in json.dumps(body)


class _ProbeTarget:
    """Tiny local HTTP target for the sandbox proxy probe tests."""

    def __init__(self) -> None:
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, fmt: str, *args: Any) -> None:  # noqa: A003
                return

            def do_GET(self) -> None:  # noqa: N802
                self.send_response(200)
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"ok")

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = int(self.server.server_address[1])
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/"

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)


class _GetProxy:
    """Minimal HTTP proxy that answers GET probes with 200."""

    def __init__(self, status: int = 200) -> None:
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        outer = self
        self.status = status
        self.requests: list[dict[str, Any]] = []

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, fmt: str, *args: Any) -> None:  # noqa: A003
                return

            def do_GET(self) -> None:  # noqa: N802
                outer.requests.append({"path": self.path, "headers": dict(self.headers)})
                self.send_response(outer.status)
                self.send_header("Content-Length", "0")
                self.end_headers()

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = int(self.server.server_address[1])
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)


def _wait_proxy_job(env, timeout: float = 10.0) -> dict[str, Any]:
    deadline = time.time() + timeout
    while time.time() < deadline:
        resp = env.client.get(
            "/api/proxies/test-clean/status", headers=env.gateway_headers
        )
        assert resp.status_code == 200, resp.text
        job = resp.json()["job"]
        if job and not job["running"]:
            return job
        time.sleep(0.02)
    raise AssertionError("proxy test job did not finish in time")


def test_sandbox_probe_keeps_working_and_removes_dead_without_traffic(env, monkeypatch):
    target = _ProbeTarget()
    good = _GetProxy(200)
    bad = _GetProxy(407)
    dead_port = _closed_port()
    try:
        monkeypatch.setenv("TRCC_PROXY_CHECK_URL", target.url)
        monkeypatch.setenv("TRCC_PROXY_CHECK_TIMEOUT", "2")
        text = "\n".join(
            [
                good.url,
                bad.url,
                f"http://user:deadsecret@127.0.0.1:{dead_port}",
            ]
        )
        _import(env, text)
        # Pretend the good proxy had an earlier failure and cooldown.
        env.db.execute(
            "UPDATE proxy_pool SET failure_count = 2, consecutive_failures = 2, "
            "cooldown_until = ?, last_error = 'old error' WHERE display = ?",
            (time.time() + 600, good.url),
        )
        requests_before = env.count("requests")
        attempts_before = env.count("upstream_attempts")

        resp = env.client.post(
            "/api/proxies/test-clean", headers=env.gateway_headers
        )
        assert resp.status_code == 200, resp.text
        started = resp.json()["job"]
        assert started["running"] is True
        assert started["total"] == 3
        data = _wait_proxy_job(env)
        assert data["running"] is False
        assert data["ok"] is True
        assert data["tested"] == 3
        assert data["working"] == 1
        assert data["removed"] == 2
        assert "deadsecret" not in resp.text
        assert "deadsecret" not in str(data)
        assert "user" not in str(data)

        # No request or attempt rows were created; the gateway was not used.
        assert env.count("requests") == requests_before
        assert env.count("upstream_attempts") == attempts_before
        assert env.transport.call_count == 0

        rows = env.db.query_all("SELECT * FROM proxy_pool ORDER BY id")
        assert len(rows) == 1
        assert rows[0]["display"] == good.url
        assert int(rows[0]["success_count"]) == 1
        assert int(rows[0]["failure_count"]) == 2
        assert int(rows[0]["consecutive_failures"]) == 0
        assert float(rows[0]["cooldown_until"]) == 0.0
        assert rows[0]["last_error"] is None
        assert float(rows[0]["last_success_at"]) > 0

        assert len(good.requests) == 1
        assert len(bad.requests) == 1
        assert good.requests[0]["headers"].get("Authorization") is None
        assert good.requests[0]["headers"].get("Cookie") is None
        assert data["results"][0]["ok"] is True
        assert data["results"][0]["removed"] is False
        assert data["results"][1]["error"] == "Proxy returned HTTP 407"
    finally:
        good.close()
        bad.close()
        target.close()


def test_sandbox_probe_aborts_without_changes_if_target_is_down(env, monkeypatch):
    dead_target = _closed_port()
    good = _GetProxy(200)
    try:
        monkeypatch.setenv("TRCC_PROXY_CHECK_URL", f"http://127.0.0.1:{dead_target}/")
        _import(env, f"{good.url}\n")
        resp = env.client.post(
            "/api/proxies/test-clean", headers=env.gateway_headers
        )
        assert resp.status_code == 200, resp.text
        job = _wait_proxy_job(env)
        assert job["ok"] is False
        assert job["running"] is False
        assert "not reachable without a proxy" in job["error"].lower()
        assert env.count("proxy_pool") == 1
        assert len(good.requests) == 0
    finally:
        good.close()
