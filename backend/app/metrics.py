"""Metrics, history, and monitoring aggregations for TokenRouter Command Center.

Every value returned here is derived only from recorded metadata in SQLite and
from settings explicitly entered by the user. Limits are never invented or
estimated. No upstream API key or raw gateway key is ever included in any
function in this module.
"""
from __future__ import annotations

import csv
import io
import json
import math
import time
from datetime import datetime, timezone
from typing import Any

from .config import (
    DEFAULT_UPSTREAM_MODEL,
    HEARTBEAT_INTERVAL_SECONDS,
    RATE_WINDOW_SECONDS,
)
from .database import (
    Database,
    utc_day_start,
    utc_month_start,
    utc_next_month_start,
)
from .security import mask_secret

_USAGE_FIELDS = (
    "request_count",
    "input_tokens",
    "output_tokens",
    "total_tokens",
    "error_count",
)

_ACCOUNT_USAGE_SELECT = """
SELECT a.*,
       COALESCE(u.request_count, 0) AS request_count,
       COALESCE(u.input_tokens, 0) AS input_tokens,
       COALESCE(u.output_tokens, 0) AS output_tokens,
       COALESCE(u.total_tokens, 0) AS total_tokens,
       COALESCE(u.error_count, 0) AS error_count
FROM accounts a
LEFT JOIN (
    SELECT account_id,
           COUNT(*) AS request_count,
           COALESCE(SUM(input_tokens), 0) AS input_tokens,
           COALESCE(SUM(output_tokens), 0) AS output_tokens,
           COALESCE(SUM(input_tokens + output_tokens), 0) AS total_tokens,
           COALESCE(SUM(CASE WHEN ok = 0 THEN 1 ELSE 0 END), 0) AS error_count
    FROM requests
    WHERE status > 0 AND account_id IS NOT NULL
    GROUP BY account_id
) u ON u.account_id = a.id
"""


def _to_int(value: Any, default: int = 0) -> int:
    if value is None:
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _to_float(value: Any, default: float = 0.0) -> float:
    if value is None:
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _to_opt_float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def iso_utc(ts: float | None) -> str | None:
    """Format an epoch timestamp as an ISO-8601 UTC string with ``Z``."""
    if ts is None:
        return None
    try:
        dt = datetime.fromtimestamp(float(ts), tz=timezone.utc)
    except (OverflowError, OSError, ValueError):
        return None
    return dt.isoformat().replace("+00:00", "Z")


# ---------------------------------------------------------------------------
# Accounts
# ---------------------------------------------------------------------------

def public_account(row: dict[str, Any]) -> dict[str, Any]:
    """Return the safe, client-visible subset of an accounts row."""
    data = row if isinstance(row, dict) else dict(row)
    proxy_mode = str(data.get("proxy_mode") or "").strip().lower()
    if proxy_mode not in ("direct", "manual", "pool", "tor"):
        proxy_mode = "manual" if data.get("proxy_enabled") else "direct"
    result: dict[str, Any] = {
        "id": data.get("id"),
        "name": data.get("name"),
        "provider": data.get("provider"),
        "base_url": data.get("base_url"),
        "model": data.get("model"),
        "enabled": bool(data.get("enabled")),
        "is_active": bool(data.get("is_active")),
        "connection_status": data.get("connection_status"),
        "last_status": data.get("last_status"),
        "last_error": data.get("last_error"),
        "last_error_at": data.get("last_error_at"),
        "last_success_at": data.get("last_success_at"),
        "last_latency_ms": data.get("last_latency_ms"),
        "quota_rpm": data.get("quota_rpm"),
        "quota_tpm": data.get("quota_tpm"),
        "daily_token_limit": data.get("daily_token_limit"),
        "monthly_token_limit": data.get("monthly_token_limit"),
        "provider_rpm_limit": data.get("provider_rpm_limit"),
        "provider_tpm_limit": data.get("provider_tpm_limit"),
        "provider_limit_source": data.get("provider_limit_source"),
        "proxy_mode": proxy_mode,
        "proxy_enabled": proxy_mode != "direct",
        "proxy_configured": bool(data.get("proxy_url_encrypted")) or proxy_mode in ("pool", "tor"),
        "proxy_display": data.get("proxy_display") or "",
        "api_key_masked": mask_secret(),
        "created_at": data.get("created_at"),
        "updated_at": data.get("updated_at"),
    }
    if any(field in data for field in _USAGE_FIELDS):
        for field in _USAGE_FIELDS:
            result[field] = _to_int(data.get(field))
    return result


def list_accounts(state: Any, with_usage: bool = True) -> list[dict[str, Any]]:
    """List accounts active-first then by id, optionally with aggregated usage."""
    db: Database = state.db
    if with_usage:
        rows = db.query_all(_ACCOUNT_USAGE_SELECT + " ORDER BY a.is_active DESC, a.id ASC")
    else:
        rows = db.query_all("SELECT a.* FROM accounts a ORDER BY a.is_active DESC, a.id ASC")
    return [public_account(row) for row in rows]


def get_account(state: Any, account_id: int, with_usage: bool = True) -> dict[str, Any] | None:
    """Fetch one public account (with aggregated usage by default) or None."""
    db: Database = state.db
    if with_usage:
        row = db.query_one(_ACCOUNT_USAGE_SELECT + " WHERE a.id = ?", (int(account_id),))
    else:
        row = db.query_one("SELECT * FROM accounts WHERE id = ?", (int(account_id),))
    return public_account(row) if row is not None else None


# ---------------------------------------------------------------------------
# Rolling window helpers
# ---------------------------------------------------------------------------

HEALTH_WINDOW_SECONDS = 300.0


