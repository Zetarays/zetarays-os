# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS — Settings › AI › Let ZETA see (5.0, intelligence/vision.py).

The model that sees (qwen3.5:4b, 3.3 GB) is not in the image: this group
downloads it through Ollama only when the user clicks Download, with the
size shown first and a progress bar (Cancel keeps the parts already
downloaded: the next click resumes). Once installed, ZETA can describe the
screen, a window, an image or an error; the row offers Remove. Disk space and
memory are checked by ollama_manager.download before the weights arrive.
"""
import threading

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk  # noqa: E402

from i18n import tr  # noqa: E402
from intelligence import ollama_manager as og, vision  # noqa: E402


def _in_thread(job, done):
    def worker():
        try:
            r = job()
        except Exception as e:  # noqa: BLE001 - no error may bring Settings down
            r = e
        GLib.idle_add(lambda: (done(r), False)[1])
    threading.Thread(target=worker, daemon=True).start()


def build_group(toast):
    """The "Let ZETA see" group; toast(text) shows a confirmation."""
    g = Adw.PreferencesGroup(
        title=tr("Let ZETA see (optional, {size} GB)").format(size="%.1f" % vision.DOWNLOAD_GB),
        description=tr("With this model ZETA can describe what is on the screen, explain a window, an "
                       "image or an error message. The pictures stay on this computer and are never "
                       "saved. Without it, ZETA reads only the text on the screen."))
    row = Adw.ActionRow(title=vision.VISION_MODEL, subtitle="…")
    get = Gtk.Button(label=tr("Download"), valign=Gtk.Align.CENTER, css_classes=["suggested-action"])
    remove = Gtk.Button(label=tr("Remove"), valign=Gtk.Align.CENTER, visible=False)
    row.add_suffix(get)
    row.add_suffix(remove)
    g.add(row)
    progress_row = Adw.ActionRow(title=tr("Downloading {name}").format(name=vision.VISION_MODEL),
                                 visible=False)
    bar = Gtk.ProgressBar(valign=Gtk.Align.CENTER, hexpand=True, show_text=True)
    cancel = Gtk.Button(label=tr("Cancel"), valign=Gtk.Align.CENTER)
    progress_row.add_suffix(bar)
    progress_row.add_suffix(cancel)
    g.add(progress_row)
    state = {"stop": False}

    def refresh():
        have = vision.vision_model()
        get.set_visible(not have)
        remove.set_visible(have == vision.VISION_MODEL)
        if have:
            row.set_title(have)
            row.set_subtitle(tr("Installed: ZETA can see the screen and images."))
        else:
            row.set_subtitle(tr("Not installed. Download: {size} GB, from the Ollama library; it "
                                "needs about 4 GB of free memory while ZETA looks.").format(
                                    size="%.1f" % vision.DOWNLOAD_GB))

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
            ok, msg = og.download(vision.VISION_MODEL, progress, lambda: state["stop"])
            if ok:
                # the faster copy of the image part, now rather than at the first question
                progress(tr("Preparing…"), None)
                vision.engine_projector(vision.VISION_MODEL)
            return ok, msg
        _in_thread(job, done)

    def ask_remove(_b):
        d = Adw.AlertDialog(heading=tr("Remove {name}?").format(name=vision.VISION_MODEL),
                            body=tr("ZETA will read only the text on the screen again. You can "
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
                out = og.remove(vision.VISION_MODEL)
                vision.prune_projectors()
                return out
            _in_thread(job, done)
        d.connect("response", answer)
        d.present(g.get_root())

    get.connect("clicked", download)
    cancel.connect("clicked", lambda *_: state.__setitem__("stop", True))
    remove.connect("clicked", ask_remove)
    refresh()
    return g
