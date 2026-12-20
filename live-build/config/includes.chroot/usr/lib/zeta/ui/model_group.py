# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS — the Settings group of an optional Ollama model, shared by
ui/vision_settings.py and ui/semantic_settings.py.

The model's row has Download and Remove; while it downloads, a row with the
progress bar and Cancel shows under it (Cancel keeps the parts already
downloaded: the next click resumes). Remove asks first. The page keeps what
is its own: how the row shows the state, what runs after the download and
after the removal.
"""

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk  # noqa: E402

from i18n import tr  # noqa: E402
from intelligence import ollama_manager as og  # noqa: E402
from ui.page_tools import bar_progress, bg  # noqa: E402


class ModelGroup:
    """group (Adw.PreferencesGroup), row, get and remove (its buttons) for the
    page's refresh(); connect() wires the buttons."""

    def __init__(self, model, title, description, toast):
        self.model = model
        self.toast = toast
        self.refresh = None
        self.stop = False
        self.group = Adw.PreferencesGroup(title=title, description=description)
        self.row = Adw.ActionRow(title=model, subtitle="…")
        self.get = Gtk.Button(label=tr("Download"), valign=Gtk.Align.CENTER, css_classes=["suggested-action"])
        self.remove = Gtk.Button(label=tr("Remove"), valign=Gtk.Align.CENTER, visible=False)
        self.row.add_suffix(self.get)
        self.row.add_suffix(self.remove)
        self.group.add(self.row)
        self.progress_row = Adw.ActionRow(title=tr("Downloading {name}").format(name=model), visible=False)
        self.bar = Gtk.ProgressBar(valign=Gtk.Align.CENTER, hexpand=True, show_text=True)
        self.cancel = Gtk.Button(label=tr("Cancel"), valign=Gtk.Align.CENTER)
        self.progress_row.add_suffix(self.bar)
        self.progress_row.add_suffix(self.cancel)
        self.group.add(self.progress_row)
        self.progress = bar_progress(self.bar)

    def connect(self, refresh, after_download, after_remove, remove_body):
        """refresh(): show the state (called now and after each change).
        after_download(progress): in the download's thread, once the model
        is in. after_remove(outcome): in the removal's thread, with Ollama's
        (ok, message). remove_body: the text of the «Remove?» dialog."""
        self.refresh = refresh
        self.get.connect("clicked", lambda _b: self._download(after_download))
        self.cancel.connect("clicked", lambda *_: setattr(self, "stop", True))
        self.remove.connect("clicked", lambda _b: self._ask_remove(after_remove, remove_body))
        refresh()

    def _told(self, res):
        self.toast(res[1] if isinstance(res, tuple) else str(res))
        self.refresh()

    def _download(self, after_download):
        self.stop = False
        self.get.set_sensitive(False)
        self.progress_row.set_visible(True)
        self.bar.set_fraction(0)
        self.bar.set_text(tr("starting…"))

        def job():
            ok, msg = og.download(self.model, self.progress, lambda: self.stop)
            if ok:
                after_download(self.progress)
            return ok, msg

        def done(res):
            self.get.set_sensitive(True)
            self.progress_row.set_visible(False)
            self._told(res)
        bg(job, done)

    def _ask_remove(self, after_remove, body):
        d = Adw.AlertDialog(heading=tr("Remove {name}?").format(name=self.model), body=body)
        d.add_response("no", tr("Cancel"))
        d.add_response("yes", tr("Remove"))
        d.set_response_appearance("yes", Adw.ResponseAppearance.DESTRUCTIVE)

        def answer(_d, r):
            if r != "yes":
                return

            def job():
                out = og.remove(self.model)
                after_remove(out)
                return out
            bg(job, self._told)
        d.connect("response", answer)
        d.present(self.group.get_root())
