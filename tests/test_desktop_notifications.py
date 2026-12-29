"""Tests for the desktop notification event logic (no GTK, no D-Bus)."""
from __future__ import annotations

import importlib.util
from pathlib import Path

LOGIC_PATH = Path(__file__).resolve().parents[1] / "desktop" / "trcc_notify.py"
spec = importlib.util.spec_from_file_location("trcc_notify", LOGIC_PATH)
notify = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(notify)


def _monitoring(providers=None, accounts=None):
    return {
        "providers": providers if providers is not None else [],
        "accounts": accounts if accounts is not None else [],
    }


def _provider(name="TokenRouter", status="available"):
    return {"provider": name, "status": status, "last_error": None}


def _account(account_id=1, name="Main", active=False, reason=None):
    return {
        "id": account_id,
        "name": name,
        "hard_stop": {"active": active, "reason": reason, "resets_at": None},
    }


def test_first_snapshot_is_baseline_and_does_not_alert():
    tracker = notify.NotificationTracker()
    data = _monitoring(
        [_provider("TokenRouter", "cooldown")],
        [_account(1, "Main", True, "Daily limit reached")],
    )
    assert tracker.observe_monitoring(data) == []
    assert tracker.observe_monitoring(data) == []
    assert tracker.observe_gateway("stopped") == []


def test_provider_alert_on_entering_cooldown_or_error_once():
    tracker = notify.NotificationTracker()
    tracker.observe_monitoring(_monitoring([_provider()]))
    alerts = tracker.observe_monitoring(_monitoring([_provider(status="cooldown")]))
    assert len(alerts) == 1
    assert alerts[0]["key"] == "provider:TokenRouter"
    assert "cooldown" in alerts[0]["title"].lower()
    assert alerts[0]["body"]

    # Same bad status does not notify again; cooldown -> error is not a new entry.
    assert tracker.observe_monitoring(_monitoring([_provider(status="cooldown")])) == []
    assert tracker.observe_monitoring(_monitoring([_provider(status="error")])) == []

    # Recovery resets it; a later error is a new event.
    assert tracker.observe_monitoring(_monitoring([_provider(status="available")])) == []
    alerts = tracker.observe_monitoring(_monitoring([_provider(status="error")]))
    assert len(alerts) == 1
    assert alerts[0]["key"] == "provider:TokenRouter"
    assert "error" in alerts[0]["title"].lower()


def test_provider_degraded_does_not_alert():
    tracker = notify.NotificationTracker()
    tracker.observe_monitoring(_monitoring([_provider()]))
    assert tracker.observe_monitoring(_monitoring([_provider(status="degraded")])) == []


def test_account_alert_on_entering_hard_stop_once():
    tracker = notify.NotificationTracker()
    tracker.observe_monitoring(_monitoring([], [_account()]))
    alerts = tracker.observe_monitoring(
        _monitoring([], [_account(1, "Main", True, "Daily token limit reached (100/100).")])
    )
    assert len(alerts) == 1
    alert = alerts[0]
    assert alert["key"] == "account:1"
    assert "Main" in alert["title"]
    assert "Daily token limit reached" in alert["body"]
    assert alert["urgency"] == "high"

    assert tracker.observe_monitoring(_monitoring([], [_account(1, "Main", True)])) == []
    assert tracker.observe_monitoring(_monitoring([], [_account(1, "Main", False)])) == []
    alerts = tracker.observe_monitoring(_monitoring([], [_account(1, "Main", True)]))
    assert len(alerts) == 1


def test_gateway_stop_alert_and_expected_stop_suppression():
    tracker = notify.NotificationTracker()
    assert tracker.observe_gateway("checking") == []
    assert tracker.observe_gateway("stopped") == []
    assert tracker.observe_gateway("running") == []

    alerts = tracker.observe_gateway("stopped")
    assert len(alerts) == 1
    assert alerts[0]["key"] == "gateway-stopped"
    assert alerts[0]["urgency"] == "high"
    assert tracker.observe_gateway("stopped") == []

    assert tracker.observe_gateway("running") == []
    assert tracker.observe_gateway("stopped", expected_stop=True) == []
    assert tracker.observe_gateway("running") == []
    assert len(tracker.observe_gateway("stopped")) == 1


def test_mute_suppresses_new_alerts_but_keeps_state_in_sync():
    tracker = notify.NotificationTracker()
    tracker.observe_monitoring(_monitoring([_provider()], [_account()]))
    tracker.observe_gateway("running")
    tracker.set_muted(True)

    # These events happen while muted; they must not replay after unmuting.
    assert tracker.observe_monitoring(_monitoring([_provider(status="cooldown")], [_account(1, "Main", True)])) == []
    assert tracker.observe_gateway("stopped") == []
    tracker.set_muted(False)

    assert tracker.observe_gateway("stopped") == []  # still stopped; no replay
    tracker.observe_gateway("running")
    alerts = tracker.observe_gateway("stopped")
    assert len(alerts) == 1
    assert tracker.observe_monitoring(_monitoring([_provider(status="error")], [_account(1, "Main", False)])) == []
    alerts = tracker.observe_monitoring(_monitoring([_provider(status="available")], [_account(1, "Main", True)]))
    assert len(alerts) == 1


def test_observe_combines_gateway_and_monitoring_events():
    tracker = notify.NotificationTracker()
    tracker.observe("running", _monitoring([_provider()], [_account()]))
    alerts = tracker.observe(
        "stopped",
        _monitoring([_provider(status="error")], [_account(1, "Main", True, "Monthly limit reached")]),
    )
    keys = {alert["key"] for alert in alerts}
    assert keys == {"gateway-stopped", "provider:TokenRouter", "account:1"}


def test_invalid_monitoring_is_ignored():
    tracker = notify.NotificationTracker()
    assert tracker.observe_monitoring(None) == []
    assert tracker.observe_monitoring({}) == []
    assert tracker.observe_monitoring({"providers": "bad", "accounts": [None, {"id": "x"}]}) == []
