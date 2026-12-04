# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS: recent notifications and Do Not Disturb, a view of zeta-clipboard
(opened by "zeta-dnd history" and by the bell in the bar).

The notifications come from mako over D-Bus (fr.emersion.Mako: the ones still
on screen, or hidden by Do Not Disturb, and the history), asked
asynchronously: the panel appears at once and fills in a moment later.
Each reading is merged into the saved history (system/notifications.py), so
the list survives a restart of mako; the rows are grouped by app.
"Clear" dismisses the ones on screen and empties the saved history (mako
has no command to empty its own: see system/notifications.py).
"""
import time

import gi
gi.require_version("Gtk", "4.0")
from gi.repository import Gio, GLib, Gtk, Pango  # noqa: E402

from i18n import tr  # noqa: E402
from system import notifications as N  # noqa: E402
from system import spawn  # noqa: E402

CSS = """
list.notif-list { background: none; }
list.notif-list > row { border-radius: 12px; padding: 10px 12px; margin-bottom: 6px;
                        background: @surface_2; }
list.notif-list > row.notif-group { background: none; padding: 8px 4px 2px 4px; margin-bottom: 2px; }
.notif-app { font-size: 11px; color: @ink_dim; font-weight: 500; }
.notif-count { font-size: 10px; color: @ink_dim; background: @hover; border-radius: 999px;
               padding: 0 7px; }
