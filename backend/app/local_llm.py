"""Separate local LLM gateway and API for Ollama models.

The local LLM has its own OpenAI-compatible gateway at ``/local/v1`` and its
own control API at ``/api/local-llm``. It does not use gateway accounts or the
TokenRouter request distributor.

At service launch the backend refreshes and checks every installed Ollama
model, scans the device memory to estimate the maximum context tokens each
model can handle, and records which reasoning efforts each model supports.
Models, effort and max tokens can be changed through the control API or the
local gateway API itself.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import platform
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from . import hoststats
from .client_info import client_label, ollama_connections
from .config import ollama_service, ollama_url
from .deps import (
    AuthContext,
    get_state,
    require_api_auth,
    require_gateway_auth,
    require_mutation_auth,
)
from .security import redact_text

logger = logging.getLogger("trcc.local_llm")

router = APIRouter()

LOCAL_PROVIDER = "Local LLM"
OLLAMA_URL_SETTING_KEY = "ollama_url"
LOCAL_MODEL_SETTING_KEY = "local_llm_model"
LOCAL_EFFORT_SETTING_KEY = "local_llm_effort"
LAST_REFRESH_SETTING_KEY = "local_llm_last_refresh"
EFFORT_LEVELS = ("off", "low", "medium", "high")
RESERVED_MEMORY_MB = 1024.0
_RANGE_BUCKETS = {15: 60, 60: 300, 1440: 3600}
_DEFAULT_RANGE_MINUTES = 60
_SERVICE_TIMEOUT_SECONDS = 3.0
_OLLAMA_TIMEOUT = httpx.Timeout(3.0, connect=1.0)
_CHAT_TIMEOUT = httpx.Timeout(900.0, connect=10.0)


# ---------------------------------------------------------------------------
# Config / settings helpers
# ---------------------------------------------------------------------------


def refresh_on_start_enabled() -> bool:
    raw = os.environ.get("TRCC_LOCAL_LLM_REFRESH_ON_START", "1").strip().lower()
    return raw not in {"0", "false", "no", "off"}


def _get_setting(state: Any, key: str, default: Any = None) -> Any:
    try:
        row = state.db.query_one("SELECT value FROM settings WHERE key = ?", (key,))
    except Exception:
        return default
    if not row:
        return default
    try:
        return json.loads(row["value"])
    except Exception:
        return default


def _set_setting(state: Any, key: str, value: Any) -> None:
    with state.db.transaction() as conn:
        if value is None:
            conn.execute("DELETE FROM settings WHERE key = ?", (key,))
        else:
            conn.execute(
                "INSERT INTO settings(key, value) VALUES(?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, json.dumps(value)),
            )


def ollama_base_url(state: Any) -> str:
    """Stored local URL, else TRCC_OLLAMA_URL, else the default local URL."""
    stored = _get_setting(state, OLLAMA_URL_SETTING_KEY)
    if isinstance(stored, str) and stored.strip():
        return stored.strip().rstrip("/")
    return ollama_url()


def validate_ollama_base_url(raw: Any) -> str:
    text = str(raw or "").strip().rstrip("/")
    try:
        parts = urlsplit(text)
        parts.port  # noqa: B018 - raises ValueError on a bad port
    except ValueError:
        raise HTTPException(
            status_code=400,
            detail="Ollama URL must look like http://127.0.0.1:11434.",
        )
    if (
        parts.scheme not in ("http", "https")
        or not parts.hostname
        or parts.username is not None
        or parts.password is not None
        or parts.path not in ("", "/")
        or parts.query
        or parts.fragment
    ):
        raise HTTPException(
            status_code=400,
            detail="Ollama URL must look like http://127.0.0.1:11434.",
        )
    return text


# ---------------------------------------------------------------------------
# Ollama discovery / model check
# ---------------------------------------------------------------------------


def discover_models(base: str) -> dict[str, Any]:
    """List installed Ollama models with metadata and capabilities."""
    result: dict[str, Any] = {
        "available": False,
        "url": base,
        "openai_base_url": f"{base}/v1",
        "models": [],
        "error": None,
    }
    try:
        with httpx.Client(
            trust_env=False,
            timeout=_OLLAMA_TIMEOUT,
            follow_redirects=False,
        ) as client:
            resp = client.get(f"{base}/api/tags")
    except Exception:
        result["error"] = (
            f"Ollama is not reachable at {base}. Start Ollama, then check again."
        )
        return result
    if resp.status_code != 200:
        result["error"] = f"Ollama returned HTTP {resp.status_code}."
        return result
    try:
        data = resp.json()
    except Exception:
        result["error"] = "Ollama returned an invalid response."
        return result
    raw_models = data.get("models") if isinstance(data, dict) else None
    models: list[dict[str, Any]] = []
    if isinstance(raw_models, list):
        for item in raw_models:
            if not isinstance(item, dict):
                continue
            name = item.get("name") or item.get("model")
            if not isinstance(name, str) or not name.strip():
                continue
            details = item.get("details") if isinstance(item.get("details"), dict) else {}
            size = item.get("size")
            context_length = details.get("context_length")
            if not isinstance(context_length, (int, float)) or isinstance(context_length, bool):
                context_length = None
            capabilities = item.get("capabilities")
            caps = [
                str(cap).strip().lower()
                for cap in capabilities
                if isinstance(cap, str) and cap.strip()
            ] if isinstance(capabilities, list) else []
            models.append(
                {
                    "name": name.strip(),
                    "size": size if isinstance(size, (int, float)) and not isinstance(size, bool) else None,
                    "modified_at": item.get("modified_at")
                    if isinstance(item.get("modified_at"), str)
                    else None,
                    "parameter_size": details.get("parameter_size")
                    if isinstance(details.get("parameter_size"), str)
                    else None,
                    "family": details.get("family")
                    if isinstance(details.get("family"), str)
                    else None,
                    "quantization_level": details.get("quantization_level")
                    if isinstance(details.get("quantization_level"), str)
                    else None,
                    "context_length": int(context_length) if context_length is not None else None,
                    "capabilities": caps,
                }
            )
    models.sort(key=lambda entry: entry["name"].lower())
    result["available"] = True
    result["models"] = models
    return result


def _fetch_show(base: str, name: str, timeout: float = 3.0) -> tuple[dict[str, Any] | None, str | None]:
    """Check one installed model with Ollama /api/show. Does not load it."""
    try:
        with httpx.Client(
            trust_env=False,
            timeout=httpx.Timeout(timeout, connect=1.0),
            follow_redirects=False,
        ) as client:
            resp = client.post(f"{base}/api/show", json={"model": name})
    except Exception as exc:
        return None, f"Model check failed: {type(exc).__name__}"
    if resp.status_code != 200:
        return None, f"Model check returned HTTP {resp.status_code}."
    try:
        data = resp.json()
    except Exception:
        return None, "Model check returned an invalid response."
    if not isinstance(data, dict):
        return None, "Model check returned an invalid response."
    return data, None


def effort_levels(capabilities: list[str] | None) -> list[str]:
    caps = {str(cap).strip().lower() for cap in capabilities or []}
    if "thinking" in caps:
        return list(EFFORT_LEVELS)
    return ["off"]


def _model_info_int(info: dict[str, Any], suffix: str) -> int | None:
    for key, value in info.items():
        if key == suffix or key.endswith("." + suffix):
            try:
                return int(float(value))
            except (TypeError, ValueError):
                continue
    return None


def estimate_kv_bytes_per_token(show: dict[str, Any] | None) -> int | None:
    """Estimate KV cache bytes per token from /api/show model_info."""
    if not isinstance(show, dict):
        return None
    info = show.get("model_info")
    if not isinstance(info, dict):
        return None
    layers = _model_info_int(info, "block_count")
    heads_kv = _model_info_int(info, "head_count_kv") or _model_info_int(info, "head_count")
    key_len = _model_info_int(info, "key_length")
    value_len = _model_info_int(info, "value_length")
    embedding = _model_info_int(info, "embedding_length")
    head_count = _model_info_int(info, "head_count")
    if not layers or not heads_kv:
        return None
    if key_len is None and embedding and head_count:
        key_len = int(embedding / head_count)
    if value_len is None:
        value_len = key_len
    if not key_len or not value_len:
        return None
    # K and V caches in fp16 (2 bytes each), one entry per layer and KV head.
    return int(2 * layers * heads_kv * (key_len + value_len))


def estimate_max_tokens(
    context_length: int | None,
    model_size: float | None,
    kv_bytes_per_token: int | None,
    usable_memory_mb: float | None,
) -> int | None:
    """Maximum context tokens this device can handle for the model."""
    cap = int(context_length) if isinstance(context_length, int) and context_length > 0 else None
    if usable_memory_mb is None or not model_size or not kv_bytes_per_token:
        return cap
    headroom_bytes = max(0.0, float(usable_memory_mb) * 1024.0 * 1024.0 - float(model_size))
    fit = int(headroom_bytes // kv_bytes_per_token)
    fit = (fit // 256) * 256
    if fit < 0:
        fit = 0
    if cap is not None:
        return min(cap, fit)
    return fit if fit > 0 else None


def _number(value: Any) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    return None


def device_capacity() -> dict[str, Any]:
    """Scan free RAM and free VRAM to estimate what can load right now."""
    memory = hoststats.memory_usage()
    ram_total = _number(memory.get("total_mb"))
    ram_available = _number(memory.get("available_mb"))
    gpus: list[dict[str, Any]] = []
    vram_total_mb = 0.0
    vram_free_mb = 0.0
    has_vram = False
    for gpu in [*hoststats.read_nvidia_gpus(), *hoststats.read_amd_gpus()]:
        total_mb = _number(gpu.get("memory_total_mb"))
        used_mb = _number(gpu.get("memory_used_mb"))
        free_mb: float | None = None
        if total_mb is not None and total_mb > 0:
            vram_total_mb += total_mb
            has_vram = True
            # Unknown usage is treated as zero free memory (do not overestimate).
            free_mb = max(0.0, total_mb - used_mb) if used_mb is not None else 0.0
            vram_free_mb += free_mb
        gpus.append(
            {
                "name": str(gpu.get("name") or "GPU"),
                "memory_total_mb": round(total_mb, 1) if total_mb is not None else None,
                "memory_used_mb": round(used_mb, 1) if used_mb is not None else None,
                "memory_free_mb": round(free_mb, 1) if free_mb is not None else None,
            }
        )
    usable: float | None = None
    if ram_available is not None:
        usable = max(0.0, ram_available + vram_free_mb - RESERVED_MEMORY_MB)
    return {
        "ram_total_mb": round(ram_total, 1) if ram_total is not None else None,
        "ram_available_mb": round(ram_available, 1) if ram_available is not None else None,
        "vram_total_mb": round(vram_total_mb, 1) if has_vram else None,
        "vram_free_mb": round(vram_free_mb, 1) if has_vram else None,
        "usable_memory_mb": round(usable, 1) if usable is not None else None,
        "reserved_mb": RESERVED_MEMORY_MB,
        "gpus": gpus,
        "scanned_at": time.time(),
    }


# ---------------------------------------------------------------------------
# Model registry
# ---------------------------------------------------------------------------


def _auto_add_ollama_accounts(state: Any, rows: list[dict[str, Any]], base: str) -> int:
    """On a fresh install, expose available Ollama models as active accounts.

    This lets a new user use the main gateway without entering a provider,
    model alias, or API key. It runs once; later changes stay under user control.
    """
    if _get_setting(state, "local_llm_auto_accounts_done", False):
        return 0
    available = [
        row for row in rows
        if row.get("available") and isinstance(row.get("name"), str) and str(row.get("name")).strip()
    ]
    if not available:
        return 0
    try:
        if int(state.db.scalar("SELECT COUNT(*) FROM accounts") or 0) > 0:
            return 0
    except Exception:
        return 0
    provider = "Ollama (local)"
    now = time.time()
    added = 0
    try:
        with state.db.transaction() as conn:
            for row in available:
                name = str(row["name"]).strip()
                key_blob = state.crypto.encrypt("ollama")
                conn.execute(
                    """
                    INSERT INTO accounts (
                        name, provider, base_url, model, api_key_encrypted,
                        enabled, is_active, quota_rpm, quota_tpm,
                        daily_token_limit, monthly_token_limit,
                        provider_rpm_limit, provider_tpm_limit, provider_limit_source,
                        proxy_enabled, proxy_url_encrypted, proxy_display, proxy_mode,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        name, provider, f"{base}/v1", name, key_blob,
                        1, 1, None, None, None, None, None, None, "",
                        0, None, "", "direct", now, now,
                    ),
                )
                conn.execute(
                    "INSERT OR IGNORE INTO provider_state(provider) VALUES(?)",
                    (provider,),
                )
                added += 1
    except Exception:
        logger.warning("Local LLM auto account setup failed", exc_info=True)
        return 0
    if added:
        _set_setting(state, "local_llm_auto_accounts_done", True)
        logger.info("Local LLM auto-added %d Ollama account(s)", added)
    return added


