#!/usr/bin/python3
"""StatusNotifierItem tray icon over D-Bus for TokenRouter Command Center.

Uses only Gio/GLib from PyGObject (no Gtk.StatusIcon, which does not show
on Wayland/Hyprland). The item implements org.kde.StatusNotifierItem and
com.canonical.dbusmenu directly on the session bus.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import gi
gi.require_version("Gio", "2.0")
gi.require_version("GLib", "2.0")
from gi.repository import Gio, GLib

sys.path.insert(0, str(Path(__file__).resolve().parent))
import trcc_logic as logic  # noqa: E402

WATCHER_NAME = "org.kde.StatusNotifierWatcher"
WATCHER_PATH = "/StatusNotifierWatcher"
WATCHER_IFACE = "org.kde.StatusNotifierWatcher"
SNI_IFACE = "org.kde.StatusNotifierItem"
MENU_IFACE = "com.canonical.dbusmenu"
SNI_PATH = "/StatusNotifierItem"
MENU_PATH = "/MenuBar"
ICON_NAME = "tokenrouter-command-center"

SNI_XML = """
<node>
  <interface name="org.kde.StatusNotifierItem">
    <method name="ContextMenu">
      <arg name="x" type="i" direction="in"/>
      <arg name="y" type="i" direction="in"/>
    </method>
    <method name="Activate">
      <arg name="x" type="i" direction="in"/>
      <arg name="y" type="i" direction="in"/>
    </method>
    <method name="SecondaryActivate">
      <arg name="x" type="i" direction="in"/>
      <arg name="y" type="i" direction="in"/>
    </method>
    <method name="Scroll">
      <arg name="delta" type="i" direction="in"/>
      <arg name="orientation" type="s" direction="in"/>
    </method>
    <signal name="NewTitle"/>
    <signal name="NewIcon"/>
    <signal name="NewAttentionIcon"/>
    <signal name="NewOverlayIcon"/>
    <signal name="NewToolTip"/>
    <signal name="NewStatus">
      <arg name="status" type="s"/>
    </signal>
    <property name="Category" type="s" access="read"/>
    <property name="Id" type="s" access="read"/>
    <property name="Title" type="s" access="read"/>
    <property name="Status" type="s" access="read"/>
    <property name="WindowId" type="i" access="read"/>
    <property name="IconThemePath" type="s" access="read"/>
    <property name="Menu" type="o" access="read"/>
    <property name="ItemIsMenu" type="b" access="read"/>
    <property name="IconName" type="s" access="read"/>
    <property name="IconPixmap" type="a(iiay)" access="read"/>
    <property name="OverlayIconName" type="s" access="read"/>
    <property name="OverlayIconPixmap" type="a(iiay)" access="read"/>
    <property name="AttentionIconName" type="s" access="read"/>
    <property name="AttentionIconPixmap" type="a(iiay)" access="read"/>
    <property name="AttentionMovieName" type="s" access="read"/>
    <property name="ToolTip" type="(sa(iiay)ss)" access="read"/>
  </interface>
</node>
"""

MENU_XML = """
<node>
  <interface name="com.canonical.dbusmenu">
    <property name="Version" type="u" access="read"/>
    <property name="TextDirection" type="s" access="read"/>
    <property name="Status" type="s" access="read"/>
    <property name="IconThemePath" type="as" access="read"/>
    <method name="GetLayout">
      <arg name="parentId" type="i" direction="in"/>
      <arg name="recursionDepth" type="i" direction="in"/>
      <arg name="propertyNames" type="as" direction="in"/>
      <arg name="revision" type="u" direction="out"/>
      <arg name="layout" type="(ia{sv}av)" direction="out"/>
    </method>
    <method name="GetGroupProperties">
      <arg name="ids" type="ai" direction="in"/>
      <arg name="propertyNames" type="as" direction="in"/>
      <arg name="properties" type="a(ia{sv})" direction="out"/>
    </method>
    <method name="GetProperty">
      <arg name="id" type="i" direction="in"/>
      <arg name="name" type="s" direction="in"/>
      <arg name="value" type="v" direction="out"/>
    </method>
    <method name="Event">
      <arg name="id" type="i" direction="in"/>
      <arg name="eventId" type="s" direction="in"/>
      <arg name="data" type="v" direction="in"/>
      <arg name="timestamp" type="u" direction="in"/>
    </method>
    <method name="EventGroup">
      <arg name="events" type="a(isvu)" direction="in"/>
      <arg name="idErrors" type="ai" direction="out"/>
    </method>
    <method name="AboutToShow">
      <arg name="id" type="i" direction="in"/>
      <arg name="needUpdate" type="b" direction="out"/>
    </method>
    <method name="AboutToShowGroup">
      <arg name="ids" type="ai" direction="in"/>
      <arg name="updatesNeeded" type="ai" direction="out"/>
      <arg name="idErrors" type="ai" direction="out"/>
    </method>
    <signal name="ItemsPropertiesUpdated">
      <arg name="updatedProps" type="a(ia{sv})"/>
      <arg name="removedProps" type="a(ias)"/>
    </signal>
    <signal name="LayoutUpdated">
      <arg name="revision" type="u"/>
      <arg name="parent" type="i"/>
    </signal>
    <signal name="ItemActivationRequested">
      <arg name="id" type="i"/>
      <arg name="timestamp" type="u"/>
    </signal>
  </interface>
