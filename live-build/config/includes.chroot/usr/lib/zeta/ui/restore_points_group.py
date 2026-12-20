# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS: Settings > Backup > Restore Points (5.0).

Timeshift snapshots of the system files (rsync mode), shown as restore
points:

  Automatic restore points   the switch read by the APT hook (system wide,
                             /etc/zeta/restore-points.conf, changed through
                             pkexec /usr/libexec/zeta-snapshot auto on|off)
  Something broke after the update
                             shown only when the check after a package change
                             failed (system/update_check.py), with "Go back
                             to before the update"
  Restore points             the list, newest first, each with "Restore…":
                             a confirmation explains what happens (the system
                             files go back, personal files stay, the computer
                             restarts by itself), then the administrator
                             password, then Timeshift restores
                             (snapshots.restore). ZETA never restores by
                             itself.
  Create a restore point now / Open Timeshift

ZETA's «go back to yesterday» and the notification after a broken update
open this page: the restore point chosen is highlighted, and for the
notification its confirmation opens at once (restore_points.take_choice).
"""
import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk  # noqa: E402

from i18n import ntr, tr  # noqa: E402
from system import restore_points, snapshots, update_check  # noqa: E402
from ui.page_tools import bg, confirm, spawn, toast  # noqa: E402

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
        self.restore_buttons = []

        self.problem = Adw.ActionRow(title=tr("Something broke after the update"), visible=False,
                                     use_markup=False)
        self.problem.add_prefix(Gtk.Image(icon_name="dialog-warning-symbolic"))
        self.b_problem = Gtk.Button(label=tr("Go back to before the update"), valign=Gtk.Align.CENTER)
        self.b_problem.add_css_class("destructive-action")
        self.problem.add_suffix(self.b_problem)
        self.add(self.problem)
        self._problem_item = None
        self.b_problem.connect("clicked", lambda *_: self._ask_restore(self._problem_item))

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
        bg(lambda: (snapshots.listing(), restore_points.take_choice(), update_check.read_problem()),
           self._show)

    def _show(self, result):
        found, chosen, problem = result if isinstance(result, tuple) else ([], None, None)
        for r in self.rows:
            self.state.remove(r)
        self.rows = []
        self.restore_buttons = []
        self._show_problem(problem, found)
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
            if chosen and item["name"] == chosen["name"]:
                row.add_css_class("accent")
                mark = (button, item)
            self.state.add_row(row)
            self.rows.append(row)
            self.restore_buttons.append(button)
        if mark is not None:
            self.state.set_expanded(True)
            button, item = mark
            ask = chosen["ask"]
            GLib.idle_add(lambda: (self._ask_restore(item) if ask else button.grab_focus(), False)[1])

    def _show_problem(self, problem, found):
        """The row "Something broke after the update", when the check after
        the last package change failed; its button when the restore point
        made before that change still exists."""
        self.problem.set_visible(problem is not None)
        if problem is None:
            return
        name = problem.get("restore_point")
        item = next((s for s in found if s["name"] == name), None) if name else None
        self._problem_item = item
        self.b_problem.set_visible(item is not None)
        what = update_check.summary(problem)
        self.problem.set_subtitle(
            tr("{what} The restore point of {date} brings the system back to how it was before.")
            .format(what=what, date=date_text(item["time"])) if item is not None else
            tr("{what} There is no restore point from before it.").format(what=what))

    # ------------------------------------------------------------ actions
    def _ask_restore(self, item):
        when = date_text(item["time"])
        confirm(self, tr("Bring the system back to {date}?").format(date=when),
                tr("The system files and the installed programs go back to how they were then; "
                   "your personal files are not touched. It takes a few minutes, then the computer "
                   "restarts by itself: save your work and close your apps first."),
                tr("Restore and Restart"), lambda: self._restore(item), destructive=True)

    def _restore(self, item):
        busy = self.restore_buttons + [self.b_create, self.b_problem]
        for b in busy:
            b.set_sensitive(False)
        self.state.set_subtitle(tr("Bringing the system back to {date}… the computer restarts by "
                                   "itself when it is done.").format(date=date_text(item["time"])))

        def done(res):
            ok, message = res if isinstance(res, tuple) else (False, str(res))
            if ok:
                self.state.set_subtitle(message)
                return
            for b in busy:
                b.set_sensitive(True)
            if message:
                toast(self, message)
            self.refresh()
        bg(lambda: snapshots.restore(item["name"]), done)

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
