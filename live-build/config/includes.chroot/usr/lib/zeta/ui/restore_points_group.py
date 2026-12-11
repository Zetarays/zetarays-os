# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS: Settings > Backup > Restore Points (5.0).

Timeshift snapshots of the system files (rsync mode), shown as restore
points:

  Automatic restore points   the switch read by the APT hook (system wide,
                             /etc/zeta/restore-points.conf, changed through
                             pkexec /usr/libexec/zeta-snapshot auto on|off)
  Restore points             the list, newest first, each with "Restore…":
                             a dialog explains what happens (the system files
                             go back, personal files stay, the computer
                             restarts by itself), then Timeshift opens and the
                             user picks the same date there. ZETA never
                             restores by itself.
  Create a restore point now / Open Timeshift

ZETA's «go back to yesterday» opens this page: the restore point it chose is
highlighted (system/restore_points.take_choice).
"""
import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk  # noqa: E402

from i18n import ntr, tr  # noqa: E402
from system import restore_points, snapshots  # noqa: E402
from ui.page_tools import bg, spawn, toast  # noqa: E402

SHOWN = 10            # restore points listed


def date_text(when):
    """A datetime in the user's format, or "Never"."""
    if when is None:
        return tr("Never")
    return GLib.DateTime.new_from_unix_local(int(when.timestamp())).format("%x %X") or ""


def kind_text(item):
    if item.get("auto"):
        return tr("Automatic, before an update")
    if item.get("manual"):
        return tr("Created in Settings")
    return item.get("comment") or tr("Created with Timeshift")


def auto_subtitle(conf):
    """The switch's explanation; after the upgrade from 4.5, when it was
    left off (the old «Snapshot before each system update» was off), it
    says so."""
    if conf.get("origin") == "upgrade" and not conf.get("enabled"):
        return tr("Off since the upgrade, as your old setting was. Turn it on to get a restore "
                  "point before updates and installs.")
    return tr("Before updates and installs, at most one every 6 hours; the newest five are "
              "kept. Skipped when the disk is almost full or the battery is low.")


class RestorePointsGroup(Adw.PreferencesGroup):
    def __init__(self, live=False):
        super().__init__(
            title=tr("Restore Points"),
            description=tr("A copy of the system files (not your personal folders): if an update "
                           "or a change breaks something, the computer can go back to how it was."))
        self.live = live
        self._updating = False
        self.rows = []

        self.auto = Adw.SwitchRow(title=tr("Automatic restore points"),
                                  subtitle=auto_subtitle(restore_points.read_conf()),
                                  active=restore_points.enabled())
        self.auto.connect("notify::active", self._on_auto)
        self.add(self.auto)

        self.state = Adw.ExpanderRow(title=tr("Restore points"), subtitle="…")
        self.add(self.state)

        create = Adw.ActionRow(title=tr("Create a restore point now"),
                               subtitle=tr("The first one takes a few minutes"))
        self.b_create = Gtk.Button(label=tr("Create Now"), valign=Gtk.Align.CENTER)
        self.b_create.connect("clicked", lambda *_: self._create())
        create.add_suffix(self.b_create)
        self.add(create)

        manage = Adw.ActionRow(title=tr("Open Timeshift"),
                               subtitle=tr("Restore a snapshot, delete old ones, schedule them"),
                               activatable=True)
        manage.add_suffix(Gtk.Image(icon_name="go-next-symbolic"))
        manage.connect("activated", lambda *_: spawn("timeshift-launcher"))
        self.add(manage)

        if not snapshots.installed():
            self.state.set_subtitle(tr("Not installed"))
            for r in (self.auto, create, manage):
                r.set_sensitive(False)
        elif live:
            self.state.set_subtitle(tr("Snapshots need ZETA RAYS installed on the computer."))
            for r in (self.auto, create, manage):
                r.set_sensitive(False)
        self.connect("map", lambda *_: self.refresh())

    # ------------------------------------------------------------ the list
    def refresh(self):
        if not snapshots.installed() or self.live:
            return
        conf = restore_points.read_conf()
        self._updating = True
        self.auto.set_active(conf["enabled"])
        self.auto.set_subtitle(auto_subtitle(conf))
        self._updating = False
        bg(lambda: (snapshots.listing(), restore_points.take_choice()), self._show)

    def _show(self, result):
        found, chosen = result if isinstance(result, tuple) else ([], None)
        for r in self.rows:
            self.state.remove(r)
        self.rows = []
        self.state.set_enable_expansion(bool(found))
        if not found:
            self.state.set_subtitle(tr("No restore points yet"))
            return
        self.state.set_subtitle(ntr("{n} restore point, the newest from {date}",
                                    "{n} restore points, the newest from {date}",
                                    len(found)).format(n=len(found),
                                                       date=date_text(found[0]["time"])))
        mark = None
        for item in found[:SHOWN]:
            row = Adw.ActionRow(title=date_text(item["time"]), subtitle=kind_text(item),
                                use_markup=False)
            row.add_prefix(Gtk.Image(icon_name="document-open-recent-symbolic"))
            button = Gtk.Button(label=tr("Restore…"), valign=Gtk.Align.CENTER)
            button.connect("clicked", lambda _b, it=item: self._ask_restore(it))
            row.add_suffix(button)
            if chosen and item["name"] == chosen:
                row.add_css_class("accent")
                mark = button
            self.state.add_row(row)
            self.rows.append(row)
        if mark is not None:
            self.state.set_expanded(True)
            GLib.idle_add(lambda: (mark.grab_focus(), False)[1])

    # ------------------------------------------------------------ actions
    def _ask_restore(self, item):
        when = date_text(item["time"])
        dlg = Adw.AlertDialog(
            heading=tr("Bring the system back to {date}?").format(date=when),
            body=tr("Timeshift opens: choose the restore point of {date} in its list and click "
                    "Restore. The system files and the installed programs go back to how they "
                    "were then; your personal files are not touched. When it has finished, the "
                    "computer restarts by itself: save your work first.").format(date=when))
        dlg.add_response("cancel", tr("Cancel"))
        dlg.add_response("open", tr("Open Timeshift"))
        dlg.set_response_appearance("open", Adw.ResponseAppearance.SUGGESTED)
        dlg.set_default_response("cancel")
        dlg.set_close_response("cancel")
        dlg.connect("response", lambda _d, resp: spawn("timeshift-launcher") if resp == "open"
                    else None)
        dlg.present(self.get_root())

    def _on_auto(self, row, _p):
        if self._updating:
            return
        on = row.get_active()
        row.set_sensitive(False)

        def done(res):
            row.set_sensitive(True)
            ok, message = res if isinstance(res, tuple) else (False, str(res))
            conf = restore_points.read_conf()
            self._updating = True
            row.set_active(conf["enabled"])
            row.set_subtitle(auto_subtitle(conf))
            self._updating = False
            if not ok and message:
                toast(self, message)
        bg(lambda: snapshots.set_automatic(on), done)

    def _create(self):
        self.b_create.set_sensitive(False)
        self.state.set_subtitle(tr("Creating a restore point… you can keep working."))

        def done(res):
            self.b_create.set_sensitive(True)
            ok, message = res if isinstance(res, tuple) else (False, str(res))
            if message:
                toast(self, tr("Restore point created.") if ok else message)
            self.refresh()
        bg(lambda: snapshots.create("manual"), done)