def _rolling_max_count(timestamps: list[float], window: float = RATE_WINDOW_SECONDS) -> int:
    """Maximum number of event timestamps inside any open-left 60s window."""
    ts = sorted(float(t) for t in timestamps if t is not None)
    best = 0
    left = 0
    for right in range(len(ts)):
        while ts[right] - ts[left] >= window:
            left += 1
        current = right - left + 1
        if current > best:
            best = current
    return best


def _rolling_max_sum(
    pairs: list[tuple[float, int]], window: float = RATE_WINDOW_SECONDS
) -> int:
    """Maximum summed weight inside any open-left 60s window."""
    ordered = sorted(
        ((float(ts), _to_int(weight)) for ts, weight in pairs if ts is not None),
        key=lambda item: item[0],
    )
    best = 0
    current = 0
    left = 0
    for right, (ts, weight) in enumerate(ordered):
        current += weight
        while ts - ordered[left][0] >= window:
            current -= ordered[left][1]
            left += 1
        if current > best:
            best = current
    return best


# ---------------------------------------------------------------------------
# Time parsing and dashboard
# ---------------------------------------------------------------------------

_RANGE_BUCKET_SECONDS: dict[int, int] = {
    5: 5,
    15: 15,
    60: 60,
    1440: 900,
    10080: 7200,
    43200: 21600,
}


def _gateway_counts(state: Any) -> tuple[int, int]:
    gateway = getattr(state, "gateway", None)
    if gateway is None:
        return 0, 0
    active = getattr(gateway, "active_requests", None)
    queued = getattr(gateway, "queued_requests", None)
    if active is None or queued is None:
        try:
            snapshot = gateway.status_snapshot()
            if isinstance(snapshot, dict):
                if active is None:
                    active = snapshot.get("active_requests")
                if queued is None:
                    queued = snapshot.get("queued_requests")
        except Exception:
            pass
    return max(0, _to_int(active)), max(0, _to_int(queued))


def _normalize_active_by_account(raw: Any) -> dict[int, int]:
    result: dict[int, int] = {}
    if isinstance(raw, dict):
        for key, value in raw.items():
            count = _to_int(value)
            if count > 0:
                result[_to_int(key)] = count
    return result


