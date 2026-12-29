"""Tests for LAN access (runtime switch, middleware) and host device stats."""
from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app import hoststats, network

ADDRESSES = [{"interface": "wlan0", "ip": "192.168.1.109"}]


@pytest.fixture
def fake_network(monkeypatch):
    monkeypatch.setattr(
        network, "local_addresses", lambda force=False: [dict(item) for item in ADDRESSES]
    )
    monkeypatch.setattr(network, "machine_hostname", lambda: "testbox")
    return ADDRESSES


# ---------------------------------------------------------------------------
# LAN access API
# ---------------------------------------------------------------------------


def test_network_access_requires_auth(env, fake_network):
    resp = env.client.get("/api/network/access")
    assert resp.status_code == 401


def test_network_access_defaults_to_off_and_lists_detected_address(env, fake_network):
    resp = env.client.get("/api/network/access", headers=env.gateway_headers)
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["enabled"] is False
    assert data["local_client"] is True
    assert data["port"] == 4000
    assert data["hostname"] == "testbox"
    assert data["addresses"] == ADDRESSES
    assert data["urls"] == ["http://192.168.1.109:4000"]
    assert data["gateway_urls"] == ["http://192.168.1.109:4000/v1"]
    assert "restart" in data["auto_disable_note"].lower()
    assert env.state.lan_access_enabled is False


