# SPDX-License-Identifier: GPL-3.0-or-later
"""Settings › AI › ZETA's Brain (6.0, intelligence/brain.py).

Shown only while ZETA has no chat model (the lite image, or every chat model
removed): one row with the size to download and one button (Download, Pause,
Resume), and a progress bar while the files come. The download runs in its own
process (/usr/libexec/zeta-brain), so closing Settings does not stop it; this
group follows its state file through a file monitor, no timer. Once the brain
is installed the group hides itself. On a computer where no model would fit
the memory (4 GB, brain.too_small) the group only says that the AI needs
more memory: no button, nothing to download.
"""
import os

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, Gtk  # noqa: E402

from i18n import tr  # noqa: E402
from intelligence import brain  # noqa: E402
from ui.page_tools import bg as _in_thread  # noqa: E402


def build_group(toast):
    """The "ZETA's Brain" group; toast(text) shows a confirmation."""
    g = Adw.PreferencesGroup(
        title=tr("ZETA's Brain"),
        description=tr("This computer has no chat model for ZETA yet. Until it is downloaded, "
                       "ZETA opens apps, changes settings and gives exact answers, but can't "
                       "chat or write. The files come from the Ollama library and are checked "
                       "one by one; nothing about you is sent."),
        visible=False)
    row = Adw.ActionRow(title=tr("Download ZETA's brain"), subtitle="…")
    button = Gtk.Button(valign=Gtk.Align.CENTER, css_classes=["suggested-action"])
    row.add_suffix(button)
    g.add(row)
    bar_row = Adw.ActionRow(visible=False)
    bar = Gtk.ProgressBar(valign=Gtk.Align.CENTER, hexpand=True, show_text=True)
    bar_row.add_suffix(bar)
    g.add(bar_row)
    seen = {"info": {}, "state": "idle", "monitor": None}

    def show_too_small():
        g.set_description(brain.too_small_text())
        row.set_visible(False)
        bar_row.set_visible(False)
        g.set_visible(True)

    def show(state):
        st = state.get("state", "idle")
        info = seen["info"]
        if not info and st not in brain.ACTIVE:
            if seen["state"] in brain.ACTIVE and st == "done":
                toast(tr("ZETA's brain is ready."))
            g.set_visible(False)
            seen["state"] = st
            return
        seen["state"] = st
        g.set_visible(True)
        row.set_title(info.get("model", "") or tr("Download ZETA's brain"))
        if st == "idle":
            row.set_subtitle(tr("Download ZETA's brain: {size} GB. You can use the computer "
                                "in the meantime.").format(size=brain.gb(info.get("left", 0))))
        else:
            row.set_subtitle(brain.status_text(state))
        button.set_label({"idle": tr("Download"), "downloading": tr("Pause")}.get(st, tr("Resume")))
        button.set_sensitive(st != "installing")
        total = state.get("total") or info.get("total") or 0
        bar_row.set_visible(st in ("downloading", "paused", "installing"))
        if total:
            bar.set_fraction(min(1.0, state.get("done", 0) / total))
            bar.set_text("%.0f%%" % (100 * bar.get_fraction()))

    def refresh():
        def job():
            return brain.offer(), brain.read_state(), brain.too_small()

        def done(res):
            if isinstance(res, tuple) and res[2]:
                show_too_small()
            elif isinstance(res, tuple):
                seen["info"] = res[0]
                show(res[1])
                if res[0] and seen["monitor"] is None:
                    watch()
        _in_thread(job, done)

    def watch():
        os.makedirs(brain.STATE_DIR, mode=0o700, exist_ok=True)
        monitor = Gio.File.new_for_path(brain.STATE_DIR).monitor_directory(Gio.FileMonitorFlags.NONE, None)
        monitor.connect("changed", changed)
        seen["monitor"] = monitor

    def changed(_m, file, _other, _event):
        if file.get_basename() != "state.json":
            return
        state = brain.read_state()
        if state.get("state") in ("done", "failed"):
            refresh()                       # what is left to download changed
        else:
            show(state)

    def clicked(_b):
        if seen["state"] == "downloading":
            brain.pause()
            return
        if not brain.start():
            show(brain.read_state())

    button.connect("clicked", clicked)
    refresh()
    return g
