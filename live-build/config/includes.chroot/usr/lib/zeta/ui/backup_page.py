# SPDX-License-Identifier: GPL-3.0-or-later
"""Settings > Backup, in the spirit of Time Machine.

Two kinds of copies:

- Personal files: Déjà Dup (deja-dup), encrypted and incremental, to an
  external drive, a network folder or another disk. This page shows when
  the last backup was made, starts one, opens the restore window and turns
  the automatic backups on or off (org.gnome.DejaDup "periodic"; the
  monitor that runs them is started at login by zeta-session-services).
- Restore points: Timeshift in rsync mode (the installed system is ext4),
  a copy of the system files that can bring the computer back to how it
  was (ui/restore_points_group.py: the list with Restore, the automatic
  ones before every package change, "Create Now").

On the live system there is nothing to back up yet: the page says so.
"""
import os
import shutil

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk  # noqa: E402

from i18n import tr  # noqa: E402
from system import snapshots  # noqa: E402
from ui.page_tools import gsettings, spawn  # noqa: E402
from ui.restore_points_group import RestorePointsGroup  # noqa: E402

MONITOR = "/usr/libexec/deja-dup/deja-dup-monitor"


def _date_text(when):
    """A GLib.DateTime or datetime in the user's format, or "Never"."""
    if when is None:
        return tr("Never")
    if not isinstance(when, GLib.DateTime):
        when = GLib.DateTime.new_from_unix_local(int(when.timestamp()))
    return when.format("%x %X") or ""


class BackupPage(Adw.PreferencesPage):
    def __init__(self):
        super().__init__()
        self.live = snapshots.is_live()
        self.dejadup = gsettings("org.gnome.DejaDup") if shutil.which("deja-dup") else None

        if self.live:
            g = Adw.PreferencesGroup()
            row = Adw.ActionRow(
                title=tr("Backups need ZETA RAYS installed on the computer"),
                subtitle=tr("You are using ZETA RAYS from the installation media: nothing here is "
                            "kept after a restart, so there is nothing to back up yet."))
            row.add_prefix(Gtk.Image(icon_name="dialog-information-symbolic"))
            g.add(row)
            self.add(g)

        # --- personal files (Déjà Dup)
        gp = Adw.PreferencesGroup(
            title=tr("Personal files"),
            description=tr("Your folders, encrypted, to an external drive, a network folder or "
                           "another disk. Only what changed is copied each time."))
        self.last = Adw.ActionRow(title=tr("Last backup"), subtitle="…")
        gp.add(self.last)
        self.auto = Adw.SwitchRow(title=tr("Back up automatically"),
                                  subtitle=tr("When a backup is due and the backup location is "
                                              "reachable"))
        gp.add(self.auto)
        now = Adw.ActionRow(title=tr("Back up now"))
        self.b_now = Gtk.Button(label=tr("Back Up Now"), valign=Gtk.Align.CENTER,
                                css_classes=["suggested-action"])
        self.b_now.connect("clicked", lambda *_: spawn("deja-dup", "--backup"))
        now.add_suffix(self.b_now)
        gp.add(now)
        restore = Adw.ActionRow(title=tr("Restore files"),
                                subtitle=tr("Bring back files or folders from a backup"),
                                activatable=True)
        restore.add_suffix(Gtk.Image(icon_name="go-next-symbolic"))
        restore.connect("activated", lambda *_: spawn("deja-dup"))
        gp.add(restore)
        settings = Adw.ActionRow(title=tr("Backup settings"),
                                 subtitle=tr("Where to save, which folders, how long to keep"),
                                 activatable=True)
        settings.add_suffix(Gtk.Image(icon_name="go-next-symbolic"))
        settings.connect("activated", lambda *_: spawn("deja-dup"))
        gp.add(settings)
        if self.dejadup is None:
            self.last.set_subtitle(tr("Not installed"))
            for r in (self.auto, now, restore, settings):
                r.set_sensitive(False)
        else:
            self.auto.set_active(self.dejadup.get_boolean("periodic"))
            self.auto.connect("notify::active", self._on_auto)
            self.dejadup.connect("changed", lambda *_: self._read_dejadup())
            self._read_dejadup()
            if self.live:
                for r in (self.auto, now):
                    r.set_sensitive(False)
        self.add(gp)

        # --- system restore points (Timeshift): ui/restore_points_group.py
        self.add(RestorePointsGroup(self.live))

    # ------------------------------------------------------------ Déjà Dup
    def _read_dejadup(self):
        text = self.dejadup.get_string("last-backup")
        when = GLib.DateTime.new_from_iso8601(text, None) if text else None
        self.last.set_subtitle(_date_text(when.to_local() if when else None))

    def _on_auto(self, row, _p):
        on = row.get_active()
        if on == self.dejadup.get_boolean("periodic"):
            return
        self.dejadup.set_boolean("periodic", on)
        if on and os.access(MONITOR, os.X_OK):
            # the monitor waits in the background and starts the backup when
            # it is due (at the next logins it is started by the session)
            spawn("/usr/libexec/zeta-session-services")
