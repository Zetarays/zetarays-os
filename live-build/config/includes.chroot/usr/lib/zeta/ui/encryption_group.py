# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS: Security > Disk encryption (6.0; security/encryption.py).

Visible only when the system disk is encrypted. «Make a Recovery Key»: a
second key, shown once, to print or save away from this computer; a new one
replaces the old. «Open with the security chip»: the disk opens by itself on
this computer (TPM 2.0, clevis), with a clear word that a firmware update can
make it ask for the password again; «Remove Chip Unlock» takes it away. Each
change asks for the disk password (it goes to the helper's stdin) and for an
administrator's password (pkexec /usr/libexec/zeta-disk-encryption).
"""
import os
import time

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Adw, Gio, GLib, Gtk, Pango, PangoCairo  # noqa: E402

from i18n import tr  # noqa: E402
from security import encryption as E  # noqa: E402
from ui.page_tools import bg, confirm, pkexec_helper  # noqa: E402


def _error_text(code):
    return {
        "password": tr("The disk password is not right."),
        "boot": tr("Not available here: on this computer the password is asked by the boot "
                   "menu, before the system starts."),
        "no-chip": tr("This computer has no TPM 2.0 security chip."),
        "not-encrypted": tr("The system disk is not encrypted."),
        "install": tr("The security chip components could not be installed. Check the internet "
                      "connection and try again."),
        "busy": tr("Another change to the disk is in progress. Try again in a moment."),
    }.get(code, tr("The change did not work. Try again; the details are in "
                   "/var/log/zeta-disk-encryption.log."))


class EncryptionGroup(Adw.PreferencesGroup):
    def __init__(self):
        super().__init__(
            title=tr("Disk encryption"),
            description=tr("The system disk is encrypted: without its password nobody can read "
                           "it, not even by taking the disk out."),
            visible=False)
        self.busy = False
        self.recovery = Adw.ActionRow(title=tr("Recovery key"))
        self.recovery_button = Gtk.Button(valign=Gtk.Align.CENTER)
        self.recovery_button.connect("clicked", lambda *_: self._ask_password(self._make_recovery))
        self.recovery.add_suffix(self.recovery_button)
        self.add(self.recovery)

        self.chip = Adw.ActionRow(title=tr("Open with the security chip"))
        self.chip.set_subtitle_lines(4)
        self.chip_button = Gtk.Button(valign=Gtk.Align.CENTER)
        self.chip_button.connect("clicked", lambda *_: self._on_chip())
        self.chip.add_suffix(self.chip_button)
        self.add(self.chip)
        self.state = {}
        self.refresh()

    # ------------------------------------------------------------ reading
    def refresh(self):
        bg(E.read_status, self._show)

    def _show(self, state):
        if not isinstance(state, dict) or not state.get("encrypted"):
            self.set_visible(False)
            return
        self.state = state
        self.set_visible(True)
        made = state.get("recovery")
        self.recovery.set_subtitle(
            tr("Made on {date}. A new key replaces it.").format(date=made) if made else
            tr("A second key that opens the disk if you forget the password. Print it or save "
               "it away from this computer."))
        self.recovery_button.set_label(tr("Make a New Key") if made else tr("Make a Recovery Key"))
        self.recovery_button.set_sensitive(not self.busy)

        on = state.get("tpm")
        if state.get("boot_encrypted"):
            text = _error_text("boot")
        elif not state.get("tpm_chip"):
            text = _error_text("no-chip")
        elif on:
            text = tr("On: the disk opens by itself on this computer. After a firmware update "
                      "or a Secure Boot change it asks for the password again.")
        else:
            text = tr("The disk opens by itself on this computer and nowhere else. After a "
                      "firmware update or a Secure Boot change it asks for the password again: "
                      "keep it.")
        self.chip.set_subtitle(text)
        usable = state.get("tpm_chip") and not state.get("boot_encrypted")
        self.chip_button.set_label(tr("Remove Chip Unlock") if on else tr("Turn On"))
        self.chip_button.set_visible(bool(usable or on))
        self.chip_button.set_sensitive(not self.busy and on is not None)

    def _working(self, row, text):
        self.busy = True
        row.set_subtitle(text)
        self.recovery_button.set_sensitive(False)
        self.chip_button.set_sensitive(False)

    def _finished(self, res, on_ok):
        self.busy = False
        ok, outcome = res if isinstance(res, tuple) else (False, {"error": str(res)})
        if ok:
            on_ok(outcome)
        elif outcome is not None:
            self._message(tr("Not changed"), _error_text(outcome.get("error")))
        self.refresh()

    def _message(self, heading, body):
        dlg = Adw.AlertDialog(heading=heading, body=body)
        dlg.add_response("close", tr("Close"))
        dlg.present(self.get_root())

    # ------------------------------------------------------------ disk password
    def _ask_password(self, then):
        dlg = Adw.AlertDialog(heading=tr("Disk password"),
                              body=tr("Type the password you use to open the disk when the "
                                      "computer starts."))
        entry = Adw.PasswordEntryRow(title=tr("Disk password"), activates_default=True)
        box = Gtk.ListBox(css_classes=["boxed-list"], selection_mode=Gtk.SelectionMode.NONE)
        box.append(entry)
        dlg.set_extra_child(box)
        dlg.add_response("cancel", tr("Cancel"))
        dlg.add_response("ok", tr("Continue"))
        dlg.set_response_appearance("ok", Adw.ResponseAppearance.SUGGESTED)
        dlg.set_default_response("ok")
        dlg.set_close_response("cancel")

        def chosen(_d, resp):
            password = entry.get_text()
            entry.set_text("")
            if resp == "ok" and password:
                then(password)
        dlg.connect("response", chosen)
        dlg.present(self.get_root())

    # ------------------------------------------------------------ recovery key
    def _make_recovery(self, password):
        self._working(self.recovery, tr("Making the recovery key…"))
        bg(lambda: pkexec_helper(E.HELPER, "recovery-key", secret=password, timeout=300),
           lambda res: self._finished(res, lambda out: self._show_key(out.get("key", ""))))

    def _show_key(self, key):
        dlg = Adw.AlertDialog(
            heading=tr("Your recovery key"),
            body=tr("It is shown only now. Print it or save it away from this computer (on "
                    "paper, a USB stick, another device). When the computer starts, type it "
                    "instead of the password, dashes included."))
        label = Gtk.Label(label=key, selectable=True, wrap=True, css_classes=["title-3", "monospace"])
        printer = Gtk.Button(label=tr("Print"))
        printer.connect("clicked", lambda *_: self._print(key))
        save = Gtk.Button(label=tr("Save to a File"))
        save.connect("clicked", lambda *_: self._save(key))
        buttons = Gtk.Box(spacing=12, halign=Gtk.Align.CENTER)
        buttons.append(printer)
        buttons.append(save)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        box.append(label)
        box.append(buttons)
        dlg.set_extra_child(box)
        dlg.add_response("done", tr("Done"))
        dlg.present(self.get_root())

    def _sheet(self, key):
        return "\n".join([
            tr("ZETA RAYS: disk recovery key"), "",
            tr("Computer: {name}").format(name=os.uname().nodename),
            tr("Made on: {date}").format(date=time.strftime("%Y-%m-%d")), "",
            key, "",
            tr("When the computer asks for the disk password, type this key, dashes included."),
            tr("A new recovery key made later replaces this one."), ""])

    def _print(self, key):
        op = Gtk.PrintOperation(n_pages=1)

        def draw(_op, context, _page):
            layout = context.create_pango_layout()
            layout.set_font_description(Pango.FontDescription.from_string("Monospace 13"))
            layout.set_text(self._sheet(key), -1)
            cr = context.get_cairo_context()
            cr.move_to(24, 24)
            PangoCairo.show_layout(cr, layout)
        op.connect("draw-page", draw)
        try:
            op.run(Gtk.PrintOperationAction.PRINT_DIALOG, self.get_root())
        except GLib.Error:
            self._message(tr("Not printed"), tr("The printer could not be used."))

    def _save(self, key):
        dialog = Gtk.FileDialog(title=tr("Save the Recovery Key"), modal=True,
                                initial_name="recovery-key-%s.txt" % os.uname().nodename)

        def chosen(dlg, outcome):
            try:
                file = dlg.save_finish(outcome)
                file.replace_contents(self._sheet(key).encode("utf-8"), None, False,
                                      Gio.FileCreateFlags.PRIVATE, None)
            except GLib.Error:
                return                          # canceled, or not writable: the key is still shown
        dialog.save(self.get_root(), None, chosen)

    # ------------------------------------------------------------ chip
    def _on_chip(self):
        if self.state.get("tpm"):
            confirm(self, tr("Remove chip unlock?"),
                    tr("From the next start the disk asks for its password again."),
                    tr("Remove"), self._chip_off, destructive=True)
            return
        confirm(self, tr("Open the disk with the security chip?"),
                tr("The disk will open by itself when this computer starts; your account "
                   "password still protects your files. After a firmware update or a Secure "
                   "Boot change the disk asks for its password again, so keep it. The chip "
                   "components are installed from the software sources if missing."),
                tr("Turn On"), lambda: self._ask_password(self._chip_on))

    def _chip_on(self, password):
        self._working(self.chip, tr("Setting up the chip: this can take a few minutes…"))
        bg(lambda: pkexec_helper(E.HELPER, "tpm-on", secret=password, timeout=1800),
           lambda res: self._finished(res, lambda _o: self._message(
               tr("Chip unlock is on"),
               tr("From the next start the disk opens by itself. Keep the password: it is "
                  "still needed after a firmware update."))))

    def _chip_off(self):
        self._working(self.chip, tr("Removing chip unlock…"))
        bg(lambda: pkexec_helper(E.HELPER, "tpm-off", timeout=300),
           lambda res: self._finished(res, lambda _o: None))
