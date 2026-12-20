# SPDX-License-Identifier: GPL-3.0-or-later
"""Settings > Keyboard & Mouse > ZETA's shortcuts.

One row per action of system/shortcuts.py (talk with ZETA, ZETA mode, look at
an area...): a click asks for the new keys, which are checked against every
shortcut Hyprland has; a changed row can go back to its default. The change
applies at once (hyprctl eval) and stays after logging in again
(zeta_shortcuts.lua, run at the end of hyprland.lua).
"""
import os

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gtk  # noqa: E402

from i18n import tr  # noqa: E402
from system import shortcuts  # noqa: E402
from ui.page_tools import bg, hypr_eval  # noqa: E402

GTK_MODS = (("SUPER", Gdk.ModifierType.SUPER_MASK), ("CTRL", Gdk.ModifierType.CONTROL_MASK),
            ("ALT", Gdk.ModifierType.ALT_MASK), ("SHIFT", Gdk.ModifierType.SHIFT_MASK))
# keys that keep their usual job in the dialog when pressed alone
DIALOG_KEYS = ("Escape", "Tab", "ISO_Left_Tab", "Return", "KP_Enter")
HYPRLAND_LUA = os.path.expanduser("~/.config/hypr/hyprland.lua")


VOID_SYMBOL = 0xFFFFFF     # GDK_KEY_VoidSymbol: Gdk.keyval_from_name's answer to a name it lacks


def key_value(name):
    """The GDK keyval of a key as Hyprland writes it ("SPACE", "J", "RETURN").
    GDK names are case-sensitive ("space", "Return") and an unknown one
    gives VoidSymbol, not 0: the label read «Shift+Super+0xffffff»."""
    for n in dict.fromkeys((name, name.lower(), name.capitalize())):
        k = Gdk.keyval_from_name(n)
        if k and k != VOID_SYMBOL:
            return Gdk.keyval_to_lower(k)
    return 0


def label(keys):
    """The keys as GTK shows them in this language ("Shift+Super+J")."""
    p = shortcuts.parse(keys)
    keyval = key_value(p[1]) if p else 0
    if not keyval:
        return keys
    mask = Gdk.ModifierType(0)
    for name, bit in GTK_MODS:
        if name in p[0]:
            mask |= bit
    return Gtk.accelerator_get_label(keyval, mask)


def taken():
    """Shortcuts bound now; from the configuration file outside a session."""
    now = shortcuts.bound_now()
    if now is not None:
        return now
    try:
        with open(HYPRLAND_LUA, encoding="utf-8") as f:
            return shortcuts.bound_in_text(f.read())
    except OSError:
        return []


class ShortcutsGroup(Adw.PreferencesGroup):
    def __init__(self):
        super().__init__(title=tr("ZETA's shortcuts"),
                         description=tr("Click a shortcut to choose other keys."))
        self.overrides = shortcuts.load()
        self.rows = {}
        self.restore = Gtk.Button(label=tr("Restore"), valign=Gtk.Align.CENTER, css_classes=["flat"],
                                  tooltip_text=tr("Restore ZETA's shortcuts"))
        self.restore.connect("clicked", lambda *_: self._apply({}))
        self.set_header_suffix(self.restore)
        for action in shortcuts.ACTIONS:
            row = Adw.ActionRow(title=shortcuts.title(action.id), activatable=True)
            if action.id == "talk":
                row.set_subtitle(tr("The Copilot key and the assistant key of some keyboards "
                                    "talk with ZETA too."))
            keys = Gtk.Label(css_classes=["dim-label"])
            reset = Gtk.Button(icon_name="edit-undo-symbolic", valign=Gtk.Align.CENTER,
                               css_classes=["flat"], tooltip_text=tr("Back to the default keys"))
            reset.connect("clicked", lambda _b, a=action: self._apply(
                shortcuts.changed(self.overrides, a.id, a.keys)))
            row.add_suffix(keys)
            row.add_suffix(reset)
            row.connect("activated", lambda _r, a=action: self._ask(a))
            self.add(row)
            self.rows[action.id] = (keys, reset)
        self._show()

    def _show(self):
        now = shortcuts.effective(self.overrides)
        for aid, (keys, reset) in self.rows.items():
            keys.set_label(label(now[aid]))
            reset.set_visible(aid in self.overrides)
        self.restore.set_visible(bool(self.overrides))

    def _apply(self, overrides):
        before, self.overrides = self.overrides, overrides
        try:
            shortcuts.save(overrides)
        except (OSError, ValueError) as e:
            print("zeta-settings: shortcuts not saved: %s" % e)
            self.overrides = before
            return
        code = shortcuts.live_code(before, overrides)
        if code:
            hypr_eval(code)
        self._show()

    def _ask(self, action):
        CaptureDialog(action, self.overrides, self._apply).present(self)


