"""Git-based software update helpers and API routes.

The updater runs fixed git/npm/python commands inside the application directory.
It never runs shell strings from request data and never reads or writes secrets.
An update is allowed only when the install is a clean git checkout that tracks a
remote branch. After pulling, it installs backend dependencies when
requirements changed, rebuilds the dashboard when frontend sources changed, and
restarts the systemd user service when that service is active.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from fastapi import APIRouter, Depends, HTTPException

from .config import APP_VERSION, SERVICE_NAME
from .deps import AuthContext, get_state, require_api_auth, require_mutation_auth
from .security import redact_text

logger = logging.getLogger("trcc.updater")

router = APIRouter(prefix="/api/update")

DEFAULT_REPO_URL = "https://github.com/sherlock00717/tokenrouter-command-center.git"
DEFAULT_CHECK_INTERVAL_SECONDS = 6 * 60 * 60
GIT_TIMEOUT_SECONDS = 45.0
INSTALL_TIMEOUT_SECONDS = 900.0
_MAX_COMMITS = 10
_PENDING_CHANGELOG_FILE = "pending_changelog.json"
_JOB_LOCK = threading.Lock()


def app_dir() -> Path:
    raw = os.environ.get("TRCC_UPDATE_APP_DIR", "").strip()
    if raw:
        return Path(raw).expanduser().resolve()
    return Path(__file__).resolve().parents[2]


def check_interval_seconds() -> float:
    raw = os.environ.get("TRCC_UPDATE_CHECK_INTERVAL_SECONDS", "").strip()
    try:
        value = float(raw) if raw else float(DEFAULT_CHECK_INTERVAL_SECONDS)
    except ValueError:
        return float(DEFAULT_CHECK_INTERVAL_SECONDS)
    if value != value or value <= 0:
        return float(DEFAULT_CHECK_INTERVAL_SECONDS)
    return max(30.0, min(7 * 24 * 60 * 60.0, value))


def _git_env() -> dict[str, str]:
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    env.setdefault("LC_ALL", "C")
    return env


def _git(args: list[str], cwd: Path, timeout: float = GIT_TIMEOUT_SECONDS) -> tuple[int, str, str]:
    if shutil.which("git") is None:
        return 127, "", "git is not installed"
    try:
        proc = subprocess.run(
            ["git", "-C", str(cwd), *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            env=_git_env(),
        )
    except subprocess.TimeoutExpired:
        return 124, "", "git command timed out"
    except OSError as exc:
        return 127, "", f"git could not run: {type(exc).__name__}"
    return proc.returncode, (proc.stdout or "").strip(), (proc.stderr or "").strip()


def _safe_remote(url: str) -> str:
    text = url.strip()
    if not text:
        return ""
    if "://" in text:
        parts = urlsplit(text)
        host = parts.hostname or ""
        if parts.port:
            host = f"{host}:{parts.port}"
        return urlunsplit((parts.scheme, host, parts.path, parts.query, parts.fragment))
    # scp-like "user@host:path": drop the user part.
    if "@" in text and ":" in text:
        return text.split("@", 1)[1]
    return text


def _short_error(text: str) -> str:
    clean = redact_text(str(text or "").strip(), limit=300)
    return clean or "Unknown error"


def _verify_ref(repo: Path, ref: str) -> bool:
    rc, out, _ = _git(["rev-parse", "--verify", "--quiet", ref], repo, timeout=10.0)
    return rc == 0 and bool(out)


def _commit_subject(repo: Path, ref: str) -> str | None:
    rc, out, _ = _git(["log", "-1", "--format=%s", ref], repo, timeout=10.0)
    return out if rc == 0 and out else None


def _list_commits(
    repo: Path, old_ref: str, new_ref: str, *, limit: int = _MAX_COMMITS
) -> list[dict[str, str]]:
    rc, out, _ = _git(
        ["log", f"--max-count={limit}", "--format=%h%x1f%s", f"{old_ref}..{new_ref}"],
        repo,
        timeout=10.0,
    )
    if rc != 0 or not out:
        return []
    commits: list[dict[str, str]] = []
    for line in out.splitlines():
        commit, _, subject = line.partition("\x1f")
        if commit and subject:
            commits.append({"commit": commit, "subject": subject})
    return commits


def _repo_version(repo: Path) -> str | None:
    try:
        for line in (repo / "VERSION").read_text(encoding="utf-8").splitlines():
            value = line.strip()
            if value:
                return value
    except OSError:
        pass
    return None


def _changelog_changes(repo: Path, version: str) -> list[str]:
    """Return the bullet list for one version from CHANGELOG.md."""
    try:
        lines = (repo / "CHANGELOG.md").read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    changes: list[str] = []
    in_section = False
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("## "):
            if in_section:
                break
            title = stripped[3:].strip()
            if title.startswith(f"[{version}]"):
                in_section = True
            continue
        if in_section and stripped and stripped[0] in "-*" and len(stripped) > 2:
            changes.append(stripped[1:].strip())
    return changes


def _pending_changelog_path(state: Any) -> Path:
    return state.paths.home / _PENDING_CHANGELOG_FILE


def _write_pending_changelog(
    state: Any, repo: Path, old_commit: str, new_commit: str
) -> None:
    version = _repo_version(repo) or APP_VERSION
    changes = _changelog_changes(repo, version)
    commits = _list_commits(repo, old_commit, new_commit, limit=25)
    if not changes:
        changes = [item["subject"] for item in commits]
    if not changes:
        return
    payload = {
        "version": version,
        "changes": changes,
        "commits": commits,
        "from_commit": old_commit[:7] or None,
        "to_commit": new_commit[:7] or None,
        "updated_at": time.time(),
    }
    path = _pending_changelog_path(state)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def _read_pending_changelog(state: Any) -> dict[str, Any] | None:
    path = _pending_changelog_path(state)
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    changes = payload.get("changes")
    commits = payload.get("commits")
    if not isinstance(changes, list) or not isinstance(commits, list):
        return None
    return {
        "version": str(payload.get("version") or APP_VERSION),
        "changes": [str(item) for item in changes if str(item).strip()],
        "commits": [
            item
            for item in commits
            if isinstance(item, dict) and item.get("commit") and item.get("subject")
        ],
        "from_commit": payload.get("from_commit"),
        "to_commit": payload.get("to_commit"),
        "updated_at": float(payload.get("updated_at") or 0.0),
    }


def repo_status(fetch: bool = False) -> dict[str, Any]:
    """Inspect the application git checkout. Never raises."""
    repo = app_dir()
    status: dict[str, Any] = {
        "app_dir": str(repo),
        "git_available": shutil.which("git") is not None,
        "is_git_repo": False,
        "repo_url": None,
        "branch": None,
        "current_commit": None,
        "current_short": None,
        "current_subject": None,
        "remote_commit": None,
        "remote_short": None,
        "remote_subject": None,
        "behind": 0,
        "ahead": 0,
        "dirty": False,
        "dirty_files": 0,
        "update_available": False,
        "can_update": False,
        "commits": [],
        "checked_at": time.time(),
        "error": None,
    }
    if not status["git_available"]:
        status["error"] = "git is not installed on this computer."
        return status
    if not (repo / ".git").exists():
        status["error"] = "This install is not a git checkout. Auto-update needs an install copied from a git clone."
        return status
    rc, out, err = _git(["rev-parse", "--is-inside-work-tree"], repo, timeout=10.0)
    if rc != 0 or out.lower() != "true":
        status["error"] = f"Not a git work tree: {_short_error(err)}"
        return status
    status["is_git_repo"] = True

    rc, branch, err = _git(["rev-parse", "--abbrev-ref", "HEAD"], repo, timeout=10.0)
    if rc != 0:
        status["error"] = f"Could not read the current branch: {_short_error(err)}"
        return status
    if branch == "HEAD":
        status["error"] = "The checkout has a detached HEAD. Check out a branch before updating."
        return status
    status["branch"] = branch

    rc, url, _ = _git(["remote", "get-url", "origin"], repo, timeout=10.0)
    status["repo_url"] = _safe_remote((url if rc == 0 else "") or DEFAULT_REPO_URL)

    rc, commit, err = _git(["rev-parse", "HEAD"], repo, timeout=10.0)
    if rc != 0 or not commit:
        status["error"] = f"Could not read the current commit: {_short_error(err)}"
        return status
    status["current_commit"] = commit
    status["current_short"] = commit[:7]
    status["current_subject"] = _commit_subject(repo, "HEAD")

    rc, porcelain, _ = _git(["status", "--porcelain", "--untracked-files=no"], repo, timeout=10.0)
    if rc == 0 and porcelain:
        lines = [line for line in porcelain.splitlines() if line.strip()]
        status["dirty"] = len(lines) > 0
        status["dirty_files"] = len(lines)

    fetch_error = None
    if fetch:
        rc, _, err = _git(["fetch", "--quiet", "origin"], repo, timeout=GIT_TIMEOUT_SECONDS)
        if rc != 0:
            fetch_error = _short_error(err)
            status["error"] = f"Could not fetch from the git remote: {fetch_error}"

    remote_ref = f"origin/{branch}"
    if not _verify_ref(repo, remote_ref):
        if _verify_ref(repo, "origin/main"):
            remote_ref = "origin/main"
        else:
            if status["error"] is None:
                status["error"] = "No remote branch was found for this checkout."
            return status
    rc, remote_commit, _ = _git(["rev-parse", remote_ref], repo, timeout=10.0)
    if rc == 0 and remote_commit:
        status["remote_commit"] = remote_commit
        status["remote_short"] = remote_commit[:7]
        status["remote_subject"] = _commit_subject(repo, remote_ref)
        rc, counts, _ = _git(
            ["rev-list", "--left-right", "--count", f"HEAD...{remote_ref}"], repo, timeout=10.0
        )
        if rc == 0 and counts:
            parts = counts.split()
            if len(parts) == 2:
                try:
                    status["ahead"] = int(parts[0])
                    status["behind"] = int(parts[1])
                except ValueError:
                    status["ahead"] = 0
                    status["behind"] = 0
        status["commits"] = _list_commits(repo, "HEAD", remote_ref)
    status["update_available"] = bool(
        status["remote_commit"] and status["remote_commit"] != status["current_commit"] and status["behind"] > 0
    )
    if status["error"] is None and status["dirty"]:
        status["error"] = (
            f"The checkout has {status['dirty_files']} changed file(s). Commit or stash them before updating."
        )
    elif status["error"] is None and status["ahead"] > 0:
        status["error"] = (
            f"The checkout has {status['ahead']} local commit(s) that are not on the remote branch. "
            "Push or remove them before updating."
        )
    status["can_update"] = bool(
        status["is_git_repo"]
        and not status["dirty"]
        and status["ahead"] == 0
        and fetch_error is None
        and status["error"] is None
        and status["branch"] is not None
    )
    return status


def _job_defaults() -> dict[str, Any]:
    return {
        "running": False,
        "phase": "idle",
        "message": "No update has been started.",
        "error": None,
        "updated": False,
        "restart_required": False,
        "restarting": False,
        "started_at": None,
        "finished_at": None,
    }


def job_snapshot(state: Any) -> dict[str, Any]:
    job = getattr(state, "update_job", None)
    if not isinstance(job, dict):
        return _job_defaults()
    out = _job_defaults()
    out.update(job)
    return out


def _set_job(state: Any, **fields: Any) -> None:
    job = getattr(state, "update_job", None)
    if not isinstance(job, dict):
        job = _job_defaults()
        state.update_job = job
    job.update(fields)


def _run_command(args: list[str], cwd: Path, timeout: float) -> tuple[int, str]:
    try:
        proc = subprocess.run(
            args,
            cwd=str(cwd),
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            env=_git_env(),
        )
    except subprocess.TimeoutExpired:
        return 124, "command timed out"
    except OSError as exc:
        return 127, f"command could not run: {type(exc).__name__}"
    output = (proc.stderr or proc.stdout or "").strip()
    if proc.returncode != 0:
        return proc.returncode, _short_error(output)
    return 0, ""


def _install_backend_dependencies(repo: Path) -> tuple[int, str]:
    requirements = repo / "requirements.txt"
    if not requirements.is_file():
        return 0, ""
    if shutil.which("uv"):
        return _run_command(
            ["uv", "pip", "install", "--python", sys.executable, "-r", str(requirements)],
            repo,
            INSTALL_TIMEOUT_SECONDS,
        )
    return _run_command(
        [sys.executable, "-m", "pip", "install", "-r", str(requirements)],
        repo,
        INSTALL_TIMEOUT_SECONDS,
    )


def _build_frontend(repo: Path) -> tuple[int, str]:
    frontend = repo / "frontend"
    npm = shutil.which("npm")
    if npm is None:
        return 127, "npm is not installed, so the dashboard could not be rebuilt."
    if not (frontend / "package.json").is_file():
        return 127, "frontend/package.json is missing."
    if not (frontend / "node_modules").is_dir():
        rc, err = _run_command([npm, "ci"], frontend, INSTALL_TIMEOUT_SECONDS)
        if rc != 0:
            return rc, f"npm ci failed: {err}"
    return _run_command([npm, "run", "build"], frontend, INSTALL_TIMEOUT_SECONDS)


def _service_is_active() -> bool:
    systemctl = shutil.which("systemctl")
    if systemctl is None:
        return False
    try:
        proc = subprocess.run(
            [systemctl, "--user", "is-active", SERVICE_NAME],
            capture_output=True,
            text=True,
            timeout=5.0,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return proc.returncode == 0 and (proc.stdout or "").strip().lower() == "active"


def _schedule_restart() -> bool:
    if os.environ.get("TRCC_UPDATE_NO_RESTART", "") == "1":
        return False
    systemctl = shutil.which("systemctl")
    if systemctl is None or not _service_is_active():
        return False
    try:
        subprocess.Popen(
            ["sh", "-c", f"sleep 1; '{systemctl}' --user restart {SERVICE_NAME}"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except OSError:
        return False
    return True


def _update_worker(state: Any, repo: Path, old_commit: str, target_commit: str) -> None:
    try:
        _set_job(state, phase="pulling", message="Applying the latest commit (fast-forward only)...")
        rc, _, err = _git(["merge", "--ff-only", target_commit], repo, timeout=GIT_TIMEOUT_SECONDS)
        if rc != 0:
            raise RuntimeError(f"git merge --ff-only failed: {_short_error(err)}")

        rc, new_commit, err = _git(["rev-parse", "HEAD"], repo, timeout=10.0)
        if rc != 0 or not new_commit:
            raise RuntimeError(f"Could not read the new commit: {_short_error(err)}")

        rc, changed_out, _ = _git(["diff", "--name-only", old_commit, new_commit], repo, timeout=10.0)
        changed = [line for line in changed_out.splitlines() if line.strip()] if rc == 0 else []

        if "requirements.txt" in changed or "requirements-dev.txt" in changed:
            _set_job(state, phase="installing", message="Installing updated backend dependencies...")
            rc, err = _install_backend_dependencies(repo)
            if rc != 0:
                raise RuntimeError(f"Dependency install failed: {err}")

        frontend_changed = any(
            path.startswith("frontend/") and not path.startswith("frontend/dist/") for path in changed
        )
        if frontend_changed:
            _set_job(state, phase="building", message="Rebuilding the dashboard frontend...")
            rc, err = _build_frontend(repo)
            if rc != 0:
                raise RuntimeError(f"Frontend build failed: {err}")

        try:
            _write_pending_changelog(state, repo, old_commit, new_commit)
        except Exception as exc:  # noqa: BLE001 - never fail an update for the changelog
            logger.warning("Could not save pending changelog: %s", type(exc).__name__)

        restarting = _schedule_restart()
        _set_job(
            state,
            running=False,
            phase="done",
            message=(
                f"Updated from {old_commit[:7]} to {new_commit[:7]}."
                + (" Restarting the service." if restarting else " Restart the app to use the new version.")
            ),
            updated=True,
            restarting=restarting,
            restart_required=not restarting,
            finished_at=time.time(),
        )
    except Exception as exc:  # noqa: BLE001 - worker reports any failure to the UI
        logger.warning("Git update failed: %s", _short_error(str(exc)))
        _set_job(
            state,
            running=False,
            phase="failed",
            message="Update failed.",
            error=_short_error(str(exc)),
            finished_at=time.time(),
        )


def start_update(state: Any, status: dict[str, Any]) -> bool:
    """Start the background update worker when the checkout can be updated."""
    if not status.get("update_available") or not status.get("can_update"):
        return False
    if not _JOB_LOCK.acquire(blocking=False):
        return False
    if job_snapshot(state).get("running"):
        _JOB_LOCK.release()
        return False
    _set_job(
        state,
        running=True,
        phase="starting",
        message="Starting the git update...",
        error=None,
        updated=False,
        restart_required=False,
        restarting=False,
        started_at=time.time(),
        finished_at=None,
    )

    def runner() -> None:
        try:
            _update_worker(
                state,
                app_dir(),
                str(status.get("current_commit") or ""),
                str(status.get("remote_commit") or ""),
            )
        finally:
            _JOB_LOCK.release()

    thread = threading.Thread(target=runner, name="trcc-git-update", daemon=True)
    state.update_task = thread
    thread.start()
    return True


def full_status(state: Any, *, fetch: bool) -> dict[str, Any]:
    status = repo_status(fetch=fetch)
    return {"status": status, "job": job_snapshot(state)}


@router.get("/status")
def update_status(
    _: AuthContext = Depends(require_api_auth),
    state: Any = Depends(get_state),
) -> dict[str, Any]:
    return full_status(state, fetch=False)


@router.post("/check")
def update_check(
    _: AuthContext = Depends(require_mutation_auth),
    state: Any = Depends(get_state),
) -> dict[str, Any]:
    return full_status(state, fetch=True)


@router.get("/changelog")
def update_changelog(
    _: AuthContext = Depends(require_api_auth),
    state: Any = Depends(get_state),
) -> dict[str, Any]:
    return {"changelog": _read_pending_changelog(state)}


@router.post("/changelog/ack")
def update_changelog_ack(
    _: AuthContext = Depends(require_mutation_auth),
    state: Any = Depends(get_state),
) -> dict[str, Any]:
    path = _pending_changelog_path(state)
    try:
        path.unlink()
        return {"ok": True, "cleared": True}
    except FileNotFoundError:
        return {"ok": True, "cleared": False}


@router.post("/apply")
def update_apply(
    _: AuthContext = Depends(require_mutation_auth),
    state: Any = Depends(get_state),
) -> dict[str, Any]:
    if job_snapshot(state).get("running"):
        raise HTTPException(status_code=409, detail="An update is already running.")
    status = repo_status(fetch=True)
    if not status["can_update"]:
        raise HTTPException(status_code=409, detail=status["error"] or "This checkout cannot be updated.")
    if not status["update_available"]:
        return {
            "started": False,
            "message": "Already up to date.",
            "status": status,
            "job": job_snapshot(state),
        }
    if not start_update(state, status):
        raise HTTPException(status_code=409, detail="An update is already running.")
    return {
        "started": True,
        "message": "Update started.",
        "status": status,
        "job": job_snapshot(state),
    }


async def auto_update_loop(state: Any) -> None:
    """Periodically check the remote and apply updates when the setting is on."""
    while True:
        await asyncio.sleep(check_interval_seconds())
        try:
            settings = state.settings.get_all()
            if int(settings.get("auto_update_from_git", 0) or 0) != 1:
                continue
            if job_snapshot(state).get("running"):
                continue
            status = await asyncio.to_thread(repo_status, True)
            if status.get("update_available") and status.get("can_update"):
                start_update(state, status)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - keep the loop alive
            logger.warning("Auto update check failed: %s", type(exc).__name__)

