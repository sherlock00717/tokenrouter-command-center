#!/usr/bin/python3
"""Native desktop window for TokenRouter Command Center.

Opens the local dashboard in a GTK 3 + WebKit2GTK window, with a
StatusNotifierItem tray icon and close-to-tray. The FastAPI server keeps
running on 127.0.0.1:4000, so the dashboard is still available in a normal
browser ("tokenrouter-ctl open").

This file runs with the system Python 3 because it only needs PyGObject
and the system WebKit2GTK 4.1 libraries, not the app's virtualenv.
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

APP_DIR = Path(__file__).resolve().parents[1]
CTL = APP_DIR / "scripts" / "tokenrouter-ctl"
APP_TITLE = "TokenRouter Command Center"
ICON_NAME = "tokenrouter-command-center"
BASE_URL = os.environ.get("TRCC_BASE_URL", "http://127.0.0.1:4000").rstrip("/")
APP_ID = "io.github.sherlock00717.tokenroutercommandcenter.Desktop"
POLL_SECONDS = 5
MONITORING_POLL_SECONDS = 15

sys.path.insert(0, str(Path(__file__).resolve().parent))
import trcc_logic as logic  # noqa: E402
import trcc_notify as notify_logic  # noqa: E402


def browser_fallback() -> int:
    """Open the dashboard in the default browser when no native window is possible."""
    env = dict(os.environ)
    env.pop("TRCC_NO_BROWSER", None)
    try:
        return subprocess.call([str(CTL), "open"], env=env)
    except Exception as exc:  # pragma: no cover - depends on the desktop
        sys.stderr.write(f"Could not open TokenRouter Command Center: {exc}\n")
        return 1


def request_login_url() -> str | None:
    """Ask tokenrouter-ctl to mint a one-time login URL for a healthy gateway."""
    env = dict(os.environ)
    env["TRCC_NO_BROWSER"] = "1"
    try:
        proc = subprocess.run(
            [str(CTL), "open"],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
    except Exception as exc:
        sys.stderr.write(f"Could not run tokenrouter-ctl: {exc}\n")
        return None
    if proc.returncode != 0:
        message = (proc.stderr or proc.stdout or "").strip()
        if message:
            sys.stderr.write(message + "\n")
        return None
    for line in reversed(proc.stdout.splitlines()):
        candidate = line.strip()
        if candidate.startswith("http://") or candidate.startswith("https://"):
            return candidate
    return None


def is_healthy(timeout: float = 2.0) -> bool:
    """Return True if GET /healthz reports the gateway is running."""
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(BASE_URL + "/healthz", timeout=timeout) as resp:
            body = resp.read(4096)
            return resp.status == 200 and logic.healthy_body_ok(body)
    except Exception:
        return False


def data_dir() -> Path:
    """Return the app data directory, matching the backend rules."""
    raw = os.environ.get("TRCC_HOME")
    if raw:
        return Path(raw).expanduser().resolve()
    return Path.home() / ".local" / "share" / "tokenrouter-command-center"


def read_gateway_key() -> str | None:
    """Read the gateway key for the read-only monitoring poll. Never log it."""
    try:
        key = (data_dir() / "gateway.key").read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return key or None


def fetch_monitoring(timeout: float = 3.0) -> dict | None:
    """Read GET /api/monitoring with the gateway key. Return None on any error."""
    key = read_gateway_key()
    if not key:
        return None
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        request = urllib.request.Request(
            BASE_URL + "/api/monitoring",
            headers={"Authorization": f"Bearer {key}", "Accept": "application/json"},
        )
        with opener.open(request, timeout=timeout) as resp:
            if resp.status != 200:
                return None
            data = json.loads(resp.read(2_000_000).decode("utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def _signal_adder():
    """Return a GLib signal handler helper that avoids deprecated GLib.unix_signal_add."""
    try:
        import gi
        gi.require_version("GLibUnix", "2.0")
        from gi.repository import GLib, GLibUnix

        return lambda signum, callback: GLibUnix.signal_add(
            GLib.PRIORITY_DEFAULT, signum, callback
        )
    except Exception:
        from gi.repository import GLib

        return lambda signum, callback: GLib.unix_signal_add(
            GLib.PRIORITY_DEFAULT, signum, callback
        )


def message_text(result) -> str:
    """Read the string sent by a WebKit script message handler."""
    try:
        if hasattr(result, "to_string"):
            return result.to_string() or ""
        js_value = result.get_js_value() if hasattr(result, "get_js_value") else result
        return js_value.to_string() or ""
    except Exception:
        return ""


def main() -> int:
    try:
        import gi

        gi.require_version("Gdk", "3.0")
        gi.require_version("Gtk", "3.0")
        gi.require_version("WebKit2", "4.1")
        from gi.repository import Gdk, Gio, GLib, Gtk, WebKit2

        # Match the installed desktop file so KDE and other Wayland panels
        # show the app icon and name on the taskbar instead of a generic one.
        GLib.set_prgname(ICON_NAME)
        Gdk.set_program_class(ICON_NAME)
        Gtk.Window.set_default_icon_name(ICON_NAME)
    except Exception as exc:
        sys.stderr.write(
            f"Native window is not available ({exc}); opening the browser instead.\n"
        )
        return browser_fallback()

    def open_external(uri: str) -> None:
        if not uri.lower().startswith(("http://", "https://", "mailto:")):
            return
        try:
            subprocess.Popen(
                ["xdg-open", uri],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        except Exception:
            pass

    class CommandCenterApp(Gtk.Application):
        def __init__(self) -> None:
            super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.FLAGS_NONE)
            self.window: Gtk.ApplicationWindow | None = None
            self.view: WebKit2.WebView | None = None
            self.tray = None
            self.tray_available = False
            self.state = "checking"
            self.page_mode = "none"  # none | loading | dashboard | error
            self.loading_dashboard = False
            self.error_page_loaded = False
            self.load_generation = 0
            self.poll_in_flight = False
            self.monitoring_in_flight = False
            self.notifications_muted = False
            self.expected_stop_until = 0.0
            self.notify = notify_logic.NotificationTracker()
            self.busy_actions: set[str] = set()
            self.quitting = False

        # -- lifecycle -------------------------------------------------------

        def do_startup(self) -> None:
            Gtk.Application.do_startup(self)
            add_signal = _signal_adder()
            add_signal(signal.SIGINT, self._on_term_signal)
            add_signal(signal.SIGTERM, self._on_term_signal)
            open_action = Gio.SimpleAction.new("open", None)
            open_action.connect("activate", lambda *_: self._on_notify_open())
            self.add_action(open_action)
            self._setup_tray()
            GLib.timeout_add_seconds(POLL_SECONDS, self._on_poll_timer)
            GLib.timeout_add_seconds(MONITORING_POLL_SECONDS, self._on_monitoring_timer)

        def do_shutdown(self) -> None:
            if self.tray is not None:
                try:
                    self.tray.unregister()
                except Exception:
                    pass
                self.tray = None
            Gtk.Application.do_shutdown(self)

        def do_activate(self) -> None:
            if self.window is None:
                self._build_window()
                assert self.window is not None
                self.window.show_all()
                self.window.present()
                self._refresh_health()
            else:
                self._show_window()

        # -- tray ------------------------------------------------------------

        def _setup_tray(self) -> None:
            try:
                import tray as tray_mod
            except Exception as exc:
                sys.stderr.write(f"Tray icon is not available ({exc}).\n")
                return
            try:
                connection = Gio.bus_get_sync(Gio.BusType.SESSION, None)
                if not tray_mod.tray_host_available(connection):
                    return
                tray = tray_mod.Tray(
                    connection,
                    self._on_tray_action,
                    self.state,
                    self.notifications_muted,
                )
                tray.register()
                self.tray = tray
                self.tray_available = True
            except Exception as exc:
                sys.stderr.write(f"Could not create the tray icon ({exc}).\n")
                self.tray = None
                self.tray_available = False

        def _on_tray_action(self, action: str) -> None:
            if action == "quit":
                self._quit()
            elif action == "open":
                self._show_window()
            elif action == "open_browser":
                self._open_in_browser()
            elif action == "toggle_notifications":
                self._toggle_notifications()
            elif action in ("start", "stop"):
                if action == "stop":
                    self.expected_stop_until = time.monotonic() + 20.0
                else:
                    self.expected_stop_until = 0.0
                self._run_ctl(action, self._after_ctl)

        def _toggle_notifications(self) -> None:
            self.notifications_muted = not self.notifications_muted
            self.notify.set_muted(self.notifications_muted)
            if self.tray is not None:
                try:
                    self.tray.set_notifications_muted(self.notifications_muted)
                except Exception:
                    pass

        def _on_notify_open(self) -> None:
            self._show_window()

        def _send_notifications(self, alerts: list[dict]) -> None:
            for alert in alerts:
                try:
                    note = Gio.Notification.new(str(alert.get("title") or APP_TITLE))
                    note.set_body(str(alert.get("body") or ""))
                    priority = Gio.NotificationPriority.HIGH
                    if alert.get("urgency") != "high":
                        priority = Gio.NotificationPriority.NORMAL
                    note.set_priority(priority)
                    try:
                        note.set_icon(Gio.ThemedIcon.new(ICON_NAME))
                    except Exception:
                        pass
                    note.set_default_action("app.open")
                    self.send_notification(str(alert.get("key") or "trcc-alert"), note)
                except Exception as exc:
                    sys.stderr.write(f"Could not send notification: {exc}\n")

        def _open_in_browser(self) -> None:
            try:
                subprocess.Popen(
                    [str(CTL), "open"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
            except Exception as exc:
                sys.stderr.write(f"Could not open the browser: {exc}\n")

        def _run_ctl(self, action: str, on_done=None) -> None:
            if action in self.busy_actions:
                return
            self.busy_actions.add(action)
            try:
                proc = subprocess.Popen(
                    [str(CTL), action],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
            except Exception as exc:
                self.busy_actions.discard(action)
                sys.stderr.write(f"Could not run tokenrouter-ctl {action}: {exc}\n")
                if on_done is not None:
                    on_done(False)
                return

            def watch(_pid, status):
                self.busy_actions.discard(action)
                ok = os.WIFEXITED(status) and os.WEXITSTATUS(status) == 0
                if on_done is not None:
                    on_done(ok)
                return False

            GLib.child_watch_add(GLib.PRIORITY_DEFAULT, proc.pid, watch)

        def _after_ctl(self, ok: bool) -> None:
            if not ok:
                self.expected_stop_until = 0.0
            self._refresh_health()

        # -- monitoring polling ----------------------------------------------

        def _on_monitoring_timer(self) -> bool:
            self._refresh_monitoring()
            return True

        def _refresh_monitoring(self) -> None:
            if self.monitoring_in_flight or self.state != "running":
                return
            self.monitoring_in_flight = True

            def work():
                data = fetch_monitoring()
                GLib.idle_add(self._apply_monitoring, data)

            threading.Thread(target=work, daemon=True).start()

        def _apply_monitoring(self, data) -> bool:
            self.monitoring_in_flight = False
            if not isinstance(data, dict) or self.state != "running":
                return False
            self._send_notifications(self.notify.observe_monitoring(data))
            return False

        # -- health polling --------------------------------------------------

        def _on_poll_timer(self) -> bool:
            self._refresh_health()
            return True

        def _refresh_health(self) -> None:
            if self.poll_in_flight:
                return
            self.poll_in_flight = True

            def work():
                ok = is_healthy()
                GLib.idle_add(self._apply_health, ok)

            threading.Thread(target=work, daemon=True).start()

        def _apply_health(self, ok: bool) -> bool:
            self.poll_in_flight = False
            was_running = self.state == "running"
            new_state = "running" if ok else "stopped"
            now = time.monotonic()
            expected_stop = False
            if new_state == "stopped" and now <= self.expected_stop_until:
                expected_stop = True
                self.expected_stop_until = 0.0
            elif new_state == "running" and now > self.expected_stop_until:
                self.expected_stop_until = 0.0
            self._send_notifications(
                self.notify.observe_gateway(new_state, expected_stop=expected_stop)
            )
            self.state = new_state
            if self.tray is not None:
                try:
                    self.tray.set_state(self.state)
                except Exception:
                    pass
            if ok and not was_running:
                self._refresh_monitoring()
            if self.window is None or not self.window.get_visible():
                return False
            if ok:
                if self.page_mode in ("none", "error", "loading") and not self.loading_dashboard:
                    self._load_dashboard()
            else:
                if self.page_mode == "error":
                    self._set_error_status(
                        "The gateway is still not running. The app checks again every 5 seconds.",
                        False,
                    )
                elif self.page_mode in ("none", "dashboard", "loading"):
                    self._show_error_page()
            return False

        # -- window and page -------------------------------------------------

        def _build_window(self) -> None:
            window = Gtk.ApplicationWindow(application=self)
            window.set_title(APP_TITLE)
            window.set_default_size(1360, 860)
            try:
                window.set_icon_name(ICON_NAME)
            except Exception:
                pass

            view = WebKit2.WebView()
            view.connect("decide-policy", self._on_decide_policy)
            view.connect("create", self._on_create)
            view.connect("load-failed", self._on_load_failed)
            view.connect("load-changed", self._on_load_changed)
            try:
                view.register_script_message_handler("trcc")
                view.connect("script-message-received::trcc", self._on_script_message)
            except Exception:
                pass

            window.connect("delete-event", self._on_delete_event)
            window.add(view)
            self.window = window
            self.view = view

        def _show_window(self) -> None:
            if self.window is None:
                self._build_window()
                assert self.window is not None
                self.window.show_all()
                self.window.present()
                self._refresh_health()
                return
            self.window.show_all()
            self.window.present()
            if self.page_mode in ("error", "loading"):
                if self.state == "running" and not self.loading_dashboard:
                    self._load_dashboard()
                else:
                    self._refresh_health()
            elif self.state == "stopped":
                self._show_error_page()
            elif self.state == "checking":
                self._refresh_health()

        def _on_delete_event(self, _widget, _event) -> bool:
            if logic.close_action(self.tray_available, self.quitting) == "hide":
                if self.window is not None:
                    self.window.hide()
                return True
            return False

        def _load_dashboard(self) -> None:
            if self.view is None or self.loading_dashboard:
                return
            self.loading_dashboard = True
            self.page_mode = "loading"
            self.load_generation += 1
            generation = self.load_generation

            def work():
                url = request_login_url()
                GLib.idle_add(self._finish_load_dashboard, generation, url)

            threading.Thread(target=work, daemon=True).start()

        def _finish_load_dashboard(self, generation: int, url: str | None) -> bool:
            if generation != self.load_generation:
                return False
            self.loading_dashboard = False
            if url and self.view is not None:
                self.page_mode = "dashboard"
                self.view.load_uri(url)
            else:
                self._show_error_page()
            return False

        def _show_error_page(self) -> None:
            if self.view is None:
                return
            if self.page_mode == "error" and self.error_page_loaded:
                return
            self.load_generation += 1
            self.loading_dashboard = False
            self.page_mode = "error"
            self.error_page_loaded = False
            self.view.load_html(logic.error_page_html(), BASE_URL + "/")

        def _run_js(self, script: str) -> None:
            if self.view is None:
                return
            try:
                if hasattr(self.view, "evaluate_javascript"):
                    self.view.evaluate_javascript(script, -1, None, None, None, None, None)
                else:
                    self.view.run_javascript(script, None, None, None)
            except Exception:
                pass

        def _set_error_status(self, text: str, busy: bool) -> None:
            if self.page_mode != "error":
                return
            script = (
                "window.trccStatus && window.trccStatus(%s, %s);"
                % (json.dumps(text), "true" if busy else "false")
            )
            self._run_js(script)

        def _on_load_failed(self, _view, _event, _uri, _error) -> bool:
            if self.page_mode != "error":
                self._show_error_page()
            return True

        def _on_load_changed(self, _view, event) -> None:
            if event == WebKit2.LoadEvent.FINISHED and self.page_mode == "error":
                self.error_page_loaded = True

        def _on_script_message(self, _view, result) -> None:
            message = message_text(result)
            if message == "start":
                self._set_error_status("Starting the gateway...", True)
                self._run_ctl("start", self._after_error_start)
            elif message == "retry":
                self._set_error_status("Checking again...", True)
                self._refresh_health()

        def _after_error_start(self, ok: bool) -> None:
            if ok:
                self._set_error_status("Starting the gateway...", True)
            else:
                self._set_error_status(
                    "The gateway did not start. Check the service logs.", False
                )
            self._refresh_health()

        # -- navigation ------------------------------------------------------

        def _on_decide_policy(self, _view, decision, decision_type) -> bool:
            if decision_type != WebKit2.PolicyDecisionType.NAVIGATION_ACTION:
                return False
            uri = decision.get_navigation_action().get_request().get_uri() or ""
            if uri and not uri.startswith(BASE_URL) and not uri.startswith("about:"):
                open_external(uri)
                decision.ignore()
                return True
            return False

        def _on_create(self, _view, navigation_action):
            uri = navigation_action.get_request().get_uri() or ""
            if uri and not uri.startswith(BASE_URL) and not uri.startswith("about:"):
                open_external(uri)
            return None

        # -- shutdown --------------------------------------------------------

        def _on_term_signal(self) -> bool:
            self._quit()
            return True

        def _quit(self) -> None:
            self.quitting = True
            self.quit()

    app = CommandCenterApp()
    try:
        return int(app.run([]))
    except Exception as exc:  # pragma: no cover - depends on the desktop
        sys.stderr.write(f"Native window failed ({exc}); opening the browser instead.\n")
        return browser_fallback()


if __name__ == "__main__":
    raise SystemExit(main())
