# SPDX-License-Identifier: GPL-3.0-or-later
"""Settings › AI › Offline Encyclopedia (6.0, intelligence/encyclopedia_download.py).

The editions offered (the system language's Wikipedia when Kiwix has it,
and the English one; introductions only, or whole articles without
pictures) with their size, the largest one that fits on the disk chosen
first; one button (Download, Pause, Resume) and a progress bar while the
file comes; the encyclopedia on the computer with Remove. Nothing is
downloaded before the click. The download runs in its own process
(/usr/libexec/zeta-encyclopedia), so closing Settings does not stop it;
this group follows its state file through a file monitor, no timer, and
only while Settings is open.
"""
import os

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, Gtk  # noqa: E402

from i18n import system_language, tr  # noqa: E402
from intelligence import brain, encyclopedia_download as E  # noqa: E402
from ui.page_tools import bg, whole_text_factory  # noqa: E402

RUNNING = ("downloading", "paused", "installing")


def build_group(toast):
    """The "Offline Encyclopedia" group; toast(text) shows a confirmation."""
    g = Adw.PreferencesGroup(
        title=tr("Offline Encyclopedia"),
        description=tr("ZETA can answer questions about history, geography, science, art and "
                       "cinema from a copy of Wikipedia kept on this computer, also without "
                       "internet, and says which article the answer comes from. Optional: "
                       "nothing is downloaded until you click Download."))
    options = E.choices(system_language(), E.free_space())
    # the chosen edition is the subtitle, whole: its size was cut off at the
    # right of the row and in the list
    edition = Adw.ComboRow(title=tr("Edition"), use_subtitle=True,
                           model=Gtk.StringList.new([E.choice_title(o) for o in options]))
    edition.set_subtitle_lines(0)
    edition.set_list_factory(whole_text_factory())
    edition.set_selected(E.default_choice(options))
    g.add(edition)
    row = Adw.ActionRow(title=tr("Download the encyclopedia"), subtitle="…")
    row.set_subtitle_lines(0)
    button = Gtk.Button(valign=Gtk.Align.CENTER, css_classes=["suggested-action"])
    row.add_suffix(button)
    g.add(row)
    bar_row = Adw.ActionRow(visible=False)
    bar = Gtk.ProgressBar(valign=Gtk.Align.CENTER, hexpand=True, show_text=True)
    bar_row.add_suffix(bar)
    g.add(bar_row)
    have = Adw.ActionRow(visible=False)
    have.set_subtitle_lines(0)
    remove = Gtk.Button(label=tr("Remove"), valign=Gtk.Align.CENTER, css_classes=["destructive-action"])
    have.add_suffix(remove)
    g.add(have)
    seen = {"state": {"state": "idle"}, "books": [], "free": 0, "monitor": None}

    def chosen():
        return options[edition.get_selected()]

    def fits():
        return chosen()["size"] + E.MARGIN <= seen["free"]

    def idle_subtitle():
        option = chosen()
        if not fits():
            return tr("Not enough free disk space: this edition needs {need} GB, {free} GB are "
                      "free.").format(need=E.gb(option["size"] + E.MARGIN), free=E.gb(seen["free"]))
        return tr("{size} GB from download.kiwix.org. You can use the computer in the meantime.").format(
            size=E.gb(option["size"]))

    def show():
        state, books = seen["state"], seen["books"]
        st = state.get("state", "idle")
        running = st in RUNNING
        unfinished = st in ("paused", "failed") and state.get("done", 0) > 0
        have.set_visible(bool(books) or unfinished)
        if books:
            have.set_title(GLib.markup_escape_text(E.installed_title(books[0])))
            have.set_subtitle(tr("Wikipedia, CC BY-SA licence. ZETA reads it on this computer: "
                                 "nothing is sent."))
        elif unfinished:
            have.set_title(tr("Unfinished download ({size} GB)").format(size=E.gb(state["done"])))
            have.set_subtitle(tr("Remove deletes the part already downloaded."))
        row.set_title(tr("Download the latest edition") if books else tr("Download the encyclopedia"))
        row.set_subtitle(E.status_text(state) if st in RUNNING + ("failed",) else idle_subtitle())
        button.set_label({"downloading": tr("Pause"), "paused": tr("Resume"),
                          "failed": tr("Resume")}.get(st, tr("Download")))
        button.set_sensitive(st != "installing" and (fits() or st in ("downloading", "paused", "failed")))
        edition.set_sensitive(not running)
        bar_row.set_visible(running)
        if state.get("total"):
            bar.set_fraction(min(1.0, state.get("done", 0) / state["total"]))
            bar.set_text("%.0f%%" % (100 * bar.get_fraction()))

    def refresh():
        def job():
            return E.installed(), brain.read_state(E.STATE_DIR), E.free_space()

        def done(res):
            if isinstance(res, tuple):
                seen["books"], seen["state"], seen["free"] = res
                show()
        bg(job, done)

    def changed(_m, file, _other, _event):
        if file.get_basename() != "state.json":
            return
        state = brain.read_state(E.STATE_DIR)
        if state.get("state") == "done" and seen["state"].get("state") in RUNNING:
            toast(tr("The offline encyclopedia is ready."))
        if state.get("state") in ("done", "failed", "idle"):
            refresh()                       # the files and the free space changed
        else:
            seen["state"] = state
            show()

    def watch():
        os.makedirs(E.STATE_DIR, mode=0o700, exist_ok=True)
        monitor = Gio.File.new_for_path(E.STATE_DIR).monitor_directory(Gio.FileMonitorFlags.NONE, None)
        monitor.connect("changed", changed)
        seen["monitor"] = monitor

    def clicked(_b):
        state = seen["state"]
        if state.get("state") == "downloading":
            brain.pause(E.STATE_DIR)
            return
        # Resume goes on with the edition that was coming, whatever is chosen now
        info = E.parse_name(state.get("model", "")) if state.get("state") in ("paused", "failed") else {}
        lang, flavour = (info["lang"], info["flavour"]) if info else (chosen()["lang"], chosen()["flavour"])
        if not E.start(lang, flavour):
            refresh()

    def ask_remove(_b):
        d = Adw.AlertDialog(heading=tr("Remove the offline encyclopedia?"),
                            body=tr("The file will be deleted from this computer. You can "
                                    "download it again."))
        d.add_response("no", tr("Cancel"))
        d.add_response("yes", tr("Remove"))
        d.set_response_appearance("yes", Adw.ResponseAppearance.DESTRUCTIVE)

        def answer(_d, response):
            if response == "yes":
                bg(E.remove, lambda _r: (toast(tr("Offline encyclopedia removed")), refresh()))
        d.connect("response", answer)
        d.present(g.get_root())

    edition.connect("notify::selected", lambda *_a: show())
    button.connect("clicked", clicked)
    remove.connect("clicked", ask_remove)
    watch()
    refresh()
    return g
