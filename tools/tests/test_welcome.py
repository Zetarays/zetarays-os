#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA's first start and good morning (5.0): core/firstrun.py and
core/greeting.py, without GTK, network, voice or notifications.

The clock is always passed in (fixed datetimes, never "now"), so the
once-a-day rule is checked across midnight on any day the test runs.
The Italian answers are data: tools/tests/data/welcome.json.

    python3 tools/tests/test_welcome.py
"""
import json
import os
import sys
import tempfile
import threading
from datetime import datetime, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
CHROOT = os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot")
sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))
os.environ.setdefault("ZETA_I18N_DATA", os.path.join(CHROOT, "usr", "share", "zeta", "i18n-data"))
TMP = tempfile.mkdtemp(prefix="zeta-welcome-test-")
os.environ["HOME"] = TMP                       # nothing of the user's is read or written
os.environ["LANGUAGE"] = "en"
os.environ.pop("XDG_RUNTIME_DIR", None)

from core import firstrun, greeting  # noqa: E402
from core.firstrun import Welcome  # noqa: E402
from intelligence import reminders as R  # noqa: E402
from intelligence.sources import weather  # noqa: E402

IT = json.load(open(os.path.join(HERE, "data", "welcome.json"), encoding="utf-8"))

passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
        print("OK   " + name)
    else:
        failed += 1
        print("FAIL " + name + ("  (%s)" % (detail,) if detail != "" else ""))


ALL = ["intro", "name", "wifi", "town", "memory", "keys"]

# ================================================================= the plan
check("offline computer, web on: all six steps", firstrun.plan(False, True) == ALL, firstrun.plan(False, True))
check("connected: no Wi-Fi step", firstrun.plan(True, True) == ["intro", "name", "town", "memory", "keys"])
check("looking online off: no town step", firstrun.plan(True, False) == ["intro", "name", "memory", "keys"])
check("a town already saved: no town step", "town" not in firstrun.plan(False, True, place_saved=True))
check("never more than six steps", all(len(firstrun.plan(c, o, p)) <= 6
                                       for c in (0, 1) for o in (0, 1) for p in (0, 1)))
check("always starts with her name and ends with the keys",
      all(firstrun.plan(c, o)[0] == "intro" and firstrun.plan(c, o)[-1] == "keys" for c in (0, 1) for o in (0, 1)))

# ====================================================== clicks, no microphone
w = Welcome(ALL, "en", microphone=False, account_name="Alex")
check("starts at the first step", w.step == "intro" and w.number == 1 and w.count == 6)
check("intro says what she is: a program on this computer", "program" in w.text() and "computer" in w.text())
check("no microphone: the hint says to click, not to speak", "Click" in w.text() and "Say" not in w.text())
check("no Back on the first step", not w.can_go_back())
check("back on the first step stays there", w.click("back") == [("show",)] and w.step == "intro")
check("intro: Next", w.click("next") == [("show",)] and w.step == "name")
check("name: the field starts with the account's first name", w.takes_text() and w.prefill() == "Alex")
check("name: a placeholder", w.placeholder() == "Your name")
eff = w.click("next", "  anna ")
check("name typed: saved, capitalized", eff == [("name", "Anna"), ("show",)], eff)
check("name: then Wi-Fi, with a greeting", w.step == "wifi" and w.text().startswith("Nice to meet you, Anna."))
check("the note is said too", w.spoken().startswith("Nice to meet you, Anna."))
check("Back goes to the name", w.click("back") == [("show",)] and w.step == "name" and w.note == "")
check("an empty name field passes the step", w.click("next", "") == [("show",)] and w.step == "wifi")
check("Wi-Fi buttons: open settings first", [k for k, _ in w.buttons()] == ["yes", "no"])
eff = w.click("yes")
check("Wi-Fi yes: opens the network page and goes on", eff == [("wifi",), ("show",)] and w.step == "town", eff)
eff = w.click("next", "Leeds")
check("town typed: looked up, the step waits", eff == [("town", "Leeds")] and w.waiting and w.step == "town", eff)
check("answers are ignored while the town is looked up", w.answer("skip") == [] and not w.over)
eff = w.town_found(False, problem="I can't find a place called “Leeds”.")
check("town not found: the step stays with the reason",
      eff == [("show",)] and w.step == "town" and "can't find" in w.text() and not w.waiting, eff)
w.click("next", "Leeds")
eff = w.town_found(True, "Leeds (England, United Kingdom)")
check("town found: goes on and says which", eff == [("show",)] and w.step == "memory"
      and "Leeds (England, United Kingdom)" in w.text(), w.text())
eff = w.click("no")
check("memory no: automatic memory off", eff == [("memory", False), ("show",)] and w.step == "keys", eff)
check("keys: the real shortcuts", all(k in w.text() for k in ("Super + J", "Super + D", "Super + S")), w.text())
check("keys: said as words", "Super J" in w.spoken() and "+" not in w.spoken())
check("keys: one button", [k for k, _ in w.buttons()] == ["next"])
eff = w.click("next")
check("last step: finished", eff == [("end", "finished")] and w.over == "finished" and w.step == "")
check("nothing more after the end", w.click("next") == [] and w.answer("yes") == [] and w.skip() == [])

w = Welcome(ALL, "en")
w.click("next")
w.click("next")
w.click("no")                       # wifi: not now
check("Wi-Fi not now: no effect, next step", w.step == "town")
w.click("next", "Paris")
eff = w.town_found(False, problem="x", offline=True)
check("town offline: the step passes, she will ask with the weather",
      eff == [("show",)] and w.step == "memory" and "internet" in w.text(), w.text())
check("a town result for another step is ignored", w.town_found(True, "X") == [] and w.step == "memory")

# skip from every step
for i in range(6):
    w = Welcome(ALL, "en")
    for _ in range(i):
        w.click("next") if w.step not in ("wifi", "memory") else w.click("no")
    eff = w.click("skip")
    check("skip at step %d ends everything" % (i + 1), eff == [("end", "skipped")] and w.over == "skipped")

# =============================================================== by voice
w = Welcome(ALL, "en", microphone=True)
check("with a microphone the hint says to speak", "Say “skip”" in w.text())
check("anything said at the intro goes on", w.answer("hello there") == [("show",)] and w.step == "name")
eff = w.answer("My name is John.")
check("“My name is John.”", eff[:1] == [("name", "John")], eff)
check("“go back”", w.answer("go back") == [("show",)] and w.step == "name")
check("“call me Jo”", w.answer("call me Jo")[:1] == [("name", "Jo")])
check("“repeat” says the step again", w.answer("repeat") == [("show",)] and w.step == "wifi" and w.note == "")
eff = w.answer("maybe tomorrow we will see")
check("unclear yes/no: asks again, same step", eff == [("show",)] and w.step == "wifi" and "yes" in w.note, w.note)
check("“yes please” opens the network page", w.answer("yes please") == [("wifi",), ("show",)])
eff = w.answer("I live in Leeds")
check("“I live in Leeds”", eff == [("town", "Leeds")], eff)
w.town_found(True, "Leeds")
check("“sure” turns the memory on", w.answer("sure")[:1] == [("memory", True)])
check("“skip” ends the welcome", w.answer("Skip!") == [("end", "skipped")])
check("an empty answer does nothing", Welcome(ALL).answer("  ") == [])
w = Welcome(ALL, "en")
w.click("next")
eff = w.answer("123 456")
check("a name that is not a name is asked again", eff == [("show",)] and w.step == "name"
      and "didn't catch" in w.text(), w.text())
eff = w.click("next", "12345")
check("…and typed: asked to write just the first name", eff == [("show",)] and "first name" in w.text())
check("“no” at the name step passes it", w.answer("no") == [("show",)] and w.step == "wifi")

# Italian, from the data file
for said_text, want in IT["names"]:
    check("it name %r -> %r" % (said_text, want), firstrun.name_from(said_text, "it") == want,
          firstrun.name_from(said_text, "it"))
for said_text, want in IT["towns"]:
    check("it town %r -> %r" % (said_text, want), firstrun.town_from(said_text, "it") == want,
          firstrun.town_from(said_text, "it"))
for key in ("skip", "next", "back", "repeat", "yes", "no"):
    for said_text in IT[key]:
        check("it %s: %r" % (key, said_text), firstrun.said(said_text, key, "it"))
check("English still works in Italian", firstrun.said("skip", "skip", "it"))
check("the first skip word is not a next word", not firstrun.said(IT["skip"][0], "next", "it"))
w = Welcome(ALL, "it", microphone=True)
check("it: the skip word skips all", w.answer(IT["skip"][0]) == [("end", "skipped")])
w = Welcome(["intro", "name", "memory", "keys"], "it")
w.answer(IT["next"][0])
check("it: the next word goes on", w.step == "name")
check("it: a name said", w.answer(IT["names"][0][0])[:1] == [("name", IT["names"][0][1])])
check("it: the back word", w.answer(IT["back"][0]) == [("show",)] and w.step == "name")
w.click("next")
check("it: unclear at a yes/no step asks again", w.answer(IT["unclear_yes_no"]) == [("show",)] and w.step == "memory")
check("it: the yes word turns the memory on", w.answer(IT["yes"][0])[:1] == [("memory", True)])

# ================================================================= marker
marker = os.path.join(TMP, "m", "welcome-done")
check("no marker: not done", not firstrun.done(marker))
firstrun.mark_done("skipped", marker, now=1000)
check("marker written", firstrun.done(marker) and json.load(open(marker)) == {"how": "skipped", "time": 1000})
flag = os.path.join(TMP, "first-boot-language")
choice = os.path.join(TMP, "language-choice")
check("no ready-made system: no language wait", not firstrun.language_pending(marker=choice, flag=flag))
open(flag, "w").close()
open(choice, "w").close()
check("OVA first login: Language & Region first", firstrun.language_pending(marker=choice, flag=flag))
check("OVA later login: the welcome", not firstrun.language_pending(now=os.path.getmtime(choice) + 3600,
                                                                    marker=choice, flag=flag))

# ============================================================ once a day
D = datetime(2026, 12, 8)


def at(day, hour, minute=0):
    return D + timedelta(days=day, hours=hour, minutes=minute)


check("before 5:00: no greeting day", greeting.greeting_day(at(0, 4, 59)) is None)
check("5:00: today", greeting.greeting_day(at(0, 5)) == "2026-12-08")
check("due on a new day", greeting.due(at(0, 7), "2026-12-07"))
check("not twice the same day", not greeting.due(at(0, 23, 59), "2026-12-08"))
check("not at 00:30 after midnight", not greeting.due(at(1, 0, 30), "2026-12-08"))
check("not at 4:59", not greeting.due(at(1, 4, 59), "2026-12-08"))
check("yes at 5:00 next day", greeting.due(at(1, 5), "2026-12-08"))
check("never greeted: due", greeting.due(at(0, 9), None))

state = os.path.join(TMP, "s", "greeting.json")
SEQ = [  # (when, trigger, greets?)
    (at(0, 7, 30), "session", True),
    (at(0, 7, 31), "unlock", False),
    (at(0, 13), "unlock", False),
    (at(0, 23, 59), "unlock", False),
    (at(1, 0, 1), "unlock", False),       # after midnight, still the night
    (at(1, 2), "session", False),
    (at(1, 4, 59), "unlock", False),
    (at(1, 5, 0), "unlock", True),        # the new day
    (at(1, 5, 1), "session", False),
    (at(2, 6), "unlock", True),
    (at(5, 12), "session", True),         # days away: once on return
]
for when, trig, want in SEQ:
    check("%s %s -> %s" % (when.strftime("%a %H:%M"), trig, "greets" if want else "silent"),
          greeting.claim(when, state, trig) == want)
check("the state file is private", oct(os.stat(state).st_mode & 0o777) == "0o600")
check("the day greeted is stored", greeting.last_day(state) == "2026-12-13")
greeting.mark(at(6, 8), state)
check("the welcome counts as today's greeting", not greeting.claim(at(6, 9), state, "unlock"))
check("a damaged state file greets once", (open(state, "w").write("{oops"), greeting.claim(at(6, 9), state))[1]
      and not greeting.claim(at(6, 10), state))

race = os.path.join(TMP, "race", "greeting.json")
results = []
threads = [threading.Thread(target=lambda: results.append(greeting.claim(at(0, 8), race, "x"))) for _ in range(8)]
for t in threads:
    t.start()
for t in threads:
    t.join()
check("a login and an unlock at once greet once", results.count(True) == 1, results)

# ================================================================ settings
sfile = os.path.join(TMP, "c", "greeting.json")
check("defaults: on, notification only", greeting.load_settings(sfile) == {"enabled": True, "speak": False, "weather": True})
greeting.save_setting("speak", True, sfile)
check("speak saved", greeting.load_settings(sfile) == {"enabled": True, "speak": True, "weather": True})
greeting.save_setting("enabled", False, sfile)
check("off saved, speak kept", greeting.load_settings(sfile) == {"enabled": False, "speak": True, "weather": True})
open(sfile, "w").write('{"enabled": "maybe", "speak": 1}')
check("bad values: defaults", greeting.load_settings(sfile) == {"enabled": True, "speak": False, "weather": True})
open(sfile, "w").write("not json")
check("damaged file: defaults", greeting.load_settings(sfile)["enabled"] is True)
try:
    greeting.save_setting("volume", 3, sfile)
    check("unknown setting refused", False)
except KeyError:
    check("unknown setting refused", True)

# ================================================================ the words
check("morning", greeting.salutation(at(0, 7), "Anna") == "Good morning, Anna")
check("morning, no name", greeting.salutation(at(0, 7), "") == "Good morning")
check("afternoon from 12", greeting.salutation(at(0, 12), "Anna") == "Good afternoon, Anna")
check("evening from 18", greeting.salutation(at(0, 18, 30), "Anna") == "Good evening, Anna")

fc = weather.Forecast(place="Turin", fetched=0, local_date="2026-12-08", days=[
    weather.Day("2026-12-08", code=3, high=7.2, low=0.4, rain_chance=70, rain_amount=4),
    weather.Day("2026-12-09", code=0, high=9, low=1, rain_chance=0)])
C = weather.Units()
line = greeting.weather_line(fc, at(0, 7).date(), C)
check("weather in one line: place, sky, temperatures", line.startswith("Today in Turin:") and "0°C" in line
      and "7°C" in line and "\n" not in line, line)
check("likely rain is said", "Rain is likely (70%)." in line, line)
fc.days[0].rain_chance = 10
check("unlikely rain is not", "Rain" not in greeting.weather_line(fc, at(0, 7).date(), C))
check("no line for a day the forecast does not hold", greeting.weather_line(fc, at(4, 7).date(), C) == "")


def item(i, when, kind="reminder", text="", repeat=""):
    return R.Item(i, text, int(when.timestamp()), repeat, int(at(-1, 9).timestamp()), 0, kind)


items = [item(1, at(0, 17), text="call Marco"),
         item(2, at(1, 9), text="dentist"),                  # tomorrow
         item(3, at(0, 9, 30), kind="timer", text="pasta"),  # a timer is not news
         item(4, at(0, 8), kind="alarm"),
         item(5, at(0, 12), text="lunch with Sara", repeat="daily")]
lines = greeting.agenda_lines(items, at(0, 7))
check("agenda: today's items only, in time order", len(lines) == 3 and lines[0].startswith("08:00")
      and lines[1].startswith("12:00") and lines[2].startswith("17:00"), lines)
check("agenda: the text of the reminder", "call Marco" in lines[2] and "lunch with Sara" in lines[1])
check("agenda: tomorrow's is left out", not any("dentist" in x for x in lines))
check("agenda: nothing today", greeting.agenda_lines([items[1]], at(0, 7)) == [])

g = greeting.compose(at(0, 7), "Anna", "Today in Turin: overcast, from 0°C to 7°C.",
                     ["17:00: call Marco"], "Weather data by the service")
check("title: the salutation", g.title == "Good morning, Anna")
check("body: weather, agenda, credit", g.body.splitlines() == [
    "Today in Turin: overcast, from 0°C to 7°C.", "You have 1 thing planned for today:",
    "• 17:00: call Marco", "Weather data by the service"], g.body)
check("spoken: no credit, no bullet", g.spoken.startswith("Good morning, Anna.") and "the service" not in g.spoken
      and "•" not in g.spoken and "17:00: call Marco" in g.spoken, g.spoken)
g = greeting.compose(at(0, 7), "", "", [], "Weather data by X")
check("nothing else to say: just good morning", g.title == "Good morning" and g.body == ""
      and g.spoken == "Good morning.", g)
many = ["%02d:00: thing %d" % (h, h) for h in range(8, 16)]
g = greeting.compose(at(0, 7), "Anna", "", many)
check("a long agenda is cut", "• 12:00: thing 12" in g.body and "thing 13" not in g.body
      and "…and 3 more." in g.body, g.body)
import system  # noqa: E402
ran = []
real_run = system.subprocess.run
system.subprocess.run = lambda cmd, **kw: ran.append((cmd, kw))
try:
    sent = greeting._notify(greeting.Greeting("Good morning", "a <b> & c", ""))
finally:
    system.subprocess.run = real_run
check("notification: ZETA, escaped body, waited for", sent is True and ran and ran[0][0] ==
      ["notify-send", "-a", "ZETA", "-i", "zeta-ai", "-u", "normal", "Good morning", "a &lt;b&gt; &amp; c"]
      and ran[0][1]["timeout"] == 15)

# ================================================================== the run
shown, said_aloud = [], []


def run(when, state_file, **kw):
    base = dict(settings={"enabled": True, "speak": False}, state_path=state_file, name="Anna",
                weather=("Today in Turin: clear.", "Weather data by the service"), agenda=[],
                notify=shown.append, say=said_aloud.append, dnd=lambda: False, paused=lambda: False,
                wait=False)
    base.update(kw)
    return greeting.run("unlock", now=when, **base)


rs = os.path.join(TMP, "run", "greeting.json")
g = run(at(0, 8), rs)
check("run: greets, notification only by default", g is not None and len(shown) == 1 and said_aloud == [])
check("run: the weather line is in", "Today in Turin: clear." in shown[0].body)
check("run: not again today", run(at(0, 9), rs) is None and len(shown) == 1)
check("run: the next morning", run(at(1, 6), rs) is not None and len(shown) == 2)
check("run: turned off: nothing", run(at(2, 8), rs, settings={"enabled": False, "speak": True}) is None
      and len(shown) == 2)
check("run: turned off does not use up the day", run(at(2, 9), rs) is not None)
check("run: guest mode: nothing", run(at(3, 8), rs, paused=lambda: True) is None and len(shown) == 3)
run(at(4, 8), rs, settings={"enabled": True, "speak": True})
check("run: “Speak the greeting” on: said", said_aloud and said_aloud[-1].startswith("Good morning, Anna."))
n = len(said_aloud)
run(at(5, 8), rs, settings={"enabled": True, "speak": True}, dnd=lambda: True)
check("run: Do Not Disturb: shown, not said", len(said_aloud) == n and shown[-1].title == "Good morning, Anna")
check("run: before 5:00 nothing", run(at(6, 4), rs) is None)

# a store of reminders in the temp home, read only if it exists
check("agenda: no store, no file created", greeting._agenda(at(0, 7)) == [] and not os.path.exists(R.DB))

# ======================================== the window side, with a stand-in GTK
# core/welcome_ui.py driven through a fake window: the widgets are recorded,
# GLib.idle_add runs at once. No voice, no microphone, no network (the town
# lookup is a fake). What GTK draws is checked in a VM.
import types  # noqa: E402
import time  # noqa: E402


class _W:
    def __init__(self, *a, **kw):
        self.kw, self.children, self.parent, self.text = kw, [], None, kw.get("label", "")
        self.css = list(kw.get("css_classes", []))
        self.sensitive, self.handlers = True, {}

    def append(self, child):
        child.parent = self
        self.children.append(child)

    def remove(self, child):
        self.children.remove(child)
        child.parent = None

    def get_parent(self):
        return self.parent

    def connect(self, signal, fn, *args):
        self.handlers[signal] = (fn, args)

    def emit(self, signal):
        fn, args = self.handlers[signal]
        fn(self, *args)

    def add_css_class(self, c):
        self.css.append(c)

    def set_text(self, t):
        self.text = t

    def get_text(self):
        return self.text

    def set_sensitive(self, v):
        self.sensitive = v

    def grab_focus(self):
        pass

    def set_position(self, _p):
        pass


gi_mod = types.ModuleType("gi")
repo = types.ModuleType("gi.repository")
repo.Gtk = types.SimpleNamespace(Box=_W, Label=_W, Entry=_W, Button=_W,
                                 Orientation=types.SimpleNamespace(VERTICAL=1),
                                 Align=types.SimpleNamespace(END=2, START=1, CENTER=3))
repo.GLib = types.SimpleNamespace(idle_add=lambda fn, *a: fn(*a))
gi_mod.repository = repo
sys.modules.setdefault("gi", gi_mod)
sys.modules["gi.repository"] = repo

from core import welcome_ui  # noqa: E402
from intelligence import memory  # noqa: E402
from intelligence.sources import places  # noqa: E402


class FakeWindow:
    def __init__(self):
        self.mode = "compact"
        self.said, self.user, self.states = [], [], []
        self.slot = _W()
        self._welcome_box = None
        self._recording = False
        self._busy = False
        self.zeta = types.SimpleNamespace(set_you=lambda t: None)

    def enter_zeta_mode(self):
        self.mode = "zeta"

    def leave_zeta_mode(self):
        self.mode = "compact"

    def _say_zeta(self, t):
        self.said.append(t)

    def _say_user(self, t):
        self.user.append(t)

    def _question_parent(self):
        return self.slot

    def _scroll_end(self):
        return False

    def set_state(self, st):
        self.states.append(st)

    def _update_mic(self):
        pass

    def _talking(self):
        return False


def buttons(box):
    row = box.children[-1]
    return {b.text: b for b in row.children}


welcome_ui.NOW = lambda: datetime(2026, 12, 20, 9, 15)   # pinned
win = FakeWindow()
run_ = welcome_ui.WelcomeRun(win)
win.enter_zeta_mode()
run_._ready(["intro", "name", "wifi", "town", "memory", "keys"], False, False, "Alex")
check("ui: the intro is written as ZETA's answer", win.said and "I'm ZETA" in win.said[-1])
box = win._welcome_box
check("ui: one box under the answer, styled for ZETA mode", win.slot.children == [box] and "zeta-ask" in box.css)
check("ui: step counter", box.children[0].text == "Step 1 of 6")
b = buttons(box)
check("ui: Skip and Next, no Back on the first step", set(b) == {"Skip", "Next"} and "suggested-action" in b["Next"].css, set(b))
b["Next"].emit("clicked")
box = win._welcome_box
check("ui: the old box is gone", win.slot.children == [box])
entry = box.children[1]
check("ui: the name field, prefilled", isinstance(entry, _W) and entry.text == "Alex")
check("ui: Back appears", "Back" in buttons(box))
entry.set_text("Fra")
entry.emit("activate")
check("ui: Enter in the field saves the name", memory.said_name()[0] == "Fra")
check("ui: Wi-Fi step", "Wi-Fi" in win.said[-1] and win.said[-1].startswith("Nice to meet you, Fra."))
buttons(win._welcome_box)["Open Wi-Fi Settings"].emit("clicked")
check("ui: Wi-Fi leaves ZETA mode so Settings is seen", win.mode == "compact")
places.geocode = lambda town, lang="en", **kw: [places.Place(town.title(), 45.07, 7.69, "Europe/Rome",
                                                             "Piedmont", "Italy")]
check("ui: a typed answer is taken by the welcome", run_.typed("I live in turin") and win.user[-1] == "I live in turin")
for _ in range(100):
    if run_.machine.step != "town":
        break
    time.sleep(0.02)
check("ui: the town is saved", places.load() is not None and places.load().name == "Turin")
check("ui: and said", "Turin (Piedmont, Italy)" in win.said[-1], win.said[-1])
buttons(win._welcome_box)["No"].emit("clicked")
check("ui: memory off saved", memory.Memory().auto is False)
check("ui: keys step", "Super + J" in win.said[-1])
buttons(win._welcome_box)["Let's Start"].emit("clicked")
check("ui: finished: marker and today's greeting", firstrun.done() and json.load(open(firstrun.MARKER))["how"] == "finished"
      and greeting.last_day() == "2026-12-20")
check("ui: so no good morning on top of the welcome", not greeting.claim(datetime(2026, 12, 20, 18), trigger="unlock"))
check("ui: no box left, not active", win.slot.children == [] and win._welcome_box is None and not run_.active())
check("ui: typed text goes to ZETA again", not run_.typed("hello"))

win2 = FakeWindow()
run2 = welcome_ui.WelcomeRun(win2)
os.remove(firstrun.MARKER)
run2._ready(["intro", "name", "keys"], False, False, "")
run2.skip()
check("ui: Escape / Skip: ended, marked skipped", not run2.active()
      and json.load(open(firstrun.MARKER))["how"] == "skipped" and "along the way" in win2.said[-1])
run3 = welcome_ui.WelcomeRun(FakeWindow())
os.remove(firstrun.MARKER)
run3._ready(["intro", "keys"], False, False, "")
run3.closing()
check("ui: closed in the middle counts as seen", json.load(open(firstrun.MARKER))["how"] == "closed")

# 14 Dec: the name typed at first start that cannot be saved is said, not lost in silence
class _BrokenMemory:
    def __init__(self):
        raise OSError("database is locked")


win4 = FakeWindow()
run4 = welcome_ui.WelcomeRun(win4)
real_memory = memory.Memory
memory.Memory = _BrokenMemory
try:
    run4._save(lambda m: m.set_name("Fra"))
finally:
    memory.Memory = real_memory
check("ui: a name that cannot be saved is said, with where to set it",
      win4.said and "database is locked" in win4.said[-1] and "Settings" in win4.said[-1], win4.said)

# the offer of W3-D: what was open last time, only when there is something
g = greeting.compose(at(0, 7), "Anna", "", [], "", "Last time you had Firefox open.")
check("greeting: the resume offer is in the text and in the voice",
      "Last time you had Firefox open." in g.body and "pick up where I left off" in g.body
      and "Last time you had Firefox open." in g.spoken, g.body)
g = greeting.compose(at(0, 7), "Anna", "", [], "", "")
check("greeting: no record, no offer", "pick up" not in g.body, g.body)

# offline lite computer (AUD-4b L6): no Wi-Fi now means no brain step either
steps = firstrun.plan(False, False, brain=True)
check("lite offline: Wi-Fi then brain planned", steps.index("wifi") + 1 == steps.index("brain"), steps)
w = Welcome(steps, "en", brain_size="2.5")
w.click("next")
w.click("next", "Anna")
check("lite offline: at the Wi-Fi step", w.step == "wifi", w.step)
eff = w.click("no")
check("Wi-Fi declined: the brain step leaves", w.step != "brain" and "brain" not in w.steps, (w.step, w.steps))
check("Wi-Fi declined: told the brain needs the internet", "internet" in w.note and "Settings" in w.note, w.note)
w.back()
check("back to Wi-Fi", w.step == "wifi")
eff = w.click("yes")
check("Wi-Fi accepted: the brain step comes back, next", eff[0] == ("wifi",) and w.step == "brain", (eff, w.step))
w2 = Welcome(firstrun.plan(True, False, brain=True), "en", brain_size="2.5")
check("connected: the brain step stays", "brain" in w2.steps and "wifi" not in w2.steps, w2.steps)

print("test_welcome: %d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
