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

import gi
gi.require_version("Adw", "1")
from gi.repository import Adw  # noqa: E402

from i18n import tr  # noqa: E402
from search import semantic  # noqa: E402
from ui.model_group import ModelGroup  # noqa: E402
from ui.page_tools import bg as _in_thread  # noqa: E402


def build_group(toast):
    """The "Search by meaning" group; toast(text) shows a confirmation."""
    mg = ModelGroup(
        semantic.MODEL,
        tr("Search by meaning (optional, {size} GB)").format(size="%.1f" % semantic.DOWNLOAD_GB),
        tr("With this model, search and ZETA also find documents that say the same thing in "
           "other words: “rental contract” finds the lease, “car insurance” the policy. "
           "Your documents are prepared only while the computer is plugged in and the "
           "screen is locked, and nothing leaves this computer."),
        toast)
    prepare = Adw.SwitchRow(title=tr("Prepare documents while I'm away"), visible=False)
    mg.group.add(prepare)
    state = {"busy": False}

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
        mg.get.set_visible(not have)
        mg.remove.set_visible(have)
        prepare.set_visible(have)
        state["busy"] = True
        prepare.set_active(not semantic.load_config()["paused"])
        state["busy"] = False
        if have:
            mg.row.set_subtitle(tr("Installed: search finds documents by what they mean."))
            show_progress()
        else:
            mg.row.set_subtitle(tr("Not installed. Download: {size} GB, from the Ollama library; it "
                                   "needs about 1 GB of free memory while it works.").format(
                                       size="%.1f" % semantic.DOWNLOAD_GB))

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

    def removed(out):
        if out[0]:
            semantic.forget()                 # the vectors are useless without it

    prepare.connect("notify::active", toggled)
    mg.connect(refresh,
               lambda _progress: semantic.update_todo_flag(),     # the timer may start preparing
               removed,
               tr("Search will find documents only by their words again. You can "
                  "download the model again."))
    return mg.group
