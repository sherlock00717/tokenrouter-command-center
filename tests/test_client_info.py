"""Direct Ollama connection parsing from real ss output."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from backend.app import client_info


@pytest.fixture(autouse=True)
def _clear_scan_cache():
    with client_info._scan_cache_lock:
        client_info._scan_cache.clear()
    yield
    with client_info._scan_cache_lock:
        client_info._scan_cache.clear()


# Real `ss -Htnp state established` format: no state column and no header.
# One ESTAB line is included to keep support for ss versions that show it.
SS_OUTPUT = """0      0          127.0.0.1:51234       127.0.0.1:11434  users:(("hermes",pid=1111,fd=7))
0      0          127.0.0.1:51235       127.0.0.1:11434  users:(("python",pid=9999,fd=8))
0      0          127.0.0.1:11434       127.0.0.1:51234  users:(("ollama",pid=2222,fd=12))
0      0          127.0.0.1:51236       10.0.0.50:11434  users:(("other",pid=3333,fd=9))
0      0          127.0.0.1:11434       192.168.1.50:43000  users:(("ollama",pid=2222,fd=13))
0      0          127.0.0.1:51237       127.0.0.1:11434
ESTAB  0      0          127.0.0.1:51238       127.0.0.1:11434  users:(("curl",pid=4444,fd=3))
"""


def test_ollama_connections_parses_real_ss_output(monkeypatch):
    calls: list[list[str]] = []

    def fake_run(args, **kwargs):
        calls.append(args)
        return SimpleNamespace(returncode=0, stdout=SS_OUTPUT, stderr="")

    monkeypatch.setattr(client_info.subprocess, "run", fake_run)
    result = client_info.ollama_connections(
        "http://127.0.0.1:11434", own_pid=9999
    )
    assert calls == [["ss", "-Htnp", "state", "established"]]
    assert result["available"] is True
    assert result["target_port"] == 11434
    assert result["via_token_router"] == 1
    assert result["other_count"] == 2
    assert result["other_apps"] == [
        {"name": "curl", "count": 1},
        {"name": "hermes", "count": 1},
    ]
    assert result["remote_count"] == 1
    assert result["unknown_count"] == 1
    assert result["total"] == 5


def test_ollama_connections_caches_scan_for_few_seconds(monkeypatch):
    calls = 0

    def fake_run(args, **kwargs):
        nonlocal calls
        calls += 1
        return SimpleNamespace(returncode=0, stdout=SS_OUTPUT, stderr="")

    monkeypatch.setattr(client_info.subprocess, "run", fake_run)
    first = client_info.ollama_connections("http://127.0.0.1:11434", own_pid=9999)
    second = client_info.ollama_connections("http://127.0.0.1:11434", own_pid=9999)
    assert calls == 1
    assert first == second

    with client_info._scan_cache_lock:
        for key, (_, value) in list(client_info._scan_cache.items()):
            client_info._scan_cache[key] = (
                client_info.time.monotonic() - client_info._SCAN_CACHE_TTL_SECONDS - 1,
                value,
            )

    third = client_info.ollama_connections("http://127.0.0.1:11434", own_pid=9999)
    assert calls == 2
    assert third == first
