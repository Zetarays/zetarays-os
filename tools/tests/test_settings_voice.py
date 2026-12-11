#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for Settings by voice (5.0): usr/lib/zeta/intelligence/agent/
cap_settings.py and cap_system.py, and their place in agent/understanding.py.

  1. phrase -> capability + arguments (Italian and English, language data in
     data/settings-voice.json), and chat sentences that change nothing;
  2. what each capability says and does, with the back-ends of the Settings
     pages replaced by a fake world kept in memory: the value is read back,
     the answer says it, Outcome.data["undo"] brings the old one back and is
     refused once the value was changed again;
  3. the pure logic of cap_system (web search address, durations, ready answers).

Nothing of the user's is touched: HOME is a temporary folder and no command
runs. What needs a real desktop (Hyprland, Thunar, zeta-appearance) is in
.cache/v50/reports/settings.md.

    python3 tools/tests/test_settings_voice.py
"""
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
CHROOT = os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot")
sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))
os.environ.setdefault("ZETA_I18N_DATA", os.path.join(CHROOT, "usr", "share", "zeta", "i18n-data"))
TMP = os.path.realpath(tempfile.mkdtemp(prefix="zeta-settings-voice-test-"))
os.environ["HOME"] = TMP
os.environ["XDG_DATA_HOME"] = os.path.join(TMP, ".local", "share")
os.environ.pop("XDG_CONFIG_HOME", None)
for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES"):
    os.environ.pop(name, None)
os.environ["LANG"] = "C"                       # the answers below are checked in English

from intelligence.agent import agent, cap_settings as CS, cap_system as CY, cap_undo as U  # noqa: E402
from intelligence.agent import capabilities as C, state as S  # noqa: E402
from intelligence.agent.understanding import understanding  # noqa: E402

passed = failed = 0


def check(label, ok, detail=""):
    global passed, failed
    if ok:
        passed += 1
    else:
        failed += 1
        print("FAIL %s %s" % (label, detail))


with open(os.path.join(HERE, "data", "settings-voice.json"), encoding="utf-8") as f:
    PHRASES = json.load(f)

MINE = {n for n, c in C.REGISTRY.items() if c.execute.__module__ in (CS.__name__, CY.__name__)}

# --- 1. understanding ---------------------------------------------------------------
check("enough Italian phrases", len(PHRASES["it"]) >= 60, len(PHRASES["it"]))
check("enough English phrases", len(PHRASES["en"]) >= 40, len(PHRASES["en"]))
check("enough chat sentences", len(PHRASES["chat"]) >= 40, len(PHRASES["chat"]))
for phrase, name, args in PHRASES["it"] + PHRASES["en"]:
    got = understanding(phrase)
    check("understood: %s" % phrase, got == [(name, args)], "%r != %r" % (got, [(name, args)]))
for phrase in PHRASES["chat"]:
    got = understanding(phrase) or []
    check("chat stays chat: %s" % phrase, not any(n in MINE for n, _a in got), got)

check("settings capabilities registered", {
    "set_text_size", "set_accent_color", "do_not_disturb", "set_keyboard_layout", "set_pointer_speed",
    "natural_scrolling", "set_display_scale", "set_power_mode", "set_lock_delay", "notification_sound",
    "show_hidden_files", "night_light_schedule", "set_language", "set_dock_position", "screen_off",
    "system_info", "uptime", "search_web", "how_to"} <= MINE, sorted(MINE))
check("undo check registered", U._CHECKS.get("setting") is CS.check_setting)
check("the old recognizer is gone", not os.path.exists(os.path.join(
    CHROOT, "usr", "lib", "zeta", "intelligence", "intents.py")))


# --- 2. a fake world for the back-ends ------------------------------------------------
class World:
    def __init__(self):
        self.appearance = {"font-size": "10", "cursor-size": "24", "scale": "auto", "auto-lock": "10",
                           "screen-off": "10", "notification-sound": "0", "dock-position": "bottom"}
        self.dnd = False
        self.accent = "#3A8DFF"
        self.profiles = {"active": "balanced", "available": ["power-saver", "balanced", "performance"]}
        self.night = {"enabled": False, "schedule": "sunset", "from": "20:00", "to": "07:00",
                      "temperature": 4500}
        self.input = {"sensitivity": 0.0, "natural_scroll": False, "touchpad_natural_scroll": True}
        self.layouts = ["it", "us"]
        self.active = 0
        self.hidden = False
        self.pages = []
        self.broken = set()                 # back-ends that accept the change but don't apply it


W = World()


def appearance_set(key, value):
    if key in W.broken:
        return True, ""
    W.appearance[key] = str(value)
    return True, ""


def dnd_set(on):
    if "dnd" not in W.broken:
        W.dnd = on
    return True, ""


def accent_set(color):
    W.accent = color
    return True, ""


class Power:
    @staticmethod
    def power_profiles():
        return dict(W.profiles)

    @staticmethod
    def set_power_profile(mode):
        W.profiles["active"] = mode


class NightLight:
    @staticmethod
    def load():
        return dict(W.night)

    @staticmethod
    def update(**values):
        W.night.update(values)
        return dict(W.night)

    @staticmethod
    def apply(conf):
        return True


class InputPage:
    @staticmethod
    def load():
        return dict(W.input)

    @staticmethod
    def save(prefs):
        W.input.update(prefs)

    @staticmethod
    def hypr_table(prefs):
        return {}

    @staticmethod
    def lua_literal(table):
        return "{}"

    @staticmethod
    def session_layouts():
        return ",".join(W.layouts), ""

    @staticmethod
    def layout_names():
        return {"it": "Italian", "us": "English (US)", "de": "German"}


def keyboards():
    return [{"main": True, "active_keymap": InputPage.layout_names()[W.layouts[W.active]],
             "active_layout_index": W.active}]


def switch_layout(index):
    W.active = index
    return True


def hidden_files_set(on):
    W.hidden = on
    return True, ""


def open_settings_page(page):
    W.pages.append(page)
    return C.Outcome(True, "opened")


CS.appearance_get = lambda: dict(W.appearance)
CS.appearance_set = appearance_set
CS.dnd_get = lambda: W.dnd
CS.dnd_set = dnd_set
CS.accent_get = lambda: W.accent
CS.accent_set = accent_set
CS.notification_sound_available = lambda: True
CS.power_module = lambda: Power
CS.night_light_module = lambda: NightLight
CS.input_page = lambda: InputPage
CS.hypr_eval = lambda code: True
CS.hypr_option = lambda name: None
CS.keyboards = keyboards
CS.switch_layout = switch_layout
CS.hidden_files_get = lambda: W.hidden
CS.hidden_files_set = hidden_files_set
CS.open_settings_page = open_settings_page
S.desktop_active = lambda: True
S.wait = lambda condition, seconds, step=0.2: bool(condition())


def run(phrase):
    """Understand a phrase and run it through the agent, as ZETA does."""
    acts = understanding(phrase)
    if not acts or len(acts) != 1:
        return None
    return agent.execute(acts[0][0], acts[0][1], None, origin="test")


def undo_round(label, phrase, read, said):
    """phrase changes the value; the answer says `said`; undo brings it back;
    a second undo after another change is refused."""
    before = read()
    out = run(phrase)
    check(label + ": done", out is not None and out.ok, out and out.message)
    if not out or not out.ok:
        return None
    check(label + ": says the value", said in out.message, out.message)
    undo = out.data.get("undo") or {}
    check(label + ": undo data", undo.get("capability") and isinstance(undo.get("arguments"), dict)
          and undo.get("check") == "setting" and undo.get("label"), undo)
    check(label + ": value changed", read() != before, read())
    check(label + ": check passes", CS.check_setting(undo.get("left")) is None)
    back = U.revert(undo)
    check(label + ": undone", back.ok and read() == before, "%s / %r" % (back.message, read()))
    return undo


undo_round("text size", "make the text bigger", lambda: W.appearance["font-size"], "12 points")
out = agent.execute("set_text_size", {"size": 20}, None, origin="test")
check("text size max", out.ok and "16 points" in out.message and W.appearance["font-size"] == "16", out.message)
check("text size normal", run("reset the text size").ok and W.appearance["font-size"] == "10")
undo_round("pointer size", "make the pointer bigger", lambda: W.appearance["cursor-size"], "32")
undo_round("lock delay", "lock the screen after 5 minutes", lambda: W.appearance["auto-lock"], "5 minutes")
undo_round("lock never", "never lock the screen", lambda: W.appearance["auto-lock"], "no longer locks")
undo_round("screen off delay", "turn off the screen after 1 hour", lambda: W.appearance["screen-off"], "1 hour")
undo_round("scale", "set the scale to 125%", lambda: W.appearance["scale"], "125%")
undo_round("scale bigger", "make the screen scale bigger", lambda: W.appearance["scale"], "%")
undo_round("bar", "move the bar to the top", lambda: W.appearance["dock-position"], "top")
undo_round("sounds", "turn on notification sounds", lambda: W.appearance["notification-sound"], "on")
undo_round("dnd", "enable do not disturb", lambda: W.dnd, "Do Not Disturb is on")
undo_round("accent", "make the accent color red", lambda: W.accent, "Red")
undo_round("accent extra", "make the accent color orange", lambda: W.accent, "Orange")
undo_round("power", "power saver mode", lambda: W.profiles["active"], "Power Saver")
undo_round("keyboard", "switch the keyboard to english", lambda: W.active, "English (US)")
undo_round("keyboard next", "next keyboard", lambda: W.active, "English (US)")
undo_round("pointer speed", "set the mouse speed to 70%", lambda: W.input["sensitivity"], "70%")
undo_round("pointer faster", "make the mouse faster", lambda: W.input["sensitivity"], "70%")
undo_round("scrolling", "turn on natural scrolling", lambda: (W.input["natural_scroll"],
                                                              W.input["touchpad_natural_scroll"]), "mouse")
undo_round("hidden files", "show hidden files", lambda: W.hidden, "shown")
undo_round("night light", "night light from 9 pm to 7 am", lambda: dict(W.night), "21:00 to 07:00")
undo_round("night sunset", "night light from sunset to sunrise", lambda: dict(W.night), "sunset")

# an undo never overwrites a newer choice
out = run("make the text bigger")
undo = out.data["undo"]
run("make the text bigger")
check("check refuses", CS.check_setting(undo["left"]) is not None)
back = U.revert(undo)
check("undo refused after a new change", not back.ok and W.appearance["font-size"] == "14", back.message)
out = agent.execute(undo["capability"], undo["arguments"], None, origin="test")
check("capability refuses too", not out.ok and out.data.get("changed"), out.message)
W.appearance["font-size"] = "10"

# already so / not applied / not available
check("already off", run("turn off do not disturb").message.startswith("Do Not Disturb is already off"))
W.broken.add("dnd")
out = run("turn on do not disturb")
check("not applied is not ok", not out.ok and "couldn't change" in out.message, out.message)
W.broken.discard("dnd")
W.layouts = ["it"]
out = run("switch the keyboard to german")
check("missing keyboard opens Language & Region", not out.ok and W.pages[-1] == "language", out.message)
W.layouts = ["it", "us"]
out = run("change the language to english")
check("language only opens the page", out.ok and W.pages[-1] == "language" and "english" in out.message,
      out.message)
W.profiles["available"] = ["power-saver", "balanced"]
out = run("switch to performance mode")
check("missing power mode", not out.ok and "Performance" in out.message, out.message)
out = run("auto-hide the dock")
check("dock auto-hide answered honestly", out.ok and "no automatic hiding" in out.message, out.message)
check("undo labels are texts", all(isinstance(CS._undo_label(n, {}), str) and CS._undo_label(n, {})
                                   for n in MINE))

# --- 3. cap_system pure logic --------------------------------------------------------------
check("search url", CY.search_url("black cats", "google") == "https://www.google.com/search?q=black+cats")
check("search url default", CY.search_url("cats", "nope").startswith("https://duckduckgo.com/?q=cats"))
check("wikipedia in the system language", "wikipedia.org" in CY.search_url("x", "wikipedia"))
check("duration minutes", CY._duration(5 * 60) == "5 minutes", CY._duration(300))
check("duration mixed", CY._duration(86400 + 2 * 3600 + 60) == "1 day, 2 hours and 1 minute",
      CY._duration(86400 + 2 * 3600 + 60))
check("duration zero", CY._duration(10) == "0 minutes", CY._duration(10))
opened = []
C.open_url = lambda a: (opened.append(a["url"]), C.Outcome(True, "ok"))[1]
out = run("search google for cats")
check("web search opens the browser", out.ok and opened and "cats" in opened[-1] and "Google" in out.message,
      out.message)
for topic in ("trash", "terminal", "dock_autohide", "open_file", "accent"):
    out = agent.execute("how_to", {"topic": topic}, None, origin="test")
    check("ready answer %s" % topic, out.ok and len(out.message) > 30, out.message)
check("no ready answer", not agent.execute("how_to", {"topic": "nope"}, None, origin="test").ok)
check("uptime from /proc", CY._uptime_seconds(os.path.join(TMP, "missing")) is None)
with open(os.path.join(TMP, "uptime"), "w") as f:
    f.write("3725.5 100.0\n")
check("uptime parsed", CY._uptime_seconds(os.path.join(TMP, "uptime")) == 3725.5)

shutil.rmtree(TMP, ignore_errors=True)
print("%d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
