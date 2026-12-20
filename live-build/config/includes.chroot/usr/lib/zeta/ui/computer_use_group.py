# SPDX-License-Identifier: GPL-3.0-or-later
"""Settings › AI › ZETA uses the computer (6.0, system/computer_settings.py).

On/off, the mode (Guide, Background, Drive: Drive is explained the first
time it is chosen), "ask before every action", the apps ZETA never touches,
the model the sessions use (intelligence/vision.computer_model) with the
recommended download and its size from the pinned manifest, and the latest
sessions (steps and results, never the typed text). The texts are pure
functions, tested without GTK (tools/tests/test_computer_models.py).
"""
from i18n import fmt_number, ntr, tr
from system import computer_settings as CS


def intro():
    return tr("ZETA can do things for you in the apps on the screen: fill in a form, find a setting, "
              "book a table. It shows every step, asks before anything sensitive, stops when you "
              "press Esc twice and pauses when you move the mouse or type.")


def mode_title(mode):
    return {"guide": tr("Guide"), "background": tr("Background"), "drive": tr("Drive")}[mode]


def mode_subtitle(mode):
    return {
        "guide": tr("ZETA shows where to click, and you click."),
        "background": tr("ZETA presses buttons and fills in fields through the apps, without moving "
                         "your pointer."),
        "drive": tr("ZETA also moves the pointer and types, like a person at the keyboard."),
    }[mode]


def drive_explanation():
    return tr("In Drive mode ZETA moves the pointer and types on its own, with a border around the "
              "screen while it works. Press Esc twice to stop it at once; moving the mouse or typing "
              "pauses it. It always asks before sending, buying, paying or deleting, and it never "
              "types passwords.")


def model_subtitle(model, sees):
    if not model:
        return tr("No model installed yet.")
    if sees:
        return tr("{model}: it sees the screen and works in any app.").format(model=model)
    return tr("{model}: it works with the buttons and fields the apps describe, without looking at "
              "the screen.").format(model=model)


def download_gb(model):
    """The download size of a pinned model in GB (0.0 when it has no pin)."""
    from intelligence import model_store
    try:
        return model_store.total_size(model_store.load_pin(model)) / 1e9
    except model_store.StoreError:
        return 0.0


def download_subtitle(model, gb):
    size = fmt_number(gb, 1)
    return tr("Recommended for this computer: {model}, {size} GB to download. It reads screens "
              "better, also web pages and apps that do not describe their buttons.").format(
        model=model, size=size)


def session_line(session):
    mark = "✓" if session.get("ok") else "✗"
    steps = int(session.get("steps", 0) or 0)
    line = ntr("{mark} {time}: {n} step", "{mark} {time}: {n} steps", steps).format(
        mark=mark, time=session.get("t", ""), n=steps)
    apps = ", ".join(session.get("apps") or [])
    return line + (" · " + apps if apps else "")


