"""Local Ollama model discovery and local-model accounts."""
from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from typing import Any, Iterator

import pytest

from conftest import UPSTREAM_MODEL


class FakeOllama:
    """Small local HTTP server that imitates Ollama's /api/tags endpoint."""

    def __init__(self, models: list[dict[str, Any]] | None = None) -> None:
        self.models = models if models is not None else [
            {
                "name": "llama3.2:latest",
                "size": 2019393189,
                "modified_at": "2026-01-02T03:04:05Z",
                "details": {"parameter_size": "3.2B", "family": "llama", "quantization_level": "Q4_K_M"},
            },
            {
                "name": "qwen2.5-coder:7b",
                "size": 4683087332,
                "modified_at": "2026-01-03T03:04:05Z",
                "details": {"parameter_size": "7.6B", "family": "qwen2", "quantization_level": "Q4_K_M"},
            },
        ]
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, fmt: str, *args: Any) -> None:  # noqa: A003
                return

            def do_GET(self) -> None:  # noqa: N802
                if self.path != "/api/tags":
                    self.send_response(404)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                data = json.dumps({"models": outer.models}).encode("utf-8")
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
        return f"http://127.0.0.1:{self.port}"

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)


@pytest.fixture
def fake_ollama() -> Iterator[FakeOllama]:
    server = FakeOllama()
    try:
        yield server
    finally:
        server.close()


def test_ollama_models_lists_local_models(env, fake_ollama, monkeypatch):
    monkeypatch.setenv("TRCC_OLLAMA_URL", fake_ollama.url)
    resp = env.client.get("/api/ollama/models", headers=env.gateway_headers)
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["available"] is True
    assert data["url"] == fake_ollama.url
    assert data["openai_base_url"] == f"{fake_ollama.url}/v1"
    assert data["error"] is None
    assert [m["name"] for m in data["models"]] == ["llama3.2:latest", "qwen2.5-coder:7b"]
    assert data["models"][0]["parameter_size"] == "3.2B"


def test_ollama_models_reports_unreachable_server(env, monkeypatch):
    import socket

    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = int(sock.getsockname()[1])
    sock.close()
    monkeypatch.setenv("TRCC_OLLAMA_URL", f"http://127.0.0.1:{port}")
    resp = env.client.get("/api/ollama/models", headers=env.gateway_headers)
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["available"] is False
    assert data["models"] == []
    assert "not reachable" in data["error"].lower()


def test_ollama_account_needs_no_api_key_and_routes_to_local_model(env):
    resp = env.client.post(
        "/api/accounts",
        json={
            "name": "Ollama local",
            "provider": "Ollama (local)",
            "base_url": "http://127.0.0.1:11434/v1",
            "model": "llama3.2:latest",
            "api_key": "",
        },
        headers=env.gateway_headers,
    )
    assert resp.status_code == 201, resp.text
    acct = resp.json()
    assert acct["provider"] == "Ollama (local)"
    assert acct["base_url"] == "http://127.0.0.1:11434/v1"
    assert acct["model"] == "llama3.2:latest"
    assert "api_key" not in acct
    row = env.db.query_one(
        "SELECT api_key_encrypted FROM accounts WHERE id = ?", (acct["id"],)
    )
    assert env.state.crypto.decrypt(bytes(row["api_key_encrypted"])) == "ollama"

    models = env.client.get("/v1/models", headers=env.gateway_headers)
    assert models.status_code == 200, models.text
    ids = {item["id"] for item in models.json()["data"]}
    assert ids == {"llama3.2:latest"}

    chat = env.chat(model="llama3.2:latest")
    assert chat.status_code == 200, chat.text
    assert env.transport.call_count == 1
    sent = env.transport.requests[0]
    assert sent.origin == "http://127.0.0.1:11434"
    assert sent.path == "/v1/chat/completions"
    assert sent.authorization == "Bearer ollama"
    assert sent.json["model"] == "llama3.2:latest"


def test_ollama_account_without_provider_or_key_is_allowed(env):
    resp = env.client.post(
        "/api/accounts",
        json={
            "name": "Local model",
            "base_url": "http://127.0.0.1:11434/v1",
            "model": "llama3.2:latest",
        },
        headers=env.gateway_headers,
    )
    assert resp.status_code == 201, resp.text
    acct = resp.json()
    assert acct["provider"] == "Ollama (local)"
    assert acct["model"] == "llama3.2:latest"
    row = env.db.query_one(
        "SELECT api_key_encrypted FROM accounts WHERE id = ?", (acct["id"],)
    )
    assert env.state.crypto.decrypt(bytes(row["api_key_encrypted"])) == "ollama"


