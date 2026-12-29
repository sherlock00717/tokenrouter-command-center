"""Proxy list parsing and Tor endpoint helpers for the proxy pool."""
from __future__ import annotations

import hashlib
import socket
from dataclasses import dataclass
from urllib.parse import urlsplit

from .config import tor_proxy_url

PROXY_SCHEMES = ("http", "https", "socks5", "socks5h")
_PROXY_DEFAULT_PORTS = {"http": 80, "https": 443, "socks5": 1080, "socks5h": 1080}
_MAX_URL_LENGTH = 2048


@dataclass(frozen=True)
class ParsedProxy:
    url: str
    display: str
    scheme: str
    host: str
    port: int
    url_hash: str


def parse_proxy_url(raw: str) -> ParsedProxy:
    """Validate and normalize one proxy URL. Raises ValueError when invalid."""
    url = str(raw or "").strip()
    if not url:
        raise ValueError("empty proxy URL")
    if len(url) > _MAX_URL_LENGTH:
        raise ValueError("proxy URL is too long")
    if any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in url):
        raise ValueError("proxy URL contains whitespace or control characters")
    if "?" in url or "#" in url or "\\" in url:
        raise ValueError("proxy URL contains a query, fragment, or backslash")
    try:
        parsed = urlsplit(url)
        hostname = parsed.hostname
        port = parsed.port
    except ValueError as exc:
        raise ValueError("proxy URL has an invalid host or port") from exc
    scheme = parsed.scheme.lower()
    if scheme not in PROXY_SCHEMES:
        raise ValueError("unsupported proxy scheme")
    if not hostname:
        raise ValueError("proxy URL must include a host")
    if parsed.path not in ("", "/"):
        raise ValueError("proxy URL must not include a path")
    if port is None:
        port = _PROXY_DEFAULT_PORTS[scheme]
    if not (1 <= int(port) <= 65535):
        raise ValueError("proxy URL has an invalid port")
    host = f"[{hostname}]" if ":" in hostname else hostname
    display = f"{scheme}://{host}:{port}"
    normalized = url.rstrip("/")
    return ParsedProxy(
        url=normalized,
        display=display,
        scheme=scheme,
        host=hostname,
        port=int(port),
        url_hash=hashlib.sha256(normalized.encode("utf-8")).hexdigest(),
    )


def parse_proxy_list(text: str) -> dict[str, object]:
    """Parse a newline-separated proxy list.

    Returns unique valid entries plus counters for duplicate, invalid, and
    unsupported (SOCKS4) lines.
    """
    entries: list[ParsedProxy] = []
    seen: set[str] = set()
    duplicate = 0
    invalid = 0
    unsupported = 0
    total_lines = 0
    for raw_line in str(text or "").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        total_lines += 1
        scheme = line.split("://", 1)[0].lower() if "://" in line else ""
        if scheme in ("socks4", "socks4a"):
            unsupported += 1
            continue
        try:
            entry = parse_proxy_url(line)
        except ValueError:
            invalid += 1
            continue
        if entry.url_hash in seen:
            duplicate += 1
            continue
        seen.add(entry.url_hash)
        entries.append(entry)
    return {
        "entries": entries,
        "total_lines": total_lines,
        "duplicate": duplicate,
        "invalid": invalid,
        "unsupported": unsupported,
    }


def tor_endpoint() -> tuple[str, str, int, str, str]:
    """Return (url, host, port) for the configured local Tor SOCKS endpoint."""
    url = tor_proxy_url()
    parsed = urlsplit(url)
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or 9050
    scheme = parsed.scheme.lower() or "socks5h"
    host_display = f"[{host}]" if ":" in host else host
    return url, host, int(port), scheme, host_display


def tor_available(timeout: float = 0.4) -> bool:
    """Check if the local Tor SOCKS port accepts a TCP connection."""
    _url, host, port, _scheme, _display = tor_endpoint()
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False
