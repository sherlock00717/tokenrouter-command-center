"""Shared application state and Pydantic request schemas."""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, ConfigDict, Field

from .config import AppPaths
from .database import Database
from .security import CryptoBox
from .settings import SettingsStore

if TYPE_CHECKING:  # pragma: no cover
    from .gateway import GatewayEngine


@dataclass
class AppState:
    """Everything a request handler or background task needs."""

    paths: AppPaths
    db: Database
    crypto: CryptoBox
    settings: SettingsStore
    gateway_key: str
    launcher_key: str
    gateway_url: str
    started_at: float = field(default_factory=time.time)
    gateway: "GatewayEngine | None" = None
    heartbeat_task: Any = None
    # Runtime-only switch: resets to False on every service restart (never stored).
    lan_access_enabled: bool = False
    # In-memory proxy sandbox test job (never stored).
    proxy_check_job: dict[str, Any] | None = None
    proxy_check_task: Any = None
    # In-memory automatic proxy re-check task (never stored).
    proxy_recheck_task: Any = None
    # In-memory local LLM launch refresh task and active request details.
    local_llm_task: Any = None
    local_llm_active: dict[str, int] = field(default_factory=dict)
    local_llm_active_details: dict[int, dict[str, Any]] = field(default_factory=dict)
    local_llm_seq: int = 0
    # In-memory git update job and background task (never stored).
    update_job: dict[str, Any] | None = None
    update_task: Any = None
    auto_update_task: Any = None


# ---------------------------------------------------------------------------
# Request schemas. Account payloads deliberately use plain strings with a
# small cap here; detailed validation lives in api.py so error messages stay
# clear and never echo submitted secrets.
# ---------------------------------------------------------------------------

class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    key: str = Field(min_length=1, max_length=512)


class RotateGatewayKeyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    current_key: str = Field(min_length=1, max_length=512)
    new_key: str = Field(min_length=4, max_length=128)


class TicketExchangeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    ticket: str = Field(min_length=1, max_length=512)


class OllamaSettingsPayload(BaseModel):
    """Local Ollama host URL. Empty string resets to the environment/default URL."""

    model_config = ConfigDict(extra="forbid")

    url: str = Field(default="", max_length=200)


class AccountPayload(BaseModel):
    """Used for both create and update. For update, api_key=None keeps the key."""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    name: str = Field(min_length=1, max_length=80)
    provider: str = Field(default="", max_length=80)
    base_url: str = Field(min_length=1, max_length=500)
    model: str = Field(min_length=1, max_length=200)
    api_key: str | None = Field(default=None, max_length=4096)
    proxy_enabled: bool = False
    proxy_url: str | None = Field(default=None, max_length=2048)
    proxy_mode: str | None = Field(default=None, max_length=20)
    enabled: bool = True
    quota_rpm: int | None = Field(default=None, ge=1, le=1_000_000)
    quota_tpm: int | None = Field(default=None, ge=1, le=2_000_000_000)
    daily_token_limit: int | None = Field(default=None, ge=1, le=2_000_000_000)
    monthly_token_limit: int | None = Field(default=None, ge=1, le=2_000_000_000)
    provider_rpm_limit: int | None = Field(default=None, ge=1, le=1_000_000)
    provider_tpm_limit: int | None = Field(default=None, ge=1, le=2_000_000_000)
    provider_limit_source: str = Field(default="", max_length=500)


class ProxyImportPayload(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    text: str = Field(min_length=1, max_length=400_000)


class AutostartRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    enabled: bool


class LanAccessRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    enabled: bool


class SettingsPayload(BaseModel):
    model_config = ConfigDict(extra="allow", hide_input_in_errors=True)
