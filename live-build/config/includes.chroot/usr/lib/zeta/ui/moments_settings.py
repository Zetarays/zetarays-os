# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS — Settings › AI › ZETA speaks first (5.1).

  "ZETA can speak first"   off by default: download finished, low battery,
                           a break after two hours, a birthday tomorrow
                           (intelligence/nudges.py). Turning it on writes
                           the Downloads path unit and arms the break timer;
                           off removes them: nothing is left watching.
  "Say it aloud"           the voice too, not only the notification
  "Suggest routines"       on by default (opt-out): at login, at most once a
                           week, "every morning you open ...: one word?"
                           (intelligence/routines.py)
  Rules                    how many rules ZETA runs on events, and how to
                           see them (intelligence/rules.py)

The texts are pure functions (tested without GTK); build_group() makes the
group, and every change that runs systemctl is done in a thread.
"""
import threading

from i18n import ntr, tr


def describe_moments(s: dict) -> str:
    """The subtitle of the main switch."""
    if not s.get("enabled"):
        return tr("Off: ZETA speaks only when you ask. When on, she tells you when a download "
                  "finishes, the battery is low, you have been at the computer for two hours, or "
                  "someone's birthday is tomorrow.")
    return tr("On: at most {n} a day, never in Do Not Disturb, in guest mode, over a full-screen "
              "window or between {start}:00 and {end}:00.").format(
        n=s.get("per_day", 3), start=s.get("quiet_from", 22), end=s.get("quiet_to", 8))


def describe_rules(rules: list) -> str:
    if not rules:
        return tr("No rules yet. Say for example “when I connect the headphones, set the volume to 30%”.")
    return ntr("{n} rule. Ask ZETA “what rules do you have?” to hear it.",
               "{n} rules. Ask ZETA “what rules do you have?” to hear them.", len(rules)).format(n=len(rules))


def build_group(toast):
    import gi
    gi.require_version("Adw", "1")
    from gi.repository import Adw, GLib
    from intelligence import nudges, routines, rules

    g = Adw.PreferencesGroup(
        title=tr("ZETA speaks first"),
        description=tr("Only on real events, and only what you allow. Everything stays on this computer."))
    s = nudges.settings()
    main = Adw.SwitchRow(title=tr("ZETA can speak first"), subtitle=describe_moments(s))
    main.set_active(bool(s["enabled"]))
    voice = Adw.SwitchRow(title=tr("Say it aloud"),
                          subtitle=tr("Besides the notification, ZETA says it with her voice."))
    voice.set_active(bool(s["voice"]))
    voice.set_sensitive(bool(s["enabled"]))

    def done(want, ok):
        main.set_sensitive(True)
        if not ok:
            main.handler_block(handler)
            main.set_active(not want)
            main.handler_unblock(handler)
            toast(tr("Choice not saved."))
        current = nudges.settings()
        main.set_subtitle(describe_moments(current))
        voice.set_sensitive(bool(current["enabled"]))
        return False

    def toggled(row, _p):
        row.set_sensitive(False)          # until systemctl has answered
        want = row.get_active()

        def work():
            ok = nudges.set_enabled(want)
            GLib.idle_add(done, want, ok)
        threading.Thread(target=work, daemon=True).start()

    handler = main.connect("notify::active", toggled)
    voice.connect("notify::active", lambda r, _p: nudges.save_settings({"voice": r.get_active()})
                  or toast(tr("Choice not saved.")))

    suggest = Adw.SwitchRow(title=tr("Suggest routines"),
                            subtitle=tr("At login, at most once a week: “every morning you open these "
                                        "apps: shall I make it one word?”. Off: nothing is noted."))
    suggest.set_active(not routines.is_off())
    suggest.connect("notify::active", lambda r, _p: routines.set_off(not r.get_active())
                    or toast(tr("Choice not saved.")))

    count = Adw.ActionRow(title=tr("Rules"), subtitle=describe_rules(rules.load_rules()))
    for row in (main, voice, suggest, count):
        g.add(row)
    return g
