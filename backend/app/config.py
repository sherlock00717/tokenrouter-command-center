"""Static configuration, constants, and filesystem paths.

No secret is ever hard-coded here. Secrets are generated at runtime and stored
in the private data directory (mode 0700, files mode 0600).
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

APP_NAME = "TokenRouter Command Center"
APP_ID = "io.github.sherlock00717.tokenroutercommandcenter"
SERVICE_NAME = "tokenrouter-command-center.service"


def _read_version() -> str:
    """Read the single version source at the repository root."""
    version_file = Path(__file__).resolve().parents[2] / "VERSION"
    try:
        for line in version_file.read_text(encoding="utf-8").splitlines():
            value = line.strip()
            if value:
                return value
    except OSError:
        pass
    return "0.0.0"


APP_VERSION = _read_version()

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 4000
DEFAULT_GATEWAY_URL = f"http://{DEFAULT_HOST}:{DEFAULT_PORT}/v1"

DEFAULT_MODEL_ALIAS = "deepseek-free"
DEFAULT_UPSTREAM_MODEL = "deepseek/deepseek-v4.1-flash-1214-free"
DEFAULT_PROVIDER = "Local"

# Rolling window used for RPM / TPM accounting.
RATE_WINDOW_SECONDS = 60.0
# Heartbeat cadence used to estimate gateway uptime.
HEARTBEAT_INTERVAL_SECONDS = 30.0
# Dashboard live stream cadence.
SSE_INTERVAL_SECONDS = 2.0


def gateway_url() -> str:
    """Public local gateway URL shown in the Hermes page and docs."""
    return os.environ.get("TRCC_GATEWAY_URL", DEFAULT_GATEWAY_URL).rstrip("/")


DEFAULT_PROXY_CHECK_URL = "http://example.com/"
DEFAULT_PROXY_CHECK_TIMEOUT = 5.0


def proxy_check_url() -> str:
    """Neutral URL used only by the isolated proxy pool probe."""
    raw = os.environ.get("TRCC_PROXY_CHECK_URL", DEFAULT_PROXY_CHECK_URL).strip() or DEFAULT_PROXY_CHECK_URL
    parsed = urlsplit(raw)
    scheme = parsed.scheme.lower()
    if (
        scheme not in ("http", "https")
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or any(ch.isspace() or ord(ch) < 32 for ch in raw)
    ):
        return DEFAULT_PROXY_CHECK_URL
    return raw


def proxy_check_timeout() -> float:
    raw = os.environ.get("TRCC_PROXY_CHECK_TIMEOUT", "").strip()
    try:
        value = float(raw)
    except ValueError:
        return DEFAULT_PROXY_CHECK_TIMEOUT
    if value != value or value <= 0:
        return DEFAULT_PROXY_CHECK_TIMEOUT
    return max(1.0, min(30.0, value))


DEFAULT_PROXY_RECHECK_INTERVAL_SECONDS = 30.0


def proxy_recheck_interval() -> float:
    """How often the automatic proxy re-check pass runs (seconds)."""
    raw = os.environ.get("TRCC_PROXY_RECHECK_INTERVAL_SECONDS", "").strip()
    try:
        value = float(raw) if raw else DEFAULT_PROXY_RECHECK_INTERVAL_SECONDS
    except ValueError:
        return DEFAULT_PROXY_RECHECK_INTERVAL_SECONDS
    if value != value or value <= 0:
        return DEFAULT_PROXY_RECHECK_INTERVAL_SECONDS
    return max(1.0, min(300.0, value))


DEFAULT_TOR_PROXY_URL = "socks5h://127.0.0.1:9050"
DEFAULT_OLLAMA_URL = "http://127.0.0.1:11434"


def ollama_url() -> str:
    """Local Ollama API origin used to list installed models."""
    return os.environ.get("TRCC_OLLAMA_URL", DEFAULT_OLLAMA_URL).rstrip("/")


DEFAULT_OLLAMA_SERVICE = "ollama.service"


def ollama_service() -> str:
    """Systemd user unit name for the local Ollama server."""
    return (
        os.environ.get("TRCC_OLLAMA_SERVICE", DEFAULT_OLLAMA_SERVICE).strip()
        or DEFAULT_OLLAMA_SERVICE
    )


def tor_proxy_url() -> str:
    """Local Tor SOCKS endpoint used by accounts with proxy_mode=tor."""
    return os.environ.get("TRCC_TOR_PROXY_URL", DEFAULT_TOR_PROXY_URL).strip() or DEFAULT_TOR_PROXY_URL


@dataclass(frozen=True)
class AppPaths:
    """Resolved filesystem locations for one application instance."""

    home: Path
    database: Path
    master_key: Path
    gateway_key: Path
    launcher_key: Path
    backups_dir: Path

    @classmethod
    def resolve(cls, home: str | os.PathLike[str] | None = None) -> "AppPaths":
        if home is None:
            raw = os.environ.get("TRCC_HOME")
            base = Path(raw).expanduser() if raw else Path.home() / ".local" / "share" / "tokenrouter-command-center"
        else:
            base = Path(home).expanduser()
        base = base.resolve()
        return cls(
            home=base,
            database=base / "data.db",
            master_key=base / "master.key",
            gateway_key=base / "gateway.key",
            launcher_key=base / "launcher.key",
            backups_dir=base / "backups",
        )

    def ensure(self) -> "AppPaths":
        """Create the private data directories and restrict permissions."""
        self.home.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(self.home, 0o700)
        self.backups_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(self.backups_dir, 0o700)
        return self
