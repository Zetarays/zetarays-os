# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS — Settings › AI › Memory › "What I know about you".

Every long-term memory ZETA has about the user, each one editable and
deletable; the name ZETA calls the user; the switch "Remember by herself"
(the automatic memory of 5.0, intelligence/memory.py); since 5.1 the
corrections ZETA learned ("no, I meant the Work folder",
agent/cap_learn.py), each one deletable; export; "Forget everything" with a
confirmation. Everything is read from and written to the
local store (intelligence/store.py) in a thread: the window never waits.

The pure part (what each row says) is rows() and correction_rows(), tested
without GTK by tools/tests/test_character.py and test_a2_corrections.py.
"""
import os
import threading
import time

from i18n import ntr, tr
from intelligence import memory as M
from intelligence import store


def summary(facts, name: str) -> str:
    """The subtitle of the row that opens the page: «4 memories · I call you Fra»."""
    parts = [ntr("{n} memory", "{n} memories", len(facts)).format(n=len(facts)) if facts
             else tr("nothing yet")]
    if name:
        parts.append(tr("I call you {name}").format(name=name))
    return " · ".join(parts)


def rows(facts) -> list:
    """(fact id, title, text) of each memory, newest first: the title says
    when it was saved and whether ZETA learned it by herself."""
    out = []
    for f in facts:
        day = time.strftime("%Y-%m-%d", time.localtime(f.created))
        title = tr("learned by ZETA on {date}").format(date=day) if f.auto else day
        out.append((f.id, title, f.text))
    return out


def correction_rows(corrections) -> list:
    """(correction id, title, subtitle) of each correction ZETA learned:
    the words as said, and what they do now."""
    from intelligence.agent import cap_learn
    out = []
    for c in corrections:
        day = time.strftime("%Y-%m-%d", time.localtime(c.created))
        out.append((c.id, "“%s”" % c.said, tr("{action} · learned on {date}").format(
            action=cap_learn.describe(c.capability, c.arguments), date=day)))
    return out


def _in_thread(job, done):
    """job() in a thread; done(result) back on the window's thread."""
    from gi.repository import GLib

    def worker():
        try:
            r = job()
        except Exception as e:  # noqa: BLE001 - no error may bring Settings down
            r = e
        GLib.idle_add(lambda: (done(r), False)[1])
    threading.Thread(target=worker, daemon=True).start()


