"""SQLite persistence layer.

A single connection guarded by a re-entrant lock is used. SQLite in WAL mode
handles this workload comfortably (a local single-user gateway), and the lock
keeps transactions safe when FastAPI runs sync work in its threadpool.
"""
from __future__ import annotations

import os
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator, Sequence

SCHEMA_VERSION = 7

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS accounts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    provider TEXT NOT NULL DEFAULT 'Local',
    base_url TEXT NOT NULL,
    model TEXT NOT NULL,
    api_key_encrypted BLOB NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    is_active INTEGER NOT NULL DEFAULT 0,
    quota_rpm INTEGER,
    quota_tpm INTEGER,
    daily_token_limit INTEGER,
    monthly_token_limit INTEGER,
    provider_rpm_limit INTEGER,
    provider_tpm_limit INTEGER,
    provider_limit_source TEXT NOT NULL DEFAULT '',
    proxy_enabled INTEGER NOT NULL DEFAULT 0,
    proxy_url_encrypted BLOB,
    proxy_display TEXT NOT NULL DEFAULT '',
    proxy_mode TEXT NOT NULL DEFAULT 'direct',
    connection_status TEXT NOT NULL DEFAULT 'unknown',
    cooldown_until REAL NOT NULL DEFAULT 0,
    last_status INTEGER,
    last_error TEXT,
    last_error_at REAL,
    last_success_at REAL,
    last_latency_ms REAL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    finished_at REAL,
    kind TEXT NOT NULL DEFAULT 'gateway',
    model TEXT NOT NULL DEFAULT '',
    upstream_model TEXT,
    provider TEXT NOT NULL DEFAULT '',
    account_id INTEGER REFERENCES accounts(id) ON DELETE SET NULL,
    account_name TEXT NOT NULL DEFAULT '',
    client TEXT NOT NULL DEFAULT '',
    duration_ms REAL NOT NULL DEFAULT 0,
    status INTEGER NOT NULL DEFAULT 0,
    ok INTEGER NOT NULL DEFAULT 0,
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    attempts INTEGER NOT NULL DEFAULT 0,
    error TEXT,
    error_code TEXT,
    client_disconnected INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_requests_ts ON requests(ts);
CREATE INDEX IF NOT EXISTS idx_requests_finished ON requests(finished_at);
CREATE INDEX IF NOT EXISTS idx_requests_status ON requests(status);
CREATE INDEX IF NOT EXISTS idx_requests_provider ON requests(provider);
CREATE INDEX IF NOT EXISTS idx_requests_model ON requests(model);
CREATE INDEX IF NOT EXISTS idx_requests_account ON requests(account_id);
CREATE INDEX IF NOT EXISTS idx_requests_kind ON requests(kind);

CREATE TABLE IF NOT EXISTS upstream_attempts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id INTEGER NOT NULL REFERENCES requests(id) ON DELETE CASCADE,
    ts REAL NOT NULL,
    finished_at REAL,
    provider TEXT NOT NULL DEFAULT '',
    account_id INTEGER,
    attempt INTEGER NOT NULL DEFAULT 1,
    status INTEGER NOT NULL DEFAULT 0,
    duration_ms REAL NOT NULL DEFAULT 0,
    retry_after REAL,
    error TEXT
);
CREATE INDEX IF NOT EXISTS idx_attempts_request ON upstream_attempts(request_id);
CREATE INDEX IF NOT EXISTS idx_attempts_ts ON upstream_attempts(ts);
CREATE INDEX IF NOT EXISTS idx_attempts_provider_ts ON upstream_attempts(provider, ts);

