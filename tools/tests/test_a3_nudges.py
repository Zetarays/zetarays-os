#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for "ZETA can speak first" (5.1, intelligence/nudges.py) and the
routines discovered from what the user opens (intelligence/routines.py,
agent/cap_routines.py), with the Settings texts (ui/moments_settings.py,
without GTK) and the shell gates (/usr/libexec/zeta-nudge).

No notification daemon, systemd or memory database is needed: every command
is recorded by a fake, the Downloads folder is temporary, facts are fakes.

    python3 tools/tests/test_a3_nudges.py
"""
import json
import os
import subprocess
import sys
import tempfile
import time
import types
from datetime import date, datetime, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..", "..")
CHROOT = os.path.join(ROOT, "live-build", "config", "includes.chroot")
sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))
os.environ.setdefault("ZETA_I18N_DATA", os.path.join(CHROOT, "usr", "share", "zeta", "i18n-data"))
TMP = os.path.realpath(tempfile.mkdtemp(prefix="zeta-a3-nudges-"))
os.environ["HOME"] = TMP
RUNTIME = os.path.join(TMP, "run")
os.makedirs(RUNTIME, mode=0o700)
os.environ["XDG_RUNTIME_DIR"] = RUNTIME
os.environ.pop("XDG_CONFIG_HOME", None)
os.environ.pop("XDG_DATA_HOME", None)
for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES"):
    os.environ.pop(name, None)
os.environ["LANG"] = "C"

from intelligence import nudges as N, routines as RT  # noqa: E402
from intelligence.agent import capabilities as C  # noqa: E402
from intelligence.agent.understanding import understanding  # noqa: E402
from ui import moments_settings as MS  # noqa: E402

FAILED = []

with open(os.path.join(HERE, "data", "a3.json"), encoding="utf-8") as _f:
    IT = json.load(_f)["it"]


def check(name, cond, detail=""):
    if cond:
        print("ok   " + name)
    else:
        FAILED.append(name)
        print("FAIL " + name + ("  " + repr(detail) if detail else ""))


# ---------------------------------------------------------------- settings
s = N.settings()
check("off by default", s["enabled"] is False and s["voice"] is False and s["per_day"] == 3)
check("save settings", N.save_settings({"per_day": 5, "bogus": 1}) and N.settings()["per_day"] == 5)
json.dump({"enabled": "yes", "per_day": 99}, open(N.SETTINGS, "w"))
check("odd values ignored", N.settings()["enabled"] is False and N.settings()["per_day"] == 3)
os.unlink(N.SETTINGS)

# ---------------------------------------------------------------- silence
on = dict(N.DEFAULTS, enabled=True)
noon = datetime(2026, 12, 14, 12, 0)
check("quiet hours across midnight", N.in_quiet_hours(23, 22, 8) and N.in_quiet_hours(7, 22, 8)
      and not N.in_quiet_hours(12, 22, 8))
check("silent when off", N.silent_reason(N.DEFAULTS, {}, noon, False, False, False) == "off")
check("speaks when on", N.silent_reason(on, {}, noon, False, False, False) == "")
check("silent for guests", N.silent_reason(on, {}, noon, True, False, False) == "guest")
check("silent in dnd", N.silent_reason(on, {}, noon, False, True, False) == "dnd")
check("silent in full screen", N.silent_reason(on, {}, noon, False, False, True) == "fullscreen")
check("silent at night", N.silent_reason(on, {}, datetime(2026, 12, 14, 23, 30), False, False, False) == "quiet")
check("daily limit", N.silent_reason(on, {"day": "2026-12-14", "count": 3}, noon, False, False, False) == "limit")
check("limit is per day", N.silent_reason(on, {"day": "2026-12-13", "count": 3}, noon, False, False, False) == "")

told = []
state = {}
fake = dict(guest=False, dnd=False, fullscreen=False)
ok = N.speak_first("battery", {"percent": 14}, "battery:1", state, noon, on,
                   deliver_fn=lambda *a: told.append(a), **fake)
check("told once", ok and len(told) == 1 and "14" in told[0][1], told)
ok = N.speak_first("battery", {"percent": 13}, "battery:1", state, noon, on,
                   deliver_fn=lambda *a: told.append(a), **fake)
check("same thing not told twice", not ok and len(told) == 1)
for i in range(5):
    N.speak_first("break", {"minutes": 120}, "break:%d" % i, state, noon, on,
                  deliver_fn=lambda *a: told.append(a), **fake)
check("at most per_day", len(told) == 3, len(told))
ok = N.speak_first("battery", {"percent": 14}, "battery:2", {}, noon, N.DEFAULTS,
                   deliver_fn=lambda *a: told.append(a), **fake)
check("nothing when off", not ok)

# ---------------------------------------------------------------- messages
for kind, data in (("download", {"name": "a.pdf", "folder": "Downloads"}), ("battery", {"percent": 12}),
                   ("break", {"minutes": 120}), ("birthday", {"fact": "Marco: birthday 15 December"}),
                   ("birthday", {"own": True})):
    title, body = N.message(kind, **data)
    check("message " + kind, title and body, (title, body))


class Note:
    def __init__(self, out):
        self.out = out

    def communicate(self, timeout=None):
        return self.out, ""

    def kill(self):
        pass


cmds, opened, said = [], [], []
clicked = N.deliver("battery", "T", "B <x>", {"voice": True},
                    popen=lambda c, **k: cmds.append(c) or Note("default\n"),
                    say=said.append, opener=lambda: opened.append(1))
check("deliver: notify-send waits for a click", cmds and cmds[0][0] == "notify-send" and "--wait" in cmds[0])
check("deliver: body escaped", "B &lt;x&gt;" in cmds[0], cmds[0])
check("deliver: click opens ZETA", clicked == "default" and opened == [1])
check("deliver: voice when chosen", said == ["T. B <x>"])

# ---------------------------------------------------------------- download
dl = os.path.join(TMP, "Downloads")
os.makedirs(dl)
st = {}
t0 = time.time()
open(os.path.join(dl, "film.mp4.part"), "w").write("x")
check("partial: nothing yet", N.download_check(dl, st, t0) is None and st["download"]["partials"] == ["film.mp4.part"])
os.unlink(os.path.join(dl, "film.mp4.part"))
open(os.path.join(dl, "film.mp4"), "w").write("data")
found = N.download_check(dl, st, t0 + 5)
check("finished download found", found and found["name"] == "film.mp4", found)
check("not again", N.download_check(dl, st, t0 + 6) is None)
open(os.path.join(dl, "copied.txt"), "w").write("x")
check("a file copied in is no download", N.download_check(dl, st, t0 + 7) is None)
check("crdownload is partial", N.partial("x.crdownload") and N.partial(".hidden") and not N.partial("x.pdf"))
unit = N.download_unit_text("/home/a/100% Downloads")
check("download unit escapes %", "PathChanged=/home/a/100%% Downloads" in unit and "zeta-nudge@download.service" in unit)
os.makedirs(os.path.join(TMP, ".config"), exist_ok=True)
open(os.path.join(TMP, ".config", "user-dirs.dirs"), "w").write('XDG_DOWNLOAD_DIR="$HOME/My Downloads"\n')
check("xdg download dir", N.user_dir("DOWNLOAD", TMP, os.path.join(TMP, ".config")) == os.path.join(TMP, "My Downloads"))

# ---------------------------------------------------------------- battery
bst = {}
check("battery above threshold", N.battery_key({"ac": False, "capacity": 40, "discharging": True}, bst, 15) is None)
k1 = N.battery_key({"ac": False, "capacity": 14, "discharging": True}, bst, 15)
k2 = N.battery_key({"ac": False, "capacity": 12, "discharging": True}, bst, 15)
check("one key per discharge", k1 and k1 == k2)
N.battery_key({"ac": True, "capacity": 12, "discharging": False}, bst, 15)
time.sleep(1.1)
k3 = N.battery_key({"ac": False, "capacity": 12, "discharging": True}, bst, 15)
check("new discharge new key", k3 and k3 != k1, (k1, k3))

# ---------------------------------------------------------------- birthdays
F = types.SimpleNamespace
facts = [F(id=1, text=IT["birthday_fact"], slot="person:marco:birthday"),
         F(id=2, text="My birthday is December 15th", slot="birthday"),
         F(id=3, text="Anna's birthday is 3/4", slot="person:anna:birthday"),
         F(id=4, text="I like 15 December", slot="likes")]
b = N.birthdays_tomorrow(facts, date(2026, 12, 14))
check("birthdays tomorrow", [x["fact"] for x in b] == [facts[0].text, facts[1].text], b)
check("own birthday", [x["own"] for x in b] == [False, True])
check("day month forms", N.day_month(IT["day_month"]) == (5, 5) and N.day_month("May 5th") == (5, 5)
      and N.day_month("5/6") == (5, 6) and N.day_month("nothing") is None)

# the birthday moment reads the memory only while ZETA may use it
from intelligence import memory as MEM, store as ST  # noqa: E402
ST.add_fact("My birthday is December 15th", slot="birthday", auto=False)
check("memory on: birthdays read", len(N._memory_facts()) == 1, N._memory_facts())
_real_memory = MEM.Memory
MEM.Memory = lambda: types.SimpleNamespace(enabled=False, long_term=True)
check("memory off: no birthday", N._memory_facts() == [])
MEM.Memory = lambda: types.SimpleNamespace(enabled=True, long_term=False)
check("long-term memory off: no birthday", N._memory_facts() == [])
MEM.Memory = _real_memory
_real_paused = MEM.paused
MEM.paused = lambda: True
check("guest mode: no birthday", N._memory_facts() == [])
MEM.paused = _real_paused

# ---------------------------------------------------------------- the switch
calls = []


def run(c, timeout=15):
    calls.append(c)
    return (3, "inactive\n", "") if "is-active" in c else (0, "", "")


check("switch on", N.set_enabled(True, run=run) and N.settings()["enabled"])
check("download unit written", os.path.exists(os.path.join(N.UNIT_DIR, N.DOWNLOAD_UNIT)))
check("break timer armed (transient)", any(c[0] == "systemd-run" and "--unit=" + N.BREAK_UNIT in c for c in calls))
saved = open(N.SETTINGS).read()
check("gate text matches the file", '"enabled": true' in saved, saved)
calls.clear()
check("switch off", N.set_enabled(False, run=run) and not N.settings()["enabled"])
check("download unit removed", not os.path.exists(os.path.join(N.UNIT_DIR, N.DOWNLOAD_UNIT)))
check("break timer stopped", any(c[:3] == ["systemctl", "--user", "stop"] for c in calls))
check("off text", "Off" in MS.describe_moments(N.settings()))
check("on text", "3" in MS.describe_moments(dict(N.DEFAULTS, enabled=True)))
check("rules text", "2 rules" in MS.describe_rules([{}, {}]) and MS.describe_rules([]))

# ---------------------------------------------------------------- the shell gate
NUDGE = os.path.join(CHROOT, "usr", "libexec", "zeta-nudge")
env = dict(os.environ, HOME=TMP, XDG_RUNTIME_DIR=RUNTIME)
check("gate refuses unknown kind", subprocess.run(["sh", NUDGE, "rm"], env=env).returncode == 2)
check("gate refuses unknown mark", subprocess.run(["sh", NUDGE, "mark", "x"], env=env).returncode == 2)
check("gate: off = no python", subprocess.run(["sh", NUDGE, "break"], env=env).returncode == 0)
MARK = os.path.join(CHROOT, "usr", "libexec", "zeta-screentime-mark")
check("screentime mark calls the gate", "/usr/libexec/zeta-nudge mark" in open(MARK).read())

# ---------------------------------------------------------------- routines
apps = {"thunderbird": "Thunderbird", "firefox-esr": "Firefox ESR", "org.gnome.calendar": "Calendar",
        "gimp": "GIMP"}


def app_of(k):
    return types.SimpleNamespace(name=apps[k]) if k in apps else None


today = date(2026, 12, 14)
days = {}
for i in range(1, 6):
    d = (today - timedelta(days=i)).isoformat()
    days[d] = {"thunderbird": 8 * 60 + i, "firefox-esr": 8 * 60 + 10, "org.gnome.calendar": 8 * 60 + 20,
               "foot": 8 * 60, "gimp": 15 * 60}
days[today.isoformat()] = {"thunderbird": 480}
keys = RT.discover(days, today)
check("discover morning apps", keys == ["thunderbird", "firefox-esr", "org.gnome.calendar"], keys)
check("needs 3 mornings", RT.discover({k: v for k, v in list(days.items())[:2]}, today) == [])
now = datetime(2026, 12, 14, 9, 0).timestamp()
data = {"version": 1, "days": days}
p = RT.proposal(now, data, opened={}, app_of=app_of, scenes=([], []))
check("proposal", p and p["apps"] == ["Thunderbird", "Firefox ESR", "Calendar"] and "Thunderbird" in p["text"], p)
check("not twice a week", RT.proposal(now, dict(data, last_proposal=now - 86400), opened={}, app_of=app_of,
                                      scenes=([], [])) is None)
check("scene already there", RT.proposal(now, data, opened={}, app_of=app_of,
                                         scenes=(["morning"], [["Calendar", "Firefox ESR", "Thunderbird"]])) is None)
check("name taken", RT.routine_name(["Morning"]) == "morning 2")
check("off: no proposal", RT.proposal(now, dict(data, off=True), opened={}, app_of=app_of, scenes=([], [])) is None)

clock = [datetime(2026, 12, 14, 8, 5).timestamp()]
log = RT.OpenLog(clock=lambda: clock[0])
check("note first opening", log.note("Thunderbird"))
check("not twice a day", not log.note("thunderbird"))
check("terminal not noted", not log.note("foot"))
check("noted minute", RT.load_data()["days"]["2026-12-14"]["thunderbird"] == 485)
check("file private", oct(os.stat(RT.PATH).st_mode & 0o777) == "0o600")

RT.remember_proposal(p, now=time.time())
check("pending", RT.pending() is not None)
check("yes understood while pending", understanding(IT["routine_yes"]) == [("accept_routine", {})])
made = []
ok, text = RT.accept(execute=lambda n, a, c, origin="": made.append((n, a, origin)) or
                     types.SimpleNamespace(ok=True, message="Scene morning created."))
check("accept creates a scene", ok and made == [("create_scene", {"name": p["name"],
                                                                  "items": "Thunderbird, Firefox ESR, Calendar"},
                                                 "routine")], made)
check("no longer pending", RT.pending() is None)
check("bare yes is not a routine", understanding(IT["bare_yes"]) != [("accept_routine", {})])
check("stop understood", understanding(IT["routine_stop"]) == [("stop_routines", {"off": True})])
check("stop understood en", understanding("stop suggesting routines") == [("stop_routines", {"off": True})])
out = C.REGISTRY["stop_routines"].execute({"off": True})
check("stop routines", out.ok and RT.is_off() and RT.load_data()["days"] == {})
back = C.REGISTRY["stop_routines"].execute(out.data["undo"]["arguments"])
check("undo turns proposals on", back.ok and not RT.is_off())

print("FAILED: %d" % len(FAILED) if FAILED else "OK")
sys.exit(1 if FAILED else 0)
