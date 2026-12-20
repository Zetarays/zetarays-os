# SPDX-License-Identifier: GPL-3.0-or-later
"""Settings › AI › ZETA uses the computer: what ZETA learned, and other apps.

Three rows added to the group of ui/computer_use_group.py:
  - the learned routines (intelligence/agent/computer_memory.py): their
    name, app and steps; rename, delete;
  - your notes about apps ("Firefox: the Save button is in the ⋮ menu"),
    read by a session only while that app is in front: add, forget;
  - "Let other apps on this computer use ZETA's hands" (zeta-mcp, off by
    default): turning it on explains the risk first; when on, where apps
    connect and a button that copies the token.
The texts are pure functions, tested without GTK (tools/tests/test_computer_memory.py).
"""
from i18n import ntr, tr


def routine_line(routine: dict) -> str:
    steps = int(routine.get("steps") or 0)
    count = ntr("{n} step", "{n} steps", steps).format(n=steps)
    app = routine.get("app_name") or tr("any app")
    return tr("{app}, {steps}").format(app=app, steps=count)


def parse_note(text: str):
    """(app, note) of "App: the note"; None when there is no app or no note."""
    app, sep, note = str(text or "").partition(":")
    app, note = " ".join(app.split()), " ".join(note.split())
    return (app, note) if sep and app and note else None


def mcp_warning() -> str:
    return tr("Off by default. When it is on, the apps you give the token to can read the window in front "
              "and act through ZETA, with ZETA's rules: never passwords or the lock screen, and sending, "
              "buying, paying or deleting is always confirmed by you in ZETA's window. What those apps do "
              "with what they read is up to them: an app that uses an online AI can send the window's text "
              "off this computer. Turn it on only for apps you trust.")


def connect_line(port: int, endpoint: str) -> str:
    return tr("Address: http://127.0.0.1:{port}{endpoint}, or the command zeta-mcp. Both need the "
              "token.").format(port=port, endpoint=endpoint)


def add(group, toast):
    """Adds the rows to `group`; returns refresh(), called when the page is shown."""
    import gi
    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import Adw, Gdk, GLib, Gtk
    from intelligence.agent import computer_memory as M
    from intelligence.agent import mcp_server as MCP
    from ui.page_tools import bg

    def filled(expander, kept, rows):
        for row in kept:
            expander.remove(row)
        kept[:] = rows
        for row in rows:
            expander.add_row(row)

    def button(icon, tip, action):
        b = Gtk.Button(icon_name=icon, tooltip_text=tip, valign=Gtk.Align.CENTER, css_classes=["flat"])
        b.connect("clicked", lambda _b: action())
        return b

    # -------------------------------------------------------- learned routines
    learned = Adw.ExpanderRow(title=tr("Learned routines"),
                              subtitle=tr("Tasks ZETA did once and can repeat without the model, checking "
                                          "every step. A text it typed is kept only if it was in your "
                                          "request."))
    routine_rows = []

    def rename(rid, name):
        bg(lambda: M.rename(rid, name), lambda ok: toast(tr("Renamed")) if ok is True else None)

    def show_routines(found):
        rows = []
        for r in found if isinstance(found, list) else []:
            row = Adw.EntryRow(title=GLib.markup_escape_text(routine_line(r)), text=r["name"],
                               show_apply_button=True)
            row.connect("apply", lambda w, rid=r["id"]: rename(rid, w.get_text()))
            row.add_suffix(button("user-trash-symbolic", tr("Delete"),
                                  lambda rid=r["id"]: bg(lambda: M.delete(rid), lambda _ok: refresh())))
            rows.append(row)
        filled(learned, routine_rows, rows or [Adw.ActionRow(title=tr("No routine yet."))])

    group.add(learned)

    # -------------------------------------------------------- notes about apps
    noted = Adw.ExpanderRow(title=tr("Notes about apps"),
                            subtitle=tr("Tips for ZETA about an app; it reads them only when that app is in "
                                        "front."))
    add_note = Adw.EntryRow(title=tr("Add a note: the app, a colon, the note"), show_apply_button=True)
    noted.add_row(add_note)
    note_rows = []

    def note_added(ok):
        if ok is True:
            refresh()
        else:
            toast(tr("Not kept: write the app, a colon and the note, without passwords or card numbers."))

    def new_note(row):
        found = parse_note(row.get_text())
        if found is None:
            note_added(False)
            return
        row.set_text("")
        bg(lambda: M.add_note(*found), note_added)

    add_note.connect("apply", new_note)

    def show_notes(found):
        rows = []
        for app, notes in found if isinstance(found, list) else []:
            row = Adw.ActionRow(title=GLib.markup_escape_text(app),
                                subtitle=GLib.markup_escape_text("\n".join(notes)))
            row.set_subtitle_lines(0)
            row.add_suffix(button("edit-clear-all-symbolic", tr("Forget"),
                                  lambda a=app: bg(lambda: M.forget_notes(a), lambda _ok: refresh())))
            rows.append(row)
        filled(noted, note_rows, rows or [Adw.ActionRow(title=tr("No notes yet."))])

    group.add(noted)

    # -------------------------------------------------------- other apps (MCP)
    others = Adw.SwitchRow(title=tr("Let other apps on this computer use ZETA's hands"), subtitle=mcp_warning())
    others.set_subtitle_lines(0)
    connect = Adw.ActionRow(title=tr("How apps connect"), subtitle=connect_line(MCP.PORT, MCP.ENDPOINT),
                            visible=False)
    connect.set_subtitle_lines(0)
    copy = Gtk.Button(label=tr("Copy token"), valign=Gtk.Align.CENTER)
    connect.add_suffix(copy)
    busy = {"set": False}

    def show_on(on):
        busy["set"] = True
        others.set_active(bool(on))
        busy["set"] = False
        connect.set_visible(bool(on))

    def turned(row, _p):
        if busy["set"]:
            return
        if not row.get_active():
            bg(MCP.turn_off, lambda _r: show_on(False))
            return
        d = Adw.AlertDialog(heading=tr("Let other apps use ZETA's hands?"), body=mcp_warning())
        d.add_response("no", tr("Cancel"))
        d.add_response("yes", tr("Turn on"))
        d.set_response_appearance("yes", Adw.ResponseAppearance.DESTRUCTIVE)

        def answer(_d, response):
            if response == "yes":
                bg(MCP.turn_on, lambda r: show_on(not isinstance(r, Exception)))
            else:
                show_on(False)
        d.connect("response", answer)
        d.present(group.get_root())

    def copy_token(_b):
        value = MCP.token()
        if value:
            Gdk.Display.get_default().get_clipboard().set(value)
            toast(tr("Token copied: paste it only into an app you trust."))

    others.connect("notify::active", turned)
    copy.connect("clicked", copy_token)
    group.add(others)
    group.add(connect)

    def refresh(*_a):
        bg(M.routines, show_routines)
        bg(M.all_notes, show_notes)
        bg(MCP.enabled, lambda on: show_on(on is True))

    return refresh