</node>
"""


def tray_host_available(connection=None) -> bool:
    """Return True if a StatusNotifierWatcher has a registered host."""
    try:
        conn = connection or Gio.bus_get_sync(Gio.BusType.SESSION, None)
        res = conn.call_sync(
            "org.freedesktop.DBus",
            "/org/freedesktop/DBus",
            "org.freedesktop.DBus",
            "NameHasOwner",
            GLib.Variant("(s)", (WATCHER_NAME,)),
            GLib.VariantType.new("(b)"),
            Gio.DBusCallFlags.NONE,
            1000,
            None,
        )
        if not res.unpack()[0]:
            return False
        res = conn.call_sync(
            WATCHER_NAME,
            WATCHER_PATH,
            "org.freedesktop.DBus.Properties",
            "Get",
            GLib.Variant("(ss)", (WATCHER_IFACE, "IsStatusNotifierHostRegistered")),
            GLib.VariantType.new("(v)"),
            Gio.DBusCallFlags.NONE,
            1000,
            None,
        )
        return bool(res.unpack()[0])
    except Exception:
        return False


def load_icon_pixmaps(size: int = 64) -> list:
    """Load the app icon as ARGB32 network-order pixmaps for SNI hosts."""
    candidates = [
        Path.home() / ".local/share/icons/hicolor/256x256/apps/tokenrouter-command-center.png",
        Path.home() / ".local/share/icons/hicolor/scalable/apps/tokenrouter-command-center.svg",
        Path(__file__).resolve().parents[1] / "packaging" / "tokenrouter-command-center-256.png",
    ]
    try:
        gi.require_version("GdkPixbuf", "2.0")
        from gi.repository import GdkPixbuf
    except Exception:
        return []
    for path in candidates:
        if not path.is_file():
            continue
        try:
            if path.suffix.lower() == ".svg":
                pb = GdkPixbuf.Pixbuf.new_from_file_at_scale(str(path), size, size, True)
            else:
                pb = GdkPixbuf.Pixbuf.new_from_file(str(path))
                pb = pb.scale_simple(size, size, GdkPixbuf.InterpType.BILINEAR)
            if pb is None:
                continue
            if pb.get_n_channels() != 4 or not pb.get_has_alpha():
                pb = pb.add_alpha(False, 0, 0, 0)
            w, h = pb.get_width(), pb.get_height()
            stride = pb.get_rowstride()
            pixels = pb.get_pixels()
            data = bytearray()
            for y in range(h):
                row = pixels[y * stride : y * stride + w * 4]
                for x in range(0, len(row), 4):
                    data.extend((row[x + 3], row[x], row[x + 1], row[x + 2]))
            return [(w, h, bytes(data))]
        except Exception:
            continue
    return []


class Tray:
    """Owns the StatusNotifierItem object and its D-Bus menu."""

    def __init__(
        self,
        connection,
        on_action,
        state: str = "checking",
        notifications_muted: bool = False,
    ) -> None:
        self.connection = connection
        self.on_action = on_action
        self.state = state
        self.notifications_muted = bool(notifications_muted)
        self.bus_name = f"org.kde.StatusNotifierItem-{os.getpid()}-1"
        self.revision = 1
        self.menu_items = logic.build_menu(state, self.notifications_muted)
        self.icon_pixmaps = load_icon_pixmaps()
        self._sni_iface = Gio.DBusNodeInfo.new_for_xml(SNI_XML).interfaces[0]
        self._menu_iface = Gio.DBusNodeInfo.new_for_xml(MENU_XML).interfaces[0]
        self._sni_reg = None
        self._menu_reg = None
        self._registered = False

    def register(self) -> None:
        reply = self._own_name()
        if reply not in (1, 4):
            raise RuntimeError("could not own tray bus name")
        self._sni_reg = self.connection.register_object(
            SNI_PATH,
            self._sni_iface,
            self._sni_method_call,
            self._sni_get_property,
            None,
        )
        self._menu_reg = self.connection.register_object(
            MENU_PATH,
            self._menu_iface,
            self._menu_method_call,
            self._menu_get_property,
            None,
        )
        self.connection.call_sync(
            WATCHER_NAME,
            WATCHER_PATH,
            WATCHER_IFACE,
            "RegisterStatusNotifierItem",
            GLib.Variant("(s)", (self.bus_name,)),
            None,
            Gio.DBusCallFlags.NONE,
            2000,
            None,
        )
        self._registered = True

    def _own_name(self) -> int:
        return self.connection.call_sync(
            "org.freedesktop.DBus",
            "/org/freedesktop/DBus",
            "org.freedesktop.DBus",
            "RequestName",
            GLib.Variant("(s" + "u)", (self.bus_name, 0)),
            GLib.VariantType.new("(u)"),
            Gio.DBusCallFlags.NONE,
            2000,
            None,
        ).unpack()[0]

    def unregister(self) -> None:
        for reg in (self._sni_reg, self._menu_reg):
            if reg is not None:
                try:
                    self.connection.unregister_object(reg)
                except Exception:
                    pass
        self._sni_reg = None
        self._menu_reg = None
        self._registered = False

    def set_state(self, state: str) -> None:
        if state == self.state:
            return
        self.state = state
        self.menu_items = logic.build_menu(state, self.notifications_muted)
        self.revision += 1
        title, description = logic.tooltip_for(state)
        tooltip = GLib.Variant("(sa(iiay)ss)", (ICON_NAME, self.icon_pixmaps, title, description))
        try:
            self._emit_props_changed({"ToolTip": tooltip})
            self._emit_sni_signal("NewToolTip")
            self._emit_menu_signal("LayoutUpdated", GLib.Variant("(ui)", (self.revision, 0)))
        except Exception:
            pass

    def _emit_sni_signal(self, name: str, params=None) -> None:
        self.connection.emit_signal(None, SNI_PATH, SNI_IFACE, name, params)

    def _emit_menu_signal(self, name: str, params=None) -> None:
        self.connection.emit_signal(None, MENU_PATH, MENU_IFACE, name, params)

    def _emit_props_changed(self, changed: dict) -> None:
        self.connection.emit_signal(
            None,
            SNI_PATH,
            "org.freedesktop.DBus.Properties",
            "PropertiesChanged",
            GLib.Variant("(sa{sv}as)", (SNI_IFACE, changed, [])),
        )

    def _sni_get_property(self, _conn, _sender, _path, _iface, name):
        if name == "Category":
            return GLib.Variant("s", "ApplicationStatus")
        if name == "Id":
            return GLib.Variant("s", "tokenrouter-command-center")
        if name == "Title":
            return GLib.Variant("s", logic.TITLE)
        if name == "Status":
            return GLib.Variant("s", "Active")
        if name == "WindowId":
            return GLib.Variant("i", 0)
        if name == "IconThemePath":
            return GLib.Variant("s", "")
        if name == "Menu":
            return GLib.Variant("o", MENU_PATH)
        if name == "ItemIsMenu":
            return GLib.Variant("b", False)
        if name == "IconName":
            return GLib.Variant("s", ICON_NAME)
        if name == "IconPixmap":
            return GLib.Variant("a(iiay)", self.icon_pixmaps)
        if name in ("OverlayIconName", "AttentionIconName", "AttentionMovieName"):
            return GLib.Variant("s", "")
        if name in ("OverlayIconPixmap", "AttentionIconPixmap"):
            return GLib.Variant("a(iiay)", [])
        if name == "ToolTip":
            title, description = logic.tooltip_for(self.state)
            return GLib.Variant(
                "(sa(iiay)ss)",
                (ICON_NAME, self.icon_pixmaps, title, description),
            )
        return None

    def _sni_method_call(self, _conn, _sender, _path, _iface, method, _params, invocation):
        if method == "Activate":
            GLib.idle_add(self._dispatch_action, "open")
        elif method == "SecondaryActivate":
            GLib.idle_add(self._dispatch_action, "open_browser")
        invocation.return_value(None)

    def _dispatch_action(self, action: str) -> bool:
        try:
            self.on_action(action)
        except Exception as exc:
            sys.stderr.write(f"Tray action failed ({action}): {exc}\n")
        return False

    def _find_item(self, item_id: int):
        for item in self.menu_items:
            if item["id"] == item_id:
                return item
        return None

    def set_notifications_muted(self, muted: bool) -> None:
        muted = bool(muted)
        if muted == self.notifications_muted:
            return
        self.notifications_muted = muted
        self.menu_items = logic.build_menu(self.state, self.notifications_muted)
        self.revision += 1
        try:
            self._emit_menu_signal("LayoutUpdated", GLib.Variant("(ui)", (self.revision, 0)))
        except Exception:
            pass

    @staticmethod
    def _item_props(item: dict) -> dict:
        props = {
            "label": GLib.Variant("s", item.get("label", "")),
            "enabled": GLib.Variant("b", bool(item.get("enabled", True))),
            "visible": GLib.Variant("b", bool(item.get("visible", True))),
            "type": GLib.Variant("s", item.get("type", logic.TYPE_STANDARD)),
        }
        if "checked" in item:
            props["toggle-type"] = GLib.Variant("s", "checkmark")
            props["toggle-state"] = GLib.Variant("i", 1 if item["checked"] else 0)
        return props

    def _layout(self, item_id: int, depth: int):
        if item_id == logic.MENU_ROOT:
            props = {"children-display": GLib.Variant("s", "submenu")}
            children = []
            if depth != 0:
                child_depth = -1 if depth < 0 else depth - 1
                for item in self.menu_items:
                    children.append(
                        GLib.Variant("(ia{sv}av)", self._layout(item["id"], child_depth))
                    )
            return (logic.MENU_ROOT, props, children)
        item = self._find_item(item_id)
        if item is None:
            return None
        return (item["id"], self._item_props(item), [])

    def _menu_get_property(self, _conn, _sender, _path, _iface, name):
        if name == "Version":
            return GLib.Variant("u", 3)
        if name == "TextDirection":
            return GLib.Variant("s", "ltr")
        if name == "Status":
            return GLib.Variant("s", "normal")
        if name == "IconThemePath":
            return GLib.Variant("as", [])
        return None

    def _menu_method_call(self, _conn, _sender, _path, _iface, method, params, invocation):
        args = params.unpack()
        if method == "GetLayout":
            parent_id, depth, _names = args
            layout = self._layout(int(parent_id), int(depth))
            if layout is None:
                invocation.return_dbus_error(MENU_IFACE + ".Error", "Unknown menu item")
                return
            invocation.return_value(
                GLib.Variant("(u(ia{sv}av))", (self.revision, layout))
            )
        elif method == "GetGroupProperties":
            ids, _names = args
            if ids:
                wanted = [int(i) for i in ids]
            else:
                wanted = [logic.MENU_ROOT] + [i["id"] for i in self.menu_items]
            out = []
            for item_id in wanted:
                if item_id == logic.MENU_ROOT:
                    props = {"children-display": GLib.Variant("s", "submenu")}
                else:
                    item = self._find_item(item_id)
                    if item is None:
                        continue
                    props = self._item_props(item)
                out.append((item_id, props))
            invocation.return_value(GLib.Variant("(a(ia{sv}))", (out,)))
        elif method == "GetProperty":
            item_id, prop_name = int(args[0]), str(args[1])
            value = None
            if item_id == logic.MENU_ROOT:
                if prop_name == "children-display":
                    value = GLib.Variant("s", "submenu")
            else:
                item = self._find_item(item_id)
                if item is not None:
                    value = self._item_props(item).get(prop_name)
            if value is None:
                invocation.return_dbus_error(MENU_IFACE + ".Error", "Unknown property")
                return
            invocation.return_value(GLib.Variant("(v)", (value,)))
        elif method == "Event":
            item_id, event_id = int(args[0]), str(args[1])
            if event_id == "clicked":
                action = logic.ACTION_BY_MENU_ID.get(item_id)
                if action:
                    GLib.idle_add(self._dispatch_action, action)
            invocation.return_value(None)
        elif method == "EventGroup":
            invocation.return_value(GLib.Variant("(ai)", ([],)))
        elif method == "AboutToShow":
            invocation.return_value(GLib.Variant("(b)", (False,)))
        elif method == "AboutToShowGroup":
            invocation.return_value(GLib.Variant("(aiai)", ([], [])))
        else:
            invocation.return_dbus_error(MENU_IFACE + ".Error", "Unknown method")
