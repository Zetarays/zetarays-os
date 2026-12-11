# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS: Settings > Account > Fingerprint (5.0; system/fingerprint.py).

Visible only when fprintd finds a reader. The saved fingers, each with a
delete button; «Add a Fingerprint» (a window that follows fprintd-enroll
step by step); «Unlock the screen with a fingerprint» (the user's
hyprlock.conf) and «Use it for administrator passwords» (sudo and the
password windows, system wide through pkexec /usr/libexec/zeta-fingerprint).
The password always keeps working; the login screen and the disk encryption
always ask for it.
"""
import getpass
import subprocess
import threading

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk  # noqa: E402

from i18n import tr  # noqa: E402
from system import fingerprint as F  # noqa: E402
from ui.page_tools import bg, confirm, pkexec_helper, toast  # noqa: E402


class FingerprintGroup(Adw.PreferencesGroup):
    def __init__(self):
        super().__init__(
            title=tr("Fingerprint"),
            description=tr("Unlock the screen and confirm administrator actions with a finger. "
                           "The password always works too; the login screen and the disk "
                           "encryption always ask for the password."),
            visible=False)
        self.user = getpass.getuser()
        self._updating = False
        self.finger_rows = []
        self.proc = None

        self.add_row = Adw.ActionRow(title=tr("Add a Fingerprint"), activatable=True)
        self.add_row.add_prefix(Gtk.Image(icon_name="list-add-symbolic"))
        self.add_row.connect("activated", lambda *_: self._choose_finger())
        self.add(self.add_row)

        self.lock = Adw.SwitchRow(title=tr("Unlock the screen with a fingerprint"),
                                  subtitle=tr("From the next time the screen locks"))
        self.lock.connect("notify::active", self._on_lock)
        self.add(self.lock)

        self.admin = Adw.SwitchRow(
            title=tr("Use it for administrator passwords"),
            subtitle=tr("sudo and the password windows: touch the reader, or wait 10 seconds "
                        "to type the password."))
        self.admin.connect("notify::active", self._on_admin)
        self.add(self.admin)

        self.connect("map", lambda *_: self.refresh())

    # ------------------------------------------------------------ reading
    def refresh(self):
        def work():
            if not F.has_reader():
                return None
            return {"fingers": F.enrolled(self.user), "lock": F.lock_screen_state(),
                    "admin": F.admin_state(), "admin_ok": F.admin_available()}
        bg(work, self._show)

    def _show(self, d):
        if not isinstance(d, dict):
            self.set_visible(False)
            return
        self.set_visible(True)
        for r in self.finger_rows:
            self.remove(r)
        self.finger_rows = []
        for finger in d["fingers"]:
            row = Adw.ActionRow(title=F.finger_name(finger))
            row.add_prefix(Gtk.Image(icon_name="auth-fingerprint-symbolic"))
            b = Gtk.Button(icon_name="user-trash-symbolic", valign=Gtk.Align.CENTER,
                           tooltip_text=tr("Delete"), css_classes=["flat"])
            b.connect("clicked", lambda _b, f=finger: self._ask_delete(f))
            row.add_suffix(b)
            self.add(row)
            self.finger_rows.append(row)
        # the saved fingers first, then the rest
        for w in (self.add_row, self.lock, self.admin):
            self.remove(w)
            self.add(w)
        has = bool(d["fingers"])
        self._updating = True
        self.lock.set_active(d["lock"])
        self.admin.set_active(d["admin"])
        self._updating = False
        self.lock.set_sensitive(has or d["lock"])
        self.admin.set_sensitive(d["admin_ok"] and (has or d["admin"]))

    # ------------------------------------------------------------ fingers
    def _ask_delete(self, finger):
        def go():
            def work():
                try:
                    r = subprocess.run(F.delete_argv(self.user, finger), capture_output=True,
                                       text=True, timeout=120)
                    return r.returncode == 0
                except (OSError, ValueError, subprocess.SubprocessError):
                    return False

            def done(ok):
                if ok is not True:
                    toast(self, tr("The fingerprint was not deleted."))
                self.refresh()
            bg(work, done)
        confirm(self, tr("Delete this fingerprint?"),
                tr("{finger} will no longer unlock the computer.").format(
                    finger=F.finger_name(finger)),
                tr("Delete"), go, destructive=True)

    def _choose_finger(self):
        model = Gtk.StringList.new([F.finger_name(f) for f in F.FINGERS])
        drop = Gtk.DropDown(model=model)
        dlg = Adw.AlertDialog(heading=tr("Add a Fingerprint"),
                              body=tr("Which finger? Then follow the instructions: the reader "
                                      "reads it a few times."))
        dlg.set_extra_child(drop)
        dlg.add_response("cancel", tr("Cancel"))
        dlg.add_response("start", tr("Start"))
        dlg.set_response_appearance("start", Adw.ResponseAppearance.SUGGESTED)
        dlg.set_default_response("start")
        dlg.set_close_response("cancel")
        dlg.connect("response", lambda _d, resp: self._enroll(F.FINGERS[drop.get_selected()])
                    if resp == "start" else None)
        dlg.present(self.get_root())

    def _enroll(self, finger):
        dlg = Adw.AlertDialog(heading=F.finger_name(finger),
                              body=tr("Place your finger on the reader."))
        dlg.add_response("close", tr("Cancel"))
        dlg.set_close_response("close")
        state = {"end": False}

        def update(kind, text):
            dlg.set_body(text)
            if kind in ("done", "failed"):
                state["end"] = True
                dlg.set_response_label("close", tr("Close"))
            return False

        def worker():
            kind, text = "failed", tr("The fingerprint could not be saved. Try again.")
            try:
                self.proc = subprocess.Popen(F.enroll_argv(finger), stdout=subprocess.PIPE,
                                             stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                             text=True)
                for line in self.proc.stdout:
                    k, t = F.enroll_event(line)
                    if k in ("done", "failed"):
                        kind, text = k, t
                    elif k:
                        GLib.idle_add(update, k, t)
                self.proc.wait()
            except (OSError, ValueError):
                pass
            if kind != "done" and self.proc is not None and self.proc.returncode == 0:
                kind, text = F.enroll_event("Enroll result: enroll-completed")
            self.proc = None
            GLib.idle_add(update, kind, text)
            GLib.idle_add(lambda: (self.refresh(), False)[1])

        def closed(_d, _resp):
            p = self.proc
            if p is not None and not state["end"]:
                p.terminate()          # fprintd releases the reader when its client leaves
        dlg.connect("response", closed)
        dlg.present(self.get_root())
        threading.Thread(target=worker, daemon=True).start()

    # ------------------------------------------------------------ switches
    def _on_lock(self, row, _p):
        if self._updating:
            return
        on = row.get_active()

        def done(ok):
            if ok is not True:
                toast(self, tr("Not changed."))
                self.refresh()
            else:
                toast(self, tr("The lock screen will accept your fingerprint.") if on
                      else tr("The lock screen asks only for the password."))
        bg(lambda: F.set_lock_screen(on), done)

    def _on_admin(self, row, _p):
        if self._updating:
            return
        on = row.get_active()
        row.set_sensitive(False)

        def done(res):
            row.set_sensitive(True)
            ok, outcome = res if isinstance(res, tuple) else (False, {"error": str(res)})
            if not ok and outcome:
                toast(self, tr("Not changed."))
            self.refresh()
        bg(lambda: pkexec_helper(F.HELPER, "admin", "on" if on else "off", timeout=120), done)
