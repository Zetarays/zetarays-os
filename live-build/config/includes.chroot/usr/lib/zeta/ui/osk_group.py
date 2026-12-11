# SPDX-License-Identifier: GPL-3.0-or-later
"""Settings › Accessibility › Typing: the on-screen keyboard switch
(system/osk.py; the change is applied by `zeta-osk set`).

The texts are pure functions (tested without GTK); GTK is imported only
when the group is built.
"""
from i18n import tr
from system import osk


def subtitle(found, available):
    if not available:
        return tr("Not installed")
    if found["touch"]:
        return tr("Appears by itself on this touch screen when no keyboard is connected. "
                  "The keyboard button in the bar shows or hides it.")
    return tr("A keyboard at the bottom of the screen, to type with the mouse or a touch screen. "
              "The keyboard button in the bar shows or hides it.")


def group():
    import gi
    gi.require_version("Adw", "1")
    from gi.repository import Adw
    from ui.page_tools import spawn

    found = osk.detect()
    available = osk.installed()
    g = Adw.PreferencesGroup(title=tr("Typing"))
    row = Adw.SwitchRow(title=tr("On-screen keyboard"), subtitle=subtitle(found, available),
                        active=available and osk.switch_state(osk.load_config()["mode"], found))
    row.set_sensitive(available)

    def changed(r, _p):
        spawn("zeta-osk", "set", osk.mode_for_switch(r.get_active(), found))
    row.connect("notify::active", changed)
    g.add(row)
    return g