def test_non_ollama_provider_still_requires_api_key(env):
    resp = env.client.post(
        "/api/accounts",
        json={
            "name": "Remote",
            "provider": "TokenRouter",
            "base_url": "http://127.0.0.1:9001/v1",
            "model": UPSTREAM_MODEL,
        },
        headers=env.gateway_headers,
    )
    assert resp.status_code == 400, resp.text


# ---------------------------------------------------------------------------
# Local AI page: Ollama service state, start/stop, and per-model speed stats
# ---------------------------------------------------------------------------


class FakeSystemctl:
    """Records systemctl --user calls and simulates the Ollama unit state."""

    def __init__(
        self, active: bool = True, enabled: bool = True, fail: dict[str, str] | None = None
    ) -> None:
        self.active = active
        self.enabled = enabled
        self.fail = fail or {}
        self.calls: list[list[str]] = []

    def __call__(self, args: list[str], timeout: float = 3.0):
        self.calls.append(list(args))
        action = args[0]
        if action in self.fail:
            return True, SimpleNamespace(returncode=1, stdout="", stderr=self.fail[action])
        if action == "stop":
            self.active = False
        elif action == "start":
            self.active = True
        elif action == "enable":
            self.enabled = True
        elif action == "disable":
            self.enabled = False
        if action == "is-active":
            return True, SimpleNamespace(
                returncode=0 if self.active else 3,
                stdout="active\n" if self.active else "inactive\n",
                stderr="",
            )
        if action == "is-enabled":
            return True, SimpleNamespace(
                returncode=0 if self.enabled else 1,
                stdout="enabled\n" if self.enabled else "disabled\n",
                stderr="",
            )
        return True, SimpleNamespace(returncode=0, stdout="", stderr="")


def _ollama_account(env) -> int:
    resp = env.client.post(
        "/api/accounts",
        json={
            "name": "Ollama local",
            "provider": "Ollama (local)",
            "base_url": "http://127.0.0.1:11434/v1",
            "model": "llama3.2:latest",
            "api_key": "",
        },
        headers=env.gateway_headers,
    )
    assert resp.status_code == 201, resp.text
    return int(resp.json()["id"])


def _insert_local_request(env, account_id: int, model: str, *, inp: int, out: int, dur_ms: int, finished: float) -> None:
    env.db.execute(
        "INSERT INTO requests(ts, finished_at, kind, model, upstream_model, provider, account_id, "
        "account_name, duration_ms, status, ok, input_tokens, output_tokens, attempts) "
        "VALUES(?, ?, 'gateway', ?, ?, 'Ollama (local)', ?, 'Ollama local', ?, 200, 1, ?, ?, 1)",
        (finished - dur_ms / 1000.0, finished, model, model, account_id, dur_ms, inp, out),
    )


def test_ollama_status_reports_service_state_and_models(env, fake_ollama, monkeypatch):
    monkeypatch.setenv("TRCC_OLLAMA_URL", fake_ollama.url)
    fake = FakeSystemctl(active=True)
    monkeypatch.setattr("backend.app.api._run_systemctl", fake)
    resp = env.client.get("/api/ollama/status", headers=env.gateway_headers)
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["available"] is True
    assert data["url"] == fake_ollama.url
    assert data["service"] == {
        "unit_name": "ollama.service",
        "active": True,
        "autostart_enabled": True,
        "available": True,
    }
    assert data["range_minutes"] == 60
    assert [m["name"] for m in data["models"]] == ["llama3.2:latest", "qwen2.5-coder:7b"]
    assert data["models"][0]["stats"]["requests"] == 0
    assert data["models"][0]["stats"]["avg_tokens_per_sec"] is None
    assert ["is-active", "ollama.service"] in fake.calls


def test_ollama_status_reports_stopped_service_when_server_down(env, monkeypatch, tmp_path):
    import socket

    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    monkeypatch.setenv("TRCC_OLLAMA_URL", f"http://127.0.0.1:{port}")
    monkeypatch.setattr("backend.app.api._run_systemctl", FakeSystemctl(active=False))
    resp = env.client.get("/api/ollama/status", headers=env.gateway_headers)
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["available"] is False
    assert data["service"]["active"] is False
    assert data["models"] == []


