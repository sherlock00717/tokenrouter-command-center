"""Separate local LLM gateway (/local/v1) and control API (/api/local-llm)."""
from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from typing import Any, Iterator

import pytest

from backend.app import local_llm


MODELS = [
    {
        "name": "plain-model:latest",
        "size": 1_000_000_000,
        "modified_at": "2026-01-02T03:04:05Z",
        "details": {
            "parameter_size": "2B",
            "family": "llama",
            "quantization_level": "Q4_K_M",
            "context_length": 8192,
        },
        "capabilities": ["tools", "completion"],
    },
    {
        "name": "think-model:latest",
        "size": 4_000_000_000,
        "modified_at": "2026-01-03T03:04:05Z",
        "details": {
            "parameter_size": "7B",
            "family": "qwen",
            "quantization_level": "Q4_K_M",
            "context_length": 32768,
        },
        "capabilities": ["tools", "thinking", "completion"],
    },
]

SHOW = {
    "plain-model:latest": {
        "serving_context_length": 2048,
        "capabilities": ["tools", "completion"],
        "model_info": {
            "llama.block_count": 16,
            "llama.embedding_length": 2048,
            "llama.attention.head_count": 16,
            "llama.attention.head_count_kv": 4,
            "llama.attention.key_length": 128,
            "llama.attention.value_length": 128,
            "llama.context_length": 8192,
        },
    },
    "think-model:latest": {
        "serving_context_length": 4096,
        "capabilities": ["tools", "thinking", "completion"],
        "model_info": {
            "qwen.block_count": 32,
            "qwen.embedding_length": 4096,
            "qwen.attention.head_count": 32,
            "qwen.attention.head_count_kv": 8,
            "qwen.attention.key_length": 128,
            "qwen.attention.value_length": 128,
            "qwen.context_length": 32768,
        },
    },
}

DEVICE = {
    "ram_total_mb": 16384.0,
    "ram_available_mb": 6144.0,
    "vram_total_mb": 4096.0,
    "vram_free_mb": 2048.0,
    "usable_memory_mb": 7168.0,
    "reserved_mb": 1024.0,
    "gpus": [{"name": "Test GPU", "memory_total_mb": 4096.0}],
    "scanned_at": 1.0,
}


class FakeLocalOllama:
    """Fake Ollama server: tags, show, and OpenAI chat (normal + stream)."""

    def __init__(self) -> None:
        self.show_calls: list[str] = []
        self.chat_calls: list[dict[str, Any]] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, fmt: str, *args: Any) -> None:  # noqa: A003
                return

            def _json(self, status: int, payload: Any) -> None:
                data = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self) -> None:  # noqa: N802
                if self.path == "/api/tags":
                    self._json(200, {"models": MODELS})
                    return
                self._json(404, {"error": "not found"})

            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b""
                try:
                    body = json.loads(raw.decode("utf-8")) if raw else {}
                except Exception:
                    body = {}
                if self.path == "/api/show":
                    name = str(body.get("model") or "")
                    outer.show_calls.append(name)
                    if name in SHOW:
                        self._json(200, SHOW[name])
                    else:
                        self._json(404, {"error": "model not found"})
                    return
                if self.path == "/v1/chat/completions":
                    outer.chat_calls.append(body)
                    model = str(body.get("model") or "")
                    if body.get("stream"):
                        chunks = [
                            {
                                "id": "chatcmpl-test",
                                "object": "chat.completion.chunk",
                                "created": 1,
                                "model": model,
                                "choices": [{"index": 0, "delta": {"content": "Hel"}, "finish_reason": None}],
                            },
                            {
                                "id": "chatcmpl-test",
                                "object": "chat.completion.chunk",
                                "created": 1,
                                "model": model,
                                "choices": [{"index": 0, "delta": {"content": "lo"}, "finish_reason": "stop"}],
                            },
                        ]
                        data = "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n"
                        raw_out = data.encode("utf-8")
                        self.send_response(200)
                        self.send_header("Content-Type", "text/event-stream")
                        self.send_header("Content-Length", str(len(raw_out)))
                        self.end_headers()
                        self.wfile.write(raw_out)
                        return
                    self._json(
                        200,
                        {
                            "id": "chatcmpl-test",
                            "object": "chat.completion",
                            "created": 1,
                            "model": model,
                            "choices": [
                                {
                                    "index": 0,
                                    "message": {"role": "assistant", "content": "Hello from local"},
                                    "finish_reason": "stop",
                                }
                            ],
                            "usage": {"prompt_tokens": 3, "completion_tokens": 2, "total_tokens": 5},
                        },
                    )
                    return
                self._json(404, {"error": "not found"})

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


