# SPDX-License-Identifier: GPL-3.0-or-later
"""Small helpers shared by the newer Settings pages (Keyboard & Mouse,
Date & Time, Accessibility, Storage, Backup, Users, Firewall, ZETA WATCH…).

They stay light on purpose: a page imports this module, not the larger
settings_pages module with the network and audio code.
"""
import os
import subprocess
import threading

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
# Adw is imported where it is used: the screenshot tool (capture_ui) uses
# bg() from here and does not need libadwaita loaded.
from gi.repository import Gio, GLib, Gtk  # noqa: E402

from i18n import tr  # noqa: E402
# the one way to run a /usr/libexec/zeta-* helper (through pkexec), for every page
from system.root_helper import call as pkexec_helper  # noqa: E402,F401
from system import appearance_value  # noqa: E402,F401  (pages import it from here)


def bg(work, done=None, pass_errors=True):
    """Run work() in a thread, then done(result) in the UI thread.

    The one helper for every Settings page and the screenshot tool. When
    work() raises: with pass_errors, done receives the exception (the page
    shows it); without, the error is printed and done is not called (for
    callers that only know how to handle a normal result)."""
    def runner():
        try:
            res = work()
        except Exception as e:  # noqa: BLE001 - reported to the page, never lost
            if not pass_errors:
                import traceback
                traceback.print_exc()
                return
            res = e
        if done:
            GLib.idle_add(lambda: (done(res), False)[1])
    threading.Thread(target=runner, daemon=True).start()


def whole_text_factory():
    """A list item factory for an Adw.ComboRow of strings that shows each
    string whole, on one line. The default one ellipsizes at about 20
    characters: the Italian mode name and the edition size were cut off; a
    wrapped label lost its second line in the row (FX-UI, 19 Dec)."""
    factory = Gtk.SignalListItemFactory()
    factory.connect("setup", lambda _f, item: item.set_child(Gtk.Label(xalign=0)))
    factory.connect("bind", lambda _f, item: item.get_child().set_label(item.get_item().get_string()))
    return factory


def bar_progress(bar):
    """progress(text, fraction) for a download running in a thread: shows it
    on the Gtk.ProgressBar (fraction None: the bar pulses)."""
    def progress(text, fraction):
        def ui():
            bar.set_text(text[:60])
            if fraction is not None:
                bar.set_fraction(fraction)
            else:
                bar.pulse()
            return False
        GLib.idle_add(ui)
    return progress


def toast(widget, text):
    root = widget.get_root()
    if hasattr(root, "toast"):
        root.toast(text)


def spawn(*cmd):
    """Start a program detached from Settings; False when it is missing.
    The program is reaped when it exits, so a closed window never stays
    behind as a zombie process while Settings is open."""
    from system import spawn_reaped
    return spawn_reaped(list(cmd), stdin=subprocess.DEVNULL) is not None


def run_quiet(cmd, timeout=30):
    """Run a command and wait (call it in a thread); True on success."""
    try:
        return subprocess.run(cmd, capture_output=True, timeout=timeout).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def helper_result(res):
    """pkexec_helper's (ok, outcome) as bg() hands it to done(): an
    exception raised by the work becomes (False, {"error": text})."""
    return res if isinstance(res, tuple) else (False, {"error": str(res)})


_BUSY = {}


def set_busy(key, text=None):
    """Work that goes on after Settings closes, told before the window
    closes (zeta-settings): text while it runs, None once it ended."""
    if text:
        _BUSY[key] = text
    else:
        _BUSY.pop(key, None)


def busy_texts():
    return list(_BUSY.values())


def full_value(row):
    """A ComboRow that shows its value in full. libadwaita lets the value
    shrink to «Sem…» when the row also has a long subtitle or a button after
    it (Settings › AI › Voice, seen 9 Dec): the value labels stop ellipsizing,
    the subtitle wraps instead. Again after each choice, the label can be new."""
    from gi.repository import Pango

    def apply(*_a):
        stack = [row]
        while stack:
            w = stack.pop()
            if isinstance(w, Gtk.Popover):
                continue                        # the list of choices: unchanged
            if isinstance(w, Gtk.Label) and not (w.has_css_class("title") or w.has_css_class("subtitle")):
                w.set_ellipsize(Pango.EllipsizeMode.NONE)
            child = w.get_first_child()
            while child is not None:
                stack.append(child)
                child = child.get_next_sibling()
        return False
    # the value label is made when the row is shown, and again after a choice
    row.connect("map", lambda *_a: GLib.idle_add(apply))
    row.connect("notify::selected", lambda *_a: GLib.idle_add(apply))
    return row


def scale_row(title, subtitle, lo, hi, step, value, on_change, marks=()):
    """An Adw.ActionRow with a slider; on_change(value) runs when it moves."""
    from gi.repository import Adw
    row = Adw.ActionRow(title=title, subtitle=subtitle)
    scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, lo, hi, step)
    scale.set_value(value)
    scale.set_draw_value(False)
    scale.set_hexpand(True)
    scale.set_size_request(220, -1)
    scale.set_valign(Gtk.Align.CENTER)
    for v, label in marks:
        scale.add_mark(v, Gtk.PositionType.BOTTOM, label)
    scale.connect("value-changed", lambda s: on_change(s.get_value()))
    row.add_suffix(scale)
    row.scale = scale
    return row


def confirm(widget, heading, body, ok_label, on_ok, destructive=False):
    from gi.repository import Adw
    dlg = Adw.AlertDialog(heading=heading, body=body)
    dlg.add_response("cancel", tr("Cancel"))
    dlg.add_response("ok", ok_label)
    dlg.set_response_appearance("ok", Adw.ResponseAppearance.DESTRUCTIVE if destructive
                                else Adw.ResponseAppearance.SUGGESTED)
    dlg.set_default_response("cancel" if destructive else "ok")
    dlg.set_close_response("cancel")
    dlg.connect("response", lambda _d, resp: on_ok() if resp == "ok" else None)
    dlg.present(widget.get_root())


def gsettings(schema):
    """Gio.Settings for a schema, or None when it is not installed."""
    source = Gio.SettingsSchemaSource.get_default()
    if source is None or source.lookup(schema, True) is None:
        return None
    return Gio.Settings.new(schema)


def size_text(n):
    return GLib.format_size(max(0, int(n or 0)))


def lua_literal(value):
    """A Lua literal for plain values: booleans, numbers, short identifier-like
    strings and tables of them. Anything else is refused: the generated
    files are run by the compositor."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return ("%.3f" % value).rstrip("0").rstrip(".") if value != int(value) else "%.1f" % value
    if isinstance(value, str):
        if not all(c.isalnum() or c in "_:,.-" for c in value) or len(value) > 64:
            raise ValueError("unsafe Lua string: %r" % value)
        return '"%s"' % value
    if isinstance(value, dict):
        parts = []
        for k, v in value.items():
            if not (isinstance(k, str) and k.replace("_", "a").isalnum() and not k[0].isdigit()):
                raise ValueError("unsafe Lua key: %r" % k)
            parts.append("%s = %s" % (k, lua_literal(v)))
        return "{ " + ", ".join(parts) + " }"
    raise ValueError("unsupported Lua value: %r" % (value,))


def hypr_eval(code):
    """Run Lua inside the running Hyprland (no effect outside a session)."""
    if not os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"):
        return
    spawn("hyprctl", "eval", code)
