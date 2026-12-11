# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS: Settings › Photos & Calendar (5.0).

  Photos      the folders the Photos app reads (Pictures always, plus the
              added ones, each with Remove), "Find photos by what is in
              them" (only useful with the optional vision model: the row
              says so) and Pause, with how many photos are ready.
  Calendar    GNOME Calendar, Contacts and Online Accounts are installed on
              demand (about 170 MB with Evolution Data Server): the row says
              the size measured by apt and has Install; once installed, Open
              buttons. ZETA's reminders and events show in the calendar.

Nothing runs in the background: the page reads when it is shown. The texts
are pure functions tested by tools/tests/test_apps.py.
"""
from __future__ import annotations

import os

from i18n import tr

from intelligence import agenda as A
from system import photos as P


# ================================================================ texts (pure)
def describe_subtitle(model: str, cfg: dict, counts: dict) -> str:
    if not model:
        return tr("Needs the optional vision model (Settings › AI › Let ZETA see). Without it photos are "
                  "found by month, year and folder names.")
    if not cfg.get("describe", True):
        return tr("Off: photos are found by month, year and folder names.")
    total, done = counts.get("total", 0), counts.get("described", 0)
    if cfg.get("paused"):
        return tr("Paused: {done} of {total} photos ready.").format(done=done, total=total)
    if total and done >= total:
        return tr("On: all {total} photos are ready.").format(total=total)
    return tr("On: {done} of {total} photos ready. It works only on this computer, while the screen is "
              "locked and the charger is in, never on battery.").format(done=done, total=total)


def calendar_subtitle(installed: bool, size: str) -> str:
    if installed:
        return tr("Installed. Add Google, Nextcloud or other accounts from the Calendar menu "
                  "(Online Accounts). ZETA's reminders and events appear there too.")
    return tr("Not installed ({size}). Until then ZETA keeps your events in its own calendar and "
              "reads them when you ask “what do I have tomorrow?”.").format(size=size)


# ================================================================ the page
def PhotosCalendarPage():
    import gi
    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import Adw, Gtk

    from ui import page_tools

    class Page(Adw.PreferencesPage):
        def __init__(self):
            super().__init__()
            self.folder_rows = []
            self.g_photos = Adw.PreferencesGroup(
                title=tr("Photos"),
                description=tr("The Photos app shows the photos of these folders by month."))
            add = Gtk.Button(icon_name="list-add-symbolic", valign=Gtk.Align.CENTER, css_classes=["flat"],
                             tooltip_text=tr("Add a folder…"))
            add.connect("clicked", lambda *_: self._add_folder())
            self.g_photos.set_header_suffix(add)
            self.add(self.g_photos)

            self.g_find = Adw.PreferencesGroup(title=tr("Find photos by what is in them"))
            self.sw_describe = Adw.SwitchRow(title=tr("Describe photos for search"))
            self.sw_describe.connect("notify::active", self._describe_changed)
            self.sw_pause = Adw.SwitchRow(title=tr("Pause"))
            self.sw_pause.connect("notify::active", self._pause_changed)
            self.g_find.add(self.sw_describe)
            self.g_find.add(self.sw_pause)
            self.add(self.g_find)

            self.g_cal = Adw.PreferencesGroup(title=tr("Calendar and Contacts"))
            self.r_cal = Adw.ActionRow(title=tr("Calendar, Contacts and Online Accounts"))
            self.r_cal.set_subtitle_lines(4)
            self.b_install = Gtk.Button(label=tr("Install"), valign=Gtk.Align.CENTER,
                                        css_classes=["suggested-action"])
            self.b_install.connect("clicked", lambda *_: self._install())
            self.b_cal = Gtk.Button(label=tr("Calendar"), valign=Gtk.Align.CENTER)
            self.b_cal.connect("clicked", lambda *_: page_tools.spawn("gnome-calendar"))
            self.b_contacts = Gtk.Button(label=tr("Contacts"), valign=Gtk.Align.CENTER)
            self.b_contacts.connect("clicked", lambda *_: page_tools.spawn("gnome-contacts"))
            for b in (self.b_install, self.b_cal, self.b_contacts):
                self.r_cal.add_suffix(b)
            self.g_cal.add(self.r_cal)
            self.add(self.g_cal)
            self._loading = False
            self.connect("map", lambda *_: self.refresh())

        # -------------------------------------------------------- reading
        def refresh(self):
            def work():
                cfg = P.load_config()
                roots = P.roots(cfg, P.pictures_folder(), P.protected_paths())
                counts = {}
                if os.path.exists(P.DB):
                    idx = P.Index()
                    counts = idx.counts()
                    idx.close()
                try:
                    from intelligence import vision
                    model = vision.vision_model()
                except Exception:  # noqa: BLE001
                    model = ""
                installed = A.calendar_installed() and A.contacts_installed()
                size = ""
                if not installed:
                    from intelligence.agent import cap_calendar
                    size = cap_calendar._size_words(cap_calendar._sizes())
                return cfg, roots, counts, model, installed, size
            page_tools.bg(work, self._show)

        def _show(self, res):
            if isinstance(res, Exception):
                return
            cfg, roots, counts, model, installed, size = res
            for r in self.folder_rows:
                self.g_photos.remove(r)
            self.folder_rows = []
            pictures = os.path.realpath(P.pictures_folder())
            for f in [pictures] + [x for x in cfg["folders"] if os.path.realpath(x) != pictures]:
                r = Adw.ActionRow(title=os.path.basename(f.rstrip("/")) or f, subtitle=f, use_markup=False)
                if f in cfg["folders"]:
                    b = Gtk.Button(icon_name="user-trash-symbolic", valign=Gtk.Align.CENTER, css_classes=["flat"],
                                   tooltip_text=tr("Remove from Photos (the folder and its files stay)"))
                    b.connect("clicked", lambda *_a, p=f: self._remove(p))
                    r.add_suffix(b)
                if os.path.realpath(f) not in roots:
                    r.set_subtitle(tr("{folder} (not read: missing or protected)").format(folder=f))
                self.g_photos.add(r)
                self.folder_rows.append(r)
            self._loading = True
            self.sw_describe.set_active(bool(cfg.get("describe", True)))
            self.sw_pause.set_active(bool(cfg.get("paused")))
            self._loading = False
            self.sw_describe.set_subtitle(describe_subtitle(model, cfg, counts))
            self.sw_describe.set_sensitive(bool(model))
            self.sw_pause.set_visible(bool(model) and cfg.get("describe", True))
            self.r_cal.set_subtitle(calendar_subtitle(installed, size))
            self.b_install.set_visible(not installed)
            self.b_cal.set_visible(installed)
            self.b_contacts.set_visible(installed)

        # -------------------------------------------------------- changing
        def _save(self, **changes):
            cfg = P.load_config()
            cfg.update(changes)
            P.save_config(cfg)
            if cfg.get("paused") or not cfg.get("describe", True):
                page_tools.bg(lambda: page_tools.run_quiet(
                    ["systemctl", "--user", "stop", "zeta-photos-describe.service"], 15))
                P.update_todo_flag(0, cfg, "")
            return cfg

        def _describe_changed(self, sw, _p):
            if not self._loading:
                self._save(describe=sw.get_active())
                self.refresh()

        def _pause_changed(self, sw, _p):
            if not self._loading:
                self._save(paused=sw.get_active())
                if not sw.get_active():
                    page_tools.spawn("zeta-photos", "--scan")       # writes the "to do" flag again
                self.refresh()

        def _remove(self, folder):
            cfg = P.load_config()
            cfg["folders"] = [f for f in cfg["folders"] if f != folder]
            P.save_config(cfg)
            self.refresh()

        def _add_folder(self):
            dialog = Gtk.FileDialog(title=tr("Add a folder of photos"))

            def done(d, result):
                try:
                    f = d.select_folder_finish(result)
                except Exception:  # noqa: BLE001 - canceled
                    return
                path = f.get_path() if f else None
                if not path:
                    return
                if P.under(path, P.protected_paths()):
                    page_tools.toast(self, tr("This folder is protected: Photos does not read it."))
                    return
                cfg = P.load_config()
                if path not in cfg["folders"]:
                    cfg["folders"].append(path)
                    P.save_config(cfg)
                self.refresh()
            dialog.select_folder(self.get_root(), None, done)

        def _install(self):
            # apt measures the sizes first (seconds): never on the window's thread
            from intelligence.agent import cap_calendar
            self.b_install.set_sensitive(False)

            def done(res):
                self.b_install.set_sensitive(True)
                if isinstance(res, Exception):
                    return
                if res.ok and (res.data or {}).get("in_progress"):
                    page_tools.toast(self, tr("Installation started in the terminal: it will ask for your password."))
                else:
                    page_tools.toast(self, res.message)
                    self.refresh()
            page_tools.bg(lambda: cap_calendar.install_calendar({}), done)

    return Page()
