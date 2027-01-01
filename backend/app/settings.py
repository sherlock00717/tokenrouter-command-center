"""Validated application settings persisted in SQLite."""
from __future__ import annotations

import json
import math
from typing import Any

from .config import DEFAULT_MODEL_ALIAS
from .database import Database

# kind, default, minimum, maximum
SETTINGS_SPECS: dict[str, dict[str, Any]] = {
    "gateway_rpm_limit": {"kind": "int", "default": 20, "min": 1, "max": 100000},
    "gateway_tpm_limit": {"kind": "int", "default": 0, "min": 0, "max": 2_000_000_000},
    "gateway_concurrency": {"kind": "int", "default": 2, "min": 1, "max": 64},
    "request_timeout_seconds": {"kind": "float", "default": 120.0, "min": 1.0, "max": 900.0},
    "queue_timeout_seconds": {"kind": "float", "default": 30.0, "min": 0.1, "max": 300.0},
    "max_retries": {"kind": "int", "default": 2, "min": 0, "max": 5},
    "retry_base_delay_seconds": {"kind": "float", "default": 1.0, "min": 0.01, "max": 30.0},
    "retry_max_delay_seconds": {"kind": "float", "default": 30.0, "min": 0.05, "max": 300.0},
    "retry_after_max_wait_seconds": {"kind": "float", "default": 10.0, "min": 0.0, "max": 300.0},
    "provider_cooldown_seconds": {"kind": "float", "default": 30.0, "min": 1.0, "max": 3600.0},
    "health_check_interval_seconds": {"kind": "int", "default": 0, "min": 0, "max": 86400},
    "auto_update_from_git": {"kind": "int", "default": 1, "min": 0, "max": 1},
}

SETTINGS_DEFAULTS: dict[str, int | float] = {k: v["default"] for k, v in SETTINGS_SPECS.items()}

# Settings that may be changed but are never returned? None currently.
PUBLIC_SETTING_KEYS = tuple(SETTINGS_SPECS.keys())

MODEL_ALIAS = DEFAULT_MODEL_ALIAS


class SettingsValidationError(ValueError):
    """Raised when a settings update is invalid."""


def _coerce(name: str, raw: Any) -> int | float:
    spec = SETTINGS_SPECS[name]
    if isinstance(raw, bool) or raw is None:
        raise SettingsValidationError(f"{name} must be a number")
    kind = spec["kind"]
    if kind == "int":
        if isinstance(raw, float):
            if not raw.is_integer():
                raise SettingsValidationError(f"{name} must be a whole number")
            value: int | float = int(raw)
        elif isinstance(raw, str):
            try:
                value = int(raw.strip())
            except ValueError as exc:
                raise SettingsValidationError(f"{name} must be a whole number") from exc
        elif isinstance(raw, int):
            value = raw
        else:
            raise SettingsValidationError(f"{name} must be a whole number")
    else:
        if isinstance(raw, (int, float)):
            value = float(raw)
        elif isinstance(raw, str):
            try:
                value = float(raw.strip())
            except ValueError as exc:
                raise SettingsValidationError(f"{name} must be a number") from exc
        else:
            raise SettingsValidationError(f"{name} must be a number")
        if not math.isfinite(float(value)):
            raise SettingsValidationError(f"{name} must be a finite number")
    if value < spec["min"] or value > spec["max"]:
        raise SettingsValidationError(
            f"{name} must be between {spec['min']} and {spec['max']}"
        )
    return value


def validate_settings_patch(patch: Any, current: dict[str, int | float] | None = None) -> dict[str, int | float]:
    """Validate a partial update against current values; returns merged dict."""
    if not isinstance(patch, dict):
        raise SettingsValidationError("Settings payload must be a JSON object")
    merged: dict[str, int | float] = dict(current or SETTINGS_DEFAULTS)
    if not patch:
        return merged
    unknown = sorted(set(patch) - set(SETTINGS_SPECS))
    if unknown:
        raise SettingsValidationError(f"Unknown setting(s): {', '.join(unknown)}")
    for name, raw in patch.items():
        merged[name] = _coerce(name, raw)
    interval = merged["health_check_interval_seconds"]
    if interval != 0 and interval < 30:
        raise SettingsValidationError("health_check_interval_seconds must be 0 (disabled) or at least 30")
    if merged["retry_max_delay_seconds"] < merged["retry_base_delay_seconds"]:
        raise SettingsValidationError("retry_max_delay_seconds must be greater than or equal to retry_base_delay_seconds")
    return merged


class SettingsStore:
    def __init__(self, db: Database):
        self.db = db

    def get_all(self) -> dict[str, int | float]:
        values = dict(SETTINGS_DEFAULTS)
        for row in self.db.query_all("SELECT key, value FROM settings"):
            key = row["key"]
            if key not in SETTINGS_SPECS:
                continue
            try:
                raw = json.loads(row["value"])
                values[key] = _coerce(key, raw)
            except (ValueError, TypeError, json.JSONDecodeError):
                # Ignore corrupt overrides and fall back to the safe default.
                continue
        # Enforce cross-field constraints even if older DB rows were odd.
        if values["retry_max_delay_seconds"] < values["retry_base_delay_seconds"]:
            values["retry_max_delay_seconds"] = values["retry_base_delay_seconds"]
        interval = values["health_check_interval_seconds"]
        if interval != 0 and interval < 30:
            values["health_check_interval_seconds"] = 0
        return values

    def get(self, key: str) -> int | float:
        return self.get_all()[key]

    def update(self, patch: dict[str, Any]) -> dict[str, int | float]:
        current = self.get_all()
        merged = validate_settings_patch(patch, current)
        changed = {k: merged[k] for k in patch}
        if changed:
            with self.db.transaction() as conn:
                for key, value in changed.items():
                    conn.execute(
                        "INSERT INTO settings(key, value) VALUES(?, ?) "
                        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                        (key, json.dumps(value)),
                    )
        return self.get_all()
