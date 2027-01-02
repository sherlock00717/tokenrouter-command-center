"""Client identity and local connection helpers for the live flow graph.

Strings are metadata only. They are shortened and redacted before storage or
display. Local socket inspection is best-effort and never raises.
"""
from __future__ import annotations

import copy
import os
import re
import subprocess
import threading
import time
from typing import Any
from urllib.parse import urlsplit

from .security import redact_text

_SS_USER = re.compile(r'\("([^"]+)",pid=(\d+)')
_SCAN_CACHE_TTL_SECONDS = 3.0
_scan_cache_lock = threading.Lock()
_scan_cache: dict[tuple[str, int, int], tuple[float, dict[str, Any]]] = {}


def _cached_scan(key: tuple[str, int, int]) -> dict[str, Any] | None:
    now = time.monotonic()
    with _scan_cache_lock:
        entry = _scan_cache.get(key)
        if entry is None:
            return None
        stored_at, value = entry
        if now - stored_at >= _SCAN_CACHE_TTL_SECONDS:
            _scan_cache.pop(key, None)
            return None
        return copy.deepcopy(value)


def _store_scan(key: tuple[str, int, int], value: dict[str, Any]) -> None:
    with _scan_cache_lock:
        _scan_cache[key] = (time.monotonic(), copy.deepcopy(value))


def _split_host_port(value: str) -> tuple[str, int | None]:
    token = value.strip()
    if token.startswith("[") and "]:" in token:
        host, port_text = token[1:].split("]:", 1)
    elif ":" in token:
        host, port_text = token.rsplit(":", 1)
    else:
        return token, None
    try:
        return host, int(port_text)
    except ValueError:
        return host, None


def _is_loopback_host(host: str) -> bool:
    value = str(host or "").strip().lower().strip("[]")
    if value.startswith("::ffff:"):
        value = value[7:]
    return value in {"127.0.0.1", "localhost", "::1", "testclient", "testserver"} or value.startswith("127.")


def _host_matches(peer_host: str, configured_host: str) -> bool:
    peer = str(peer_host or "").strip().lower().strip("[]")
    target = str(configured_host or "").strip().lower().strip("[]")
    if peer.startswith("::ffff:"):
        peer = peer[7:]
    if target.startswith("::ffff:"):
        target = target[7:]
    if _is_loopback_host(target):
        return _is_loopback_host(peer)
    return peer == target


def _parse_ss_line(raw_line: str) -> tuple[str, str, str] | None:
    """Parse one ``ss -Htnp state established`` line.

    With ``-H`` and ``state established``, ss omits the state column. Some ss
    versions still include it, so accept both forms.
    """
    fields = raw_line.strip().split(None, 5)
    if not fields:
        return None
    if fields[0].isdigit():
        if len(fields) < 4:
            return None
        local_raw, peer_raw = fields[2], fields[3]
        rest = fields[4] if len(fields) > 4 else ""
    else:
        if len(fields) < 5:
            return None
        local_raw, peer_raw = fields[3], fields[4]
        rest = fields[5] if len(fields) > 5 else ""
    return local_raw, peer_raw, rest


def client_label(request: Any) -> str:
    """Return a short, safe label for the app that sent an HTTP request."""
    headers = getattr(request, "headers", None)
    if headers is not None:
        for name in ("x-trcc-client", "x-client-name", "x-app-name", "x-title"):
            try:
                value = headers.get(name)
            except Exception:
                value = None
            if isinstance(value, str) and value.strip():
                return redact_text(value.strip(), limit=60)
        try:
            agent = headers.get("user-agent")
        except Exception:
            agent = None
        if isinstance(agent, str) and agent.strip():
            return redact_text(agent.strip(), limit=60)
    client = getattr(request, "client", None)
    host = str(getattr(client, "host", "") or "")
    if _is_loopback_host(host):
        return "local client"
    return redact_text(host, limit=60) if host else "local client"


def ollama_connections(ollama_url: str, own_pid: int | None = None) -> dict[str, Any]:
    """Inspect established local TCP connections to the Ollama port.

    A client connection owned by this TokenRouter process is counted as
    ``via_token_router``. Other client processes are reported as direct apps.
    Remote (non-loopback) peers are also counted as outside TokenRouter.
    """
    result: dict[str, Any] = {
        "available": False,
        "target_port": None,
        "via_token_router": 0,
        "other_count": 0,
        "other_apps": [],
        "remote_count": 0,
        "unknown_count": 0,
        "total": 0,
    }
    parsed = urlsplit(str(ollama_url or ""))
    host = parsed.hostname or ""
    port = parsed.port
    if not host or port is None or not _is_loopback_host(host):
        return result
    result["target_port"] = port
    pid_self = os.getpid() if own_pid is None else int(own_pid)
    cache_key = (host.lower().strip("[]"), int(port), pid_self)
    cached = _cached_scan(cache_key)
    if cached is not None:
        return cached

    try:
        proc = subprocess.run(
            ["ss", "-Htnp", "state", "established"],
            capture_output=True,
            text=True,
            timeout=1.0,
            check=False,
        )
    except Exception:
        _store_scan(cache_key, result)
        return copy.deepcopy(result)
    if proc.returncode != 0:
        _store_scan(cache_key, result)
        return copy.deepcopy(result)
    result["available"] = True

    via = 0
    other: dict[str, int] = {}
    remote = 0
    unknown = 0
    for raw_line in proc.stdout.splitlines():
        parsed = _parse_ss_line(raw_line)
        if parsed is None:
            continue
        local_raw, peer_raw, rest = parsed
        _, local_port = _split_host_port(local_raw)
        peer_host, peer_port = _split_host_port(peer_raw)
        if local_port is None or peer_port is None:
            continue
        if peer_port == port and local_port != port and _host_matches(peer_host, host):
            # Client side of a connection to the configured Ollama host.
            user = _SS_USER.search(rest)
            if user is not None:
                name, pid_text = user.groups()
                proc_pid = int(pid_text)
                if proc_pid == pid_self:
                    via += 1
                else:
                    label = redact_text(name.strip() or f"pid {proc_pid}", limit=40)
                    other[label] = other.get(label, 0) + 1
            else:
                unknown += 1
        elif local_port == port and not _is_loopback_host(peer_host):
            # Server side of a connection from another device.
            remote += 1

    result.update(
        {
            "via_token_router": via,
            "other_count": sum(other.values()),
            "other_apps": [
                {"name": name, "count": count}
                for name, count in sorted(other.items(), key=lambda item: (-item[1], item[0]))
            ],
            "remote_count": remote,
            "unknown_count": unknown,
            "total": via + sum(other.values()) + remote + unknown,
        }
    )
    _store_scan(cache_key, result)
    return copy.deepcopy(result)