def build_group(toast, download):
    """The group; toast(text) confirms, download(name) starts a model
    download in the Ollama section of the page (its progress bar)."""
    import gi
    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import Adw, GLib, GObject, Gtk
    from intelligence import vision
    from ui.page_tools import bg, whole_text_factory

    settings = CS.load()
    g = Adw.PreferencesGroup(title=tr("ZETA uses the computer"), description=intro())
    busy = {"set": False}

    def store(changes, done=None):
        bg(lambda: CS.save(changes), done)

    enabled = Adw.SwitchRow(title=tr("Let ZETA use the computer"), active=settings["enabled"])
    enabled.connect("notify::active", lambda r, _p: store({"enabled": r.get_active()}))
    g.add(enabled)

    mode = Adw.ComboRow(title=tr("Mode"), model=Gtk.StringList.new([mode_title(m) for m in CS.MODES]))
    mode.set_subtitle_lines(0)
    mode.set_factory(whole_text_factory())       # the mode name whole, also in Italian

    def show_mode(name):
        busy["set"] = True
        mode.set_selected(CS.MODES.index(name))
        mode.set_subtitle(mode_subtitle(name))
        busy["set"] = False
        settings["mode"] = name

    def ask_drive():
        d = Adw.AlertDialog(heading=tr("Let ZETA drive?"), body=drive_explanation())
        d.add_response("no", tr("Cancel"))
        d.add_response("yes", tr("Turn on"))
        d.set_response_appearance("yes", Adw.ResponseAppearance.SUGGESTED)

        def answer(_d, response):
            if response == "yes":
                settings["drive_explained"] = True
                store({"mode": "drive", "drive_explained": True})
                show_mode("drive")
            else:
                show_mode(settings["mode"])
        d.connect("response", answer)
        d.present(g.get_root())

    def mode_changed(row, _p):
        if busy["set"]:
            return
        name = CS.MODES[row.get_selected()]
        if name == "drive" and not settings["drive_explained"]:
            ask_drive()
            return
        store({"mode": name})
        show_mode(name)

    show_mode(settings["mode"])
    mode.connect("notify::selected", mode_changed)
    g.add(mode)

    ask = Adw.SwitchRow(title=tr("Ask before every action"),
                        subtitle=tr("Off: ZETA asks only before sending, buying, paying, deleting or "
                                    "installing."),
                        active=settings["ask_every_action"])
    ask.connect("notify::active", lambda r, _p: store({"ask_every_action": r.get_active()}))
    g.add(ask)

    wait = Adw.SpinRow.new_with_range(0, CS.MAX_COUNTDOWN, 1)
    wait.set_title(tr("Seconds to cancel an action already allowed"))
    wait.set_subtitle(tr("After «Don't ask again for this app», ZETA still counts down before sending or deleting there. "
                      "0: no countdown."))
    wait.set_value(settings["countdown_seconds"])
    wait.connect("notify::value", lambda r, _p: store({"countdown_seconds": int(r.get_value())}))
    g.add(wait)

    apps = Adw.ExpanderRow(title=tr("Apps ZETA never touches"))
    add = Adw.EntryRow(title=tr("Add an app (its name or window class)"), show_apply_button=True)
    apps.add_row(add)
    app_rows = []

    def show_apps(names):
        for row in app_rows:
            apps.remove(row)
        app_rows.clear()
        settings["never_apps"] = names
        apps.set_subtitle(tr("None") if not names else ", ".join(names)[:80])
        for name in names:
            row = Adw.ActionRow(title=GLib.markup_escape_text(name))
            drop = Gtk.Button(label=tr("Remove"), valign=Gtk.Align.CENTER)
            drop.connect("clicked", lambda _b, n=name: store(
                {"never_apps": [a for a in settings["never_apps"] if a != n]},
                lambda res: show_apps(res["never_apps"]) if isinstance(res, dict) else None))
            row.add_suffix(drop)
            apps.add_row(row)
            app_rows.append(row)

    def add_app(row):
        name = row.get_text().strip()
        if not name:
            return
        row.set_text("")
        store({"never_apps": settings["never_apps"] + [name]},
              lambda res: show_apps(res["never_apps"]) if isinstance(res, dict) else None)

    add.connect("apply", add_app)
    show_apps(settings["never_apps"])
    g.add(apps)
    for row in (mode, ask, apps):          # the choices count only while it is on
        enabled.bind_property("active", row, "sensitive", GObject.BindingFlags.SYNC_CREATE)

    model_row = Adw.ActionRow(title=tr("Model"), subtitle="…")
    model_row.set_subtitle_lines(0)
    get = Gtk.Button(label=tr("Download"), valign=Gtk.Align.CENTER, css_classes=["suggested-action"],
                     visible=False)
    model_row.add_suffix(get)
    g.add(model_row)
    wanted = {"model": ""}

    def model_job():
        name, sees = vision.computer_model()
        offer = vision.computer_download(name if sees else "")
        return name, sees, offer, download_gb(offer) if offer else 0.0

    def show_model(res):
        if isinstance(res, Exception):
            model_row.set_subtitle(str(res))
            return
        name, sees, offer, gb = res
        wanted["model"] = offer
        lines = [model_subtitle(name, sees)] + ([download_subtitle(offer, gb)] if offer and gb else [])
        model_row.set_subtitle(GLib.markup_escape_text("\n".join(lines)))
        get.set_visible(bool(offer and gb))
        get.set_sensitive(True)

    def start_download(_b):
        get.set_sensitive(False)
        download(wanted["model"])
        toast(tr("Downloading {name}: the progress is in the Ollama section.").format(name=wanted["model"]))

    get.connect("clicked", start_download)

    sessions = Adw.ExpanderRow(title=tr("Recent sessions"),
                               subtitle=tr("Steps, results and apps only, never what ZETA typed."))
    session_rows = []

    def show_sessions(found):
        for row in session_rows:
            sessions.remove(row)
        session_rows.clear()
        for s in (found if isinstance(found, list) else []) or [{}]:
            row = Adw.ActionRow(title=GLib.markup_escape_text(session_line(s) if s else tr("No session yet.")))
            sessions.add_row(row)
            session_rows.append(row)

    g.add(sessions)
    from ui import computer_memory_rows
    learned = computer_memory_rows.add(g, toast)     # routines, app notes, other apps (zeta-mcp)

    def refresh(*_a):
        bg(model_job, show_model)
        bg(CS.read_sessions, show_sessions)
        learned()

    g.connect("map", refresh)
    return g