def refresh_registry(state: Any, *, probe: bool = True) -> dict[str, Any]:
    """Refresh and check all installed models. Status is saved in SQLite."""
    base = ollama_base_url(state)
    checked_at = time.time()
    discovery = discover_models(base)
    device = device_capacity()
    if not discovery["available"]:
        error = discovery["error"]
        try:
            with state.db.transaction() as conn:
                conn.execute(
                    "UPDATE local_llm_models SET available = 0, error = ?, checked_at = ?",
                    (error, checked_at),
                )
        except Exception:
            pass
        _set_setting(
            state,
            LAST_REFRESH_SETTING_KEY,
            {"at": checked_at, "ok": False, "error": error},
        )
        return {
            "ok": False,
            "available": False,
            "url": base,
            "error": error,
            "device": device,
            "checked_at": checked_at,
            "models": _registry_rows(state),
        }

    rows: list[dict[str, Any]] = []
    for raw in discovery["models"]:
        name = raw["name"]
        show: dict[str, Any] | None = None
        show_error: str | None = None
        if probe:
            show, show_error = _fetch_show(base, name)
        info = show.get("model_info") if isinstance(show, dict) else {}
        if not isinstance(info, dict):
            info = {}
        context_length = raw.get("context_length") or _model_info_int(info, "context_length")
        serving_ctx = show.get("serving_context_length") if isinstance(show, dict) else None
        if not isinstance(serving_ctx, (int, float)) or isinstance(serving_ctx, bool):
            serving_ctx = None
        capabilities = raw.get("capabilities") or (
            show.get("capabilities") if isinstance(show, dict) and isinstance(show.get("capabilities"), list) else []
        )
        capabilities = [str(cap).strip().lower() for cap in capabilities if isinstance(cap, str) and cap.strip()]
        efforts = effort_levels(capabilities)
        kv = estimate_kv_bytes_per_token(show)
        max_tokens = estimate_max_tokens(
            context_length if isinstance(context_length, int) else None,
            raw.get("size"),
            kv,
            device.get("usable_memory_mb"),
        )
        available = (show is not None) if probe else True
        rows.append(
            {
                "name": name,
                "size": raw.get("size"),
                "modified_at": raw.get("modified_at"),
                "parameter_size": raw.get("parameter_size"),
                "family": raw.get("family"),
                "quantization_level": raw.get("quantization_level"),
                "capabilities": capabilities,
                "context_length": context_length if isinstance(context_length, int) else None,
                "serving_context_length": int(serving_ctx) if serving_ctx is not None else None,
                "max_tokens": max_tokens,
                "efforts": efforts,
                "available": available,
                "checked_at": checked_at,
                "error": show_error,
            }
        )
        logger.info(
            "Local LLM model checked: %s available=%s max_tokens=%s efforts=%s",
            name,
            available,
            max_tokens,
            ",".join(efforts),
        )

    names = {row["name"] for row in rows}
    with state.db.transaction() as conn:
        conn.execute("DELETE FROM local_llm_models")
        for row in rows:
            conn.execute(
                "INSERT INTO local_llm_models(name, size, modified_at, parameter_size, family, "
                "quantization_level, capabilities, context_length, serving_context_length, max_tokens, "
                "efforts, available, checked_at, error) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    row["name"],
                    row["size"],
                    row["modified_at"],
                    row["parameter_size"],
                    row["family"],
                    row["quantization_level"],
                    json.dumps(row["capabilities"]),
                    row["context_length"],
                    row["serving_context_length"],
                    row["max_tokens"],
                    json.dumps(row["efforts"]),
                    1 if row["available"] else 0,
                    row["checked_at"],
                    row["error"],
                ),
            )
    active = _get_setting(state, LOCAL_MODEL_SETTING_KEY)
    if active and active not in names:
        _set_setting(state, LOCAL_MODEL_SETTING_KEY, None)
    _set_setting(
        state,
        LAST_REFRESH_SETTING_KEY,
        {"at": checked_at, "ok": True, "error": None},
    )
    _auto_add_ollama_accounts(state, rows, base)
    return {
        "ok": True,
        "available": True,
        "url": base,
        "error": None,
        "device": device,
        "checked_at": checked_at,
        "models": _registry_rows(state),
    }