class FakeSystemctl:
    def __init__(self, active: bool = True, enabled: bool = True) -> None:
        self.active = active
        self.enabled = enabled
        self.calls: list[list[str]] = []

    def __call__(self, args: list[str], timeout: float = 3.0):
        self.calls.append(list(args))
        action = args[0]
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
        if action == "start":
            self.active = True
        elif action == "stop":
            self.active = False
        elif action == "enable":
            self.enabled = True
        elif action == "disable":
            self.enabled = False
        return True, SimpleNamespace(returncode=0, stdout="", stderr="")


@pytest.fixture
def fake_llm() -> Iterator[FakeLocalOllama]:
    server = FakeLocalOllama()
    try:
        yield server
    finally:
        server.close()


@pytest.fixture
def local_setup(fake_llm, monkeypatch, env):
    monkeypatch.setenv("TRCC_OLLAMA_URL", fake_llm.url)
    monkeypatch.setattr(local_llm, "device_capacity", lambda: dict(DEVICE))
    monkeypatch.setattr(local_llm, "_run_systemctl", FakeSystemctl(active=True))
    return env


def test_refresh_checks_registered_models_and_scans_tokens_and_efforts(local_setup, fake_llm):
    env = local_setup
    resp = env.client.post("/api/local-llm/refresh", headers=env.gateway_headers)
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["ok"] is True
    assert sorted(fake_llm.show_calls) == ["plain-model:latest", "think-model:latest"]
    by_name = {m["name"]: m for m in data["models"]}
    assert by_name["think-model:latest"]["efforts"] == ["off", "low", "medium", "high"]
    assert by_name["plain-model:latest"]["efforts"] == ["off"]
    assert by_name["think-model:latest"]["available"] is True
    assert by_name["think-model:latest"]["checked_at"] > 0
    expected_think = local_llm.estimate_max_tokens(
        32768, 4_000_000_000, 2 * 32 * 8 * (128 + 128), 7168.0
    )
    expected_plain = local_llm.estimate_max_tokens(
        8192, 1_000_000_000, 2 * 16 * 4 * (128 + 128), 7168.0
    )
    assert by_name["think-model:latest"]["max_tokens"] == expected_think
    assert by_name["plain-model:latest"]["max_tokens"] == expected_plain
    assert expected_think > 0 and expected_plain > 0
    assert data["device"]["usable_memory_mb"] == 7168.0
    assert data["device"]["ram_available_mb"] == 6144.0
    assert data["device"]["vram_free_mb"] == 2048.0
    rows = env.db.query_all("SELECT * FROM local_llm_models ORDER BY name")
    assert [r["name"] for r in rows] == ["plain-model:latest", "think-model:latest"]

    status = env.client.get("/api/local-llm/status", headers=env.gateway_headers)
    assert status.status_code == 200, status.text
    payload = status.json()
    assert payload["available"] is True
    assert payload["gateway_base_url"] == "/local/v1"
    assert payload["last_refresh_ok"] is True
    assert payload["config"]["model"] == "plain-model:latest"
    assert [m["name"] for m in payload["models"]] == ["plain-model:latest", "think-model:latest"]
    assert payload["models"][1]["max_tokens"] == expected_think