def _normalize_active_request_details(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    details: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        request_id = item.get("request_id")
        if request_id is None:
            continue
        account_raw = item.get("account_id")
        account_id = None if account_raw is None else _to_int(account_raw)
        details.append(
            {
                "request_id": _to_int(request_id),
                "account_id": account_id,
                "account_name": str(item.get("account_name") or ""),
                "provider": str(item.get("provider") or ""),
                "model": str(item.get("model") or ""),
                "upstream_model": str(item.get("upstream_model") or ""),
                "kind": str(item.get("kind") or "gateway"),
                "stream": bool(item.get("stream")),
                "client": str(item.get("client") or ""),
                "started_at": _to_float(item.get("started_at")),
                "elapsed_ms": max(0.0, _to_float(item.get("elapsed_ms"))),
                "attempts": max(1, _to_int(item.get("attempts"))),
            }
        )
    details.sort(key=lambda detail: detail["started_at"])
    return details


def _normalize_queued_request_details(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    details: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        request_id = item.get("request_id")
        if request_id is None:
            continue
        account_raw = item.get("account_id")
        account_id = None if account_raw is None else _to_int(account_raw)
        details.append(
            {
                "request_id": _to_int(request_id),
                "account_id": account_id,
                "account_name": str(item.get("account_name") or ""),
                "provider": str(item.get("provider") or ""),
                "model": str(item.get("model") or ""),
                "upstream_model": str(item.get("upstream_model") or ""),
                "kind": str(item.get("kind") or "gateway"),
                "stream": bool(item.get("stream")),
                "client": str(item.get("client") or ""),
                "started_at": _to_float(item.get("started_at")),
                "queued_at": _to_float(item.get("queued_at")),
                "waited_ms": max(0.0, _to_float(item.get("waited_ms"))),
                "reason": str(item.get("reason") or "waiting for capacity"),
            }
        )
    details.sort(key=lambda detail: detail["queued_at"])
    return details


def _gateway_monitoring_snapshot(
    state: Any,
) -> tuple[dict[int, int], list[dict[str, Any]], list[dict[str, Any]], dict[str, float]]:
    gateway = getattr(state, "gateway", None)
    if gateway is None:
        return {}, [], [], {}
    snapshot: dict[str, Any] | None = None
    snapshot_getter = getattr(gateway, "status_snapshot", None)
    if callable(snapshot_getter):
        try:
            value = snapshot_getter()
            if isinstance(value, dict):
                snapshot = value
        except Exception:
            snapshot = None
    if snapshot is not None:
        raw_by_account = snapshot.get("active_by_account")
        raw_details = snapshot.get("active_request_details")
        raw_queued_details = snapshot.get("queued_request_details")
        raw_cooldowns = snapshot.get("cooldowns")
    else:
        raw_by_account = getattr(gateway, "active_by_account", None)
        raw_details = getattr(gateway, "active_request_details", None)
        raw_queued_details = getattr(gateway, "queued_request_details", None)
        raw_cooldowns = None
    cooldowns: dict[str, float] = {}
    if isinstance(raw_cooldowns, dict):
        for key, value in raw_cooldowns.items():
            remaining = _to_float(value)
            if remaining > 0:
                cooldowns[str(key)] = remaining
    return (
        _normalize_active_by_account(raw_by_account),
        _normalize_active_request_details(raw_details),
        _normalize_queued_request_details(raw_queued_details),
        cooldowns,
    )


def _estimated_uptime_pct(db: Database, now: float) -> float:
    day_ago = now - 86400.0
    row = db.query_one(
        "SELECT COUNT(*) AS count, MIN(ts) AS first_ts FROM heartbeats WHERE ts >= ? AND ts <= ?",
        (day_ago, now),
    )
    count = _to_int(row.get("count") if row else 0)
    if count <= 0:
        return 100.0
    first_ts = _to_opt_float(row.get("first_ts") if row else None)
    if first_ts is None:
        return 100.0
    window_start = max(first_ts, day_ago)
    expected = math.floor((now - window_start) / HEARTBEAT_INTERVAL_SECONDS) + 1
    if expected <= 0:
        return 100.0
    return min(100.0, (count / expected) * 100.0)


def build_dashboard_state(state: Any, minutes: int = 60) -> dict[str, Any]:
    """Build the complete live dashboard payload for a time range."""
    db: Database = state.db
    now = time.time()
    range_minutes = int(minutes)
    if range_minutes < 1:
        range_minutes = 60
    bucket_seconds = _RANGE_BUCKET_SECONDS.get(range_minutes)
    if bucket_seconds is None:
        bucket_seconds = max(1, range_minutes)
    point_count = max(1, int(round((range_minutes * 60.0) / bucket_seconds)))
    current_bucket = int(math.floor(now / bucket_seconds) * bucket_seconds)
    start_bucket = current_bucket - (point_count - 1) * bucket_seconds

    stats_row = db.query_one(
        """
        SELECT COUNT(*) AS total_requests,
               COALESCE(SUM(CASE WHEN ok = 1 THEN 1 ELSE 0 END), 0) AS successful_requests,
               COALESCE(SUM(CASE WHEN ok = 0 THEN 1 ELSE 0 END), 0) AS failed_requests,
               COALESCE(SUM(CASE WHEN status = 429 THEN 1 ELSE 0 END), 0) AS http_429_errors,
               COALESCE(SUM(CASE WHEN status >= 500 AND status < 600 THEN 1 ELSE 0 END), 0) AS http_5xx_errors,
               COALESCE(SUM(input_tokens), 0) AS input_tokens,
               COALESCE(SUM(output_tokens), 0) AS output_tokens,
               COALESCE(SUM(input_tokens + output_tokens), 0) AS total_tokens,
               COALESCE(AVG(duration_ms), 0) AS avg_response_time_ms,
               COALESCE(SUM(CASE WHEN kind = 'gateway' THEN 1 ELSE 0 END), 0) AS gateway_requests,
               COALESCE(SUM(CASE WHEN kind = 'test' THEN 1 ELSE 0 END), 0) AS test_requests,
               COALESCE(SUM(CASE WHEN kind = 'health' THEN 1 ELSE 0 END), 0) AS health_requests,
               COALESCE(SUM(CASE WHEN kind = 'hermes_test' THEN 1 ELSE 0 END), 0) AS hermes_test_requests
        FROM requests
        WHERE status > 0 AND ts >= ? AND ts <= ?
        """,
        (start_bucket, now),
    ) or {}
    total_requests = _to_int(stats_row.get("total_requests"))
    successful_requests = _to_int(stats_row.get("successful_requests"))
    current_row = db.query_one(
        """
        SELECT COUNT(*) AS rpm,
               COALESCE(SUM(input_tokens + output_tokens), 0) AS tpm
        FROM requests
        WHERE status > 0 AND finished_at > ?
        """,
        (now - RATE_WINDOW_SECONDS,),
    ) or {}
    active_requests, queued_requests = _gateway_counts(state)
    uptime_seconds = max(0.0, now - _to_float(getattr(state, "started_at", now), now))
    success_rate = (successful_requests / total_requests * 100.0) if total_requests > 0 else None

    stats: dict[str, Any] = {
        "total_requests": total_requests,
        "successful_requests": successful_requests,
        "failed_requests": _to_int(stats_row.get("failed_requests")),
        "http_429_errors": _to_int(stats_row.get("http_429_errors")),
        "http_5xx_errors": _to_int(stats_row.get("http_5xx_errors")),
        "input_tokens": _to_int(stats_row.get("input_tokens")),
        "output_tokens": _to_int(stats_row.get("output_tokens")),
        "total_tokens": _to_int(stats_row.get("total_tokens")),
        "avg_response_time_ms": _to_float(stats_row.get("avg_response_time_ms")),
        "current_rpm": _to_int(current_row.get("rpm")),
        "current_tpm": _to_int(current_row.get("tpm")),
        "active_requests": active_requests,
        "estimated_uptime_pct": _estimated_uptime_pct(db, now),
        "success_rate": success_rate,
        "uptime_seconds": uptime_seconds,
        "gateway_requests": _to_int(stats_row.get("gateway_requests")),
        "test_requests": _to_int(stats_row.get("test_requests")),
        "health_requests": _to_int(stats_row.get("health_requests")),
        "hermes_test_requests": _to_int(stats_row.get("hermes_test_requests")),
        "queued_requests": queued_requests,
    }

    agg_rows = db.query_all(
        """
        SELECT CAST(ts / ? AS INTEGER) AS bucket_idx,
               COUNT(*) AS requests,
               COALESCE(SUM(CASE WHEN ok = 1 THEN 1 ELSE 0 END), 0) AS successful,
               COALESCE(SUM(CASE WHEN ok = 0 THEN 1 ELSE 0 END), 0) AS failed,
               COALESCE(SUM(CASE WHEN status = 429 THEN 1 ELSE 0 END), 0) AS http_429,
               COALESCE(SUM(CASE WHEN status >= 500 AND status < 600 THEN 1 ELSE 0 END), 0) AS http_5xx,
               COALESCE(SUM(input_tokens), 0) AS input_tokens,
               COALESCE(SUM(output_tokens), 0) AS output_tokens,
               COALESCE(SUM(input_tokens + output_tokens), 0) AS total_tokens,
               COALESCE(AVG(duration_ms), 0) AS avg_latency_ms
        FROM requests
        WHERE status > 0 AND ts >= ? AND ts <= ?
        GROUP BY bucket_idx
        """,
        (bucket_seconds, start_bucket, now),
    )
    by_bucket: dict[int, dict[str, Any]] = {}
    for row in agg_rows:
        by_bucket[_to_int(row.get("bucket_idx")) * bucket_seconds] = row
    series: list[dict[str, Any]] = []
    for index in range(point_count):
        bucket_ts = start_bucket + index * bucket_seconds
        row = by_bucket.get(bucket_ts)
        requests = _to_int(row.get("requests") if row else 0)
        input_tokens = _to_int(row.get("input_tokens") if row else 0)
        output_tokens = _to_int(row.get("output_tokens") if row else 0)
        total_tokens = _to_int(row.get("total_tokens") if row else 0)
        series.append(
            {
                "ts": bucket_ts,
                "requests": requests,
                "successful": _to_int(row.get("successful") if row else 0),
                "failed": _to_int(row.get("failed") if row else 0),
                "http_429": _to_int(row.get("http_429") if row else 0),
                "http_5xx": _to_int(row.get("http_5xx") if row else 0),
                "input_tokens": input_tokens,
                "output_tokens": output_tokens,
                "total_tokens": total_tokens,
                "avg_latency_ms": _to_float(row.get("avg_latency_ms") if row else 0.0),
                "tokens_per_minute": (total_tokens * 60.0 / bucket_seconds) if row else 0.0,
                "requests_per_minute": (requests * 60.0 / bucket_seconds) if row else 0.0,
            }
        )

    settings = state.settings.get_all()
    active_row = db.query_one(
        _ACCOUNT_USAGE_SELECT + " WHERE a.is_active = 1 LIMIT 1"
    )
    active_account = public_account(active_row) if active_row is not None else None
    queue = {
        "active": active_requests,
        "queued": queued_requests,
        "concurrency_limit": settings.get("gateway_concurrency"),
    }
    runtime = {
        "uptime_seconds": uptime_seconds,
        "started_at": getattr(state, "started_at", None),
        "active_requests": active_requests,
        "queued_requests": queued_requests,
    }
    return {
        "generated_at": now,
        "range_minutes": range_minutes,
        "bucket_seconds": bucket_seconds,
        "stats": stats,
        "series": series,
        "accounts": list_accounts(state),
        "settings": settings,
        "queue": queue,
        "active_account": active_account,
        "runtime": runtime,
    }


# ---------------------------------------------------------------------------
# Monitoring
# ---------------------------------------------------------------------------

def _provider_status(ps: dict[str, Any] | None, cooldown_remaining: float) -> str:
    if cooldown_remaining > 0:
        return "cooldown"
    if not ps:
        return "unknown"
    last_status = ps.get("last_status")
    last_status_int = _to_int(last_status) if last_status is not None else None
    success_ts = _to_opt_float(ps.get("last_success_at"))
    failure_ts = _to_opt_float(ps.get("last_error_at"))
    if success_ts is not None and (failure_ts is None or success_ts >= failure_ts):
        return "available"
    if failure_ts is not None:
        if last_status_int in (429, 503):
            return "degraded"
        return "error"
    if last_status_int is None:
        return "unknown"
    if 200 <= last_status_int < 300:
        return "available"
    if last_status_int in (429, 503):
        return "degraded"
    if last_status_int == 0 and ps.get("last_attempt_at") is None:
        return "unknown"
    return "error"


def _provider_published(
    account_rows: list[dict[str, Any]],
) -> dict[str, Any]:
    for row in account_rows:
        rpm = row.get("provider_rpm_limit")
        tpm = row.get("provider_tpm_limit")
        source = row.get("provider_limit_source") or ""
        if rpm is not None or tpm is not None or source:
            return {
                "rpm": rpm,
                "tpm": tpm,
                "source": source or None,
            }
    return {"rpm": None, "tpm": None, "source": None}


def _parse_headers_json(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError, json.JSONDecodeError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _health_check_info(db: Database, settings: dict[str, Any]) -> dict[str, Any]:
    interval = settings.get("health_check_interval_seconds", 0)
    last_row = db.query_one(
        """
        SELECT ts, finished_at, status, ok, error
        FROM requests
        WHERE kind = 'health' AND status > 0
        ORDER BY ts DESC, id DESC
        LIMIT 1
        """
    )
    last_run_at = None
    last_status = None
    last_error = None
    if last_row is not None:
        last_status = _to_int(last_row.get("status"))
        last_run_at = (
            _to_opt_float(last_row.get("finished_at"))
            if last_row.get("finished_at") is not None
            else _to_opt_float(last_row.get("ts"))
        )
        if not bool(last_row.get("ok")):
            last_error = last_row.get("error")
    last_success_at = db.scalar(
        """
        SELECT MAX(COALESCE(finished_at, ts))
        FROM requests
        WHERE kind = 'health' AND status > 0 AND ok = 1
        """
    )
    latest_provider_health_ok = db.scalar(
        "SELECT MAX(last_health_ok_at) FROM provider_state"
    )
    success_candidates = [
        value
        for value in (
            _to_opt_float(last_success_at),
            _to_opt_float(latest_provider_health_ok),
        )
        if value is not None
    ]
    last_success_at = max(success_candidates) if success_candidates else None
    if last_run_at is None and last_success_at is not None:
        last_run_at = last_success_at
    return {
        "interval_seconds": interval,
        "enabled": bool(interval and _to_float(interval) > 0),
        "scope": "active_account",
        "last_run_at": last_run_at,
        "last_status": last_status,
        "last_error": last_error,
        "last_success_at": last_success_at,
    }


def _monitoring_account(
    db: Database,
    row: dict[str, Any],
    now: float,
    ps_by_provider: dict[str, dict[str, Any]],
    active_by_account: dict[int, int] | None = None,
    account_cooldowns: dict[str, float] | None = None,
) -> dict[str, Any]:
    account_id = _to_int(row.get("id"))
    provider = row.get("provider") or ""

    attempts_rows = db.query_all(
        "SELECT ts FROM upstream_attempts WHERE account_id = ? ORDER BY ts",
        (account_id,),
    )
    attempt_timestamps = [_to_float(r.get("ts")) for r in attempts_rows]
    current_rpm = sum(
        1 for ts in attempt_timestamps if ts > now - RATE_WINDOW_SECONDS
    )
    observed_max_rpm = _rolling_max_count(attempt_timestamps)

    token_rows = db.query_all(
        """
        SELECT finished_at, input_tokens, output_tokens, ok, duration_ms
        FROM requests
        WHERE account_id = ? AND status > 0 AND finished_at IS NOT NULL
        ORDER BY finished_at
        """,
        (account_id,),
    )
    current_tpm = sum(
        _to_int(r.get("input_tokens")) + _to_int(r.get("output_tokens"))
        for r in token_rows
        if _to_float(r.get("finished_at")) > now - RATE_WINDOW_SECONDS
    )
    observed_max_tpm = _rolling_max_sum(
        [
            (
                _to_float(r.get("finished_at")),
                _to_int(r.get("input_tokens")) + _to_int(r.get("output_tokens")),
            )
            for r in token_rows
        ]
    )

    health_rows = [
        r for r in token_rows if _to_float(r.get("finished_at")) > now - HEALTH_WINDOW_SECONDS
    ]
    health_requests = len(health_rows)
    health_success = sum(1 for r in health_rows if bool(r.get("ok")))
    health_failed = health_requests - health_success
    health_tokens = sum(
        _to_int(r.get("input_tokens")) + _to_int(r.get("output_tokens")) for r in health_rows
    )
    health_durations = sorted(
        _to_float(r.get("duration_ms"))
        for r in health_rows
        if r.get("duration_ms") is not None and _to_float(r.get("duration_ms")) >= 0
    )
    health_avg_latency = (
        sum(health_durations) / len(health_durations) if health_durations else None
    )
    health_slow_latency = (
        health_durations[min(len(health_durations) - 1, math.ceil(len(health_durations) * 0.95) - 1)]
        if health_durations
        else None
    )
    health_success_rate = (
        round((health_success / health_requests) * 100.0, 2) if health_requests else None
    )
    health_error_rate = (
        round((health_failed / health_requests) * 100.0, 2) if health_requests else None
    )
    health = {
        "window_seconds": int(HEALTH_WINDOW_SECONDS),
        "requests": health_requests,
        "successful_requests": health_success,
        "failed_requests": health_failed,
        "tokens": health_tokens,
        "requests_per_minute": round(health_requests * 60.0 / HEALTH_WINDOW_SECONDS, 2),
        "tokens_per_minute": round(health_tokens * 60.0 / HEALTH_WINDOW_SECONDS, 2),
        "success_rate": health_success_rate,
        "error_rate": health_error_rate,
        "avg_latency_ms": round(health_avg_latency, 3) if health_avg_latency is not None else None,
        "slow_latency_ms": round(health_slow_latency, 3) if health_slow_latency is not None else None,
    }

    day_start = utc_day_start(now)
    month_start = utc_month_start(now)
    next_month_start = utc_next_month_start(now)
    totals = db.query_one(
        """
        SELECT COUNT(*) AS request_count,
               COALESCE(SUM(CASE WHEN ok = 0 THEN 1 ELSE 0 END), 0) AS error_count,
               COALESCE(SUM(input_tokens + output_tokens), 0) AS total_tokens,
               COALESCE(SUM(CASE WHEN ts >= ? THEN input_tokens + output_tokens ELSE 0 END), 0) AS daily_tokens,
               COALESCE(SUM(CASE WHEN ts >= ? AND ts < ? THEN input_tokens + output_tokens ELSE 0 END), 0) AS monthly_tokens
        FROM requests
        WHERE account_id = ? AND status > 0
        """,
        (day_start, month_start, next_month_start, account_id),
    ) or {}
    attempts_total = db.scalar(
        "SELECT COUNT(*) FROM upstream_attempts WHERE account_id = ?", (account_id,), 0
    )
    daily_tokens = _to_int(totals.get("daily_tokens"))
    monthly_tokens = _to_int(totals.get("monthly_tokens"))

    daily_limit = row.get("daily_token_limit")
    monthly_limit = row.get("monthly_token_limit")
    hard_stop_active = False
    hard_stop_reason = None
    hard_stop_resets_at = None
    if daily_limit is not None and daily_tokens >= _to_int(daily_limit):
        hard_stop_active = True
        hard_stop_resets_at = utc_day_start(now) + 86400.0
        hard_stop_reason = (
            f"Daily token limit reached ({daily_tokens}/{_to_int(daily_limit)} tokens used). "
            f"Resets at {iso_utc(hard_stop_resets_at)}."
        )
    elif monthly_limit is not None and monthly_tokens >= _to_int(monthly_limit):
        hard_stop_active = True
        hard_stop_resets_at = utc_next_month_start(now)
        hard_stop_reason = (
            f"Monthly token limit reached ({monthly_tokens}/{_to_int(monthly_limit)} tokens used). "
            f"Resets at {iso_utc(hard_stop_resets_at)}."
        )

    ps = ps_by_provider.get(provider)
    cooldown_until = _to_float(ps.get("cooldown_until")) if ps else 0.0
    cooldown_remaining = max(0.0, cooldown_until - now)
    if account_cooldowns:
        scoped = _to_float(account_cooldowns.get(f"{provider} (account {account_id})") or 0.0)
        cooldown_remaining = max(cooldown_remaining, scoped)

    source = row.get("provider_limit_source") or None
    active_now = int((active_by_account or {}).get(account_id, 0))
    return {
        "id": account_id,
        "active_requests": active_now,
        "name": row.get("name"),
        "provider": provider,
        "enabled": bool(row.get("enabled")),
        "is_active": bool(row.get("is_active")),
        "connection_status": row.get("connection_status"),
        "last_success_at": row.get("last_success_at"),
        "last_error": row.get("last_error"),
        "last_error_at": row.get("last_error_at"),
        "last_status": row.get("last_status"),
        "last_latency_ms": row.get("last_latency_ms"),
        "health": health,
        "configured": {
            "rpm": row.get("quota_rpm"),
            "tpm": row.get("quota_tpm"),
            "daily_tokens": daily_limit,
            "monthly_tokens": monthly_limit,
        },
        "provider_published": {
            "rpm": row.get("provider_rpm_limit"),
            "tpm": row.get("provider_tpm_limit"),
            "source": source,
        },
        "observed": {
            "current_rpm": current_rpm,
            "current_tpm": current_tpm,
            "observed_max_rpm": observed_max_rpm,
            "observed_max_tpm": observed_max_tpm,
            "daily_tokens": daily_tokens,
            "monthly_tokens": monthly_tokens,
            "total_tokens": _to_int(totals.get("total_tokens")),
            "request_count": _to_int(totals.get("request_count")),
            "error_count": _to_int(totals.get("error_count")),
            "attempts": _to_int(attempts_total),
        },
        "hard_stop": {
            "active": hard_stop_active,
            "reason": hard_stop_reason,
            "resets_at": hard_stop_resets_at,
        },
        "provider_cooldown_remaining_seconds": cooldown_remaining,
    }


def _monitoring_provider(
    db: Database,
    provider: str,
    now: float,
    ps: dict[str, Any] | None,
    account_rows: list[dict[str, Any]],
) -> dict[str, Any]:
    cooldown_until = _to_float(ps.get("cooldown_until")) if ps else 0.0
    cooldown_remaining = max(0.0, cooldown_until - now) if cooldown_until > now else 0.0
    status = _provider_status(ps, cooldown_remaining)

    avg_latency = db.scalar(
        "SELECT AVG(duration_ms) FROM requests WHERE status > 0 AND provider = ?",
        (provider,),
        0.0,
    )
    current_rpm = db.scalar(
        "SELECT COUNT(*) FROM upstream_attempts WHERE provider = ? AND ts > ?",
        (provider, now - RATE_WINDOW_SECONDS),
        0,
    )
    current_tpm = db.scalar(
        """
        SELECT COALESCE(SUM(input_tokens + output_tokens), 0)
        FROM requests
        WHERE provider = ? AND status > 0 AND finished_at IS NOT NULL AND finished_at > ?
        """,
        (provider, now - RATE_WINDOW_SECONDS),
        0,
    )
    attempt_rows = db.query_all(
        "SELECT ts FROM upstream_attempts WHERE provider = ? ORDER BY ts",
        (provider,),
    )
    observed_max_rpm = _rolling_max_count([_to_float(r.get("ts")) for r in attempt_rows])

    token_rows = db.query_all(
        """
        SELECT finished_at, input_tokens, output_tokens
        FROM requests
        WHERE provider = ? AND status > 0 AND finished_at IS NOT NULL
        ORDER BY finished_at
        """,
        (provider,),
    )
    observed_max_tpm = _rolling_max_sum(
        [
            (
                _to_float(r.get("finished_at")),
                _to_int(r.get("input_tokens")) + _to_int(r.get("output_tokens")),
            )
            for r in token_rows
        ]
    )

    enabled_accounts = sum(1 for r in account_rows if bool(r.get("enabled")))
    status_rows = db.query_all(
        """
        SELECT status, COUNT(*) AS count
        FROM upstream_attempts
        WHERE provider = ?
        GROUP BY status
        ORDER BY status ASC
        """,
        (provider,),
    )
    status_counts = [
        {"status": _to_int(r.get("status")), "count": _to_int(r.get("count"))}
        for r in status_rows
    ]

    history_rows = db.query_all(
        """
        SELECT a.ts AS ts,
               a.status AS status,
               a.duration_ms AS duration_ms,
               a.attempt AS attempt,
               COALESCE(r.account_name, '') AS account_name,
               COALESCE(NULLIF(r.model, ''), r.upstream_model, '') AS model,
               a.error AS error
        FROM upstream_attempts a
        LEFT JOIN requests r ON r.id = a.request_id
        WHERE a.provider = ?
        ORDER BY a.ts DESC, a.id DESC
        LIMIT 20
        """,
        (provider,),
    )
    status_history = [
        {
            "ts": _to_float(r.get("ts")),
            "status": _to_int(r.get("status")),
            "duration_ms": _to_float(r.get("duration_ms")),
            "attempt": _to_int(r.get("attempt")),
            "account_name": r.get("account_name") or "",
            "model": r.get("model") or "",
            "error": r.get("error"),
        }
        for r in history_rows
    ]

    error_rows = db.query_all(
        """
        SELECT id AS request_id,
               ts,
               status,
               error,
               error_code,
               kind,
               account_name,
               model
        FROM requests
        WHERE provider = ? AND status > 0 AND ok = 0
        ORDER BY ts DESC, id DESC
        LIMIT 10
        """,
        (provider,),
    )
    recent_errors = [
        {
            "ts": _to_float(r.get("ts")),
            "status": _to_int(r.get("status")),
            "error": r.get("error"),
            "error_code": r.get("error_code"),
            "kind": r.get("kind"),
            "account_name": r.get("account_name"),
            "model": r.get("model"),
            "request_id": _to_int(r.get("request_id")),
        }
        for r in error_rows
    ]

    return {
        "provider": provider,
        "status": status,
        "cooldown_until": cooldown_until,
        "cooldown_remaining_seconds": cooldown_remaining,
        "last_success_at": ps.get("last_success_at") if ps else None,
        "last_failure_at": ps.get("last_error_at") if ps else None,
        "last_status": ps.get("last_status") if ps else None,
        "last_error": ps.get("last_error") if ps else None,
        "last_latency_ms": ps.get("last_latency_ms") if ps else None,
        "avg_latency_ms": _to_float(avg_latency),
        "current_rpm": _to_int(current_rpm),
        "current_tpm": _to_int(current_tpm),
        "observed_max_rpm": observed_max_rpm,
        "observed_max_tpm": observed_max_tpm,
        "enabled_accounts": enabled_accounts,
        "total_accounts": len(account_rows),
        "provider_published": _provider_published(account_rows),
        "provider_reported_headers": _parse_headers_json(
            ps.get("rate_limit_headers") if ps else None
        ),
        "status_counts": status_counts,
        "status_history": status_history,
        "recent_errors": recent_errors,
    }


def build_monitoring(state: Any) -> dict[str, Any]:
    """Build the monitoring payload with observed/provider-published data only."""
    db: Database = state.db
    now = time.time()
    settings = state.settings.get_all()

    account_rows = db.query_all("SELECT * FROM accounts ORDER BY is_active DESC, id ASC")
    ps_rows = db.query_all("SELECT * FROM provider_state")
    ps_by_provider: dict[str, dict[str, Any]] = {
        str(r.get("provider")): r for r in ps_rows if r.get("provider")
    }
    provider_names: set[str] = {
        str(r.get("provider"))
        for r in account_rows
        if r.get("provider")
    }
    provider_names.update(ps_by_provider.keys())

    providers = []
    for provider in sorted(provider_names):
        provider_accounts = [r for r in account_rows if r.get("provider") == provider]
        providers.append(
            _monitoring_provider(
                db,
                provider,
                now,
                ps_by_provider.get(provider),
                provider_accounts,
            )
        )

    (
        active_by_account,
        active_request_details,
        queued_request_details,
        cooldowns_now,
    ) = _gateway_monitoring_snapshot(state)
    from .local_llm import local_llm_monitoring

    local_llm = local_llm_monitoring(state, now)
    accounts = [
        _monitoring_account(db, row, now, ps_by_provider, active_by_account, cooldowns_now)
        for row in account_rows
    ]

    return {
        "generated_at": now,
        "gateway_limits": dict(settings),
        "estimated_limits": None,
        "limits_policy": {
            "summary": (
                "Limits are never invented or estimated. Provider-published limits are "
                "only those entered by the user; usage and observed maxima come from recorded requests."
            ),
            "estimated_limits": "None. Limits labelled as estimated are never generated.",
            "provider_published": (
                "Only user-entered provider limits and headers actually returned by the provider."
            ),
            "observed": "Computed from completed and attempted real requests stored locally.",
        },
        "providers": providers,
        "accounts": accounts,
        "active_request_details": active_request_details,
        "queued_request_details": queued_request_details,
        "local_llm": local_llm,
        "health_checks": _health_check_info(db, settings),
    }


# ---------------------------------------------------------------------------
# History
# ---------------------------------------------------------------------------

def parse_time_bound(value: str | None) -> float | None:
    """Parse an epoch-seconds or ISO-8601 (with Z) time filter value."""
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError("Invalid time value")
    if isinstance(value, (int, float)):
        number = float(value)
        if not math.isfinite(number):
            raise ValueError("Invalid time value: must be finite")
        return number
    raw = str(value).strip()
    if not raw:
        raise ValueError("Invalid time value: empty")
    try:
        number = float(raw)
    except ValueError:
        number = None
    if number is not None:
        if not math.isfinite(number):
            raise ValueError("Invalid time value: must be finite")
        return number
    text = raw
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError as exc:
        raise ValueError(f"Invalid time value: {raw[:60]}") from exc
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def _history_where(filters: dict[str, Any]) -> tuple[str, list[Any]]:
    clauses = ["r.status > 0"]
    params: list[Any] = []
    provider = filters.get("provider")
    if provider is not None and str(provider) != "":
        clauses.append("r.provider = ?")
        params.append(str(provider))
    model = filters.get("model")
    if model is not None and str(model) != "":
        clauses.append("r.model = ?")
        params.append(str(model))
    status = filters.get("status")
    if status is not None:
        clauses.append("r.status = ?")
        params.append(int(status))
    if filters.get("failed") is True:
        clauses.append("r.ok = 0")
    kind = filters.get("kind")
    if kind is not None and str(kind) != "":
        clauses.append("r.kind = ?")
        params.append(str(kind))
    start = filters.get("start")
    if start is not None:
        clauses.append("r.ts >= ?")
        params.append(float(start))
    end = filters.get("end")
    if end is not None:
        clauses.append("r.ts <= ?")
        params.append(float(end))
    return " AND ".join(clauses), params


def _history_item(row: dict[str, Any]) -> dict[str, Any]:
    account_id = row.get("account_id")
    ts = _to_float(row.get("ts"))
    input_tokens = _to_int(row.get("input_tokens"))
    output_tokens = _to_int(row.get("output_tokens"))
    return {
        "id": _to_int(row.get("id")),
        "timestamp": ts,
        "timestamp_iso": iso_utc(ts),
        "kind": row.get("kind"),
        "model": row.get("model"),
        "upstream_model": row.get("upstream_model"),
        "provider": row.get("provider"),
        "account_id": account_id,
        "account_identifier": f"acct-{account_id}" if account_id is not None else "deleted",
        "account_name": row.get("account_name"),
        "client": row.get("client") or "",
        "duration_ms": _to_float(row.get("duration_ms")),
        "status": _to_int(row.get("status")),
        "success": bool(row.get("ok")),
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "total_tokens": input_tokens + output_tokens,
        "attempts": _to_int(row.get("attempts")),
        "error": row.get("error"),
        "error_code": row.get("error_code"),
        "client_disconnected": bool(row.get("client_disconnected")),
    }


def _fetch_history_items(
    db: Database,
    filters: dict[str, Any],
    limit: int | None,
    offset: int = 0,
) -> list[dict[str, Any]]:
    where, params = _history_where(filters)
    sql = f"SELECT r.* FROM requests r WHERE {where} ORDER BY r.ts DESC, r.id DESC"
    query_params: list[Any] = list(params)
    if limit is not None:
        sql += " LIMIT ? OFFSET ?"
        query_params.extend([int(limit), int(offset)])
    rows = db.query_all(sql, query_params)
    return [_history_item(row) for row in rows]


def query_history(
    db: Database,
    filters: dict[str, Any],
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[dict[str, Any]], int]:
    """Return completed history items and total count for the filters."""
    where, params = _history_where(filters or {})
    total = _to_int(db.scalar(f"SELECT COUNT(*) FROM requests r WHERE {where}", params, 0))
    items = _fetch_history_items(db, filters or {}, limit=limit, offset=offset)
    return items, total


_CSV_COLUMNS = [
    "timestamp",
    "timestamp_iso",
    "kind",
    "model",
    "upstream_model",
    "provider",
    "account_id",
    "account_name",
    "duration_ms",
    "status",
    "success",
    "input_tokens",
    "output_tokens",
    "total_tokens",
    "attempts",
    "error",
    "error_code",
]


def export_history(
    db: Database,
    filters: dict[str, Any],
    fmt: str,
) -> tuple[str, str, str]:
    """Export all matching completed history rows as CSV or JSON."""
    fmt_norm = str(fmt or "").strip().lower()
    if fmt_norm not in ("csv", "json"):
        raise ValueError("format must be 'csv' or 'json'")
    items = _fetch_history_items(db, filters or {}, limit=None)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    if fmt_norm == "json":
        return (
            json.dumps(items, ensure_ascii=False),
            "application/json",
            f"tokenrouter-history-{stamp}.json",
        )
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(_CSV_COLUMNS)
    for item in items:
        writer.writerow([item.get(column) for column in _CSV_COLUMNS])
    return (
        buffer.getvalue(),
        "text/csv; charset=utf-8",
        f"tokenrouter-history-{stamp}.csv",
    )


def history_facets(db: Database) -> dict[str, Any]:
    """Distinct completed-request filter facets."""
    providers = [
        row["provider"]
        for row in db.query_all(
            "SELECT DISTINCT provider FROM requests WHERE status > 0 AND provider != '' ORDER BY provider"
        )
    ]
    models = [
        row["model"]
        for row in db.query_all(
            "SELECT DISTINCT model FROM requests WHERE status > 0 AND model != '' ORDER BY model"
        )
    ]
    kinds = [
        row["kind"]
        for row in db.query_all(
            "SELECT DISTINCT kind FROM requests WHERE status > 0 AND kind != '' ORDER BY kind"
        )
    ]
    statuses = [
        _to_int(row["status"])
        for row in db.query_all(
            "SELECT DISTINCT status FROM requests WHERE status > 0 ORDER BY status"
        )
    ]
    return {"providers": providers, "models": models, "kinds": kinds, "statuses": statuses}


# ---------------------------------------------------------------------------
# Hermes
# ---------------------------------------------------------------------------

def hermes_info(state: Any, request_base_url: str | None = None) -> dict[str, Any]:
    """Information needed to point Hermes at the local gateway (no raw key)."""
    active_rows = state.db.query_all(
        "SELECT * FROM accounts WHERE is_active = 1 AND enabled = 1 ORDER BY id ASC"
    )
    active_row = active_rows[0] if active_rows else None
    active_account = public_account(active_row) if active_row is not None else None
    base_url = getattr(state, "gateway_url", None) or request_base_url or ""
    upstream_model = (
        str(active_row.get("model")) if active_row is not None and active_row.get("model") else ""
    )
    provider = (
        active_row.get("provider") if active_row is not None and active_row.get("provider") else "Local"
    )
    return {
        "base_url": base_url,
        "model": upstream_model,
        "gateway_key_masked": mask_secret(),
        "upstream_model": upstream_model,
        "provider": provider,
        "active_account": active_account,
        "active_account_count": len(active_rows),
        "key_file": str(state.paths.gateway_key),
        "notes": [
            "Configure Hermes with this base_url and the active model ID; requests spread round-robin across active enabled accounts.",
            "Use the local gateway key as a Bearer token. It is revealed only by an explicit authenticated request on this page.",
            "Upstream provider keys remain encrypted on this machine and are never displayed.",
            "TokenRouter Command Center does not modify Hermes configuration; back up Hermes before editing it.",
        ],
    }

