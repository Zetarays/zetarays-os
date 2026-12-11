# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS: Settings > Power & Battery > «Keep the battery at 80%» (5.0).

A switch in the Battery group, visible only when the laptop lets the system
stop the charge (system/battery_limit.py). The change goes through
/usr/libexec/zeta-battery-limit (pkexec, `set 80` or `set off`; an
administrator's password, like the other system settings) and is applied
again at every boot.
"""
import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw  # noqa: E402

from i18n import tr  # noqa: E402
from system import battery_limit as B  # noqa: E402
from ui.page_tools import bg, pkexec_helper, toast  # noqa: E402


def set_limit(on):
    """Through the helper (in a thread). (ok, error text or None)."""
    ok, outcome = pkexec_helper(B.HELPER, "set", str(B.LIMIT) if on else "off", timeout=120)
    if outcome is None:
        return False, None
    return ok, None if ok else (outcome.get("error") or tr("Not changed."))


class BatteryLimitRow:
    """Holds the switch row (self.row). Adw.SwitchRow is a final type in
    libadwaita: it cannot be subclassed (GType registration fails), so the
    row is built here and the page adds self.row."""

    def __init__(self):
        self.row = Adw.SwitchRow(
            title=tr("Keep the battery at {n}%").format(n=B.LIMIT),
            subtitle=tr("Charging stops at {n}%: the battery lasts more years. Turn it off before "
                        "a trip to charge it fully.").format(n=B.LIMIT),
            visible=False)
        self._updating = False
        self.row.connect("notify::active", self._changed)

    def refresh(self):
        """Read in a thread; hidden when the hardware has no threshold."""
        bg(lambda: (B.supported(), B.is_limited()), self._show)

    def _show(self, result):
        supported, limited = result if isinstance(result, tuple) else (False, False)
        self.row.set_visible(bool(supported))
        if supported and not self.row.get_sensitive():
            return                                  # a change is still running
        self._updating = True
        self.row.set_active(bool(limited))
        self._updating = False

    def _changed(self, _row, _p):
        if self._updating:
            return
        on = self.row.get_active()
        self.row.set_sensitive(False)

        def done(res):
            self.row.set_sensitive(True)
            ok, error = res if isinstance(res, tuple) else (False, str(res))
            if ok:
                toast(self.row, tr("Charging stops at {n}%.").format(n=B.LIMIT) if on
                      else tr("The battery charges to 100% again."))
            elif error:
                toast(self.row, error)
            self.refresh()
        bg(lambda: set_limit(on), done)