def test_refresh_auto_adds_local_ollama_models_on_fresh_install(local_setup, fake_llm):
    env = local_setup
    resp = env.client.post("/api/local-llm/refresh", headers=env.gateway_headers)
    assert resp.status_code == 200, resp.text
    accounts = env.client.get("/api/accounts", headers=env.gateway_headers).json()["accounts"]
    assert {acct["model"] for acct in accounts} == {
        "plain-model:latest",
        "think-model:latest",
    }
    assert all(acct["provider"] == "Ollama (local)" for acct in accounts)
    assert all(acct["is_active"] is True for acct in accounts)
    assert all("api_key" not in acct for acct in accounts)
    models = env.client.get("/v1/models", headers=env.gateway_headers).json()["data"]
    assert {item["id"] for item in models} == {"plain-model:latest", "think-model:latest"}


def test_setup_status_detects_missing_ollama_and_missing_model(env, monkeypatch):
    monkeypatch.setattr(local_llm, "find_ollama_binary", lambda state: None)
    monkeypatch.setattr(
        local_llm,
        "discover_models",
        lambda base: {
            "available": False,
            "url": base,
            "openai_base_url": f"{base}/v1",
            "models": [],
            "error": "Ollama is not reachable.",
        },
    )
    data = env.client.get("/api/local-llm/setup", headers=env.gateway_headers).json()
    assert data["needs_install"] is True
    assert data["needs_start"] is False
    assert data["needs_model"] is False
    assert data["ready"] is False
    assert data["default_model"] == "qwen2.5:0.5b"

    monkeypatch.setattr(local_llm, "find_ollama_binary", lambda state: "/usr/bin/ollama")
    monkeypatch.setattr(
        local_llm,
        "discover_models",
        lambda base: {
            "available": True,
            "url": base,
            "openai_base_url": f"{base}/v1",
            "models": [],
            "error": None,
        },
    )
    data = env.client.get("/api/local-llm/setup", headers=env.gateway_headers).json()
    assert data["needs_install"] is False
    assert data["needs_start"] is False
    assert data["needs_model"] is True
    assert data["ready"] is False


def test_setup_downloads_default_model_when_none_exists(env, monkeypatch):
    pulled: list[str] = []
    monkeypatch.setenv("TRCC_DEFAULT_OLLAMA_MODEL", "tiny-test:latest")
    monkeypatch.setattr(local_llm, "device_capacity", lambda: dict(DEVICE))
    monkeypatch.setattr(
        local_llm,
        "discover_models",
        lambda base: {
            "available": True,
            "url": base,
            "openai_base_url": f"{base}/v1",
            "models": [
                {
                    "name": "tiny-test:latest",
                    "size": 1,
                    "modified_at": None,
                    "parameter_size": None,
                    "family": None,
                    "quantization_level": None,
                    "context_length": 8192,
                    "capabilities": ["completion"],
                }
            ]
            if pulled
            else [],
            "error": None,
        },
    )
    monkeypatch.setattr(
        local_llm,
        "_fetch_show",
        lambda base, name, timeout=3.0: ({"model_info": {}, "capabilities": []}, None),
    )

    def fake_pull(base, model, update):
        pulled.append(model)
        update(phase="pulling", message=f"Downloaded {model}", progress=100.0, model=model)

    monkeypatch.setattr(local_llm, "_pull_ollama_model", fake_pull)
    resp = env.client.post("/api/local-llm/setup", headers=env.gateway_headers)
    assert resp.status_code == 200, resp.text
    deadline = time.time() + 5.0
    while time.time() < deadline and local_llm.local_setup_status(env.state)["job"].get("running"):
        time.sleep(0.05)
    status = local_llm.local_setup_status(env.state)
    assert status["job"].get("phase") == "done", status
    assert pulled == ["tiny-test:latest"]
    accounts = env.client.get("/api/accounts", headers=env.gateway_headers).json()["accounts"]
    assert {acct["model"] for acct in accounts} == {"tiny-test:latest"}