class CaptureDialog(Adw.AlertDialog):
    """Waits for the new keys of one action. While it is open, the
    compositor's own shortcuts are paused for the Settings window (keyboard
    shortcuts inhibitor), so a key already in use reaches the check instead
    of running its action."""

    def __init__(self, action, overrides, on_save):
        super().__init__(heading=shortcuts.title(action.id), body=tr("Press the new keys. Esc cancels."))
        self.action, self.overrides, self.on_save = action, overrides, on_save
        self.keys = ""
        self.bound = None
        self.surface = None
        self.shown = Gtk.Label(label=label(shortcuts.effective(overrides)[action.id]),
                               css_classes=["title-2"])
        self.note = Gtk.Label(wrap=True, justify=Gtk.Justification.CENTER, css_classes=["dim-label"])
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.append(self.shown)
        box.append(self.note)
        self.set_extra_child(box)
        self.add_response("cancel", tr("Cancel"))
        self.add_response("save", tr("Save"))
        self.set_response_appearance("save", Adw.ResponseAppearance.SUGGESTED)
        self.set_response_enabled("save", False)
        self.set_default_response("save")
        self.set_close_response("cancel")
        keys = Gtk.EventControllerKey(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", self._pressed)
        self.add_controller(keys)
        self.connect("map", self._map)
        self.connect("closed", self._closed)
        self.connect("response", self._response)
        bg(taken, self._got_bound)

    def _got_bound(self, bound):
        self.bound = bound if isinstance(bound, list) else []
        if self.keys:
            self._check()

    def _map(self, *_a):
        surface = self.get_root().get_surface() if self.get_root() else None
        if isinstance(surface, Gdk.Toplevel):
            surface.inhibit_system_shortcuts(None)
            self.surface = surface

    def _closed(self, *_a):
        if self.surface is not None:
            self.surface.restore_system_shortcuts()
            self.surface = None

    def _pressed(self, controller, keyval, keycode, state):
        name = Gdk.keyval_name(keyval) or ""
        mods = {m for m, bit in GTK_MODS if state & bit}
        if shortcuts.is_modifier(name) or (name in DIALOG_KEYS and not mods - {"SHIFT"}):
            return False
        # the key without Shift and the other levels: what Hyprland matches
        ok, base, *_rest = controller.get_widget().get_display().translate_key(keycode, 0, 0)
        if ok and base:
            name = Gdk.keyval_name(base) or name
        parsed = shortcuts.parse(shortcuts.canonical(mods, name)) if name else None
        if parsed is None:
            self.keys = ""
            self.note.set_label(tr("These keys cannot be used."))
            self.set_response_enabled("save", False)
            return True
        self.keys = shortcuts.canonical(*parsed)
        self.shown.set_label(label(self.keys))
        self._check()
        return True

    def _check(self):
        if self.bound is None:
            self.note.set_label("")
            self.set_response_enabled("save", False)
            return
        why = shortcuts.problem(self.action.id, self.keys, self.overrides, self.bound)
        self.note.set_label(why)
        unchanged = shortcuts.same(self.keys, shortcuts.effective(self.overrides)[self.action.id])
        self.set_response_enabled("save", not why and not unchanged)

    def _response(self, _d, response):
        if response == "save" and self.keys:
            self.on_save(shortcuts.changed(self.overrides, self.action.id, self.keys))
