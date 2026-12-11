# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS — Settings › AI › Search by meaning (5.0, search/semantic.py).

The embedding model (granite-embedding:278m, 0.56 GB) is optional: this
group downloads it through Ollama only when the user clicks Download, with
the size shown first and a progress bar, like the model that sees
(ui/vision_settings.py). Once installed, the documents of the content index
are prepared while the computer is plugged in and the screen is locked; the
switch pauses that work, and the row says how far it is. Remove deletes the
model and every vector made with it.
"""
import threading

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk  # noqa: E402

from i18n import tr  # noqa: E402
from intelligence import ollama_manager as og  # noqa: E402
from search import semantic  # noqa: E402


def _in_thread(job, done):
    def worker():
        try:
            r = job()
        except Exception as e:  # noqa: BLE001 - no error may bring Settings down
            r = e
        GLib.idle_add(lambda: (done(r), False)[1])
    threading.Thread(target=worker, daemon=True).start()


def build_group(toast):
    """The "Search by meaning" group; toast(text) shows a confirmation."""
    g = Adw.PreferencesGroup(
        title=tr("Search by meaning (optional, {size} GB)").format(size="%.1f" % semantic.DOWNLOAD_GB),
        description=tr("With this model, search and ZETA also find documents that say the same thing in "
                       "other words: “rental contract” finds the lease, “car insurance” the policy. "
                       "Your documents are prepared only while the computer is plugged in and the "
                       "screen is locked, and nothing leaves this computer."))
    row = Adw.ActionRow(title=semantic.MODEL, subtitle="…")
    get = Gtk.Button(label=tr("Download"), valign=Gtk.Align.CENTER, css_classes=["suggested-action"])
    remove = Gtk.Button(label=tr("Remove"), valign=Gtk.Align.CENTER, visible=False)
    row.add_suffix(get)
    row.add_suffix(remove)
    g.add(row)
    progress_row = Adw.ActionRow(title=tr("Downloading {name}").format(name=semantic.MODEL),
                                 visible=False)
    bar = Gtk.ProgressBar(valign=Gtk.Align.CENTER, hexpand=True, show_text=True)
    cancel = Gtk.Button(label=tr("Cancel"), valign=Gtk.Align.CENTER)
    progress_row.add_suffix(bar)
    progress_row.add_suffix(cancel)
    g.add(progress_row)
    prepare = Adw.SwitchRow(title=tr("Prepare documents while I'm away"), visible=False)
    g.add(prepare)
    state = {"stop": False, "busy": False}

    def show_progress():
        def job():
            return semantic.progress()

        def done(res):
            if isinstance(res, tuple):
                n, total = res
                prepare.set_subtitle(tr("Documents ready: {done} of {total}").format(done=n, total=total)
                                     if total else tr("No documents in the search index yet."))
        _in_thread(job, done)

    def refresh():
        have = semantic.installed()
        get.set_visible(not have)
        remove.set_visible(have)
        prepare.set_visible(have)
        state["busy"] = True
        prepare.set_active(not semantic.load_config()["paused"])
        state["busy"] = False
        if have:
            row.set_subtitle(tr("Installed: search finds documents by what they mean."))
            show_progress()
        else:
            row.set_subtitle(tr("Not installed. Download: {size} GB, from the Ollama library; it "
                                "needs about 1 GB of free memory while it works.").format(
                                    size="%.1f" % semantic.DOWNLOAD_GB))

    def progress(text, fraction):
        def ui():
            bar.set_text(text[:60])
            if fraction is not None:
                bar.set_fraction(fraction)
            else:
                bar.pulse()
            return False
        GLib.idle_add(ui)

    def download(_b):
        state["stop"] = False
        get.set_sensitive(False)
        progress_row.set_visible(True)
        bar.set_fraction(0)
        bar.set_text(tr("starting…"))

        def done(res):
            ok, msg = res if isinstance(res, tuple) else (False, str(res))
            get.set_sensitive(True)
            progress_row.set_visible(False)
            toast(msg)
            refresh()

        def job():
            ok, msg = og.download(semantic.MODEL, progress, lambda: state["stop"])
            if ok:
                semantic.update_todo_flag()           # the timer may start preparing
            return ok, msg
        _in_thread(job, done)

    def toggled(_row, _p):
        if state["busy"]:
            return
        cfg = semantic.load_config()
        cfg["paused"] = not prepare.get_active()
        try:
            semantic.save_config(cfg)
        except OSError as e:
            toast(str(e))
            return
        _in_thread(semantic.update_todo_flag, lambda _r: None)

    def ask_remove(_b):
        d = Adw.AlertDialog(heading=tr("Remove {name}?").format(name=semantic.MODEL),
                            body=tr("Search will find documents only by their words again. You can "
                                    "download the model again."))
        d.add_response("no", tr("Cancel"))
        d.add_response("yes", tr("Remove"))
        d.set_response_appearance("yes", Adw.ResponseAppearance.DESTRUCTIVE)

        def answer(_d, r):
            if r != "yes":
                return

            def done(res):
                ok, msg = res if isinstance(res, tuple) else (False, str(res))
                toast(msg)
                refresh()

            def job():
                out = og.remove(semantic.MODEL)
                if out[0]:
                    semantic.forget()                 # the vectors are useless without it
                return out
            _in_thread(job, done)
        d.connect("response", answer)
        d.present(g.get_root())

    get.connect("clicked", download)
    cancel.connect("clicked", lambda *_: state.__setitem__("stop", True))
    remove.connect("clicked", ask_remove)
    prepare.connect("notify::active", toggled)
    refresh()
    return g