def test_setup_endpoint_registers_existing_ollama_models(local_setup):
    env = local_setup
    resp = env.client.post("/api/local-llm/setup", headers=env.gateway_headers)
    assert resp.status_code == 200, resp.text
    deadline = time.time() + 5.0
    accounts: list[dict[str, Any]] = []
    while time.time() < deadline:
        accounts = env.client.get("/api/accounts", headers=env.gateway_headers).json()["accounts"]
        if len(accounts) == 2 and not local_llm.local_setup_status(env.state)["job"].get("running"):
            break
        time.sleep(0.05)
    assert {acct["model"] for acct in accounts} == {"plain-model:latest", "think-model:latest"}
    assert local_llm.local_setup_status(env.state)["ready"] is True


def test_launch_refresh_checks_models_on_startup(env_factory, fake_llm, monkeypatch):
    monkeypatch.setenv("TRCC_LOCAL_LLM_REFRESH_ON_START", "1")
    monkeypatch.setenv("TRCC_OLLAMA_URL", fake_llm.url)
    monkeypatch.setattr(local_llm, "device_capacity", lambda: dict(DEVICE))
    with env_factory() as env:
        deadline = time.time() + 5.0
        rows: list[dict[str, Any]] = []
        while time.time() < deadline:
            rows = env.db.query_all("SELECT * FROM local_llm_models ORDER BY name")
            if len(rows) == 2:
                break
            time.sleep(0.05)
        assert len(rows) == 2, "launch refresh did not register models"
        assert sorted(fake_llm.show_calls) == ["plain-model:latest", "think-model:latest"]


def test_local_gateway_lists_models_and_chat_changes_model_and_effort(local_setup, fake_llm):
    env = local_setup
    assert env.client.post("/api/local-llm/refresh", headers=env.gateway_headers).status_code == 200

    denied = env.client.get("/local/v1/models")
    assert denied.status_code == 401
    assert "error" in denied.json()

    models = env.client.get("/local/v1/models", headers=env.gateway_headers)
    assert models.status_code == 200, models.text
    data = models.json()["data"]
    assert [m["id"] for m in data] == ["plain-model:latest", "think-model:latest"]
    think = next(m for m in data if m["id"] == "think-model:latest")
    assert think["efforts"] == ["off", "low", "medium", "high"]
    assert think["max_tokens"] is not None and think["max_tokens"] > 0

    # Change default model + effort through the local LLM gateway API.
    put = env.client.put(
        "/local/v1/config",
        json={"model": "think-model:latest", "effort": "high"},
        headers=env.gateway_headers,
    )
    assert put.status_code == 200, put.text
    assert put.json()["model"] == "think-model:latest"
    assert put.json()["effort"] == "high"
    cfg = env.client.get("/local/v1/config", headers=env.gateway_headers)
    assert cfg.json()["model"] == "think-model:latest"
    assert cfg.json()["effort"] == "high"

    bad_effort = env.client.put(
        "/local/v1/config",
        json={"model": "plain-model:latest", "effort": "low"},
        headers=env.gateway_headers,
    )
    assert bad_effort.status_code == 400
    assert bad_effort.json()["error"]["code"] == "invalid_request"

    bad_model = env.client.put(
        "/local/v1/config",
        json={"model": "missing:latest"},
        headers=env.gateway_headers,
    )
    assert bad_model.status_code == 404
    assert bad_model.json()["error"]["code"] == "model_not_found"

    # Per-request model + effort override.
    chat = env.client.post(
        "/local/v1/chat/completions",
        json={
            "model": "think-model:latest",
            "messages": [{"role": "user", "content": "Hi"}],
            "effort": "low",
            "max_tokens": 64,
        },
        headers=env.gateway_headers,
    )
    assert chat.status_code == 200, chat.text
    sent = fake_llm.chat_calls[-1]
    assert sent["model"] == "think-model:latest"
    assert sent["reasoning_effort"] == "low"
    assert sent["max_tokens"] == 64
    assert "effort" not in sent
    assert chat.json()["choices"][0]["message"]["content"] == "Hello from local"

    # "off" turns thinking off for a thinking model.
    chat_off = env.client.post(
        "/local/v1/chat/completions",
        json={
            "model": "think-model:latest",
            "messages": [{"role": "user", "content": "Hi"}],
            "effort": "off",
        },
        headers=env.gateway_headers,
    )
    assert chat_off.status_code == 200, chat_off.text
    sent_off = fake_llm.chat_calls[-1]
    assert sent_off.get("think") is False
    assert "reasoning_effort" not in sent_off

    # Non-thinking model: no thinking fields, and non-off effort is rejected.
    plain = env.client.post(
        "/local/v1/chat/completions",
        json={
            "model": "plain-model:latest",
            "messages": [{"role": "user", "content": "Hi"}],
            "effort": "off",
        },
        headers=env.gateway_headers,
    )
    assert plain.status_code == 200, plain.text
    sent_plain = fake_llm.chat_calls[-1]
    assert "reasoning_effort" not in sent_plain
    assert "think" not in sent_plain

    plain_low = env.client.post(
        "/local/v1/chat/completions",
        json={
            "model": "plain-model:latest",
            "messages": [{"role": "user", "content": "Hi"}],
            "reasoning_effort": "low",
        },
        headers=env.gateway_headers,
    )
    assert plain_low.status_code == 400
    assert plain_low.json()["error"]["code"] == "invalid_effort"

    # max_tokens above the device-scanned limit is rejected.
    too_many = env.client.post(
        "/local/v1/chat/completions",
        json={
            "model": "plain-model:latest",
            "messages": [{"role": "user", "content": "Hi"}],
            "max_tokens": 10_000_000,
        },
        headers=env.gateway_headers,
    )
    assert too_many.status_code == 400
    assert too_many.json()["error"]["code"] == "max_tokens_exceeded"

    unknown = env.client.post(
        "/local/v1/chat/completions",
        json={"model": "nope:latest", "messages": [{"role": "user", "content": "Hi"}]},
        headers=env.gateway_headers,
    )
    assert unknown.status_code == 404
    assert unknown.json()["error"]["code"] == "model_not_found"

    rows = env.db.query_all(
        "SELECT * FROM requests WHERE provider = 'Local LLM' ORDER BY id"
    )
    assert len(rows) == 3
    assert rows[0]["kind"] == "local"
    assert rows[0]["ok"] == 1
    assert rows[0]["model"] == "think-model:latest"
    assert rows[0]["input_tokens"] == 3
    assert rows[0]["output_tokens"] == 2


