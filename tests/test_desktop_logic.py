"""Tests for the desktop app's pure helper module (no GTK, no D-Bus)."""
from __future__ import annotations

import importlib.util
from pathlib import Path

LOGIC_PATH = Path(__file__).resolve().parents[1] / "desktop" / "trcc_logic.py"
spec = importlib.util.spec_from_file_location("trcc_logic", LOGIC_PATH)
logic = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(logic)


def test_state_label_for_known_states():
    assert logic.state_label("running") == "Gateway: Running"
    assert logic.state_label("stopped") == "Gateway: Stopped"
    assert logic.state_label("checking") == "Gateway: Checking..."
    assert logic.state_label("other") == "Gateway: Unknown"


def test_menu_when_running():
    items = {item["id"]: item for item in logic.build_menu("running")}
    assert items[logic.MENU_START]["enabled"] is False
    assert items[logic.MENU_STOP]["enabled"] is True
    assert items[logic.MENU_STATE]["label"] == "Gateway: Running"
    assert items[logic.MENU_STATE]["enabled"] is False
    assert items[logic.MENU_QUIT]["enabled"] is True
    assert items[logic.MENU_SEP_TOP]["type"] == logic.TYPE_SEPARATOR


def test_menu_when_stopped_or_checking():
    for state in ("stopped", "checking"):
        items = {item["id"]: item for item in logic.build_menu(state)}
        assert items[logic.MENU_START]["enabled"] is True
        assert items[logic.MENU_STOP]["enabled"] is False
        assert items[logic.MENU_STATE]["label"] == logic.state_label(state)


def test_menu_actions_cover_quick_actions():
    actions = set(logic.ACTION_BY_MENU_ID.values())
    assert actions == {"open", "start", "stop", "open_browser", "toggle_notifications", "quit"}
    ids = {item["id"] for item in logic.build_menu("running")}
    assert set(logic.ACTION_BY_MENU_ID) <= ids


def test_menu_mute_toggle_reflects_muted_state():
    items = {item["id"]: item for item in logic.build_menu("running", notifications_muted=False)}
    assert items[logic.MENU_MUTE]["label"] == "Mute notifications"
    assert items[logic.MENU_MUTE]["checked"] is False
    items = {item["id"]: item for item in logic.build_menu("running", notifications_muted=True)}
    assert items[logic.MENU_MUTE]["checked"] is True


def test_healthy_body_ok():
    assert logic.healthy_body_ok(b'{"status":"ok","service":"tokenrouter-command-center"}') is True
    assert logic.healthy_body_ok(b'{"status":"degraded"}') is False
    assert logic.healthy_body_ok(b"not json") is False
    assert logic.healthy_body_ok(b"[]") is False


def test_close_action():
    assert logic.close_action(True, False) == "hide"
    assert logic.close_action(True, True) == "close"
    assert logic.close_action(False, False) == "close"


def test_error_page_html_has_buttons_and_bridge():
    page = logic.error_page_html()
    assert 'id="start"' in page
    assert "Start gateway" in page
    assert 'id="retry"' in page
    assert "Try again" in page
    assert "messageHandlers.trcc.postMessage" in page
    assert 'trccSend("start")' in page
    assert 'trccSend("retry")' in page
    assert "http://127.0.0.1:4000" in page
    assert "every 5 seconds" in page