def test_lan_toggle_is_memory_only_and_disabled_after_restart(
    env_factory, tmp_path, fake_network
):
    home = tmp_path / "lan-home"
    with env_factory(home=home) as first:
        resp = first.client.post(
            "/api/network/lan-access",
            json={"enabled": True},
            headers=first.gateway_headers,
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["enabled"] is True
        assert first.state.lan_access_enabled is True
        # Nothing about LAN access is written to the settings table.
        rows = first.db.query_all("SELECT * FROM settings")
        assert not any("lan" in str(row).lower() for row in rows)

    with env_factory(home=home) as second:
        data = second.client.get(
            "/api/network/access", headers=second.gateway_headers
        ).json()
        assert data["enabled"] is False
        assert second.state.lan_access_enabled is False


def test_lan_toggle_rejects_bad_payload(env, fake_network):
    resp = env.client.post(
        "/api/network/lan-access", json={}, headers=env.gateway_headers
    )
    assert resp.status_code == 400
    resp = env.client.post(
        "/api/network/lan-access", json={"enabled": "maybe"}, headers=env.gateway_headers
    )
    assert resp.status_code in (400, 422)


def test_lan_toggle_requires_mutation_auth_for_cookie(env, fake_network):
    env.client.post("/api/auth/login", json={"key": env.gateway_key})
    no_csrf = env.client.post("/api/network/lan-access", json={"enabled": True})
    assert no_csrf.status_code == 403
    ok = env.client.post(
        "/api/network/lan-access", json={"enabled": True}, headers=env.csrf_headers
    )
    assert ok.status_code == 200
    assert ok.json()["enabled"] is True
    env.clear_cookies()


# ---------------------------------------------------------------------------
# LAN gate middleware
# ---------------------------------------------------------------------------


def test_non_loopback_client_is_blocked_until_enabled(env, fake_network):
    remote = TestClient(
        env.app,
        base_url="http://192.168.1.109:4000",
        client=("192.168.1.50", 51000),
    )

    blocked = remote.get("/healthz")
    assert blocked.status_code == 403
    assert "lan access is off" in blocked.json()["detail"].lower()

    blocked_v1 = remote.post(
        "/v1/chat/completions", json={}, headers=env.gateway_headers
    )
    assert blocked_v1.status_code == 403

    enabled = env.client.post(
        "/api/network/lan-access", json={"enabled": True}, headers=env.gateway_headers
    )
    assert enabled.status_code == 200

    assert remote.get("/healthz").status_code == 200
    access = remote.get("/api/network/access", headers=env.gateway_headers)
    assert access.status_code == 200
    assert access.json()["enabled"] is True
    assert access.json()["local_client"] is False
    assert remote.get("/api/accounts", headers=env.gateway_headers).status_code == 200

    # A LAN device cannot change the switch, even with valid credentials.
    denied = remote.post(
        "/api/network/lan-access",
        json={"enabled": False},
        headers=env.gateway_headers,
    )
    assert denied.status_code == 403
    assert env.state.lan_access_enabled is True

    # A LAN request with a Host header that is not a local address is rejected.
    bad_host = remote.get("/healthz", headers={"host": "evil.example:4000"})
    assert bad_host.status_code == 400

    disabled = env.client.post(
        "/api/network/lan-access", json={"enabled": False}, headers=env.gateway_headers
    )
    assert disabled.status_code == 200
    assert remote.get("/healthz").status_code == 403


def test_loopback_rejects_foreign_host_header(env, fake_network):
    resp = env.client.get("/healthz", headers={"host": "evil.example"})
    assert resp.status_code == 400
    assert resp.json()["detail"] == "Invalid Host header"


def test_network_helpers_parse_and_loopback():
    assert network.parse_host_header("192.168.1.109:4000") == "192.168.1.109"
    assert network.parse_host_header("LocalHost:4000") == "localhost"
    assert network.parse_host_header("[::1]:4000") == "::1"
    assert network.is_loopback_client("127.0.0.1") is True
    assert network.is_loopback_client("::ffff:127.0.0.1") is True
    assert network.is_loopback_client("192.168.1.50") is False
    raw = """[
      {"ifname": "lo", "operstate": "UNKNOWN", "addr_info": [{"family": "inet", "local": "127.0.0.1"}]},
      {"ifname": "wlan0", "operstate": "UP", "addr_info": [{"family": "inet", "local": "192.168.1.109"}, {"family": "inet6", "local": "fe80::1"}]},
      {"ifname": "docker0", "operstate": "UP", "addr_info": [{"family": "inet", "local": "172.17.0.1"}]},
      {"ifname": "enp3s0", "operstate": "DOWN", "addr_info": [{"family": "inet", "local": "10.0.0.5"}]}
    ]"""
    assert network._parse_ip_json(raw) == [{"interface": "wlan0", "ip": "192.168.1.109"}]


# ---------------------------------------------------------------------------
# Host stats parsing
# ---------------------------------------------------------------------------


def test_cpu_parsing_and_percent():
    sample = "cpu  100 0 50 850 0 0 0 0 0 0\ncpu0 1 2 3 4\n"
    assert hoststats.parse_proc_stat_line(sample) == (1000.0, 850.0)
    assert hoststats.cpu_percent((1000.0, 850.0), (2000.0, 1700.0)) == 15.0
    assert hoststats.cpu_percent(None, (1.0, 1.0)) is None
    assert hoststats.cpu_percent((1.0, 1.0), (1.0, 1.0)) is None
    assert hoststats.parse_proc_stat_line("not a stat file") is None


def test_memory_parsing():
    text = "MemTotal:       16000000 kB\nMemFree:         2000000 kB\nMemAvailable:    8000000 kB\n"
    stats = hoststats.memory_usage(text)
    assert stats["total_mb"] == pytest.approx(15625.0)
    assert stats["used_mb"] == pytest.approx(7812.5)
    assert stats["usage_percent"] == 50.0
    assert hoststats.memory_usage("")["usage_percent"] is None


def test_nvidia_smi_parsing():
    text = (
        "0, NVIDIA GeForce GTX 1650, 0, 3, 4096, 42.28\n"
        "1, Test GPU, [N/A], [N/A], [N/A], [N/A]\n"
        "bad line\n"
    )
    gpus = hoststats.parse_nvidia_smi(text)
    assert len(gpus) == 2
    assert gpus[0]["name"] == "NVIDIA GeForce GTX 1650"
    assert gpus[0]["utilization_percent"] == 0.0
    assert gpus[0]["memory_used_mb"] == 3.0
    assert gpus[0]["memory_total_mb"] == 4096.0
    assert gpus[0]["temperature_c"] == 42.3
    assert gpus[1]["utilization_percent"] is None
    assert gpus[1]["temperature_c"] is None


def test_cpu_temperature_reads_only_cpu_sensors(tmp_path):
    hwmon = tmp_path / "hwmon"
    (hwmon / "hwmon0").mkdir(parents=True)
    (hwmon / "hwmon0" / "name").write_text("k10temp\n")
    (hwmon / "hwmon0" / "temp1_input").write_text("50125\n")
    (hwmon / "hwmon1").mkdir()
    (hwmon / "hwmon1" / "name").write_text("amdgpu\n")
    (hwmon / "hwmon1" / "temp1_input").write_text("90000\n")
    assert hoststats.cpu_temperature_c(hwmon) == 50.1
    assert hoststats.cpu_temperature_c(tmp_path / "missing") is None


def test_amd_gpu_sysfs_reading(tmp_path):
    drm = tmp_path / "drm"
    # NVIDIA card without gpu_busy_percent is skipped.
    (drm / "card0" / "device").mkdir(parents=True)
    (drm / "card0" / "device" / "uevent").write_text("DRIVER=nvidia\n")
    # AMD card with busy percent, temp and VRAM.
    dev = drm / "card1" / "device"
    (dev / "hwmon" / "hwmon4").mkdir(parents=True)
    (dev / "gpu_busy_percent").write_text("16\n")
    (dev / "uevent").write_text("DRIVER=amdgpu\nPCI_ID=1002:164C\n")
    (dev / "hwmon" / "hwmon4" / "temp1_input").write_text("41000\n")
    (dev / "mem_info_vram_total").write_text(str(512 * 1024 * 1024) + "\n")
    (dev / "mem_info_vram_used").write_text(str(256 * 1024 * 1024) + "\n")
    # Connector entry must be skipped.
    (drm / "card1-eDP-1" / "device").mkdir(parents=True)
    gpus = hoststats.read_amd_gpus(drm)
    assert len(gpus) == 1
    gpu = gpus[0]
    assert gpu["name"] == "AMD Radeon GPU"
    assert gpu["utilization_percent"] == 16.0
    assert gpu["temperature_c"] == 41.0
    assert gpu["memory_total_mb"] == 512.0
    assert gpu["memory_used_mb"] == 256.0


def test_host_stats_endpoint_auth_and_shape(env, monkeypatch):
    sample = {
        "generated_at": 123.0,
        "cpu": {"usage_percent": 12.5, "temperature_c": 50.0},
        "memory": {"total_mb": 16000.0, "used_mb": 8000.0, "usage_percent": 50.0},
        "gpus": [
            {
                "index": 0,
                "name": "NVIDIA GeForce GTX 1650",
                "vendor": "nvidia",
                "utilization_percent": 1.0,
                "memory_used_mb": 100.0,
                "memory_total_mb": 4096.0,
                "temperature_c": 42.0,
            },
            {
                "index": 1,
                "name": "AMD Radeon GPU",
                "vendor": "amdgpu",
                "utilization_percent": 20.0,
                "memory_used_mb": 300.0,
                "memory_total_mb": 512.0,
                "temperature_c": 44.0,
            },
        ],
    }
    monkeypatch.setattr(hoststats, "collect_host_stats", lambda: sample)
    assert env.client.get("/api/host/stats").status_code == 401
    resp = env.client.get("/api/host/stats", headers=env.gateway_headers)
    assert resp.status_code == 200, resp.text
    assert resp.json() == sample
    assert [gpu["index"] for gpu in resp.json()["gpus"]] == [0, 1]


def test_read_nvidia_gpus_uses_process_group_timeout(monkeypatch):
    import subprocess

    def fake_run(args, timeout):
        return subprocess.CompletedProcess(
            args,
            0,
            "0, NVIDIA GeForce GTX 1650, 1, 3, 4096, 42.28\n",
            "",
        )

    monkeypatch.setattr(hoststats, "_run_in_new_process_group", fake_run)
    gpus = hoststats.read_nvidia_gpus()
    assert gpus[0]["name"] == "NVIDIA GeForce GTX 1650"
    assert gpus[0]["memory_total_mb"] == 4096.0


def test_read_nvidia_gpus_skips_when_process_group_times_out(monkeypatch):
    monkeypatch.setattr(hoststats, "_run_in_new_process_group", lambda args, timeout: None)
    assert hoststats.read_nvidia_gpus() == []