def test_ollama_start_and_stop_control_the_user_unit(env, monkeypatch):
    fake = FakeSystemctl(active=False)
    monkeypatch.setattr("backend.app.api._run_systemctl", fake)
    resp = env.client.post("/api/ollama/start", headers=env.gateway_headers)
    assert resp.status_code == 200, resp.text
    assert resp.json()["service"]["active"] is True
    assert ["start", "ollama.service"] in fake.calls

    resp = env.client.post("/api/ollama/stop", headers=env.gateway_headers)
    assert resp.status_code == 200, resp.text
    assert resp.json()["service"]["active"] is False
    assert ["stop", "ollama.service"] in fake.calls


def test_ollama_start_requires_mutation_auth(env, monkeypatch):
    fake = FakeSystemctl(active=False)
    monkeypatch.setattr("backend.app.api._run_systemctl", fake)
    login = env.client.post("/api/auth/login", json={"key": env.gateway_key})
    assert login.status_code == 200
    denied = env.client.post("/api/ollama/start")
    assert denied.status_code == 403
    assert fake.calls == []
    env.clear_cookies()


def test_ollama_start_reports_systemctl_failure(env, monkeypatch):
    fake = FakeSystemctl(fail={"start": "Failed to start ollama.service: Unit not found"})
    monkeypatch.setattr("backend.app.api._run_systemctl", fake)
    resp = env.client.post("/api/ollama/start", headers=env.gateway_headers)
    assert resp.status_code == 500
    assert "Unit not found" in resp.json()["detail"]


def test_ollama_status_computes_per_model_speed_stats(env, fake_ollama, monkeypatch):
    monkeypatch.setenv("TRCC_OLLAMA_URL", fake_ollama.url)
    monkeypatch.setattr("backend.app.api._run_systemctl", FakeSystemctl(active=True))
    account_id = _ollama_account(env)
    now = time.time()
    _insert_local_request(env, account_id, "llama3.2:latest", inp=10, out=100, dur_ms=2000, finished=now - 30)  # 50 tok/s
    _insert_local_request(env, account_id, "llama3.2:latest", inp=10, out=50, dur_ms=1000, finished=now - 20)  # 50 tok/s
    _insert_local_request(env, account_id, "llama3.2:latest", inp=40, out=300, dur_ms=3000, finished=now - 10)  # 100 tok/s
    _insert_local_request(env, account_id, "llama3.2:latest", inp=10, out=999, dur_ms=1000, finished=now - 7200)  # outside window

    resp = env.client.get("/api/ollama/status", headers=env.gateway_headers)
    assert resp.status_code == 200, resp.text
    models = {m["name"]: m for m in resp.json()["models"]}
    stats = models["llama3.2:latest"]["stats"]
    assert stats["requests"] == 3
    assert stats["avg_tokens_per_sec"] == pytest.approx(66.67, abs=0.01)
    assert stats["max_tokens_per_sec"] == 100.0
    assert stats["min_tokens_per_sec"] == 50.0
    assert stats["total_tokens"] == 510
    assert stats["current_tokens_per_min"] == 510
    assert stats["peak_tokens_per_min"] == 510
    other = models["qwen2.5-coder:7b"]["stats"]
    assert other["requests"] == 0
    assert other["avg_tokens_per_sec"] is None
    assert other["current_tokens_per_min"] == 0


def test_ollama_status_links_account_and_active_requests(env, fake_ollama, monkeypatch):
    monkeypatch.setenv("TRCC_OLLAMA_URL", fake_ollama.url)
    monkeypatch.setattr("backend.app.api._run_systemctl", FakeSystemctl(active=True))
    account_id = _ollama_account(env)

    resp = env.client.get("/api/ollama/status", headers=env.gateway_headers)
    models = {m["name"]: m for m in resp.json()["models"]}
    linked = models["llama3.2:latest"]
    assert linked["account"]["id"] == account_id
    assert linked["account"]["name"] == "Ollama local"
    assert linked["account"]["enabled"] is True
    assert linked["account"]["is_active"] is True  # new accounts join the rotation
    assert linked["active_requests"] == 0
    assert models["qwen2.5-coder:7b"]["account"] is None
    assert models["qwen2.5-coder:7b"]["active_requests"] == 0

    env.state.gateway._active_by_account[account_id] = 2
    try:
        resp = env.client.get("/api/ollama/status", headers=env.gateway_headers)
        models = {m["name"]: m for m in resp.json()["models"]}
        assert models["llama3.2:latest"]["active_requests"] == 2
    finally:
        env.state.gateway._active_by_account.pop(account_id, None)