.notif-time { font-size: 10.5px; color: @ink_dim; }
.notif-summary { font-size: 13px; font-weight: 500; }
.notif-body { font-size: 12px; color: @ink_2; }
.notif-head { font-size: 14px; font-weight: 600; }
"""


class MakoReader:
    """Asks mako, asynchronously, for its notifications: the ones on screen
    (or hidden by Do Not Disturb), the history, its process id and its
    modes. Never starts mako (NO_AUTO_START). Shared by the panel and
    Settings > Notifications."""

    def __init__(self):
        self.bus = None

    def call(self, method, params, reply_type, callback, iface=N.MAKO_IFACE, path=N.MAKO_PATH,
             name=N.BUS_NAME):
        if self.bus is None:
            try:
                self.bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
            except GLib.Error:
                callback(None)
                return

        def finished(bus, result):
            try:
                callback(bus.call_finish(result).unpack())
            except GLib.Error:
                callback(None)
        self.bus.call(name, path, iface, method, params,
                      GLib.VariantType.new(reply_type) if reply_type else None,
                      Gio.DBusCallFlags.NO_AUTO_START, 2000, None, finished)

    def read(self, done):
        """done(items, pid): every notification mako knows (each id once)."""
        state = {"pending": 3, "pid": 0, "items": []}

        def one_done():
            state["pending"] -= 1
            if state["pending"] > 0:
                return
            seen, items = set(), []
            for n in state["items"]:
                ident = N._id(n)
                if ident not in seen:
                    seen.add(ident)
                    items.append(n)
            done(items, state["pid"])

        def got_pid(reply):
            state["pid"] = reply[0] if reply else 0
            one_done()

        def got_list(reply):
            if reply:
                state["items"].extend(reply[0])
            one_done()

        self.call("GetConnectionUnixProcessID", GLib.Variant("(s)", (N.BUS_NAME,)), "(u)",
                  got_pid, iface="org.freedesktop.DBus", path="/org/freedesktop/DBus",
                  name="org.freedesktop.DBus")
        self.call("ListNotifications", None, "(aa{sv})", got_list)
        self.call("ListHistory", None, "(aa{sv})", got_list)

    def read_history(self, done):
        """done(entries, newest id, pid): mako's notifications (minus the
        cleared ones) merged into the saved history, which is written back."""
        def merged(items, pid):
            newest = max((N._id(n) for n in items), default=0)
            entries = N.merge_history(N.load_history(), N.not_cleared(items, pid), pid, time.time())
            try:
                N.save_history(entries)
            except OSError:
                pass
            done(entries, newest, pid)
        self.read(merged)


def _when(stamp):
    """Short time of an entry: the hour today, the date before."""
    if not stamp:
        return ""
    t = time.localtime(stamp)
    if time.strftime("%Y%m%d", t) == time.strftime("%Y%m%d"):
        return time.strftime("%H:%M", t)
    return time.strftime("%x", t)


class NotificationView(Gtk.Box):
    def __init__(self):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.reader = MakoReader()
        self.mako_pid = 0
        self.newest = 0

        head = Gtk.Box(spacing=8)
        head.append(Gtk.Label(label=tr("Notifications"), css_classes=["notif-head"],
                              hexpand=True, xalign=0))
        head.append(Gtk.Label(label=tr("Do Not Disturb"), css_classes=["zeta-small"]))
        self.dnd = Gtk.Switch(valign=Gtk.Align.CENTER,
                              tooltip_text=tr("Hide notifications. Critical ones still appear."))
        self.dnd_handler = self.dnd.connect("notify::active", self._dnd_switched)
        head.append(self.dnd)
        self.append(head)

        self.list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=["notif-list"])
        scroll = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER,
                                    child=self.list, propagate_natural_height=True,
                                    max_content_height=520)
        empty = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, vexpand=True,
                        valign=Gtk.Align.CENTER, margin_top=24, margin_bottom=24)
        empty.append(Gtk.Image(icon_name="zeta-bell", pixel_size=36, opacity=0.6))
        empty.append(Gtk.Label(label=tr("No notifications"), css_classes=["zeta-dim"]))
        self.stack = Gtk.Stack(vhomogeneous=False)
        self.stack.add_named(scroll, "list")
        self.stack.add_named(empty, "empty")
        self.append(self.stack)

        foot = Gtk.Box(spacing=8)
        foot.append(Gtk.Label(label=tr("Notifications hidden by Do Not Disturb appear here."),
                              css_classes=["zeta-dim", "zeta-small"], hexpand=True, xalign=0,
                              wrap=True))
        self.clear = Gtk.Button(label=tr("Clear"), css_classes=["zeta-flat", "zeta-small"],
                                valign=Gtk.Align.CENTER)
        self.clear.connect("clicked", lambda *_: self.clear_all())
        foot.append(self.clear)
        self.append(foot)

    # --- D-Bus ---
    def prepare(self):
        # the saved history at once, mako's newer ones a moment later
        self.fill(N.load_history())
        self.reader.read_history(self._got_history)
        self.reader.call("ListModes", None, "(as)", self._got_modes)

    def focus(self):
        self.clear.grab_focus()

    def _got_history(self, entries, newest, pid):
        self.mako_pid, self.newest = pid, newest
        self.fill(entries)

    def _got_modes(self, reply):
        on = bool(reply) and N.DND_MODE in reply[0]
        with self.dnd.handler_block(self.dnd_handler):
            self.dnd.set_active(on)

    def fill(self, entries):
        self.list.remove_all()
        for app, group in N.group_by_app(entries[:N.HISTORY_LIMIT]):
            head = Gtk.Box(spacing=6)
            head.append(Gtk.Label(label=N.plain(app) or tr("Other"), xalign=0,
                                  css_classes=["notif-app"], ellipsize=Pango.EllipsizeMode.END))
            if len(group) > 1:
                head.append(Gtk.Label(label=str(len(group)), css_classes=["notif-count"],
                                      valign=Gtk.Align.CENTER))
            row = Gtk.ListBoxRow(child=head, activatable=False, css_classes=["notif-group"])
            self.list.append(row)
            for e in group:
                self.list.append(self._entry_box(e))
        has = bool(entries)
        self.clear.set_sensitive(has)
        self.stack.set_visible_child_name("list" if has else "empty")

    @staticmethod
    def _entry_box(e):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
        top = Gtk.Box(spacing=8)
        if e["summary"]:
            top.append(Gtk.Label(label=e["summary"], xalign=0, wrap=True, hexpand=True,
                                 css_classes=["notif-summary"],
                                 wrap_mode=Pango.WrapMode.WORD_CHAR, max_width_chars=34))
        else:
            top.append(Gtk.Box(hexpand=True))
        when = _when(e["time"])
        if when:
            top.append(Gtk.Label(label=when, css_classes=["notif-time"], valign=Gtk.Align.START))
        box.append(top)
        if e["body"]:
            box.append(Gtk.Label(label=e["body"], xalign=0, wrap=True, lines=4,
                                 ellipsize=Pango.EllipsizeMode.END, css_classes=["notif-body"],
                                 wrap_mode=Pango.WrapMode.WORD_CHAR, max_width_chars=40))
        return box

    # --- actions ---
    def clear_all(self):
        if self.mako_pid:
            N.mark_cleared(self.mako_pid, self.newest)
        try:
            N.save_history([])
        except OSError:
            pass
        self.reader.call("DismissNotifications",
                         GLib.Variant("(a{sv})", ({"all": GLib.Variant("b", True),
                                                   "history": GLib.Variant("b", False)},)),
                         None, lambda _r: None)
        self.fill([])

    def _dnd_switched(self, sw, _param):
        spawn(["zeta-dnd", "on" if sw.get_active() else "off"])
