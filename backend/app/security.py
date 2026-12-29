"""Secrets, encryption, sessions, login tickets, and redaction helpers."""
from __future__ import annotations

import hashlib
import os
import re
import secrets
import time
from pathlib import Path
from typing import Callable, Iterable

from cryptography.fernet import Fernet, InvalidToken

from .database import Database

COOKIE_NAME = "trcc_session"
SESSION_TTL_SECONDS = 24 * 60 * 60
TICKET_TTL_SECONDS = 120
MASK = "••••••••••••"


def load_or_create_secret(path: Path, generator: Callable[[], str], prefix: str = "") -> str:
    """Read a secret file (mode 0600) or atomically create it if absent."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if path.exists():
        value = path.read_text(encoding="utf-8").strip()
        os.chmod(path, 0o600)
        if value:
            return value
    value = prefix + generator()
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        # Another process created it first; use the winner's value.
        existing = path.read_text(encoding="utf-8").strip()
        os.chmod(path, 0o600)
        if not existing:
            raise RuntimeError(f"Secret file {path} exists but is empty")
        return existing
    try:
        os.write(fd, value.encode("utf-8"))
        os.fsync(fd)
    finally:
        os.close(fd)
    os.chmod(path, 0o600)
    return value


def write_secret(path: Path, value: str) -> None:
    """Atomically replace a secret file with mode 0600."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = path.with_name(f".{path.name}.tmp-{os.getpid()}")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, value.encode("utf-8"))
        os.fsync(fd)
    finally:
        os.close(fd)
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def _new_fernet_key() -> str:
    return Fernet.generate_key().decode("ascii")


class CryptoBox:
    """Authenticated symmetric encryption for upstream credentials at rest."""

    def __init__(self, master_key_path: Path):
        self.master_key_path = Path(master_key_path)
        key = load_or_create_secret(self.master_key_path, _new_fernet_key)
        try:
            self._fernet = Fernet(key.encode("ascii"))
        except Exception as exc:  # pragma: no cover - corrupt key file
            raise RuntimeError(
                "master.key is not a valid encryption key. Restore the original key from backup."
            ) from exc

    def encrypt(self, plaintext: str) -> bytes:
        return self._fernet.encrypt(plaintext.encode("utf-8"))

    def decrypt(self, token: bytes | str) -> str:
        if isinstance(token, str):
            token = token.encode("utf-8")
        try:
            return self._fernet.decrypt(bytes(token)).decode("utf-8")
        except InvalidToken as exc:
            raise ValueError("Stored credential could not be decrypted with the current master key") from exc


def hash_token(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def secret_equals(candidate: str | None, expected: str) -> bool:
    """Constant-time comparison for gateway/launcher credentials."""
    if not candidate or not expected:
        return False
    return secrets.compare_digest(
        hashlib.sha256(candidate.encode("utf-8")).digest(),
        hashlib.sha256(expected.encode("utf-8")).digest(),
    )


def mask_secret(value: str | None = None) -> str:
    return MASK


def redact_text(value: object, extra_secrets: Iterable[str] = (), limit: int = 500) -> str:
    """Strip secret-looking material and control characters from error text."""
    text = str(value)
    for secret in extra_secrets:
        if secret:
            text = text.replace(secret, "[REDACTED]")
    text = re.sub(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=\-]+", "Bearer [REDACTED]", text)
    text = re.sub(r"\btrcc_[A-Za-z0-9_\-]{6,}", "trcc_[REDACTED]", text)
    text = re.sub(r"\btrl_[A-Za-z0-9_\-]{6,}", "trl_[REDACTED]", text)
    text = re.sub(r"\bsk-[A-Za-z0-9_\-]{6,}", "sk-[REDACTED]", text)
    text = text.replace("\r", " ").replace("\n", " ").replace("\x00", "")
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > limit:
        text = text[: limit - 1].rstrip() + "…"
    return text


# ---------------------------------------------------------------------------
# Sessions and launcher login tickets
# ---------------------------------------------------------------------------

def create_session(db: Database, ttl_seconds: int = SESSION_TTL_SECONDS) -> tuple[str, float]:
    raw = secrets.token_urlsafe(32)
    now = time.time()
    expires_at = now + ttl_seconds
    db.execute("DELETE FROM sessions WHERE expires_at <= ?", (now,))
    db.execute(
        "INSERT INTO sessions(token_hash, created_at, expires_at) VALUES(?,?,?)",
        (hash_token(raw), now, expires_at),
    )
    return raw, expires_at


def validate_session(db: Database, raw: str | None) -> float | None:
    if not raw:
        return None
    row = db.query_one("SELECT expires_at FROM sessions WHERE token_hash = ?", (hash_token(raw),))
    if not row:
        return None
    if float(row["expires_at"]) <= time.time():
        db.execute("DELETE FROM sessions WHERE token_hash = ?", (hash_token(raw),))
        return None
    return float(row["expires_at"])


def revoke_session(db: Database, raw: str | None) -> None:
    if raw:
        db.execute("DELETE FROM sessions WHERE token_hash = ?", (hash_token(raw),))


def revoke_sessions_except(db: Database, keep_raw: str | None) -> int:
    """Delete all sessions except the one matching keep_raw. Returns rows removed."""
    if keep_raw:
        cur = db.execute("DELETE FROM sessions WHERE token_hash != ?", (hash_token(keep_raw),))
    else:
        cur = db.execute("DELETE FROM sessions")
    return max(0, cur.rowcount)


def create_login_ticket(db: Database, ttl_seconds: int = TICKET_TTL_SECONDS) -> str:
    raw = secrets.token_urlsafe(32)
    now = time.time()
    expires_at = now + ttl_seconds
    db.execute("DELETE FROM login_tickets WHERE expires_at <= ?", (now,))
    db.execute(
        "INSERT INTO login_tickets(ticket_hash, created_at, expires_at) VALUES(?,?,?)",
        (hash_token(raw), now, expires_at),
    )
    return raw


def revoke_all_sessions(db: Database) -> int:
    cur = db.execute("DELETE FROM sessions")
    return max(0, cur.rowcount)


def consume_login_ticket(db: Database, raw: str | None) -> bool:
    if not raw:
        return False
    now = time.time()
    cur = db.execute(
        "DELETE FROM login_tickets WHERE ticket_hash = ? AND expires_at > ?",
        (hash_token(raw), now),
    )
    return cur.rowcount == 1
