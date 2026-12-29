"""Local network detection helpers for LAN access.

Detection reads the current addresses each time (with a very short cache),
so an address change is visible without restarting the app. Nothing here is
persisted: LAN access is a runtime-only switch and resets on restart.
"""
from __future__ import annotations

import json
import socket
import subprocess
import threading
import time

_CACHE_TTL_SECONDS = 1.0
_cache_lock = threading.Lock()
_cache_value: list[dict[str, str]] | None = None
_cache_time = 0.0

# Virtual bridge / VPN / container interfaces are skipped; physical and
# wireless interfaces (wlan*, en*, eth*, ww*, wl*) are kept.
_SKIP_PREFIXES = (
    "lo",
    "docker",
    "br-",
    "veth",
    "virbr",
    "vmnet",
    "tun",
    "tap",
    "wg",
    "tailscale",
    "zt",
)

_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}


def _usable_interface(name: str) -> bool:
    if not name:
        return False
    return not any(name == p or name.startswith(p) for p in _SKIP_PREFIXES)


def _parse_ip_json(text: str) -> list[dict[str, str]]:
    data = json.loads(text)
    out: list[dict[str, str]] = []
    for iface in data:
        name = str(iface.get("ifname") or "")
        if not _usable_interface(name):
            continue
        if iface.get("operstate") == "DOWN":
            continue
        for addr in iface.get("addr_info") or []:
            if addr.get("family") != "inet":
                continue
            ip = str(addr.get("local") or "")
            if not ip or ip.startswith("127.") or ip.startswith("169.254."):
                continue
            out.append({"interface": name, "ip": ip})
    return out


def local_addresses(force: bool = False) -> list[dict[str, str]]:
    """Return current non-loopback IPv4 addresses as [{interface, ip}]."""
    global _cache_value, _cache_time
    now = time.monotonic()
    if not force:
        with _cache_lock:
            if _cache_value is not None and now - _cache_time < _CACHE_TTL_SECONDS:
                return [dict(item) for item in _cache_value]
    addresses: list[dict[str, str]] = []
    try:
        proc = subprocess.run(
            ["ip", "-j", "addr", "show"],
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            addresses = _parse_ip_json(proc.stdout)
    except Exception:
        addresses = []
    if not addresses:
        try:
            host = socket.gethostname()
            ips = sorted(
                {
                    info[4][0]
                    for info in socket.getaddrinfo(host, None, socket.AF_INET)
                    if not info[4][0].startswith("127.")
                }
            )
            addresses = [{"interface": "", "ip": ip} for ip in ips]
        except Exception:
            addresses = []
    with _cache_lock:
        _cache_value = [dict(item) for item in addresses]
        _cache_time = time.monotonic()
    return addresses


def machine_hostname() -> str:
    try:
        return socket.gethostname()
    except Exception:
        return ""


def parse_host_header(value: str) -> str:
    """Turn a Host header value into a lowercase hostname (without port)."""
    host = (value or "").strip().lower()
    if not host:
        return ""
    if host.startswith("["):
        end = host.find("]")
        if end != -1:
            return host[1:end]
    if host.count(":") == 1:
        return host.split(":", 1)[0]
    return host


def is_loopback_client(host: str) -> bool:
    """Return True when the peer address is on this computer."""
    value = (host or "").strip().lower()
    if value in _LOOPBACK_HOSTS or value == "::ffff:127.0.0.1":
        return True
    # Starlette's TestClient uses this name for in-process requests.
    return value == "testclient"


def loopback_hostnames() -> set[str]:
    return {"127.0.0.1", "localhost", "::1", "testserver", "testclient"}


def allowed_hostnames(addresses: list[dict[str, str]] | None = None) -> set[str]:
    """Host header values accepted while LAN access is on."""
    hosts = loopback_hostnames()
    name = machine_hostname().lower()
    if name:
        hosts.add(name)
        hosts.add(f"{name}.local")
    for item in addresses if addresses is not None else local_addresses():
        ip = str(item.get("ip") or "").lower()
        if ip:
            hosts.add(ip)
    return hosts
