"""Fan discovery and control over hwmon sysfs (with a fake hwmon tree)."""
from __future__ import annotations

import getpass
import os
import stat
import subprocess
from pathlib import Path

import pytest

from backend.app import fans

ROOT = Path(__file__).resolve().parents[1]
HELPER = ROOT / "packaging" / "trcc-fan-perms.sh"
INSTALLER = ROOT / "scripts" / "install-fan-permissions"


def _make_hwmon(
    root: Path,
    name: str = "hwmon0",
    *,
    chip: str = "nct6775",
    pwm: int | None = 128,
    enable: int | None = 1,
    rpm: int | None = 1200,
    temp: int | None = 45000,
    writable: bool = True,
) -> Path:
    folder = root / name
    folder.mkdir(parents=True)
    (folder / "name").write_text(chip, encoding="utf-8")
    if pwm is not None:
        (folder / "pwm1").write_text(str(pwm), encoding="utf-8")
    if enable is not None:
        (folder / "pwm1_enable").write_text(str(enable), encoding="utf-8")
    if rpm is not None:
        (folder / "fan1_input").write_text(str(rpm), encoding="utf-8")
    if temp is not None:
        (folder / "temp1_input").write_text(str(temp), encoding="utf-8")
    if not writable:
        for path in folder.iterdir():
            if path.name in ("pwm1", "pwm1_enable"):
                path.chmod(0o444)
    return folder


def test_fans_list_and_manual_auto_control(env, tmp_path, monkeypatch):
    root = tmp_path / "hwmon"
    _make_hwmon(root)
    monkeypatch.setenv("TRCC_HWMON_ROOT", str(root))

    denied = env.client.get("/api/fans")
    assert denied.status_code == 401

    resp = env.client.get("/api/fans", headers=env.gateway_headers)
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["controllable"] is True
    assert data["permission_hint"] is None
    assert data["setup_command"].endswith("scripts/install-fan-permissions")
    assert len(data["fans"]) == 1
    fan = data["fans"][0]
    assert fan["id"] == "hwmon0:pwm1"
    assert fan["chip"] == "nct6775"
    assert fan["mode"] == "manual"
    assert fan["percent"] == 50
    assert fan["rpm"] == 1200
    assert fan["temperature_c"] == 45.0
    assert fan["controllable"] is True
    assert fan["auto_supported"] is True

    manual = env.client.put(
        "/api/fans/hwmon0:pwm1",
        json={"mode": "manual", "percent": 100},
        headers=env.gateway_headers,
    )
    assert manual.status_code == 200, manual.text
    assert manual.json()["fan"]["percent"] == 100
    assert (root / "hwmon0" / "pwm1").read_text() == "255"
    assert (root / "hwmon0" / "pwm1_enable").read_text() == "1"

    auto = env.client.put(
        "/api/fans/hwmon0:pwm1",
        json={"mode": "auto"},
        headers=env.gateway_headers,
    )
    assert auto.status_code == 200, auto.text
    assert auto.json()["fan"]["mode"] == "auto"
    assert (root / "hwmon0" / "pwm1_enable").read_text() == "2"


def test_fan_update_validation_and_errors(env, tmp_path, monkeypatch):
    root = tmp_path / "hwmon"
    _make_hwmon(root, "hwmon0", writable=False)
    _make_hwmon(root, "hwmon1", chip="thinkpad", pwm=None, enable=None, rpm=2500, temp=None)
    monkeypatch.setenv("TRCC_HWMON_ROOT", str(root))

    data = env.client.get("/api/fans", headers=env.gateway_headers).json()
    by_id = {fan["id"]: fan for fan in data["fans"]}
    assert by_id["hwmon0:pwm1"]["controllable"] is False
    assert by_id["hwmon1:fan1"]["controllable"] is False
    assert by_id["hwmon1:fan1"]["rpm"] == 2500
    assert by_id["hwmon1:fan1"]["mode"] == "auto"
    assert data["controllable"] is False
    hint = data["permission_hint"]
    assert isinstance(hint, str)
    assert "install-fan-permissions" in hint
    assert "root" in hint.lower()

    read_only = env.client.put(
        "/api/fans/hwmon0:pwm1",
        json={"mode": "manual", "percent": 50},
        headers=env.gateway_headers,
    )
    assert read_only.status_code == 409

    tach_only = env.client.put(
        "/api/fans/hwmon1:fan1",
        json={"mode": "manual", "percent": 50},
        headers=env.gateway_headers,
    )
    assert tach_only.status_code == 400

    missing = env.client.put(
        "/api/fans/hwmon9:pwm1",
        json={"mode": "auto"},
        headers=env.gateway_headers,
    )
    assert missing.status_code == 404

    _make_hwmon(root, "hwmon2", chip="second")
    missing_percent = env.client.put(
        "/api/fans/hwmon2:pwm1",
        json={"mode": "manual"},
        headers=env.gateway_headers,
    )
    assert missing_percent.status_code == 400
    out_of_range = env.client.put(
        "/api/fans/hwmon2:pwm1",
        json={"mode": "manual", "percent": 150},
        headers=env.gateway_headers,
    )
    assert out_of_range.status_code == 400
    bad_mode = env.client.put(
        "/api/fans/hwmon2:pwm1",
        json={"mode": "turbo", "percent": 50},
        headers=env.gateway_headers,
    )
    assert bad_mode.status_code == 400


