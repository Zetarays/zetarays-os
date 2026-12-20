# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS Settings > Recovery (6.0).

  Reinstall ZETA RAYS keeping my files
      Check (SHA256SUMS and the size of this release's image, nothing else
      is sent), then Download and prepare: /usr/libexec/zeta-reinstall-image
      (pkexec) downloads, checks and makes the next start open the reinstall
      tool (system/recovery_image.py). When an image is ready: Restart now,
      or Remove it. The lite image unless «Include the AI models» is on.
  From a USB stick
      what to do when ZETA RAYS does not start at all.

On the live system the page opens the repair tool itself (zeta-reinstall
in a terminal; the live session's sudo needs no password).
"""
import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk  # noqa: E402

from i18n import fmt_number, tr  # noqa: E402
from system import power, recovery_image, snapshots  # noqa: E402
from system.release import version  # noqa: E402
from ui.page_tools import bg, confirm, helper_result, pkexec_helper, spawn, toast  # noqa: E402

HELPER = "/usr/libexec/zeta-reinstall-image"
PREPARE_TIMEOUT = 8 * 3600


def gb(n):
    return tr("{size} GB").format(size=fmt_number((n or 0) / 1024 ** 3, 1))


class RecoveryPage(Adw.PreferencesPage):
    def __init__(self):
        super().__init__()
        if snapshots.is_live():
            self._live_group()
            return
        self.found = None
        g = Adw.PreferencesGroup(
            title=tr("Reinstall ZETA RAYS keeping my files"),
            description=tr("A fresh copy of the system files of ZETA RAYS {version}. Your files, "
                           "accounts, Wi-Fi, settings and protected folders stay. Programs you "
                           "installed yourself are listed, to install them again.")
            .format(version=version()))
        self.full = Adw.SwitchRow(title=tr("Include the AI models"),
                                  subtitle=tr("A bigger download. Without them, the models you have stay."))
        g.add(self.full)
        self.row = Adw.ActionRow(title=tr("Installation image"))
        self.progress = Gtk.ProgressBar(valign=Gtk.Align.CENTER, visible=False, width_request=120)
        self.button = Gtk.Button(valign=Gtk.Align.CENTER)
        self.button.connect("clicked", lambda *_: self._on_button())
        self.remove = Gtk.Button(label=tr("Remove"), valign=Gtk.Align.CENTER, visible=False)
        self.remove.connect("clicked", lambda *_: self._cancel())
        for w in (self.progress, self.remove, self.button):
            self.row.add_suffix(w)
        g.add(self.row)
        self.add(g)
        self.full.connect("notify::active", lambda *_: self._show_state())

        usb = Adw.PreferencesGroup(title=tr("From a USB stick"))
        usb.add(Adw.ActionRow(
            title=tr("When ZETA RAYS does not start"),
            subtitle=tr("Start the computer from a ZETA RAYS USB stick and choose «Repair an installed "
                        "ZETA RAYS»: reinstall keeping your files, go back to a restore point or "
                        "repair the boot loader.")))
        self.add(usb)
        self._show_state()

    # ------------------------------------------------------------ the live system
    def _live_group(self):
        g = Adw.PreferencesGroup(title=tr("Repair an installed ZETA RAYS"))
        row = Adw.ActionRow(title=tr("Repair tool"),
                            subtitle=tr("Reinstall a ZETA RAYS on this computer keeping its files, go "
                                        "back to a restore point or repair its boot loader."))
        b = Gtk.Button(label=tr("Open"), valign=Gtk.Align.CENTER, css_classes=["suggested-action"])
        b.connect("clicked", lambda *_: spawn("foot", "-e", "sudo", "zeta-reinstall"))
        row.add_suffix(b)
        g.add(row)
        self.add(g)

    # ------------------------------------------------------------ states
    def _show_state(self):
        ready = recovery_image.staged()
        self.progress.set_visible(False)
        self.remove.set_visible(bool(ready))
        self.full.set_sensitive(not ready)
        self.button.set_sensitive(True)
        self.button.remove_css_class("suggested-action")
        if ready:
            self.row.set_subtitle(tr("Ready: {name}, {size}. At the next restart the reinstall tool "
                                     "opens and asks before changing anything.")
                                  .format(name=ready["name"], size=gb(ready["size"])))
            self.button.set_label(tr("Restart Now"))
            self.button.add_css_class("suggested-action")
        elif self.found and self.found["full"] == self.full.get_active():
            self.row.set_subtitle(tr("{name}, {size}").format(name=self.found["name"], size=gb(self.found["size"])))
            self.button.set_label(tr("Download and Prepare…"))
            self.button.add_css_class("suggested-action")
        else:
            self.found = None
            self.row.set_subtitle(tr("Check which image is available for this computer."))
            self.button.set_label(tr("Check"))

    def _on_button(self):
        if recovery_image.staged():
            confirm(self, tr("Restart now?"), tr("The reinstall tool opens and shows what it will do. "
                                                 "Nothing changes until you confirm there."),
                    tr("Restart"), power.reboot)
        elif self.found:
            self._ask_prepare()
        else:
            self._check()

    def _check(self):
        full = self.full.get_active()
        self.button.set_sensitive(False)
        self.row.set_subtitle(tr("Checking…"))

        def done(result):
            if isinstance(result, Exception):
                self.found = None
                self._show_state()
                if isinstance(result, recovery_image.Unsigned):
                    self.row.set_subtitle(tr("The list of images is not signed by ZETA RAYS: nothing "
                                             "was downloaded."))
                else:
                    self.row.set_subtitle(tr("No image could be found: check the internet connection "
                                             "and try again."))
                return
            self.found = dict(result, full=full)
            self._show_state()
        bg(lambda: recovery_image.check(lite=not full), done)

    def _ask_prepare(self):
        body = tr("{size} are downloaded from download.zetarays.org and checked. At the next restart "
                  "the reinstall tool opens: it shows what it will do and changes nothing until you "
                  "type the name of the computer. Keep the computer plugged in.").format(
                      size=gb(self.found["size"]))
        confirm(self, tr("Prepare the reinstall?"), body, tr("Download"), self._prepare)

    def _prepare(self):
        self.button.set_sensitive(False)
        self.full.set_sensitive(False)
        self.progress.set_fraction(0)
        self.progress.set_visible(True)
        self.row.set_subtitle(tr("Downloading…"))
        args = ["prepare"] + (["--full"] if self.found["full"] else [])

        def line(data):
            try:
                fraction = float(data["progress"])
            except (KeyError, TypeError, ValueError):
                return                     # not a progress line: the reading goes on
            GLib.idle_add(lambda: (self.progress.set_fraction(fraction), False)[1])

        def done(result):
            ok, outcome = helper_result(result)
            self._show_state()
            if ok:
                toast(self, tr("Ready: the reinstall tool opens at the next restart."))
            elif outcome is not None:
                self.row.set_subtitle(outcome.get("error") or tr("Not prepared."))
        bg(lambda: pkexec_helper(HELPER, *args, timeout=PREPARE_TIMEOUT, on_line=line), done)

    def _cancel(self):
        def done(result):
            self._show_state()
            if helper_result(result)[0]:
                toast(self, tr("Removed: the next start is the usual one."))
        bg(lambda: pkexec_helper(HELPER, "cancel"), done)