def _registry_rows(state: Any) -> list[dict[str, Any]]:
    try:
        rows = state.db.query_all(
            "SELECT * FROM local_llm_models ORDER BY name COLLATE NOCASE"
        )
    except Exception:
        return []
    result: list[dict[str, Any]] = []
    for row in rows:
        capabilities = []
        efforts: list[str] = ["off"]
        for key, target in (("capabilities", capabilities), ("efforts", efforts)):
            try:
                value = json.loads(row.get(key) or "[]")
                if isinstance(value, list):
                    target[:] = [str(item) for item in value]
            except Exception:
                pass
        result.append(
            {
                "name": str(row["name"]),
                "size": row.get("size"),
                "modified_at": row.get("modified_at"),
                "parameter_size": row.get("parameter_size"),
                "family": row.get("family"),
                "quantization_level": row.get("quantization_level"),
                "capabilities": capabilities,
                "context_length": row.get("context_length"),
                "serving_context_length": row.get("serving_context_length"),
                "max_tokens": row.get("max_tokens"),
                "efforts": efforts or ["off"],
                "available": bool(row.get("available")),
                "checked_at": row.get("checked_at"),
                "error": row.get("error"),
            }
        )
    return result


def last_refresh_info(state: Any) -> dict[str, Any]:
    info = _get_setting(state, LAST_REFRESH_SETTING_KEY)
    if not isinstance(info, dict):
        info = {}
    at = info.get("at")
    return {
        "last_refresh_at": float(at) if isinstance(at, (int, float)) and not isinstance(at, bool) else None,
        "last_refresh_ok": bool(info.get("ok")) if "ok" in info else None,
        "last_refresh_error": info.get("error") if isinstance(info.get("error"), str) else None,
    }


# ---------------------------------------------------------------------------
# Effective config (active model + default effort)
# ---------------------------------------------------------------------------


class LocalConfigError(Exception):
    def __init__(self, status: int, message: str, code: str = "invalid_request") -> None:
        super().__init__(message)
        self.status = status
        self.code = code