def test_fans_empty_when_no_hwmon_interfaces(env, tmp_path, monkeypatch):
    monkeypatch.setenv("TRCC_HWMON_ROOT", str(tmp_path / "does-not-exist"))
    resp = env.client.get("/api/fans", headers=env.gateway_headers)
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["fans"] == []
    assert data["controllable"] is False
    assert data["permission_hint"] is None
    assert "hwmon" in data["notes"].lower()


# ---------------------------------------------------------------------------
# One-time root permission helper (udev rule + helper script)
# ---------------------------------------------------------------------------


def test_fan_helper_chowns_only_pwm_control_files(tmp_path):
    hwmon = tmp_path / "devices" / "platform" / "fake" / "hwmon" / "hwmon0"
    hwmon.mkdir(parents=True)
    pwm = hwmon / "pwm1"
    enable = hwmon / "pwm1_enable"
    label = hwmon / "pwm1_label"
    temp = hwmon / "temp1_input"
    for path in (pwm, enable, label, temp):
        path.write_text("128", encoding="utf-8")
        path.chmod(0o600)

    env = os.environ.copy()
    env["TRCC_FAN_SYS_ROOT"] = str(tmp_path)
    proc = subprocess.run(
        ["sh", str(HELPER), getpass.getuser(), "/devices/platform/fake/hwmon/hwmon0"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert stat.S_IMODE(pwm.stat().st_mode) == 0o644
    assert stat.S_IMODE(enable.stat().st_mode) == 0o644
    # Other hwmon files are never touched.
    assert stat.S_IMODE(label.stat().st_mode) == 0o600
    assert stat.S_IMODE(temp.stat().st_mode) == 0o600


def test_fan_helper_rejects_bad_user_and_device_path(tmp_path):
    hwmon = tmp_path / "devices" / "platform" / "fake" / "hwmon" / "hwmon0"
    hwmon.mkdir(parents=True)
    pwm = hwmon / "pwm1"
    pwm.write_text("128", encoding="utf-8")
    pwm.chmod(0o600)
    env = os.environ.copy()
    env["TRCC_FAN_SYS_ROOT"] = str(tmp_path)
    bad_user = subprocess.run(
        ["sh", str(HELPER), "no-such-user-xyz", "/devices/platform/fake/hwmon/hwmon0"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert bad_user.returncode == 0
    assert stat.S_IMODE(pwm.stat().st_mode) == 0o600
    traversal = subprocess.run(
        ["sh", str(HELPER), getpass.getuser(), "/devices/../etc"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert traversal.returncode == 0
    assert stat.S_IMODE(pwm.stat().st_mode) == 0o600


def test_fan_permission_installer_dry_run_and_status(tmp_path):
    rule_dir = tmp_path / "rules"
    helper_path = tmp_path / "lib" / "trcc-fan-perms"
    rock = tmp_path / "home" / "hwmon"
    (rock / "hwmon0").mkdir(parents=True)
    pwm = rock / "hwmon0" / "pwm1"
    pwm.write_text("128", encoding="utf-8")
    pwm.chmod(0o644)
    env = os.environ.copy()
    env["TRCC_FAN_UDEV_RULE_DIR"] = str(rule_dir)
    env["TRCC_FAN_HELPER_PATH"] = str(helper_path)
    env["TRCC_HWMON_ROOT"] = str(rock)

    dry = subprocess.run(
        [str(INSTALLER), "--dry-run", "--user", getpass.getuser()],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert dry.returncode == 0, dry.stderr
    assert "Dry run" in dry.stdout
    assert 'SUBSYSTEM=="hwmon", ACTION=="add|change"' in dry.stdout
    assert getpass.getuser() in dry.stdout
    assert not (rule_dir / "99-tokenrouter-fans.rules").exists()
    assert not helper_path.exists()

    status = subprocess.run(
        [str(INSTALLER), "--status", "--user", getpass.getuser()],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert status.returncode == 0, status.stderr
    assert "Target user:" in status.stdout
    assert "Udev rule:" in status.stdout
    assert "pwm" in status.stdout


@pytest.mark.skipif(os.geteuid() == 0, reason="needs an unprivileged user")
def test_fan_permission_installer_requires_root_for_install(tmp_path):
    rule_dir = tmp_path / "rules"
    helper_path = tmp_path / "lib" / "trcc-fan-perms"
    env = os.environ.copy()
    env["TRCC_FAN_UDEV_RULE_DIR"] = str(rule_dir)
    env["TRCC_FAN_HELPER_PATH"] = str(helper_path)
    proc = subprocess.run(
        [str(INSTALLER), "--user", getpass.getuser()],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode != 0
    assert "root" in proc.stderr.lower()
    assert not (rule_dir / "99-tokenrouter-fans.rules").exists()
    assert not helper_path.exists()

