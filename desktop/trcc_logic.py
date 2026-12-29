"""Pure helpers for the desktop app (no GTK, no D-Bus imports).

Kept free of gi imports so tests can import this module with any Python.
"""
from __future__ import annotations

import json

TITLE = "TokenRouter Command Center"
TYPE_STANDARD = "standard"
TYPE_SEPARATOR = "separator"

MENU_ROOT = 0
MENU_OPEN = 1
MENU_START = 2
MENU_STOP = 3
MENU_BROWSER = 4
MENU_SEP_TOP = 5
MENU_STATE = 6
MENU_SEP_BOTTOM = 7
MENU_QUIT = 8
MENU_MUTE = 9

ACTION_BY_MENU_ID = {
    MENU_OPEN: "open",
    MENU_START: "start",
    MENU_STOP: "stop",
    MENU_BROWSER: "open_browser",
    MENU_QUIT: "quit",
    MENU_MUTE: "toggle_notifications",
}


def state_label(state: str) -> str:
    """Return the menu/tooltip text for the gateway state."""
    return {
        "running": "Gateway: Running",
        "stopped": "Gateway: Stopped",
        "checking": "Gateway: Checking...",
    }.get(state, "Gateway: Unknown")


def tooltip_for(state: str) -> tuple[str, str]:
    """Return the tray tooltip title and description."""
    return TITLE, state_label(state)


def build_menu(state: str, notifications_muted: bool = False) -> list[dict]:
    """Return the tray menu items for the gateway state and notification mute."""
    running = state == "running"
    return [
        {"id": MENU_OPEN, "label": "Open", "enabled": True, "type": TYPE_STANDARD},
        {"id": MENU_START, "label": "Start gateway", "enabled": not running, "type": TYPE_STANDARD},
        {"id": MENU_STOP, "label": "Stop gateway", "enabled": running, "type": TYPE_STANDARD},
        {"id": MENU_BROWSER, "label": "Open in browser", "enabled": True, "type": TYPE_STANDARD},
        {"id": MENU_SEP_TOP, "label": "", "enabled": False, "type": TYPE_SEPARATOR},
        {"id": MENU_MUTE, "label": "Mute notifications", "enabled": True, "type": TYPE_STANDARD, "checked": bool(notifications_muted)},
        {"id": MENU_STATE, "label": state_label(state), "enabled": False, "type": TYPE_STANDARD},
        {"id": MENU_SEP_BOTTOM, "label": "", "enabled": False, "type": TYPE_SEPARATOR},
        {"id": MENU_QUIT, "label": "Quit", "enabled": True, "type": TYPE_STANDARD},
    ]


def close_action(tray_available: bool, quitting: bool) -> str:
    """Return "hide" to close to tray, or "close" to quit the app."""
    if tray_available and not quitting:
        return "hide"
    return "close"


def healthy_body_ok(body: bytes) -> bool:
    """Return True if a /healthz response body reports status ok."""
    try:
        data = json.loads(body.decode("utf-8"))
    except Exception:
        return False
    return isinstance(data, dict) and data.get("status") == "ok"


def error_page_html() -> str:
    """Return the local error page shown when the gateway is unreachable."""
    return """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>TokenRouter Command Center - Gateway not running</title>
<style>
  * { box-sizing: border-box; }
  html, body { height: 100%; margin: 0; }
  body {
    display: flex; align-items: center; justify-content: center;
    background: radial-gradient(1200px 600px at 20% -10%, rgba(34, 211, 238, 0.12), transparent 60%),
                radial-gradient(900px 500px at 100% 110%, rgba(139, 92, 246, 0.12), transparent 60%),
                #05080f;
    color: #e2e8f0;
    font-family: Inter, -apple-system, "Segoe UI", Roboto, sans-serif;
  }
  main {
    width: min(560px, calc(100% - 48px));
    padding: 36px 40px;
    background: rgba(13, 20, 34, 0.85);
    border: 1px solid #1e293b;
    border-radius: 18px;
    box-shadow: 0 24px 60px rgba(0, 0, 0, 0.45);
  }
  .dot {
    display: inline-block; width: 10px; height: 10px; border-radius: 50%;
    background: #f43f5e; margin-right: 10px; box-shadow: 0 0 12px rgba(244, 63, 94, 0.7);
  }
  h1 { font-size: 22px; margin: 0 0 12px; letter-spacing: -0.01em; }
  p { margin: 0 0 10px; color: #94a3b8; line-height: 1.55; font-size: 14px; }
  code {
    font-family: "JetBrains Mono", ui-monospace, monospace; font-size: 13px;
    color: #67e8f9; background: rgba(34, 211, 238, 0.08);
    padding: 2px 6px; border-radius: 6px;
  }
  .actions { display: flex; gap: 12px; margin-top: 24px; flex-wrap: wrap; }
  button {
    font: inherit; font-size: 14px; font-weight: 600; cursor: pointer;
    border-radius: 10px; padding: 10px 18px; border: 1px solid transparent;
  }
  button:disabled { opacity: 0.55; cursor: default; }
  #start { background: #22d3ee; color: #041016; }
  #start:hover:not(:disabled) { background: #67e8f9; }
  #retry { background: transparent; color: #e2e8f0; border-color: #334155; }
  #retry:hover:not(:disabled) { background: rgba(148, 163, 184, 0.1); }
  #status { margin-top: 18px; min-height: 20px; font-size: 13px; color: #cbd5e1; }
</style>
</head>
<body>
<main>
  <h1><span class="dot"></span>Gateway is not running</h1>
  <p>The desktop app could not reach the local gateway at <code>http://127.0.0.1:4000</code>.</p>
  <p>Start the gateway here, or try again. The app checks again every 5 seconds.</p>
  <div class="actions">
    <button id="start" type="button">Start gateway</button>
    <button id="retry" type="button">Try again</button>
  </div>
  <div id="status" role="status"></div>
</main>
<script>
function trccStatus(text, busy) {
  var status = document.getElementById("status");
  if (status) status.textContent = text || "";
  var start = document.getElementById("start");
  if (start) start.disabled = !!busy;
  var retry = document.getElementById("retry");
  if (retry) retry.disabled = false;
}
function trccSend(message) {
  try { window.webkit.messageHandlers.trcc.postMessage(message); } catch (e) {}
}
document.getElementById("start").addEventListener("click", function () {
  trccStatus("Starting the gateway...", true);
  trccSend("start");
});
document.getElementById("retry").addEventListener("click", function () {
  trccStatus("Checking again...", true);
  trccSend("retry");
});
</script>
</body>
</html>
"""