class LocalConfigPayload(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    model: str | None = Field(default=None, max_length=200)
    effort: str | None = Field(default=None, max_length=20)


class LocalUrlPayload(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    url: str = Field(default="", max_length=200)


class LocalAutostartPayload(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    enabled: bool


def normalize_effort(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return "medium" if value else "off"
    text = str(value).strip().lower()
    if text in ("", "off", "none", "false", "disabled", "no"):
        return "off"
    if text in ("true", "on", "yes"):
        return "medium"
    if text in ("low", "medium", "high"):
        return text
    return None


def get_config(state: Any, models: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    models = models if models is not None else _registry_rows(state)
    available_names = [m["name"] for m in models if m.get("available")]
    names = available_names or [m["name"] for m in models]
    active = _get_setting(state, LOCAL_MODEL_SETTING_KEY)
    if active not in names:
        active = names[0] if names else None
    by_name = {m["name"]: m for m in models}
    row = by_name.get(active) if active else None
    efforts = list(row.get("efforts") or ["off"]) if row else ["off"]
    effort = normalize_effort(_get_setting(state, LOCAL_EFFORT_SETTING_KEY, "off")) or "off"
    if effort not in efforts:
        effort = "off"
    return {
        "model": active,
        "effort": effort,
        "efforts": efforts,
        "context_length": row.get("context_length") if row else None,
        "max_tokens": row.get("max_tokens") if row else None,
        "available_models": names,
    }


def apply_config(state: Any, payload: LocalConfigPayload) -> dict[str, Any]:
    models = _registry_rows(state)
    by_name = {m["name"]: m for m in models}
    current = get_config(state, models)
    target_model = payload.model if payload.model is not None else current["model"]
    if target_model is None:
        raise LocalConfigError(400, "No local model is available. Refresh the model list first.")
    if target_model not in by_name:
        raise LocalConfigError(
            404,
            f"The model '{redact_text(target_model, limit=100)}' is not a registered local model. "
            f"Available models: {', '.join(sorted(by_name)) or 'none'}.",
            "model_not_found",
        )
    row = by_name[target_model]
    supported = list(row.get("efforts") or ["off"])
    if payload.effort is not None:
        target_effort = normalize_effort(payload.effort)
        if target_effort is None:
            raise LocalConfigError(400, "effort must be one of: off, low, medium, high.")
        if target_effort not in supported:
            raise LocalConfigError(
                400,
                f"Model '{target_model}' supports these efforts: {', '.join(supported)}.",
            )
    else:
        target_effort = current["effort"]
        if target_effort not in supported:
            target_effort = "off"
    if payload.model is not None:
        _set_setting(state, LOCAL_MODEL_SETTING_KEY, target_model)
    _set_setting(state, LOCAL_EFFORT_SETTING_KEY, target_effort)
    return get_config(state, models)


# ---------------------------------------------------------------------------
# Ollama service helpers (separate from the main app service helper)
# ---------------------------------------------------------------------------


def _run_systemctl(args: list[str], timeout: float = _SERVICE_TIMEOUT_SECONDS):
    try:
        proc = subprocess.run(
            ["systemctl", "--user", *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        return True, proc
    except Exception:
        return False, None


def ollama_service_state() -> dict[str, Any]:
    unit = ollama_service()
    ok, proc = _run_systemctl(["is-active", unit], timeout=_SERVICE_TIMEOUT_SECONDS)
    output = str(getattr(proc, "stdout", "") or "").strip().lower() if proc is not None else ""
    active = bool(ok and proc is not None and getattr(proc, "returncode", 1) == 0 and output == "active")
    enabled_ok, enabled_proc = _run_systemctl(["is-enabled", unit], timeout=_SERVICE_TIMEOUT_SECONDS)
    enabled_output = (
        str(getattr(enabled_proc, "stdout", "") or "").strip().lower()
        if enabled_proc is not None
        else ""
    )
    autostart = bool(
        enabled_ok
        and enabled_proc is not None
        and getattr(enabled_proc, "returncode", 1) == 0
        and enabled_output in {"enabled", "enabled-runtime"}
    )
    return {
        "unit_name": unit,
        "active": active,
        "autostart_enabled": autostart,
        "available": bool(ok),
    }


def _ollama_service_action(action: str) -> dict[str, Any]:
    unit = ollama_service()
    ok, proc = _run_systemctl([action, unit], timeout=20.0)
    if not ok or proc is None:
        raise HTTPException(status_code=500, detail="systemctl is not available on this system.")
    if getattr(proc, "returncode", 1) != 0:
        raw = (
            getattr(proc, "stderr", "")
            or getattr(proc, "stdout", "")
            or "systemctl failed"
        )
        raise HTTPException(
            status_code=500,
            detail=f"systemctl --user {action} {unit} failed: {redact_text(str(raw).strip(), limit=240)}",
        )
    return {"ok": True, "service": ollama_service_state()}


# ---------------------------------------------------------------------------
# Model speed stats (shared shape with the legacy Local AI endpoints)
# ---------------------------------------------------------------------------


def _model_stats(db: Any, range_minutes: int) -> dict[str, dict[str, Any]]:
    from . import api as api_module

    return api_module._ollama_model_stats(db, range_minutes)


def _empty_stats() -> dict[str, Any]:
    return {
        "requests": 0,
        "avg_tokens_per_sec": None,
        "max_tokens_per_sec": None,
        "min_tokens_per_sec": None,
        "current_tokens_per_min": 0,
        "peak_tokens_per_min": 0,
        "total_tokens": 0,
        "series": [],
    }


# ---------------------------------------------------------------------------
# OpenAI-style errors + request recording
# ---------------------------------------------------------------------------


def _openai_error(
    status_code: int,
    message: str,
    code: str,
    error_type: str = "invalid_request_error",
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={
            "error": {
                "message": message,
                "type": error_type,
                "param": None,
                "code": code,
            }
        },
        headers=headers or None,
    )


def _usage_int(usage: Any, *keys: str) -> int:
    if not isinstance(usage, dict):
        return 0
    for key in keys:
        value = usage.get(key)
        if isinstance(value, int) and not isinstance(value, bool) and value > 0:
            return value
    return 0


def _record_local_request(
    state: Any,
    model_name: str,
    *,
    started: float,
    status: int,
    ok: bool,
    prompt_tokens: int = 0,
    completion_tokens: int = 0,
    error: str | None = None,
    error_code: str | None = None,
    client: str = "",
) -> None:
    now = time.time()
    try:
        state.db.execute(
            "INSERT INTO requests(ts, finished_at, kind, model, upstream_model, provider, "
            "account_id, account_name, client, duration_ms, status, ok, input_tokens, output_tokens, "
            "attempts, error, error_code) VALUES(?, ?, 'local', ?, ?, ?, NULL, '', ?, ?, ?, ?, ?, ?, 1, ?, ?)",
            (
                started,
                now,
                model_name,
                model_name,
                LOCAL_PROVIDER,
                str(client or ""),
                max(0.0, (now - started) * 1000.0),
                int(status),
                1 if ok else 0,
                int(prompt_tokens),
                int(completion_tokens),
                error,
                error_code,
            ),
        )
    except Exception as exc:  # pragma: no cover - defensive
        logger.warning("Could not record local LLM request: %s", type(exc).__name__)


_local_active_lock = threading.Lock()


def _begin_local_request(
    state: Any, model_name: str, client: str, stream: bool
) -> tuple[int, float]:
    started = time.time()
    with _local_active_lock:
        seq = int(getattr(state, "local_llm_seq", 0)) + 1
        state.local_llm_seq = seq
        details = getattr(state, "local_llm_active_details", None)
        if not isinstance(details, dict):
            details = {}
            state.local_llm_active_details = details
        details[seq] = {
            "id": seq,
            "model": model_name,
            "client": client or "local client",
            "stream": bool(stream),
            "started_at": started,
        }
        active = getattr(state, "local_llm_active", None)
        if isinstance(active, dict):
            active[model_name] = int(active.get(model_name, 0)) + 1
    return seq, started


def _end_local_request(state: Any, model_name: str, active_id: int) -> None:
    with _local_active_lock:
        details = getattr(state, "local_llm_active_details", None)
        if isinstance(details, dict):
            details.pop(active_id, None)
        active = getattr(state, "local_llm_active", None)
        if isinstance(active, dict):
            active[model_name] = max(0, int(active.get(model_name, 1)) - 1)


def local_llm_monitoring(state: Any, now: float | None = None) -> dict[str, Any]:
    """Return local LLM models, active requests, clients and socket usage."""
    now = time.time() if now is None else float(now)
    base = ollama_base_url(state)
    active = getattr(state, "local_llm_active", {}) or {}
    active_details: list[dict[str, Any]] = []
    raw_details = getattr(state, "local_llm_active_details", None)
    if isinstance(raw_details, dict):
        for entry in list(raw_details.values()):
            if not isinstance(entry, dict):
                continue
            started = float(entry.get("started_at") or now)
            active_details.append(
                {
                    "id": int(entry.get("id") or 0),
                    "model": str(entry.get("model") or ""),
                    "client": str(entry.get("client") or "local client"),
                    "stream": bool(entry.get("stream")),
                    "started_at": round(started, 3),
                    "elapsed_ms": round(max(0.0, (now - started) * 1000.0), 3),
                }
            )
    active_details.sort(key=lambda item: item["started_at"])

    by_model: dict[str, dict[str, Any]] = {}
    client_counts: dict[str, int] = {}
    try:
        recent_rows = state.db.query_all(
            "SELECT model, client, COUNT(*) AS count, "
            "COALESCE(SUM(CASE WHEN ok = 1 THEN 1 ELSE 0 END), 0) AS ok_count, "
            "COALESCE(SUM(CASE WHEN ok = 0 THEN 1 ELSE 0 END), 0) AS fail_count, "
            "MAX(ts) AS last_ts "
            "FROM requests WHERE kind = 'local' AND ts > ? GROUP BY model, client",
            (now - 300.0,),
        )
    except Exception:
        recent_rows = []
    for row in recent_rows:
        model_name = str(row.get("model") or "")
        client_name = str(row.get("client") or "") or "local client"
        count = int(row.get("count") or 0)
        entry = by_model.setdefault(
            model_name, {"requests": 0, "ok": 0, "fail": 0, "last_ts": None}
        )
        entry["requests"] += count
        entry["ok"] += int(row.get("ok_count") or 0)
        entry["fail"] += int(row.get("fail_count") or 0)
        last_ts = row.get("last_ts")
        if last_ts is not None and (entry["last_ts"] is None or float(last_ts) > entry["last_ts"]):
            entry["last_ts"] = float(last_ts)
        client_counts[client_name] = client_counts.get(client_name, 0) + count

    models: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in _registry_rows(state):
        name = str(row.get("name") or "")
        if not name:
            continue
        seen.add(name)
        stats = by_model.get(name, {})
        requests = int(stats.get("requests", 0) or 0)
        ok_count = int(stats.get("ok", 0) or 0)
        models.append(
            {
                "name": name,
                "available": bool(row.get("available")),
                "active_requests": int(active.get(name, 0)),
                "requests_5m": requests,
                "success_rate": round((ok_count / requests) * 100.0, 2) if requests else None,
                "last_request_at": stats.get("last_ts"),
                "error": row.get("error"),
            }
        )
    for name, count in active.items():
        if name in seen or int(count) <= 0:
            continue
        seen.add(name)
        stats = by_model.get(name, {})
        requests = int(stats.get("requests", 0) or 0)
        ok_count = int(stats.get("ok", 0) or 0)
        models.append(
            {
                "name": name,
                "available": True,
                "active_requests": int(count),
                "requests_5m": requests,
                "success_rate": round((ok_count / requests) * 100.0, 2) if requests else None,
                "last_request_at": stats.get("last_ts"),
                "error": None,
            }
        )
    models.sort(key=lambda item: item["name"].lower())

    clients = [
        {"name": name, "requests_5m": count}
        for name, count in sorted(client_counts.items(), key=lambda item: (-item[1], item[0]))
    ]
    return {
        "gateway_url": "/local/v1",
        "ollama_url": base,
        "active_requests": sum(int(value) for value in active.values()),
        "active_request_details": active_details,
        "models": models,
        "clients": clients,
        "connections": ollama_connections(base, own_pid=os.getpid()),
    }


# ---------------------------------------------------------------------------
# First-run local AI setup
# ---------------------------------------------------------------------------


_setup_job_lock = threading.Lock()


def _default_ollama_model() -> str:
    return os.environ.get("TRCC_DEFAULT_OLLAMA_MODEL", "qwen2.5:0.5b").strip() or "qwen2.5:0.5b"


def find_ollama_binary(state: Any) -> str | None:
    candidates: list[Path] = [
        Path(state.paths.home) / "ollama" / "bin" / "ollama",
        Path.home() / ".local" / "bin" / "ollama",
    ]
    found = shutil.which("ollama")
    if found:
        candidates.append(Path(found))
    for candidate in candidates:
        try:
            if candidate.is_file() and os.access(candidate, os.X_OK):
                return str(candidate)
        except OSError:
            continue
    return None


def _get_setup_job(state: Any) -> dict[str, Any]:
    with _setup_job_lock:
        return dict(getattr(state, "local_setup_job", {}) or {})


def _job_update(state: Any, **fields: Any) -> dict[str, Any]:
    with _setup_job_lock:
        job = dict(getattr(state, "local_setup_job", {}) or {})
        job.update(fields)
        job["updated_at"] = time.time()
        state.local_setup_job = job
        return dict(job)


def local_setup_status(state: Any) -> dict[str, Any]:
    base = ollama_base_url(state)
    discovery = discover_models(base)
    binary = find_ollama_binary(state)
    model_count = len(discovery.get("models") or []) if discovery.get("available") else 0
    job = _get_setup_job(state)
    return {
        "available": bool(discovery.get("available")),
        "url": base,
        "binary_found": binary is not None,
        "binary_path": binary,
        "needs_install": not discovery.get("available") and binary is None,
        "needs_start": not discovery.get("available") and binary is not None,
        "needs_model": bool(discovery.get("available")) and model_count == 0,
        "ready": bool(discovery.get("available")) and model_count > 0,
        "model_count": model_count,
        "default_model": _default_ollama_model(),
        "error": discovery.get("error"),
        "job": job,
    }


def _ollama_archive_url() -> str:
    machine = platform.machine().lower()
    arch = "arm64" if machine in {"aarch64", "arm64"} else "amd64"
    return f"https://ollama.com/download/ollama-linux-{arch}.tar.zst"


def _ollama_env(binary: str) -> dict[str, str]:
    env = dict(os.environ)
    binary_path = Path(binary).resolve()
    bin_dir = str(binary_path.parent)
    prefix = binary_path.parent.parent
    env["PATH"] = bin_dir + os.pathsep + env.get("PATH", "")
    lib_dir = prefix / "lib" / "ollama"
    if lib_dir.is_dir():
        old = env.get("LD_LIBRARY_PATH", "")
        env["LD_LIBRARY_PATH"] = str(lib_dir) + (os.pathsep + old if old else "")
    return env


def _start_ollama_process(state: Any, binary: str) -> None:
    log_path = Path(state.paths.home) / "ollama-serve.log"
    env = _ollama_env(binary)
    with open(log_path, "ab", buffering=0) as log:
        proc = subprocess.Popen(
            [binary, "serve"],
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            env=env,
            start_new_session=True,
        )
    try:
        (Path(state.paths.home) / "ollama-serve.pid").write_text(str(proc.pid), encoding="utf-8")
    except OSError:
        pass


def _wait_ollama_reachable(state: Any, timeout: float) -> dict[str, Any]:
    base = ollama_base_url(state)
    deadline = time.time() + timeout
    discovery = discover_models(base)
    while not discovery.get("available") and time.time() < deadline:
        time.sleep(0.5)
        discovery = discover_models(base)
    return discovery


def _download_ollama_archive(state: Any, update: Any) -> str:
    url = _ollama_archive_url()
    archive = Path(state.paths.home) / "ollama-download.tar.zst"
    part = archive.with_suffix(archive.suffix + ".part")
    update(phase="installing", message="Downloading Ollama runtime...", progress=0.0, model=None)
    with httpx.Client(
        trust_env=False,
        follow_redirects=True,
        timeout=httpx.Timeout(connect=15.0, read=120.0, write=60.0, pool=10.0),
    ) as client:
        with client.stream("GET", url) as resp:
            if resp.status_code != 200:
                raise RuntimeError(f"Ollama download returned HTTP {resp.status_code}.")
            total = int(resp.headers.get("content-length") or 0)
            done = 0
            with open(part, "wb") as fh:
                for chunk in resp.iter_bytes(chunk_size=1024 * 1024):
                    if not chunk:
                        continue
                    fh.write(chunk)
                    done += len(chunk)
                    if total > 0:
                        progress = min(100.0, 100.0 * done / total)
                        update(message=f"Downloading Ollama runtime ({progress:.0f}%)", progress=progress)
    part.replace(archive)
    update(phase="installing", message="Extracting Ollama runtime...", progress=None)
    target = Path(state.paths.home) / "ollama"
    target.mkdir(parents=True, exist_ok=True)
    tar_bin = shutil.which("tar")
    extracted = False
    if tar_bin:
        proc = subprocess.run(
            [tar_bin, "--zstd", "-xf", str(archive), "-C", str(target)],
            capture_output=True,
            text=True,
            timeout=600,
            check=False,
        )
        extracted = proc.returncode == 0
    if not extracted:
        zstd_bin = shutil.which("zstd")
        if zstd_bin and tar_bin:
            p1 = subprocess.Popen([zstd_bin, "-dc", str(archive)], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            p2 = subprocess.Popen(
                [tar_bin, "-xf", "-", "-C", str(target)],
                stdin=p1.stdout,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            if p1.stdout is not None:
                p1.stdout.close()
            p2.communicate(timeout=600)
            p1.communicate(timeout=10)
            extracted = p2.returncode == 0 and p1.returncode == 0
    if not extracted:
        raise RuntimeError(
            "Could not extract the Ollama archive. Install zstd and a modern tar, then try setup again."
        )
    try:
        archive.unlink()
    except OSError:
        pass
    binary = target / "bin" / "ollama"
    if not binary.is_file():
        for candidate in target.rglob("ollama"):
            if candidate.is_file() and os.access(candidate, os.X_OK):
                binary = candidate
                break
    if not binary.is_file():
        raise RuntimeError("The Ollama archive did not contain the ollama binary.")
    return str(binary)


def _ensure_ollama_running(state: Any, update: Any) -> dict[str, Any]:
    discovery = discover_models(ollama_base_url(state))
    if discovery.get("available"):
        return discovery
    binary = find_ollama_binary(state)
    if binary is None:
        binary = _download_ollama_archive(state, update)
    update(phase="starting", message="Starting Ollama...", progress=None)
    if shutil.which("systemctl"):
        try:
            subprocess.run(
                ["systemctl", "--user", "start", ollama_service()],
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
        except Exception:
            pass
        discovery = _wait_ollama_reachable(state, timeout=8.0)
        if discovery.get("available"):
            return discovery
    _start_ollama_process(state, binary)
    discovery = _wait_ollama_reachable(state, timeout=30.0)
    if discovery.get("available"):
        return discovery
    raise RuntimeError("Ollama is installed but did not start. Check the Ollama service or log.")


def _pull_ollama_model(base: str, model: str, update: Any) -> None:
    timeout = httpx.Timeout(connect=10.0, read=300.0, write=60.0, pool=10.0)
    with httpx.Client(trust_env=False, follow_redirects=True, timeout=timeout) as client:
        with client.stream("POST", f"{base}/api/pull", json={"model": model, "stream": True}) as resp:
            if resp.status_code != 200:
                raise RuntimeError(f"Ollama returned HTTP {resp.status_code} while pulling {model}.")
            for line in resp.iter_lines():
                if not line:
                    continue
                try:
                    data = json.loads(line)
                except Exception:
                    continue
                status = str(data.get("status") or "Pulling")
                total = data.get("total")
                completed = data.get("completed")
                progress: float | None = None
                if (
                    isinstance(total, (int, float))
                    and total > 0
                    and isinstance(completed, (int, float))
                ):
                    progress = max(0.0, min(100.0, 100.0 * completed / total))
                message = f"{status} {model}" + (f" ({progress:.0f}%)" if progress is not None else "")
                update(phase="pulling", message=message, progress=progress, model=model)
                if data.get("error"):
                    raise RuntimeError(str(data["error"]))


def _setup_worker(state: Any) -> None:
    def update(**fields: Any) -> dict[str, Any]:
        return _job_update(state, **fields)

    try:
        update(running=True, phase="checking", message="Checking Ollama...", progress=None, error=None, model=None)
        base = ollama_base_url(state)
        discovery = discover_models(base)
        if not discovery.get("available"):
            discovery = _ensure_ollama_running(state, update)
        if not discovery.get("available"):
            raise RuntimeError("Ollama is not reachable after setup.")
        models = discovery.get("models") or []
        if not models:
            model = _default_ollama_model()
            update(phase="pulling", message=f"Downloading {model}...", progress=0.0, model=model)
            _pull_ollama_model(ollama_base_url(state), model, update)
            update(phase="checking", message=f"Checking {model}...", progress=None, model=model)
            deadline = time.time() + 20.0
            while time.time() < deadline:
                discovery = discover_models(ollama_base_url(state))
                if discovery.get("available") and any(
                    str(item.get("name")) == model for item in discovery.get("models") or []
                ):
                    break
                time.sleep(0.5)
        update(phase="finalizing", message="Registering local model...", progress=None)
        refresh_registry(state)
        update(
            running=False,
            phase="done",
            message="Local AI is ready.",
            progress=100.0,
            finished_at=time.time(),
        )
    except Exception as exc:
        message = str(exc) or "Local setup failed."
        logger.warning("Local setup failed: %s", message)
        _job_update(
            state,
            running=False,
            phase="error",
            message=message,
            finished_at=time.time(),
            error=message,
        )
    finally:
        with _setup_job_lock:
            job = dict(getattr(state, "local_setup_job", {}) or {})
            if job.get("running"):
                job["running"] = False
                job["finished_at"] = job.get("finished_at") or time.time()
                state.local_setup_job = job


def start_local_setup(state: Any) -> dict[str, Any]:
    job = _get_setup_job(state)
    if job.get("running"):
        return job
    _job_update(
        state,
        running=True,
        phase="queued",
        message="Starting local AI setup...",
        progress=None,
        error=None,
        model=None,
        started_at=time.time(),
        finished_at=None,
    )
    thread = threading.Thread(target=_setup_worker, args=(state,), name="trcc-local-setup", daemon=True)
    thread.start()
    return _get_setup_job(state)


# ---------------------------------------------------------------------------
# Control API: /api/local-llm
# ---------------------------------------------------------------------------


@router.get("/api/local-llm/setup")
def local_llm_setup_status(
    _: AuthContext = Depends(require_api_auth),
    state: Any = Depends(get_state),
) -> dict[str, Any]:
    return local_setup_status(state)


@router.post("/api/local-llm/setup")
def local_llm_setup_start(
    _: AuthContext = Depends(require_mutation_auth),
    state: Any = Depends(get_state),
) -> dict[str, Any]:
    start_local_setup(state)
    return local_setup_status(state)


@router.get("/api/local-llm/status")
def local_llm_status(
    _: AuthContext = Depends(require_api_auth),
    state: Any = Depends(get_state),
    range_minutes: int = Query(default=_DEFAULT_RANGE_MINUTES),
) -> dict[str, Any]:
    if range_minutes not in _RANGE_BUCKETS:
        raise HTTPException(status_code=422, detail="range_minutes must be 15, 60, or 1440.")
    base = ollama_base_url(state)
    discovery = discover_models(base)
    registry = _registry_rows(state)
    by_name = {m["name"]: m for m in registry}
    stats = _model_stats(state.db, range_minutes)
    active_counts = getattr(state, "local_llm_active", {}) or {}
    models: list[dict[str, Any]] = []
    if discovery["available"]:
        for raw in discovery["models"]:
            reg = by_name.get(raw["name"], {})
            caps = raw.get("capabilities") or reg.get("capabilities") or []
            models.append(
                {
                    **raw,
                    "capabilities": caps,
                    "serving_context_length": reg.get("serving_context_length"),
                    "max_tokens": reg.get("max_tokens"),
                    "efforts": reg.get("efforts") or effort_levels(caps),
                    "available": True,
                    "checked_at": reg.get("checked_at"),
                    "error": None,
                    "stats": stats.get(raw["name"], _empty_stats()),
                    "active_requests": int(active_counts.get(raw["name"], 0)),
                }
            )
    else:
        for reg in registry:
            models.append(
                {
                    **reg,
                    "available": False,
                    "error": reg.get("error") or discovery["error"],
                    "stats": stats.get(reg["name"], _empty_stats()),
                    "active_requests": int(active_counts.get(reg["name"], 0)),
                }
            )
    config = get_config(state, models if discovery["available"] else registry)
    service = ollama_service_state()
    models_payload = discovery.pop("models")
    del models_payload
    return {
        **discovery,
        "gateway_base_url": "/local/v1",
        "service": service,
        "range_minutes": range_minutes,
        "generated_at": time.time(),
        "device": device_capacity(),
        **last_refresh_info(state),
        "config": config,
        "models": models,
    }


@router.post("/api/local-llm/refresh")
def local_llm_refresh(
    _: AuthContext = Depends(require_mutation_auth),
    state: Any = Depends(get_state),
) -> dict[str, Any]:
    return refresh_registry(state)


@router.put("/api/local-llm/config")
def local_llm_config_update(
    payload: LocalConfigPayload,
    _: AuthContext = Depends(require_mutation_auth),
    state: Any = Depends(get_state),
) -> dict[str, Any]:
    try:
        config = apply_config(state, payload)
    except LocalConfigError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc))
    return {"ok": True, "config": config}


@router.post("/api/local-llm/start")
def local_llm_start(_: AuthContext = Depends(require_mutation_auth)) -> dict[str, Any]:
    return _ollama_service_action("start")


@router.post("/api/local-llm/stop")
def local_llm_stop(_: AuthContext = Depends(require_mutation_auth)) -> dict[str, Any]:
    return _ollama_service_action("stop")


@router.post("/api/local-llm/autostart")
def local_llm_autostart(
    payload: LocalAutostartPayload,
    _: AuthContext = Depends(require_mutation_auth),
) -> dict[str, Any]:
    return _ollama_service_action("enable" if payload.enabled else "disable")


@router.put("/api/local-llm/settings")
def local_llm_settings_update(
    payload: LocalUrlPayload,
    _: AuthContext = Depends(require_mutation_auth),
    state: Any = Depends(get_state),
) -> dict[str, Any]:
    raw = str(payload.url or "").strip()
    if not raw:
        _set_setting(state, OLLAMA_URL_SETTING_KEY, None)
        return {"ok": True, "url": ollama_url()}
    clean = validate_ollama_base_url(raw)
    _set_setting(state, OLLAMA_URL_SETTING_KEY, clean)
    return {"ok": True, "url": clean}


# ---------------------------------------------------------------------------
# Local LLM gateway: /local/v1
# ---------------------------------------------------------------------------


def _gateway_models(state: Any) -> list[dict[str, Any]]:
    base = ollama_base_url(state)
    discovery = discover_models(base)
    registry = _registry_rows(state)
    by_name = {m["name"]: m for m in registry}
    created = int(getattr(state, "started_at", time.time()))
    if discovery["available"]:
        data: list[dict[str, Any]] = []
        for raw in discovery["models"]:
            reg = by_name.get(raw["name"], {})
            caps = raw.get("capabilities") or reg.get("capabilities") or []
            data.append(
                {
                    "id": raw["name"],
                    "object": "model",
                    "created": created,
                    "owned_by": "ollama",
                    "context_length": raw.get("context_length") or reg.get("context_length"),
                    "max_tokens": reg.get("max_tokens"),
                    "efforts": reg.get("efforts") or effort_levels(caps),
                    "capabilities": caps,
                    "available": True,
                }
            )
        return data
    return [
        {
            "id": row["name"],
            "object": "model",
            "created": created,
            "owned_by": "ollama",
            "context_length": row.get("context_length"),
            "max_tokens": row.get("max_tokens"),
            "efforts": row.get("efforts") or ["off"],
            "capabilities": row.get("capabilities") or [],
            "available": False,
        }
        for row in registry
    ]


@router.get("/local/v1/models")
def local_v1_models(
    _: None = Depends(require_gateway_auth),
    state: Any = Depends(get_state),
) -> dict[str, Any]:
    return {"object": "list", "data": _gateway_models(state)}


@router.get("/local/v1/config")
def local_v1_config_get(
    _: None = Depends(require_gateway_auth),
    state: Any = Depends(get_state),
) -> dict[str, Any]:
    return get_config(state)


@router.put("/local/v1/config")
def local_v1_config_put(
    payload: LocalConfigPayload,
    _: None = Depends(require_gateway_auth),
    state: Any = Depends(get_state),
) -> Any:
    try:
        config = apply_config(state, payload)
    except LocalConfigError as exc:
        return _openai_error(exc.status, str(exc), exc.code)
    return {"ok": True, **config}


def _resolve_chat_model(state: Any, requested: Any) -> tuple[dict[str, Any] | None, JSONResponse | None]:
    base = ollama_base_url(state)
    discovery = discover_models(base)
    registry = _registry_rows(state)
    if not discovery["available"]:
        return None, _openai_error(
            503,
            discovery["error"] or f"Local Ollama is not reachable at {base}.",
            "local_llm_unavailable",
            "server_error",
        )
    raw_models = discovery["models"]
    names = [m["name"] for m in raw_models]
    wanted = str(requested).strip() if isinstance(requested, str) else ""
    if not wanted:
        wanted = get_config(state, registry)["model"] or ""
    if wanted not in names:
        return None, _openai_error(
            404,
            f"The model '{redact_text(wanted, limit=100)}' is not available on the local LLM gateway. "
            f"Available models: {', '.join(names) or 'none'}.",
            "model_not_found",
        )
    by_name = {m["name"]: m for m in registry}
    if wanted not in by_name:
        # A model installed after launch: check it now so limits are known.
        refresh_registry(state)
        registry = _registry_rows(state)
        by_name = {m["name"]: m for m in registry}
    raw = next(m for m in raw_models if m["name"] == wanted)
    reg = by_name.get(wanted, {})
    caps = raw.get("capabilities") or reg.get("capabilities") or []
    return {
        "name": wanted,
        "capabilities": caps,
        "efforts": reg.get("efforts") or effort_levels(caps),
        "max_tokens": reg.get("max_tokens"),
        "context_length": raw.get("context_length") or reg.get("context_length"),
    }, None


@router.post("/local/v1/chat/completions")
async def local_v1_chat_completions(
    request: Request,
    _: None = Depends(require_gateway_auth),
    state: Any = Depends(get_state),
) -> Response:
    try:
        body = await request.json()
    except Exception:
        return _openai_error(400, "Request body must be valid JSON.", "invalid_json")
    if not isinstance(body, dict):
        return _openai_error(400, "Request body must be a JSON object.", "invalid_request")
    request_client = client_label(request)
    messages = body.get("messages")
    if not isinstance(messages, list) or not messages:
        return _openai_error(400, "Field 'messages' must be a non-empty list.", "invalid_request")

    model, error_response = _resolve_chat_model(state, body.get("model"))
    if error_response is not None or model is None:
        return error_response or _openai_error(404, "Model not found.", "model_not_found")

    registry = _registry_rows(state)
    default_effort = get_config(state, registry)["effort"]
    raw_effort = body.get("effort", body.get("reasoning_effort", body.get("think")))
    if raw_effort is None:
        # Default effort only applies when the selected model supports it.
        effort = default_effort if default_effort in model["efforts"] else "off"
    else:
        effort = normalize_effort(raw_effort)
    if effort is None:
        return _openai_error(400, "effort must be one of: off, low, medium, high.", "invalid_effort")
    if effort not in model["efforts"]:
        return _openai_error(
            400,
            f"Model '{model['name']}' supports these efforts: {', '.join(model['efforts'])}.",
            "invalid_effort",
        )

    max_tokens_value = body.get("max_tokens", body.get("max_completion_tokens"))
    if max_tokens_value is not None:
        if (
            isinstance(max_tokens_value, bool)
            or not isinstance(max_tokens_value, int)
            or max_tokens_value < 1
        ):
            return _openai_error(400, "max_tokens must be a positive integer.", "invalid_max_tokens")
        limit = model.get("max_tokens")
        if isinstance(limit, int) and limit > 0 and max_tokens_value > limit:
            return _openai_error(
                400,
                f"max_tokens {max_tokens_value} is more than this device can handle for "
                f"'{model['name']}' ({limit} tokens).",
                "max_tokens_exceeded",
            )

    payload = dict(body)
    payload.pop("effort", None)
    payload.pop("think", None)
    payload.pop("reasoning_effort", None)
    if payload.get("max_completion_tokens") is not None:
        if payload.get("max_tokens") is None:
            payload["max_tokens"] = payload.get("max_completion_tokens")
        payload.pop("max_completion_tokens", None)
    payload["model"] = model["name"]
    stream = bool(payload.get("stream", False))
    capabilities = {str(cap).lower() for cap in model.get("capabilities") or []}
    if "thinking" in capabilities:
        if effort == "off":
            payload["think"] = False
        else:
            payload["reasoning_effort"] = effort
    elif effort != "off":
        return _openai_error(
            400,
            f"Model '{model['name']}' does not support reasoning effort. Use effort 'off'.",
            "invalid_effort",
        )

    base = ollama_base_url(state)
    url = f"{base}/v1/chat/completions"
    active_id, started = _begin_local_request(
        state, model["name"], request_client, stream
    )

    if not stream:
        prompt_tokens = 0
        completion_tokens = 0
        try:
            async with httpx.AsyncClient(trust_env=False, timeout=_CHAT_TIMEOUT) as client:
                resp = await client.post(url, json=payload)
            raw_content = resp.content
            data: Any = None
            try:
                data = resp.json()
            except Exception:
                data = None
            usage = data.get("usage") if isinstance(data, dict) else None
            prompt_tokens = _usage_int(usage, "prompt_tokens", "input_tokens")
            completion_tokens = _usage_int(usage, "completion_tokens", "output_tokens")
            ok = 200 <= resp.status_code < 300
            error_message = None
            if not ok and isinstance(data, dict):
                err_obj = data.get("error")
                if isinstance(err_obj, dict) and isinstance(err_obj.get("message"), str):
                    error_message = redact_text(err_obj["message"], limit=300)
            _record_local_request(
                state,
                model["name"],
                started=started,
                status=resp.status_code,
                ok=ok,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                error=error_message,
                error_code=None if ok else "upstream_error",
                client=request_client,
            )
            if isinstance(data, dict):
                return JSONResponse(status_code=resp.status_code, content=data)
            return Response(
                content=raw_content,
                status_code=resp.status_code,
                media_type=resp.headers.get("content-type", "application/json"),
            )
        except httpx.TimeoutException:
            message = f"Local model '{model['name']}' timed out."
            _record_local_request(
                state, model["name"], started=started, status=504, ok=False,
                error=message, error_code="local_timeout", client=request_client,
            )
            return _openai_error(504, message, "local_timeout", "server_error")
        except httpx.HTTPError:
            message = f"Local model '{model['name']}' is unreachable."
            _record_local_request(
                state, model["name"], started=started, status=502, ok=False,
                error=message, error_code="local_unreachable", client=request_client,
            )
            return _openai_error(502, message, "local_unreachable", "server_error")
        finally:
            _end_local_request(state, model["name"], active_id)

    return await _stream_local_chat(
        state, url, payload, model, started, active_id, request_client
    )


async def _stream_local_chat(
    state: Any,
    url: str,
    payload: dict[str, Any],
    model: dict[str, Any],
    started: float,
    active_id: int,
    client_name: str,
) -> Response:
    client = httpx.AsyncClient(trust_env=False, timeout=_CHAT_TIMEOUT)
    try:
        req = client.build_request("POST", url, json=payload)
        resp = await client.send(req, stream=True)
    except httpx.TimeoutException:
        await client.aclose()
        _end_local_request(state, model["name"], active_id)
        message = f"Local model '{model['name']}' timed out."
        _record_local_request(
            state, model["name"], started=started, status=504, ok=False,
            error=message, error_code="local_timeout", client=client_name,
        )
        return _openai_error(504, message, "local_timeout", "server_error")
    except httpx.HTTPError:
        await client.aclose()
        _end_local_request(state, model["name"], active_id)
        message = f"Local model '{model['name']}' is unreachable."
        _record_local_request(
            state, model["name"], started=started, status=502, ok=False,
            error=message, error_code="local_unreachable", client=client_name,
        )
        return _openai_error(502, message, "local_unreachable", "server_error")

    if resp.status_code >= 400:
        raw = await resp.aread()
        content_type = resp.headers.get("content-type", "application/json")
        await resp.aclose()
        await client.aclose()
        _end_local_request(state, model["name"], active_id)
        data: Any = None
        try:
            data = json.loads(raw)
        except Exception:
            data = None
        error_message = None
        if isinstance(data, dict):
            err_obj = data.get("error")
            if isinstance(err_obj, dict) and isinstance(err_obj.get("message"), str):
                error_message = redact_text(err_obj["message"], limit=300)
        _record_local_request(
            state, model["name"], started=started, status=resp.status_code, ok=False,
            error=error_message, error_code="upstream_error", client=client_name,
        )
        if isinstance(data, dict):
            return JSONResponse(status_code=resp.status_code, content=data)
        return Response(content=raw, status_code=resp.status_code, media_type=content_type)

    async def relay():
        done = False
        prompt_tokens = 0
        completion_tokens = 0
        buffer = ""
        try:
            async for chunk in resp.aiter_bytes():
                if not chunk:
                    continue
                buffer += chunk.decode("utf-8", errors="replace")
                while "\n" in buffer:
                    line, buffer = buffer.split("\n", 1)
                    line = line.rstrip("\r")
                    if line.startswith("data:"):
                        part = line[5:].strip()
                        if part == "[DONE]":
                            done = True
                        else:
                            try:
                                obj = json.loads(part)
                            except Exception:
                                obj = None
                            if isinstance(obj, dict) and isinstance(obj.get("usage"), dict):
                                prompt_tokens = _usage_int(obj["usage"], "prompt_tokens", "input_tokens") or prompt_tokens
                                completion_tokens = _usage_int(obj["usage"], "completion_tokens", "output_tokens") or completion_tokens
                yield chunk
            if not done and buffer.strip():
                line = buffer.strip().rstrip("\r")
                if line.startswith("data:") and line[5:].strip() == "[DONE]":
                    done = True
        finally:
            await resp.aclose()
            await client.aclose()
            _end_local_request(state, model["name"], active_id)
            _record_local_request(
                state,
                model["name"],
                started=started,
                status=200 if done else 502,
                ok=done,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                error=None if done else "Local stream ended early.",
                error_code=None if done else "stream_incomplete",
                client=client_name,
            )

    return StreamingResponse(
        relay(),
        status_code=resp.status_code,
        media_type=resp.headers.get("content-type", "text/event-stream"),
        headers={"Cache-Control": "no-cache"},
    )


# ---------------------------------------------------------------------------
# Launch refresh
# ---------------------------------------------------------------------------


async def launch_refresh(state: Any) -> None:
    """Check and refresh all registered local models once at launch."""
    try:
        result = await asyncio.to_thread(refresh_registry, state)
        logger.info(
            "Local LLM launch refresh: available=%s models=%s",
            result.get("available"),
            len(result.get("models") or []),
        )
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # pragma: no cover - defensive
        logger.warning("Local LLM launch refresh failed: %s", type(exc).__name__)
