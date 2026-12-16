#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for the rules said by voice and run by events (5.1):
intelligence/rules.py, agent/cap_rules.py, the understanding hook, the
helpers /usr/libexec/zeta-device-event and zeta-event-wanted, the udev rule
and the user units around them.

No Hyprland, udev or systemd is needed: apps are fakes, sysfs is a temporary
folder, every command is recorded. HOME and XDG_RUNTIME_DIR are temporary.

    python3 tools/tests/test_a3_rules.py
"""
import json
import os
import subprocess
import sys
import tempfile
import time
import types
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..", "..")
CHROOT = os.path.join(ROOT, "live-build", "config", "includes.chroot")
sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))
os.environ.setdefault("ZETA_I18N_DATA", os.path.join(CHROOT, "usr", "share", "zeta", "i18n-data"))
TMP = os.path.realpath(tempfile.mkdtemp(prefix="zeta-a3-rules-"))
os.environ["HOME"] = TMP
RUNTIME = os.path.join(TMP, "run")
os.makedirs(RUNTIME, mode=0o700)
os.environ["XDG_RUNTIME_DIR"] = RUNTIME
os.environ.pop("XDG_CONFIG_HOME", None)
for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES"):
    os.environ.pop(name, None)
os.environ["LANG"] = "C"

from intelligence import rules as R, timeparse  # noqa: E402
from intelligence.agent import capabilities as C, state as S  # noqa: E402
from intelligence.agent.understanding import understanding  # noqa: E402

FAILED = []

with open(os.path.join(HERE, "data", "a3.json"), encoding="utf-8") as _f:
    IT = json.load(_f)["it"]


def check(name, cond, detail=""):
    if cond:
        print("ok   " + name)
    else:
        FAILED.append(name)
        print("FAIL " + name + ("  " + repr(detail) if detail else ""))


APPS = {"firefox": types.SimpleNamespace(id="firefox-esr", name="Firefox ESR", classes={"firefox-esr", "firefox"}),
        "thunderbird": types.SimpleNamespace(id="thunderbird", name="Thunderbird", classes={"thunderbird"})}


def find_app(name):
    return APPS.get(R.norm(name))


S.find_app = find_app
R.PATH = os.path.join(TMP, ".local", "share", "zeta", "rules.json")


def parse(text):
    return R.parse(text, understanding, find_app, C.REGISTRY, timeparse=timeparse)


# ---------------------------------------------------------------- parse
p = parse(IT["headphones_volume"])["rule"]
check("it headphones on", p["trigger"] == {"type": "device", "what": "headphones", "state": "on"}, p)
check("it headphones action", [(a["capability"], a["arguments"]) for a in p["actions"]] == [("set_volume", {"level": 30})])
p = parse("when I connect the headphones set the volume to 30%")["rule"]
check("en headphones on", p["trigger"]["what"] == "headphones" and p["actions"][0]["capability"] == "set_volume")
p = parse(IT["firefox_dnd"])["rule"]
check("it window rule", p["trigger"]["type"] == "window" and "firefox" in p["trigger"]["classes"]
      and p["actions"][0]["capability"] == "do_not_disturb", p)
p = parse("turn on do not disturb when I open firefox")["rule"]
check("en window rule, action first", p["trigger"]["type"] == "window" and p["actions"][0]["arguments"] == {"on": True})
p = parse(IT["battery_saver"])["rule"]
check("it battery below", p["trigger"] == {"type": "power", "what": "battery", "below": 20}
      and p["actions"][0] == {"capability": "set_power_mode", "arguments": {"mode": "power-saver"},
                              "said": IT["saver_said"]}, p)
p = parse("when the battery drops below 15% turn on power saving")["rule"]
check("en battery below 15", p["trigger"].get("below") == 15)
p = parse(IT["charger_off_brightness"])["rule"]
check("charger off", p["trigger"] == {"type": "power", "what": "charger", "state": "off"}
      and p["actions"][0]["capability"] == "set_brightness", p)
p = parse(IT["two_actions"])["rule"]
check("two actions", [a["capability"] for a in p["actions"]] == ["set_volume", "do_not_disturb"])
p = parse(IT["thunderbird_notify"])["rule"]
check("notify action", p["actions"][0]["capability"] == R.NOTIFY and "marco" in p["actions"][0]["arguments"]["text"])
p = parse(IT["evening_dnd"])["rule"]
check("time rule", p["trigger"]["type"] == "time" and p["trigger"]["hour"] == 23 and p["trigger"]["repeat"] == "daily", p)
p = parse(IT["monday_thunderbird"])["rule"]
check("weekly time rule", p["trigger"]["repeat"].startswith("weekly"), p)
check("reminder sentence stays a reminder", parse(IT["evening_reminder"]) == {})
check("question is no rule", parse(IT["birthday_question"]) == {})
check("plain command is no rule", parse(IT["volume_now"]) == {})
check("loop refused", parse(IT["loop"]) == {"problem": "loop"})
check("not allowed action", parse(IT["empty_trash"]).get("problem") in ("not_allowed", "no_action"))
check("no shell in a rule", parse(IT["shell"]).get("rule") is None)

# ---------------------------------------------------------------- the catalog
check("allowed set_volume", R.allowed("set_volume", C.REGISTRY))
for bad in ("run_command", "add_rule", "set_language", "undo_last"):
    check("never " + bad, not R.allowed(bad, C.REGISTRY))
confirm = [n for n, c in C.REGISTRY.items() if getattr(c, "risk", "") == "confirm"]
check("no confirm action allowed", not [n for n in confirm if R.allowed(n, C.REGISTRY)],
      [n for n in confirm if R.allowed(n, C.REGISTRY)])

# ---------------------------------------------------------------- understanding hook
u = understanding(IT["headphones_volume"])
check("hook: rule, not volume now", u and u[0][0] == "add_rule", u)
check("hook: list", understanding(IT["list"]) == [("list_rules", {})])
check("hook: list en", understanding("what rules do you have?") == [("list_rules", {})])
u = understanding(IT["remove"])
check("hook: remove", u and u[0][0] == "remove_rule", u)
check("hook: plain volume unchanged", understanding(IT["volume_now"]) == [("set_volume", {"level": 30})])
u = understanding(IT["evening_reminder"])
check("hook: reminder unchanged", u and u[0][0] == "add_reminder", u)

# ---------------------------------------------------------------- describe / pick
r1 = parse(IT["headphones_volume"])["rule"]
r2 = parse(IT["battery_saver"])["rule"]
r3 = parse(IT["evening_dnd"])["rule"]
d = R.describe_all([r1, r2, r3])
check("describe all numbered", "1." in d and "3." in d, d)
check("pick by words", R.pick([r1, r2, r3], IT["remove_which"]) == ([r1], False))
check("pick by number", R.pick([r1, r2, r3], "2") == ([r2], False))
check("pick all", R.pick([r1, r2, r3], "*")[0] == [r1, r2, r3])
check("same rule", R.same(r1, parse(IT["headphones_volume"])["rule"]))

# ---------------------------------------------------------------- timers
check("on_calendar daily", R.on_calendar(r3["trigger"]) == "*-*-* 23:00:00", R.on_calendar(r3["trigger"]))
t = R.timer_text(r3)
check("timer text", "Unit=zeta-rule@%s.service" % r3["id"] in t and "Persistent=false" in t, t)
calls = []
check("install timer", R.install_timer(r3, run=lambda c, **k: calls.append(c) or (0, "", "")))
check("timer file written", os.path.exists(os.path.join(R.UNIT_DIR, R.timer_name(r3["id"]))))
check("timer enabled", any("enable" in c for c in calls), calls)
R.remove_timer(r3["id"], run=lambda c, **k: calls.append(c) or (0, "", ""))
check("timer removed", not os.path.exists(os.path.join(R.UNIT_DIR, R.timer_name(r3["id"]))))
check("bad id refused", not R.valid_id("../x") and R.valid_id(r3["id"]))

# ---------------------------------------------------------------- guards
st = {}
now = time.time()
check("may run first", R.may_run(r1, st, now) == "")
R.note_run(r1, st, now)
check("cooldown", R.may_run(r1, st, now + 5) == "cooldown")
check("after cooldown", R.may_run(r1, st, now + 60) == "")
w = parse(IT["firefox_dnd"])["rule"]
check("chain guard", R.may_run(w, st, now + 3, "window") == "chain")
check("window rules match class", R.window_rules([w, r1], "firefox-esr") == [w])
check("window rules reverse dns", R.window_rules([w], "org.mozilla.firefox") == [w])
check("device rules", R.device_rules([r1, w], True) == [r1] and R.device_rules([r1], False) == [])
check("wanted", R.wanted("audio", [r1]) and not R.wanted("power", [r1]) and R.wanted("power", [r2]))

# ---------------------------------------------------------------- power
base = os.path.join(TMP, "ps")


def sysfs(ac, cap, status, mouse=True):
    import shutil
    shutil.rmtree(base, ignore_errors=True)
    for n, vals in (("AC", {"type": "Mains", "online": "1" if ac else "0"}),
                    ("BAT0", {"type": "Battery", "capacity": str(cap), "status": status, "scope": "System"})):
        os.makedirs(os.path.join(base, n))
        for k, v in vals.items():
            open(os.path.join(base, n, k), "w").write(v + "\n")
    if mouse:
        os.makedirs(os.path.join(base, "hidpp_battery_0"))
        for k, v in {"type": "Battery", "capacity": "5", "status": "Discharging", "scope": "Device"}.items():
            open(os.path.join(base, "hidpp_battery_0", k), "w").write(v + "\n")


sysfs(False, 50, "Discharging")
pw = R.power_now(base)
check("power now ignores a mouse", pw == {"ac": False, "capacity": 50, "discharging": True}, pw)
charger_on = parse(IT["charger_on_saver"])
charger_on = charger_on.get("rule")
rules = [r2] + ([charger_on] if charger_on else [])
st = {}
check("first look fires nothing", R.power_rules(rules, pw, st) == [])
check("battery 19 fires once", R.power_rules(rules, {"ac": False, "capacity": 19, "discharging": True}, st) == [r2])
check("battery 18 not again", R.power_rules(rules, {"ac": False, "capacity": 18, "discharging": True}, st) == [])
fired = R.power_rules(rules, {"ac": True, "capacity": 18, "discharging": False}, st)
check("charger on fires charger rule", (charger_on in fired) if charger_on else True, fired)
check("rearmed after charger", R.power_rules(rules, {"ac": False, "capacity": 17, "discharging": True}, st) == [r2])
st2 = {}
check("login at 15% does not fire", R.power_rules([r2], {"ac": False, "capacity": 15, "discharging": True}, st2) == [])

ev = os.path.join(TMP, "events")
os.makedirs(ev)
open(os.path.join(ev, "audio"), "w").write("1765720000 audio-added\n")
check("read event", R.read_event("audio", ev) == (1765720000.0, "audio-added"))
check("read missing event", R.read_event("power", ev) == (0.0, ""))

# ---------------------------------------------------------------- run_rule
done, notes = [], []


def fake_execute(name, args, confirm, origin=""):
    done.append((name, args, origin))
    return types.SimpleNamespace(ok=True, message="Volume 30%.", data={"undo": {"capability": "set_volume"}})


res = R.run_rule(r1, execute=fake_execute, notify_fn=lambda t, b: notes.append((t, b)), registry=C.REGISTRY)
check("run rule executes with origin rule", done == [("set_volume", {"level": 30}, "rule")], done)
check("run rule notifies with undo hint", notes and "undo" in notes[0][1].lower(), notes)
bad = dict(r1, actions=[{"capability": "run_command", "arguments": {"command": "rm -rf ~"}}])
done.clear()
res = R.run_rule(bad, execute=fake_execute, notify_fn=False, registry=C.REGISTRY)
check("run rule refuses a forbidden action", done == [] and res and not res[0][0], res)

# ---------------------------------------------------------------- SessionHook
spawned = []
hook = R.SessionHook(spawn=spawned.append, start_login=True)
check("login moment as a transient timer", spawned and spawned[0][0] == "systemd-run" and "--on-active=90" in spawned[0])
R.save_rules([w])
hook.window("openwindow>>55aa,1,firefox-esr,Mozilla Firefox")
check("window event spawns zeta-rule", spawned[-1] == [R.HELPER, "event", "window", "firefox-esr"], spawned)
n = len(spawned)
hook.window("openwindow>>55ab,1,foot,foot")
check("other window spawns nothing", len(spawned) == n)
hook.window("openwindow>>55ac,1,$(rm -rf ~),x")
check("odd class ignored", len(spawned) == n)

# ---------------------------------------------------------------- capabilities
R.save_rules([])
with mock.patch.object(R, "_run", lambda c, **k: (0, "", "")), \
        mock.patch.object(R, "guest_active", lambda: False):
    out = C.REGISTRY["add_rule"].execute({"sentence": IT["headphones_volume"]})
    check("add_rule ok", out.ok and len(R.load_rules()) == 1, out.message)
    check("add_rule undo", out.data.get("undo", {}).get("capability") == "remove_rule")
    again = C.REGISTRY["add_rule"].execute({"sentence": IT["headphones_volume"]})
    check("add_rule twice: one rule", len(R.load_rules()) == 1 and again.data.get("already"))
    C.REGISTRY["add_rule"].execute({"sentence": IT["evening_dnd"]})
    check("time rule saved", len(R.load_rules()) == 2)
    listed = C.REGISTRY["list_rules"].execute({})
    check("list_rules", listed.ok and "2." in listed.message, listed.message)
    gone = C.REGISTRY["remove_rule"].execute({"which": IT["remove_which"]})
    check("remove_rule", gone.ok and len(R.load_rules()) == 1, gone.message)
    back = C.REGISTRY[gone.data["undo"]["capability"]].execute(gone.data["undo"]["arguments"])
    check("undo puts it back", back.ok and len(R.load_rules()) == 2)
    allgone = C.REGISTRY["remove_rule"].execute({"which": "*"})
    check("remove all", allgone.ok and R.load_rules() == [])
    perms = oct(os.stat(R.PATH).st_mode & 0o777)
    check("rules.json private", perms == "0o600", perms)
with mock.patch.object(R, "guest_active", lambda: True):
    ok = C.REGISTRY["add_rule"].check({"sentence": "x"}) if getattr(C.REGISTRY["add_rule"], "check", None) else None
    check("guest refused", ok is not None and not ok.ok)
check("risk: list read, others normal",
      C.REGISTRY["list_rules"].risk == "read" and C.REGISTRY["add_rule"].risk == "normal"
      and C.REGISTRY["remove_rule"].risk == "normal")

# ---------------------------------------------------------------- files
DEV = os.path.join(CHROOT, "usr", "libexec", "zeta-device-event")
WANTED = os.path.join(CHROOT, "usr", "libexec", "zeta-event-wanted")
check("helpers executable", all(os.access(p, os.X_OK) for p in (
    DEV, WANTED, os.path.join(CHROOT, "usr", "libexec", "zeta-rule"),
    os.path.join(CHROOT, "usr", "libexec", "zeta-nudge"))))
r = subprocess.run(["sh", DEV, "../../etc/passwd"], capture_output=True)
check("device event refuses other words", r.returncode != 0)
r = subprocess.run(["sh", "-n", DEV])
check("device event shell syntax", r.returncode == 0)
rules_file = open(os.path.join(CHROOT, "etc", "udev", "rules.d", "80-zeta-events.rules")).read()
check("udev: power change", 'SUBSYSTEM=="power_supply", ACTION=="change"' in rules_file)
check("udev: fixed words only", all("zeta-device-event " + w in rules_file
                                   for w in ("power", "audio-added", "audio-removed"))
      and "%" not in rules_file.split("zeta-device-event")[1].split("\n")[0] and "$env" not in rules_file)
check("udev: webcam microphones excluded", 'SOUND_FORM_FACTOR}!="webcam"' in rules_file)
U = os.path.join(CHROOT, "usr", "lib", "systemd", "user")
for unit in ("zeta-event@.service", "zeta-power-event.path", "zeta-audio-event.path", "zeta-rule@.service",
             "zeta-nudge@.service"):
    check("unit " + unit, os.path.exists(os.path.join(U, unit)))
W = os.path.join(CHROOT, "etc", "systemd", "user", "default.target.wants")
for unit in ("zeta-power-event.path", "zeta-audio-event.path"):
    check("enabled " + unit, os.readlink(os.path.join(W, unit)) == "/usr/lib/systemd/user/" + unit)
check("event service gated", "ExecCondition=/usr/libexec/zeta-event-wanted %i" in
      open(os.path.join(U, "zeta-event@.service")).read())
for f in ("rules.json", "nudges.json"):
    json.load(open(os.path.join(CHROOT, "usr", "share", "zeta", "i18n-data", f), encoding="utf-8"))
check("i18n data loads", True)

# ---------------------------------------------------------------- the bar (#9)
from system import dock  # noqa: E402
registry = types.SimpleNamespace(find=lambda k: None, from_command=lambda c: None, icon_file=lambda n: "")
with mock.patch.object(dock, "_app_registry", lambda: registry):
    cfg = dock.render_config([{"cmd": "thunar", "name": "Files", "icon": "x"}])
bat = cfg["image#bat"]
check("battery: signal 17, interval kept", bat.get("signal") == 17 and bat.get("interval") == 120, bat)
check("other intervals unchanged", cfg["image#net"].get("interval") == 300 and cfg["image#vol"].get("interval") == 120)
used = sorted({m.get("signal") for m in cfg.values() if isinstance(m, dict) and m.get("signal")})
check("17 used by the battery only", [k for k, m in cfg.items() if isinstance(m, dict) and m.get("signal") == 17]
      == ["image#bat"], used)
skel = open(os.path.join(CHROOT, "etc", "skel", ".config", "waybar", "config.jsonc"), encoding="utf-8").read()
check("skel bar has the signal", '"exec": "zeta-status bat", "interval": 120, "signal": 17,' in skel)
mig = json.load(open(os.path.join(CHROOT, "usr", "share", "zeta", "migration",
                                  "update-5.1-battery-signal.json"), encoding="utf-8"))
old_cfg = dict(cfg)
old_cfg["image#bat"] = {k: v for k, v in bat.items() if k != "signal"}
generated = json.dumps(old_cfg, indent=2, ensure_ascii=False)
old_skel = skel.replace(' "signal": 17,', "")
for name, text in (("generated", generated), ("skel", old_skel)):
    for step in mig["steps"]:
        if step["kind"] == "text" and step["old"] in text:
            text = text.replace(step["old"], step["new"])
    check("migration adds the signal to the %s bar" % name, text.count('"signal": 17') == 1)
    if name == "generated":
        check("migrated generated bar is JSON", json.loads(text)["image#bat"].get("signal") == 17)
DEVEV = open(DEV).read()
check("udev helper signals waybar with 17", "-RTMIN+17" in DEVEV)

print("FAILED: %d" % len(FAILED) if FAILED else "OK")
sys.exit(1 if FAILED else 0)