def test_ollama_status_range_and_series(env, fake_ollama, monkeypatch):
    monkeypatch.setenv("TRCC_OLLAMA_URL", fake_ollama.url)
    monkeypatch.setattr("backend.app.api._run_systemctl", FakeSystemctl(active=True))
    account_id = _ollama_account(env)
    now = time.time()
    _insert_local_request(env, account_id, "llama3.2:latest", inp=10, out=100, dur_ms=2000, finished=now - 120)
    _insert_local_request(env, account_id, "llama3.2:7b", inp=0, out=0, dur_ms=0, finished=now)  # ignored (no output)
    _insert_local_request(env, account_id, "llama3.2:latest", inp=10, out=300, dur_ms=3000, finished=now - 1800)
    _insert_local_request(env, account_id, "llama3.2:latest", inp=10, out=600, dur_ms=6000, finished=now - 5400)

    expected_requests = {15: 1, 60: 2, 1440: 3}
    expected_buckets = {15: 15, 60: 12, 1440: 24}
    for minutes, count in expected_requests.items():
        resp = env.client.get(
            f"/api/ollama/status?range_minutes={minutes}", headers=env.gateway_headers
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["range_minutes"] == minutes
        stats = {m["name"]: m for m in data["models"]}["llama3.2:latest"]["stats"]
        assert stats["requests"] == count
        assert len(stats["series"]) == expected_buckets[minutes]
        filled = [p for p in stats["series"] if p["tokens_per_sec"] is not None]
        assert filled, stats["series"]
        assert all(p["requests"] >= 1 for p in filled)

    assert stats["avg_tokens_per_sec"] == 83.33  # (50 + 100 + 100) / 3 over the 24 h range
    bad = env.client.get("/api/ollama/status?range_minutes=30", headers=env.gateway_headers)
    assert bad.status_code == 422


def test_ollama_url_setting_is_validated_stored_and_used(env, fake_ollama, monkeypatch):
    import socket

    # Environment points at a dead port, so only the stored setting can reach Ollama.
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    dead_port = sock.getsockname()[1]
    sock.close()
    monkeypatch.setenv("TRCC_OLLAMA_URL", f"http://127.0.0.1:{dead_port}")
    monkeypatch.setattr("backend.app.api._run_systemctl", FakeSystemctl(active=True))

    for bad in ("ftp://127.0.0.1:11434", "http://127.0.0.1:11434/v1", "http://user:pw@127.0.0.1:11434", "not a url", "http://127.0.0.1:bad"):
        resp = env.client.put("/api/ollama/settings", json={"url": bad}, headers=env.gateway_headers)
        assert resp.status_code == 400, (bad, resp.text)

    resp = env.client.put(
        "/api/ollama/settings", json={"url": fake_ollama.url + "/"}, headers=env.gateway_headers
    )
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"ok": True, "url": fake_ollama.url}

    status = env.client.get("/api/ollama/status", headers=env.gateway_headers).json()
    assert status["url"] == fake_ollama.url
    assert [m["name"] for m in status["models"]] == ["llama3.2:latest", "qwen2.5-coder:7b"]
    models = env.client.get("/api/ollama/models", headers=env.gateway_headers).json()
    assert models["available"] is True
    assert models["openai_base_url"] == f"{fake_ollama.url}/v1"

    # Empty URL resets to the environment/default value.
    resp = env.client.put("/api/ollama/settings", json={"url": ""}, headers=env.gateway_headers)
    assert resp.status_code == 200, resp.text
    assert resp.json()["url"] == f"http://127.0.0.1:{dead_port}"
    assert env.client.get("/api/ollama/status", headers=env.gateway_headers).json()["available"] is False


def test_ollama_autostart_toggles_the_user_unit(env, monkeypatch):
    fake = FakeSystemctl(active=True, enabled=False)
    monkeypatch.setattr("backend.app.api._run_systemctl", fake)

    resp = env.client.post("/api/ollama/autostart", json={"enabled": True}, headers=env.gateway_headers)
    assert resp.status_code == 200, resp.text
    assert resp.json()["service"]["autostart_enabled"] is True
    assert ["enable", "ollama.service"] in fake.calls

    resp = env.client.post("/api/ollama/autostart", json={"enabled": False}, headers=env.gateway_headers)
    assert resp.status_code == 200, resp.text
    assert resp.json()["service"]["autostart_enabled"] is False
    assert ["disable", "ollama.service"] in fake.calls

    status = env.client.get("/api/ollama/status", headers=env.gateway_headers).json()
    assert status["service"]["autostart_enabled"] is False

    login = env.client.post("/api/auth/login", json={"key": env.gateway_key})
    assert login.status_code == 200
    assert env.client.post("/api/ollama/autostart", json={"enabled": True}).status_code == 403
    assert env.client.put("/api/ollama/settings", json={"url": "http://127.0.0.1:11434"}).status_code == 403
    env.clear_cookies()