def test_local_gateway_streams_and_records_request(local_setup, fake_llm):
    env = local_setup
    assert env.client.post("/api/local-llm/refresh", headers=env.gateway_headers).status_code == 200
    resp = env.client.post(
        "/local/v1/chat/completions",
        json={
            "model": "plain-model:latest",
            "messages": [{"role": "user", "content": "Hi"}],
            "stream": True,
        },
        headers=env.gateway_headers,
    )
    assert resp.status_code == 200, resp.text
    assert "data:" in resp.text
    assert "[DONE]" in resp.text
    assert fake_llm.chat_calls[-1]["stream"] is True
    row = env.db.query_one("SELECT * FROM requests WHERE provider = 'Local LLM' ORDER BY id DESC")
    assert row is not None
    assert row["ok"] == 1
    assert row["status"] == 200


def test_control_api_config_status_stats_and_service_routes(local_setup, monkeypatch):
    env = local_setup
    fake_systemctl = FakeSystemctl(active=True)
    monkeypatch.setattr(local_llm, "_run_systemctl", fake_systemctl)
    assert env.client.post("/api/local-llm/refresh", headers=env.gateway_headers).status_code == 200

    put = env.client.put(
        "/api/local-llm/config",
        json={"model": "think-model:latest", "effort": "medium"},
        headers=env.gateway_headers,
    )
    assert put.status_code == 200, put.text
    assert put.json()["config"]["model"] == "think-model:latest"
    assert put.json()["config"]["effort"] == "medium"

    bad = env.client.put(
        "/api/local-llm/config",
        json={"model": "plain-model:latest", "effort": "high"},
        headers=env.gateway_headers,
    )
    assert bad.status_code == 400

    denied = env.client.put("/api/local-llm/config", json={"model": "plain-model:latest"})
    assert denied.status_code == 401

    env.db.execute(
        "INSERT INTO requests(ts, finished_at, kind, model, upstream_model, provider, account_id, "
        "account_name, duration_ms, status, ok, input_tokens, output_tokens, attempts) "
        "VALUES(?, ?, 'local', 'think-model:latest', 'think-model:latest', 'Local LLM', NULL, '', "
        "1000, 200, 1, 10, 20, 1)",
        (time.time() - 1.0, time.time() - 0.5),
    )
    status = env.client.get("/api/local-llm/status", headers=env.gateway_headers)
    assert status.status_code == 200, status.text
    payload = status.json()
    think = next(m for m in payload["models"] if m["name"] == "think-model:latest")
    assert think["stats"]["requests"] == 1
    assert think["stats"]["avg_tokens_per_sec"] == 20.0
    assert payload["config"]["effort"] == "medium"
    assert payload["service"]["active"] is True

    stop = env.client.post("/api/local-llm/stop", headers=env.gateway_headers)
    assert stop.status_code == 200, stop.text
    assert stop.json()["service"]["active"] is False
    start = env.client.post("/api/local-llm/start", headers=env.gateway_headers)
    assert start.status_code == 200, start.text
    assert start.json()["service"]["active"] is True
    autostart = env.client.post(
        "/api/local-llm/autostart", json={"enabled": False}, headers=env.gateway_headers
    )
    assert autostart.status_code == 200, autostart.text
    assert autostart.json()["service"]["autostart_enabled"] is False

    saved = env.client.put(
        "/api/local-llm/settings", json={"url": "http://127.0.0.2:1234/"}, headers=env.gateway_headers
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["url"] == "http://127.0.0.2:1234"
    reset = env.client.put(
        "/api/local-llm/settings", json={"url": ""}, headers=env.gateway_headers
    )
    assert reset.status_code == 200
    assert reset.json()["url"] == local_llm.ollama_url()


def test_device_capacity_uses_free_memory_not_totals(monkeypatch):
    monkeypatch.setattr(
        local_llm.hoststats,
        "memory_usage",
        lambda: {
            "total_mb": 32000.0,
            "used_mb": 26000.0,
            "available_mb": 6000.0,
            "usage_percent": 81.2,
        },
    )
    monkeypatch.setattr(
        local_llm.hoststats,
        "read_nvidia_gpus",
        lambda: [
            {
                "name": "Test GPU",
                "memory_total_mb": 8192.0,
                "memory_used_mb": 7000.0,
            }
        ],
    )
    monkeypatch.setattr(local_llm.hoststats, "read_amd_gpus", lambda: [])

    device = local_llm.device_capacity()
    assert device["ram_total_mb"] == 32000.0
    assert device["ram_available_mb"] == 6000.0
    assert device["vram_total_mb"] == 8192.0
    assert device["vram_free_mb"] == 1192.0
    assert device["usable_memory_mb"] == 6168.0
    assert device["gpus"][0]["memory_free_mb"] == 1192.0

    # A 9B model (~7.3 GB) is larger than 6.2 GB of free memory: it cannot get context tokens.
    assert local_llm.estimate_max_tokens(
        131072, 7_359_259_215, 131072, device["usable_memory_mb"]
    ) == 0
    # With the old total-memory budget it would have looked like it fits.
    assert local_llm.estimate_max_tokens(
        131072, 7_359_259_215, 131072, 32000.0 + 8192.0 - 1024.0
    ) > 0


def test_refresh_marks_models_unavailable_when_ollama_down(env, monkeypatch, tmp_path):
    import socket

    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    monkeypatch.setenv("TRCC_OLLAMA_URL", f"http://127.0.0.1:{port}")
    monkeypatch.setattr(local_llm, "device_capacity", lambda: dict(DEVICE))
    resp = env.client.post("/api/local-llm/refresh", headers=env.gateway_headers)
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["ok"] is False
    assert data["available"] is False
    assert "not reachable" in data["error"].lower()
