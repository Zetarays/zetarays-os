# SPDX-License-Identifier: GPL-3.0-or-later
"""Settings › Power & Battery › Game mode (system/game_mode.py).

Two switches: "With games" (GameMode's start and end turn the extras on and
off by themselves) and "Game mode now" (by hand, for any game), plus how
to ask for GameMode in Steam and other launchers. The texts are pure
functions (tested without GTK).
"""
from i18n import tr
from system import game_mode


def intro():
    return tr("While you play: no notifications, full power and no file indexing in the background. "
              "Everything goes back as it was when the game closes.")


def now_subtitle(state):
    sources = state.get("sources") or []
    if "game" in sources:
        return tr("On: a game is running.")
    if sources:
        return tr("On until you turn it off.")
    return tr("For games that do not turn it on by themselves.")


def launch_hint():
    return tr("Games that know GameMode ask for it by themselves. For the others, start them with "
              "“gamemoderun”: in Steam, write {option} in the game's launch options.").format(
        option="“gamemoderun %command%”")


def group():
    import gi
    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import Adw, Gtk
    from ui.page_tools import bg

    class GameModeGroup(Adw.PreferencesGroup):
        def __init__(self):
            super().__init__(title=tr("Game mode"), description=intro())
            self._setting = False
            available = game_mode.installed()
            self.auto = Adw.SwitchRow(title=tr("With games"),
                                      subtitle=tr("Turns on by itself when a game asks for it") if available
                                      else tr("Not installed"),
                                      active=available and game_mode.load_config()["automatic"])
            self.auto.set_sensitive(available)
            self.auto.connect("notify::active", self._on_auto)
            self.add(self.auto)
            self.now = Adw.SwitchRow(title=tr("Game mode now"), subtitle="")
            self.now.connect("notify::active", self._on_now)
            self.add(self.now)
            hint = Gtk.Label(label=launch_hint(), wrap=True, xalign=0, css_classes=["dim-label", "caption"],
                             margin_top=8, selectable=True)
            self.add(hint)
            self.connect("map", lambda *_: self._read())

        def _read(self):
            st = game_mode.load_state()
            self._setting = True
            self.now.set_active(bool(st.get("sources")))
            self._setting = False
            self.now.set_subtitle(now_subtitle(st))

        def _on_auto(self, row, _p):
            on = row.get_active()

            def work():
                game_mode.save_config(on)
                if not on:
                    game_mode.turn_off("game", force=False)   # a game running now: back to normal
            bg(work, lambda _r: self._read())

        def _on_now(self, row, _p):
            if self._setting:
                return
            on = row.get_active()
            row.set_sensitive(False)

            def done(_res):
                row.set_sensitive(True)
                self._read()
            bg(lambda: game_mode.turn_on("manual") if on else game_mode.turn_off("manual"), done)

    return GameModeGroup()