class KnowPage:
    """The page, shown as a dialog over Settings. `on_close()` lets the AI
    page refresh its own summary row."""

    def __init__(self, window, on_close=None):
        import gi
        gi.require_version("Gtk", "4.0")
        gi.require_version("Adw", "1")
        from gi.repository import Adw, Gtk
        self.Adw, self.Gtk = Adw, Gtk
        self.w = window
        self.on_close = on_close
        # taller than the default (about 400 px): the memories were one at a time
        self.dialog = Adw.PreferencesDialog(title=tr("What I know about you"), content_height=640)
        page = Adw.PreferencesPage()
        page.add(self._about_group())
        self.facts_group = Adw.PreferencesGroup(title=tr("Memories"))
        self._fact_rows = []
        add = Adw.EntryRow(title=tr("Add a memory (e.g. I prefer short answers)"), show_apply_button=True)
        add.connect("apply", self._add)
        self.add_row = add
        page.add(self.facts_group)
        self.corrections_group = Adw.PreferencesGroup(
            title=tr("Corrections"),
            description=tr("When you correct ZETA right after a command (“no, I meant the Work folder”), "
                           "she does it the right way next time."))
        self._correction_rows = []
        page.add(self.corrections_group)
        page.add(self._actions_group())
        self.dialog.add(page)
        self.dialog.connect("closed", lambda _d: self.on_close() if self.on_close else None)
        self.refresh()

    def present(self):
        self.dialog.present(self.w)

    def toast(self, text):
        self.dialog.add_toast(self.Adw.Toast.new(text))

    # --- the switch and the name ------------------------------------------
    def _about_group(self):
        Adw = self.Adw
        mem = M.Memory()
        g = Adw.PreferencesGroup(
            description=tr("Everything here stays on this computer, in a file only you can read. "
                           "Each question gets only the memories that match it."))
        auto = Adw.SwitchRow(
            title=tr("Remember by herself"),
            subtitle=tr("What you tell ZETA about yourself (where you live, your work, your family and "
                        "their birthdays, your allergies, what you like) is kept without asking, and she "
                        "says so. Never passwords, codes, numbers, contact details or health details."))
        auto.set_active(mem.auto)
        auto.connect("notify::active", lambda w, _p: M.Memory().set_auto(w.get_active()))
        g.add(auto)
        account = M.account_name()
        title = (tr("Name ZETA calls you (empty: {name})").format(name=account) if account
                 else tr("Name ZETA calls you"))
        self.name_row = Adw.EntryRow(title=title, show_apply_button=True)
        self.name_row.set_text(M.said_name()[0])
        self.name_row.connect("apply", self._set_name)
        g.add(self.name_row)
        return g

    def _set_name(self, row):
        text = row.get_text().strip()

        def done(saved):
            if isinstance(saved, Exception) or (text and not saved):
                self.toast(tr("That doesn't look like a name"))
                return
            row.set_text(saved)
            self.toast(tr("Saved"))
        _in_thread(lambda: M.Memory().set_name(text), done)

    # --- the memories -----------------------------------------------------
    def refresh(self):
        def done(found):
            if isinstance(found, Exception):
                self.toast(tr("Error: {error}").format(error=found))
                return
            facts, corrections = found
            self._show(facts)
            self._show_corrections(corrections)
        _in_thread(lambda: (store.list_facts(), store.list_corrections()), done)

    def _show_corrections(self, corrections):
        Adw, Gtk = self.Adw, self.Gtk
        for row in self._correction_rows:
            self.corrections_group.remove(row)
        self._correction_rows = []
        items = correction_rows(corrections)
        if not items:
            row = Adw.ActionRow(title=tr("None yet"))
            self.corrections_group.add(row)
            self._correction_rows.append(row)
            return
        for cid, title, subtitle in items:
            row = Adw.ActionRow(title=title, subtitle=subtitle)
            rm = Gtk.Button(icon_name="edit-delete-symbolic", valign=Gtk.Align.CENTER,
                            css_classes=["flat"], tooltip_text=tr("Forget this correction"))
            rm.connect("clicked", lambda _b, cid=cid: _in_thread(
                lambda: store.delete_correction(cid), lambda _r: (self.toast(tr("Forgotten")), self.refresh())))
            row.add_suffix(rm)
            self.corrections_group.add(row)
            self._correction_rows.append(row)

    def _show(self, facts):
        Adw, Gtk = self.Adw, self.Gtk
        for row in self._fact_rows:
            self.facts_group.remove(row)
        self._fact_rows = []
        self.facts_group.set_description(
            ntr("{n} memory", "{n} memories", len(facts)).format(n=len(facts)) if facts
            else tr("Nothing yet. Tell ZETA something about yourself, or add it here."))
        for fid, title, text in rows(facts):
            row = Adw.EntryRow(title=title, show_apply_button=True)
            row.set_text(text)
            row.connect("apply", lambda r, fid=fid: self._edit(fid, r))
            rm = Gtk.Button(icon_name="edit-delete-symbolic", valign=Gtk.Align.CENTER,
                            css_classes=["flat"], tooltip_text=tr("Forget this"))
            rm.connect("clicked", lambda _b, fid=fid: _in_thread(
                lambda: store.delete_fact(fid), lambda _r: (self.toast(tr("Forgotten")), self.refresh())))
            row.add_suffix(rm)
            self.facts_group.add(row)
            self._fact_rows.append(row)
        self.facts_group.add(self.add_row)
        self._fact_rows.append(self.add_row)

    def _edit(self, fid, row):
        text = row.get_text().strip()
        if M.sensitive(text):
            self.toast(tr("Not saved: ZETA doesn't keep passwords, codes or numbers"))
            self.refresh()
            return

        def done(res):
            outcome = res[1] if isinstance(res, tuple) else "error"
            self.toast({"updated": tr("Saved"), "duplicate": tr("Already remembered"),
                        "empty": tr("Not saved")}.get(outcome, tr("Not saved")))
            self.refresh()
        if not text:
            _in_thread(lambda: store.delete_fact(fid), lambda _r: (self.toast(tr("Forgotten")), self.refresh()))
            return
        _in_thread(lambda: store.update_fact(fid, M.Memory._without_secrets(text)), done)

    def _add(self, line):
        text = line.get_text().strip()
        if not text:
            return
        if M.sensitive(text):
            self.toast(tr("Not saved: ZETA doesn't keep passwords, codes or numbers"))
            return

        def done(res):
            outcome = res[1] if isinstance(res, tuple) else "error"
            if outcome in ("added", "updated"):
                line.set_text("")
                self.toast(tr("Memory saved"))
            elif outcome == "duplicate":
                self.toast(tr("Already remembered"))
            elif outcome == "full":
                self.toast(tr("The memory is full: remove something first"))
            else:
                self.toast(tr("Not saved"))
            self.refresh()
        _in_thread(lambda: store.add_fact(M.Memory._without_secrets(text)), done)

    # --- export, forget everything ------------------------------------------
    def _actions_group(self):
        Adw, Gtk = self.Adw, self.Gtk
        g = Adw.PreferencesGroup()
        row = Adw.ActionRow(title=tr("Everything ZETA remembers"),
                            subtitle=tr("A copy in Documents, or delete it all"))
        export = Gtk.Button(label=tr("Export"), valign=Gtk.Align.CENTER,
                            tooltip_text=tr("Saves everything ZETA remembers in Documents, as a JSON file"))
        export.connect("clicked", self._export)
        forget = Gtk.Button(label=tr("Forget Everything…"), valign=Gtk.Align.CENTER,
                            css_classes=["destructive-action"])
        forget.connect("clicked", self._forget_everything)
        row.add_suffix(export)
        row.add_suffix(forget)
        g.add(row)
        return g

    def _export(self, _b):
        from gi.repository import GLib
        folder = GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_DOCUMENTS) or os.path.expanduser("~")
        dest = os.path.join(folder, "zeta-memory-%s.json" % time.strftime("%Y-%m-%d-%H%M"))
        _in_thread(lambda: store.export(dest), lambda ok: self.toast(
            tr("Saved in {path}").format(path=dest) if ok is True else tr("Not saved")))

    def _forget_everything(self, _b):
        Adw = self.Adw
        d = Adw.AlertDialog(heading=tr("Forget everything ZETA knows about you?"),
                            body=tr("All the memories, the corrections ZETA learned and the name ZETA "
                                    "calls you are deleted from this computer. It cannot be undone. The "
                                    "conversation is kept: you can clear it in Settings › AI › Memory."))
        d.add_response("no", tr("Cancel"))
        d.add_response("forget", tr("Forget Everything"))
        d.set_response_appearance("forget", Adw.ResponseAppearance.DESTRUCTIVE)

        def answer(_d, r):
            if r != "forget":
                return

            def done(_x):
                self.name_row.set_text("")
                self.toast(tr("Memory cleared"))
                self.refresh()
            _in_thread(lambda: M.Memory().clear("facts"), done)
        d.connect("response", answer)
        d.present(self.dialog)


def present(window, on_close=None) -> KnowPage | None:
    from intelligence import guest
    if guest.active():
        # guest mode: the owner's memories stay closed here too
        import gi
        gi.require_version("Adw", "1")
        from gi.repository import Adw
        dialog = Adw.AlertDialog(heading=tr("What I know about you"), body=guest.refusal())
        dialog.add_response("close", tr("Close"))
        dialog.present(window)
        return None
    page = KnowPage(window, on_close)
    page.present()
    return page
