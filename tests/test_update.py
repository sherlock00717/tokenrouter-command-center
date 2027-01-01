"""Git auto-update API: status, check, apply, dirty checkout, settings."""
from __future__ import annotations

import subprocess
import time
from pathlib import Path


def _git(cwd: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout.strip()


def _init_repos(tmp_path: Path):
    remote = tmp_path / "remote.git"
    subprocess.run(
        ["git", "init", "--bare", "--initial-branch=main", str(remote)],
        capture_output=True,
        text=True,
        check=True,
    )
    seed = tmp_path / "seed"
    subprocess.run(["git", "clone", str(remote), str(seed)], capture_output=True, text=True, check=True)
    _git(seed, "config", "user.email", "test@example.com")
    _git(seed, "config", "user.name", "Test User")
    (seed / "README.txt").write_text("one\n", encoding="utf-8")
    (seed / "VERSION").write_text("1.2.0\n", encoding="utf-8")
    (seed / "CHANGELOG.md").write_text(
        "# Changelog\n\n## [1.2.0] — 2027-02-01 — Test release\n\n"
        "- First changelog line\n- Second changelog line\n\n## [1.1.0]\n\n- Old line\n",
        encoding="utf-8",
    )
    _git(seed, "add", "README.txt", "VERSION", "CHANGELOG.md")
    _git(seed, "commit", "-m", "First commit")
    _git(seed, "push", "-u", "origin", "HEAD")
    clone = tmp_path / "app"
    subprocess.run(["git", "clone", str(remote), str(clone)], capture_output=True, text=True, check=True)
    _git(clone, "config", "user.email", "test@example.com")
    _git(clone, "config", "user.name", "Test User")
    return remote, seed, clone


def test_update_status_check_apply_and_already_up_to_date(env, monkeypatch, tmp_path):
    remote, seed, clone = _init_repos(tmp_path)
    monkeypatch.setenv("TRCC_UPDATE_APP_DIR", str(clone))
    monkeypatch.setenv("TRCC_UPDATE_NO_RESTART", "1")

    resp = env.client.get("/api/update/status", headers=env.gateway_headers)
    assert resp.status_code == 200, resp.text
    data = resp.json()
    status = data["status"]
    assert status["is_git_repo"] is True
    assert status["branch"] == "main"
    assert status["current_short"]
    assert status["update_available"] is False
    assert status["can_update"] is True
    assert data["job"]["running"] is False

    # Add a new commit to the remote repository.
    (seed / "README.txt").write_text("two\n", encoding="utf-8")
    _git(seed, "add", "README.txt")
    _git(seed, "commit", "-m", "Second commit")
    _git(seed, "push")

    check = env.client.post("/api/update/check", headers=env.gateway_headers)
    assert check.status_code == 200, check.text
    status = check.json()["status"]
    assert status["update_available"] is True
    assert status["behind"] == 1
    assert status["can_update"] is True
    assert status["commits"][0]["subject"] == "Second commit"

    apply = env.client.post("/api/update/apply", headers=env.gateway_headers)
    assert apply.status_code == 200, apply.text
    body = apply.json()
    assert body["started"] is True
    assert body["job"]["running"] is True

    deadline = time.time() + 20.0
    latest: dict = {}
    while time.time() < deadline:
        latest = env.client.get("/api/update/status", headers=env.gateway_headers).json()
        if not latest["job"]["running"]:
            break
        time.sleep(0.1)
    assert latest["job"]["phase"] == "done", latest
    assert latest["job"]["updated"] is True
    assert latest["job"]["error"] is None
    assert (clone / "README.txt").read_text(encoding="utf-8") == "two\n"
    assert latest["status"]["update_available"] is False

    again = env.client.post("/api/update/apply", headers=env.gateway_headers)
    assert again.status_code == 200, again.text
    assert again.json()["started"] is False


def test_update_saves_changelog_once_after_apply(env, monkeypatch, tmp_path):
    _remote, seed, clone = _init_repos(tmp_path)
    monkeypatch.setenv("TRCC_UPDATE_APP_DIR", str(clone))
    monkeypatch.setenv("TRCC_UPDATE_NO_RESTART", "1")

    before = env.client.get("/api/update/changelog", headers=env.gateway_headers)
    assert before.status_code == 200, before.text
    assert before.json()["changelog"] is None

    (seed / "README.txt").write_text("two\n", encoding="utf-8")
    _git(seed, "add", "README.txt")
    _git(seed, "commit", "-m", "Second commit")
    _git(seed, "push")

    apply = env.client.post("/api/update/apply", headers=env.gateway_headers)
    assert apply.status_code == 200, apply.text
    assert apply.json()["started"] is True

    deadline = time.time() + 20.0
    latest: dict = {}
    while time.time() < deadline:
        latest = env.client.get("/api/update/status", headers=env.gateway_headers).json()
        if not latest["job"]["running"]:
            break
        time.sleep(0.1)
    assert latest["job"]["phase"] == "done", latest

    pending = env.client.get("/api/update/changelog", headers=env.gateway_headers)
    assert pending.status_code == 200, pending.text
    changelog = pending.json()["changelog"]
    assert changelog is not None
    assert changelog["version"] == "1.2.0"
    assert changelog["changes"] == ["First changelog line", "Second changelog line"]
    assert changelog["from_commit"] and changelog["to_commit"]
    assert any(item["subject"] == "Second commit" for item in changelog["commits"])

    ack = env.client.post("/api/update/changelog/ack", headers=env.gateway_headers)
    assert ack.status_code == 200, ack.text
    assert ack.json()["cleared"] is True
    after = env.client.get("/api/update/changelog", headers=env.gateway_headers)
    assert after.json()["changelog"] is None


def test_update_rejects_dirty_checkout(env, monkeypatch, tmp_path):
    _remote, _seed, clone = _init_repos(tmp_path)
    monkeypatch.setenv("TRCC_UPDATE_APP_DIR", str(clone))
    (clone / "README.txt").write_text("local change\n", encoding="utf-8")

    check = env.client.post("/api/update/check", headers=env.gateway_headers)
    assert check.status_code == 200, check.text
    status = check.json()["status"]
    assert status["dirty"] is True
    assert status["dirty_files"] == 1
    assert status["can_update"] is False

    apply = env.client.post("/api/update/apply", headers=env.gateway_headers)
    assert apply.status_code == 409


def test_update_rejects_local_commits_ahead_of_remote(env, monkeypatch, tmp_path):
    _remote, _seed, clone = _init_repos(tmp_path)
    monkeypatch.setenv("TRCC_UPDATE_APP_DIR", str(clone))
    (clone / "LOCAL.txt").write_text("local\n", encoding="utf-8")
    _git(clone, "add", "LOCAL.txt")
    _git(clone, "commit", "-m", "Local only commit")

    check = env.client.post("/api/update/check", headers=env.gateway_headers)
    assert check.status_code == 200, check.text
    status = check.json()["status"]
    assert status["ahead"] == 1
    assert status["update_available"] is False
    assert status["can_update"] is False
    assert "local commit" in (status["error"] or "").lower()

    apply = env.client.post("/api/update/apply", headers=env.gateway_headers)
    assert apply.status_code == 409


def test_update_reports_non_git_install(env, monkeypatch, tmp_path):
    plain = tmp_path / "plain"
    plain.mkdir()
    monkeypatch.setenv("TRCC_UPDATE_APP_DIR", str(plain))

    resp = env.client.get("/api/update/status", headers=env.gateway_headers)
    assert resp.status_code == 200, resp.text
    status = resp.json()["status"]
    assert status["is_git_repo"] is False
    assert status["can_update"] is False
    assert "not a git checkout" in (status["error"] or "").lower()

    apply = env.client.post("/api/update/apply", headers=env.gateway_headers)
    assert apply.status_code == 409


def test_auto_update_setting_is_validated_and_saved(env):
    resp = env.client.get("/api/settings", headers=env.gateway_headers)
    assert resp.status_code == 200
    # Auto update is on by default.
    assert resp.json()["auto_update_from_git"] == 1

    off = env.client.put(
        "/api/settings", json={"auto_update_from_git": 0}, headers=env.gateway_headers
    )
    assert off.status_code == 200, off.text
    assert off.json()["auto_update_from_git"] == 0

    ok = env.client.put(
        "/api/settings", json={"auto_update_from_git": 1}, headers=env.gateway_headers
    )
    assert ok.status_code == 200, ok.text
    assert ok.json()["auto_update_from_git"] == 1

    bad = env.client.put(
        "/api/settings", json={"auto_update_from_git": 2}, headers=env.gateway_headers
    )
    assert bad.status_code == 400


def test_update_check_requires_mutation_auth(env):
    login = env.client.post("/api/auth/login", json={"key": env.gateway_key})
    assert login.status_code == 200
    denied = env.client.post("/api/update/check")
    assert denied.status_code == 403
    env.clear_cookies()