CREATE TABLE IF NOT EXISTS provider_state (
    provider TEXT PRIMARY KEY,
    cooldown_until REAL NOT NULL DEFAULT 0,
    cooldown_reason TEXT,
    last_status INTEGER,
    last_error TEXT,
    last_error_at REAL,
    last_success_at REAL,
    last_latency_ms REAL,
    last_attempt_at REAL,
    last_health_ok_at REAL,
    health_failures INTEGER NOT NULL DEFAULT 0,
    rate_limit_headers TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    created_at REAL NOT NULL,
    expires_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sessions_expires ON sessions(expires_at);

CREATE TABLE IF NOT EXISTS login_tickets (
    ticket_hash TEXT PRIMARY KEY,
    created_at REAL NOT NULL,
    expires_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_tickets_expires ON login_tickets(expires_at);

CREATE TABLE IF NOT EXISTS heartbeats (
    ts REAL PRIMARY KEY
);

CREATE TABLE IF NOT EXISTS proxy_pool (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    url_hash TEXT NOT NULL UNIQUE,
    url_encrypted BLOB NOT NULL,
    display TEXT NOT NULL,
    scheme TEXT NOT NULL,
    host TEXT NOT NULL,
    port INTEGER NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    source TEXT NOT NULL DEFAULT 'import',
    success_count INTEGER NOT NULL DEFAULT 0,
    failure_count INTEGER NOT NULL DEFAULT 0,
    consecutive_failures INTEGER NOT NULL DEFAULT 0,
    last_used_at REAL,
    last_success_at REAL,
    last_failure_at REAL,
    last_error TEXT,
    cooldown_until REAL NOT NULL DEFAULT 0,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_proxy_pool_enabled ON proxy_pool(enabled);

CREATE TABLE IF NOT EXISTS local_llm_models (
    name TEXT PRIMARY KEY,
    size REAL,
    modified_at TEXT,
    parameter_size TEXT,
    family TEXT,
    quantization_level TEXT,
    capabilities TEXT NOT NULL DEFAULT '[]',
    context_length INTEGER,
    serving_context_length INTEGER,
    max_tokens INTEGER,
    efforts TEXT NOT NULL DEFAULT '["off"]',
    available INTEGER NOT NULL DEFAULT 1,
    checked_at REAL NOT NULL DEFAULT 0,
    error TEXT
);
"""

_LOCAL_LLM_SQL = """
CREATE TABLE IF NOT EXISTS local_llm_models (
    name TEXT PRIMARY KEY,
    size REAL,
    modified_at TEXT,
    parameter_size TEXT,
    family TEXT,
    quantization_level TEXT,
    capabilities TEXT NOT NULL DEFAULT '[]',
    context_length INTEGER,
    serving_context_length INTEGER,
    max_tokens INTEGER,
    efforts TEXT NOT NULL DEFAULT '["off"]',
    available INTEGER NOT NULL DEFAULT 1,
    checked_at REAL NOT NULL DEFAULT 0,
    error TEXT
);
"""

_PROXY_POOL_SQL = """
CREATE TABLE IF NOT EXISTS proxy_pool (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    url_hash TEXT NOT NULL UNIQUE,
    url_encrypted BLOB NOT NULL,
    display TEXT NOT NULL,
    scheme TEXT NOT NULL,
    host TEXT NOT NULL,
    port INTEGER NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    source TEXT NOT NULL DEFAULT 'import',
    success_count INTEGER NOT NULL DEFAULT 0,
    failure_count INTEGER NOT NULL DEFAULT 0,
    consecutive_failures INTEGER NOT NULL DEFAULT 0,
    last_used_at REAL,
    last_success_at REAL,
    last_failure_at REAL,
    last_error TEXT,
    cooldown_until REAL NOT NULL DEFAULT 0,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_proxy_pool_enabled ON proxy_pool(enabled);
"""


class Database:
    """Small, thread-safe SQLite wrapper used by every part of the backend."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(
            str(self.path),
            check_same_thread=False,
            isolation_level=None,  # autocommit; explicit transactions below
            timeout=10.0,
        )
        self._conn.row_factory = sqlite3.Row
        self._closed = False
        self._configure()
        self._migrate()
        self._secure_files()

    # -- setup ---------------------------------------------------------
    def _configure(self) -> None:
        self._conn.execute("PRAGMA journal_mode = WAL")
        self._conn.execute("PRAGMA synchronous = NORMAL")
        self._conn.execute("PRAGMA foreign_keys = ON")
        self._conn.execute("PRAGMA busy_timeout = 5000")
        self._conn.execute("PRAGMA secure_delete = ON")
        self._conn.execute("PRAGMA temp_store = MEMORY")

    def _migrate(self) -> None:
        version = int(self._conn.execute("PRAGMA user_version").fetchone()[0])
        if version == 0:
            existing = {
                row[0]
                for row in self._conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            if existing - {"sqlite_sequence"}:
                # Unknown pre-existing schema: never destroy data silently.
                raise RuntimeError(
                    "The database exists but has no TokenRouter Command Center schema version. "
                    "Move the data directory aside or restore a backup before starting."
                )
            with self._lock:
                self._conn.executescript(SCHEMA_SQL)
                self._conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        elif version > SCHEMA_VERSION:
            raise RuntimeError(
                f"Database schema version {version} is newer than this application supports ({SCHEMA_VERSION})."
            )
        elif version < SCHEMA_VERSION:
            with self._lock:
                # v2: allow several accounts to be active at the same time.
                if version < 2:
                    self._conn.execute("DROP INDEX IF EXISTS idx_accounts_single_active")
                # v3: optional per-account outbound proxy settings.
                if version < 3:
                    columns = {
                        row[1]
                        for row in self._conn.execute("PRAGMA table_info(accounts)").fetchall()
                    }
                    if "proxy_enabled" not in columns:
                        self._conn.execute(
                            "ALTER TABLE accounts ADD COLUMN proxy_enabled INTEGER NOT NULL DEFAULT 0"
                        )
                    if "proxy_url_encrypted" not in columns:
                        self._conn.execute(
                            "ALTER TABLE accounts ADD COLUMN proxy_url_encrypted BLOB"
                        )
                    if "proxy_display" not in columns:
                        self._conn.execute(
                            "ALTER TABLE accounts ADD COLUMN proxy_display TEXT NOT NULL DEFAULT ''"
                        )
                # v4: automatic proxy pool, proxy modes (direct/manual/pool/tor).
                if version < 4:
                    columns = {
                        row[1]
                        for row in self._conn.execute("PRAGMA table_info(accounts)").fetchall()
                    }
                    if "proxy_mode" not in columns:
                        self._conn.execute(
                            "ALTER TABLE accounts ADD COLUMN proxy_mode TEXT NOT NULL DEFAULT 'direct'"
                        )
                    self._conn.execute(
                        "UPDATE accounts SET proxy_mode = 'manual' "
                        "WHERE proxy_enabled = 1 AND proxy_mode = 'direct'"
                    )
                    self._conn.executescript(_PROXY_POOL_SQL)
                # v5: separate local LLM model registry.
                if version < 5:
                    self._conn.executescript(_LOCAL_LLM_SQL)
                # v6: record the client app label on each request.
                if version < 6:
                    requests_exists = self._conn.execute(
                        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'requests'"
                    ).fetchone()
                    if requests_exists:
                        columns = {
                            row[1]
                            for row in self._conn.execute("PRAGMA table_info(requests)").fetchall()
                        }
                        if "client" not in columns:
                            self._conn.execute(
                                "ALTER TABLE requests ADD COLUMN client TEXT NOT NULL DEFAULT ''"
                            )
                # v7: remember when an errored or rate-limited account may retry.
                if version < 7:
                    columns = {
                        row[1]
                        for row in self._conn.execute("PRAGMA table_info(accounts)").fetchall()
                    }
                    if "cooldown_until" not in columns:
                        self._conn.execute(
                            "ALTER TABLE accounts ADD COLUMN cooldown_until REAL NOT NULL DEFAULT 0"
                        )
                self._conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")

    def _secure_files(self) -> None:
        """Ensure SQLite files are readable only by the current user."""
        base = self.path
        for candidate in (base, Path(f"{base}-wal"), Path(f"{base}-shm"), Path(f"{base}-journal")):
            try:
                if candidate.exists():
                    os.chmod(candidate, 0o600)
            except OSError:
                pass
        try:
            os.chmod(self.path.parent, 0o700)
        except OSError:
            pass

    # -- helpers -------------------------------------------------------
    def _check_open(self) -> None:
        if self._closed:
            raise RuntimeError("Database is closed")

    def execute(self, sql: str, params: Sequence[Any] = ()) -> sqlite3.Cursor:
        with self._lock:
            self._check_open()
            cur = self._conn.execute(sql, tuple(params))
            if sql.lstrip()[:6].upper() in {"INSERT", "UPDATE", "DELETE", "REPLAC"}:
                self._secure_files()
            return cur

    def executemany(self, sql: str, seq_of_params: Sequence[Sequence[Any]]) -> sqlite3.Cursor:
        with self._lock:
            self._check_open()
            cur = self._conn.executemany(sql, seq_of_params)
            self._secure_files()
            return cur

    def query_all(self, sql: str, params: Sequence[Any] = ()) -> list[dict[str, Any]]:
        with self._lock:
            self._check_open()
            rows = self._conn.execute(sql, tuple(params)).fetchall()
            return [dict(row) for row in rows]

    def query_one(self, sql: str, params: Sequence[Any] = ()) -> dict[str, Any] | None:
        with self._lock:
            self._check_open()
            row = self._conn.execute(sql, tuple(params)).fetchone()
            return dict(row) if row is not None else None

    def scalar(self, sql: str, params: Sequence[Any] = (), default: Any = None) -> Any:
        with self._lock:
            self._check_open()
            row = self._conn.execute(sql, tuple(params)).fetchone()
            if row is None or row[0] is None:
                return default
            return row[0]

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """Explicit write transaction. Use the yielded connection for statements."""
        with self._lock:
            self._check_open()
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                yield self._conn
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
            else:
                self._conn.execute("COMMIT")
                self._secure_files()

    def backup_to(self, target: Path) -> None:
        """Write a consistent online snapshot using SQLite's backup API."""
        target = Path(target)
        target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with self._lock:
            self._check_open()
            dest = sqlite3.connect(str(target))
            try:
                self._conn.backup(dest)
            finally:
                dest.close()
        os.chmod(target, 0o600)

    def close(self) -> None:
        with self._lock:
            if not self._closed:
                self._closed = True
                self._conn.close()

    def __enter__(self) -> "Database":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


def utc_day_start(ts: float | None = None) -> float:
    now = time.time() if ts is None else ts
    return float(int(now // 86400) * 86400)


def utc_month_start(ts: float | None = None) -> float:
    from datetime import datetime, timezone

    now = time.time() if ts is None else ts
    dt = datetime.fromtimestamp(now, tz=timezone.utc)
    return dt.replace(day=1, hour=0, minute=0, second=0, microsecond=0).timestamp()


def utc_next_month_start(ts: float | None = None) -> float:
    from datetime import datetime, timezone

    now = time.time() if ts is None else ts
    dt = datetime.fromtimestamp(now, tz=timezone.utc)
    year, month = (dt.year + 1, 1) if dt.month == 12 else (dt.year, dt.month + 1)
    return datetime(year, month, 1, tzinfo=timezone.utc).timestamp()
