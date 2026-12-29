"""Pure notification event logic for the desktop app (no GTK, no D-Bus).

The desktop app polls `/healthz` every 5 s and `/api/monitoring` every 15 s.
This module turns those snapshots into one alert per new event:
a provider enters cooldown/error, an account enters a hard stop, or the
gateway stops unexpectedly.
"""
from __future__ import annotations

from typing import Any

BAD_PROVIDER_STATUSES = frozenset({"cooldown", "error"})

Alert = dict[str, str]


def _alert(key: str, title: str, body: str, urgency: str = "normal") -> Alert:
    return {"key": key, "title": title, "body": body, "urgency": urgency}


def provider_is_bad(status: Any) -> bool:
    return str(status or "").strip().lower() in BAD_PROVIDER_STATUSES


def account_in_hard_stop(account: dict[str, Any]) -> bool:
    hard_stop = account.get("hard_stop")
    return isinstance(hard_stop, dict) and bool(hard_stop.get("active"))


class NotificationTracker:
    """Tracks last observed state and returns alerts only for new events."""

    def __init__(self) -> None:
        self.muted = False
        self._gateway: str | None = None
        self._providers: dict[str, bool] | None = None
        self._accounts: dict[int, bool] | None = None

    def set_muted(self, muted: bool) -> None:
        self.muted = bool(muted)

    def observe_gateway(self, state: str, expected_stop: bool = False) -> list[Alert]:
        """Record the gateway state; alert on an unexpected running -> stopped change."""
        alerts: list[Alert] = []
        previous = self._gateway
        self._gateway = state
        if previous == "running" and state == "stopped" and not expected_stop:
            alerts.append(
                _alert(
                    "gateway-stopped",
                    "Gateway stopped unexpectedly",
                    "TokenRouter Command Center stopped. Open the app to start the gateway.",
                    "high",
                )
            )
        return [] if self.muted else alerts

    def observe_monitoring(self, monitoring: dict[str, Any] | None) -> list[Alert]:
        """Compare one /api/monitoring snapshot with the last one."""
        if not isinstance(monitoring, dict):
            return []

        providers: dict[str, bool] = {}
        provider_status: dict[str, str] = {}
        raw_providers = monitoring.get("providers")
        if isinstance(raw_providers, list):
            for item in raw_providers:
                if not isinstance(item, dict):
                    continue
                name = str(item.get("provider") or "").strip()
                if not name:
                    continue
                status = str(item.get("status") or "unknown").strip().lower()
                providers[name] = provider_is_bad(status)
                provider_status[name] = status

        accounts: dict[int, bool] = {}
        account_meta: dict[int, tuple[str, str]] = {}
        raw_accounts = monitoring.get("accounts")
        if isinstance(raw_accounts, list):
            for item in raw_accounts:
                if not isinstance(item, dict):
                    continue
                raw_id = item.get("id")
                try:
                    account_id = int(raw_id)
                except (TypeError, ValueError):
                    continue
                hard_stop = item.get("hard_stop")
                reason = ""
                if isinstance(hard_stop, dict):
                    reason = str(hard_stop.get("reason") or "").strip()
                name = str(item.get("name") or f"Account {account_id}")
                accounts[account_id] = account_in_hard_stop(item)
                account_meta[account_id] = (name, reason)

        alerts: list[Alert] = []
        first_snapshot = self._providers is None or self._accounts is None
        if not first_snapshot:
            previous_providers = self._providers or {}
            for name, bad in providers.items():
                if not bad or previous_providers.get(name, False):
                    continue
                if provider_status.get(name) == "cooldown":
                    title = f"Provider {name} is in cooldown"
                    body = "New requests fail fast until the cooldown ends. Check Monitoring for details."
                else:
                    title = f"Provider {name} has an error"
                    body = "Requests to this provider may fail. Check Monitoring for details."
                alerts.append(_alert(f"provider:{name}", title, body))
            previous_accounts = self._accounts or {}
            for account_id, stopped in accounts.items():
                if not stopped or previous_accounts.get(account_id, False):
                    continue
                name, reason = account_meta.get(account_id, (f"Account {account_id}", ""))
                body = reason or "The daily or monthly token limit was reached. This account is skipped until the limit resets."
                alerts.append(
                    _alert(
                        f"account:{account_id}",
                        f"Account {name} reached a hard stop",
                        body,
                        "high",
                    )
                )
        self._providers = providers
        self._accounts = accounts
        return [] if self.muted else alerts

    def observe(
        self,
        gateway_state: str,
        monitoring: dict[str, Any] | None = None,
        *,
        expected_stop: bool = False,
    ) -> list[Alert]:
        """Observe gateway state and one monitoring snapshot together."""
        alerts = self.observe_gateway(gateway_state, expected_stop=expected_stop)
        alerts.extend(self.observe_monitoring(monitoring))
        return alerts
