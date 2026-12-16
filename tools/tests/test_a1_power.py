#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for the scheduled shutdown (agent/cap_shutdown.py) and airplane
mode (agent/cap_airplane.py), 5.1.

Shutdown: the time is read with timeparse (at most 24 hours, at least one
minute ahead), two transient user timers are made (the warning one minute
before, then the power-off), a new time replaces the old one, cancel stops
both, and Undo cancels. systemd is a fake RUN that keeps the timers' state.

Airplane mode: /sys/class/rfkill is a temporary folder, rfkill a fake RUN
that writes its "soft" files; Undo restores exactly the radios that were
on; the NetworkManager/BlueZ way is used when rfkill is refused.

    python3 tools/tests/test_a1_power.py
"""
import os
import sys
import tempfile
from datetime import datetime, timezone
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
CHROOT = os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot")
sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))
os.environ.setdefault("ZETA_I18N_DATA", os.path.join(CHROOT, "usr", "share", "zeta", "i18n-data"))
TMP = os.path.realpath(tempfile.mkdtemp(prefix="zeta-a1-power-test-"))
os.environ["HOME"] = TMP
for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LC_TIME"):
    os.environ.pop(name, None)
os.environ["LANG"] = "C"

import json  # noqa: E402

from intelligence.agent import capabilities as C  # noqa: E402
from intelligence.agent import cap_airplane as AP  # noqa: E402
from intelligence.agent import cap_shutdown as SD  # noqa: E402
from intelligence.agent import cap_undo  # noqa: E402
from intelligence.agent import state as S  # noqa: E402

with open(os.path.join(HERE, "data", "a1_phrases.json"), encoding="utf-8") as f:
    TIMES = json.load(f)["shutdown_times"]
passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
    else:
        failed += 1
        print("FAIL", name, detail)


# ================================================================ shutdown
NOW = datetime(2026, 12, 14, 21, 30, 0)
SD.NOW = lambda: NOW
UNITS = {}                       # unit -> description, while active
CALLS = []


def systemd(cmd, timeout=10, input_=None, c_locale=False):
    CALLS.append(cmd)
    if cmd[0] == "systemd-run":
        unit = [c for c in cmd if c.startswith("--unit=")][0][7:]
        if unit in UNITS:
            return 1, "", "Unit %s.timer already exists" % unit
        UNITS[unit] = [c for c in cmd if c.startswith("--description=")][0][14:]
        return 0, "", ""
    if cmd[:3] == ["systemctl", "--user", "stop"]:
        for u in cmd[3:]:
            UNITS.pop(u[:-len(".timer")], None)
        return 0, "", ""
    if cmd[:3] == ["systemctl", "--user", "is-active"]:
        u = cmd[3][:-len(".timer")]
        return (0, "active", "") if u in UNITS else (3, "inactive", "")
    if cmd[:3] == ["systemctl", "--user", "show"]:
        return 0, UNITS.get(cmd[-1][:-len(".timer")], ""), ""
    return 0, "", ""


SD.RUN = systemd

due, why = SD.due_of(TIMES["in10"], NOW)
check("in 10 minutes", due == datetime(2026, 12, 14, 21, 40) and why is None, str((due, why)))
due, why = SD.due_of(TIMES["at23"], NOW)
check("at 23", due == datetime(2026, 12, 14, 23, 0), str(due))
due, why = SD.due_of("in 20 seconds", NOW)
check("less than a minute: refused", due is None and "less than a minute" in why, str(why))
due, why = SD.due_of("in 2 days", NOW)
check("more than 24 hours: refused", due is None and "24 hours" in why, str(why))
due, why = SD.due_of("boh", NOW)
check("no time: asked", due is None and "At what time" in why, str(why))
check("not a time: not understood", SD.understand(TIMES["vague"]) is None)

args = {"when": TIMES["at23"]}
check("check passes and keeps the time", SD._check(args) is None and
      args["_due"] == datetime(2026, 12, 14, 23, 0).timestamp())
check("preview says the time", "23:00" in SD._preview(args) and "Unsaved work" in SD._preview(args),
      SD._preview(args))
es = SD.schedule_shutdown(args)
check("scheduled", es.ok and "23:00" in es.message, es.message)
runs = [c for c in CALLS if c[0] == "systemd-run"]
check("two timers: warning and power-off", [c for c in runs[0] if c.startswith("--unit=")] == ["--unit=zeta-shutdown-warn"]
      and [c for c in runs[1] if c.startswith("--unit=")] == ["--unit=zeta-shutdown"], str(runs))
warn_at = datetime(2026, 12, 14, 22, 59).astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
check("warning one minute before (UTC)", "--on-calendar=" + warn_at in runs[0], str(runs[0]))
check("warning is a notification", "notify-send" in runs[0] and "-u" in runs[0], str(runs[0]))
check("power-off command", runs[1][-3:] == ["systemctl", "poweroff", "--no-ask-password"], str(runs[1]))
check("transient and collected", all("--user" in c and "--collect" in c for c in runs))
check("Undo cancels it", es.data["undo"] == {"capability": "cancel_shutdown", "arguments": {},
                                             "label": "Cancel the scheduled shutdown"}, str(es.data))
check("scheduled() reads the time", SD.scheduled() == datetime(2026, 12, 14, 23, 0).timestamp())
es = SD.shutdown_status({})
check("status", es.ok and "23:00" in es.message and "90 minutes" in es.message, es.message)

# a new time replaces the old one
CALLS.clear()
args = {"when": TIMES["in10"]}
SD._check(args)
es = SD.schedule_shutdown(args)
check("rescheduled", es.ok and "21:40" in es.message and CALLS[0][:3] == ["systemctl", "--user", "stop"], es.message)

# cancel
es = SD.cancel_shutdown({})
check("canceled", es.ok and "21:40" in es.message and not UNITS, es.message)
es = SD.cancel_shutdown({})
check("nothing to cancel", es.ok and es.message == "No shutdown is scheduled.", es.message)

# a minute away: no warning timer, only the power-off
cmds = SD.timer_commands(NOW.timestamp() + 62, NOW.timestamp(), "t", "b")
check("too close for a warning", len(cmds) == 1 and "--unit=zeta-shutdown" in cmds[0], str(cmds))

# systemd-run fails: nothing is left behind
SD.RUN = lambda cmd, timeout=10, **k: (1, "", "Failed to connect to bus") if cmd[0] == "systemd-run" \
    else systemd(cmd, timeout)
args = {"when": TIMES["in10"]}
SD._check(args)
es = SD.schedule_shutdown(args)
check("failure told", not es.ok and "Failed to connect" in es.message and not UNITS, es.message)
SD.RUN = systemd

# ================================================================ airplane mode
RF = os.path.join(TMP, "rfkill")


def radio(n, kind, soft=0, hard=0):
    d = os.path.join(RF, "rfkill%d" % n)
    os.makedirs(d, exist_ok=True)
    for k, v in (("type", kind), ("soft", soft), ("hard", hard)):
        with open(os.path.join(d, k), "w") as f:
            f.write("%s\n" % v)


def set_soft(kind, value):
    for d in os.listdir(RF):
        with open(os.path.join(RF, d, "type")) as f:
            if kind in ("all", f.read().strip()):
                with open(os.path.join(RF, d, "soft"), "w") as f2:
                    f2.write("%d\n" % value)


RF_CALLS = []


def rfkill(cmd, timeout=10, input_=None, c_locale=False):
    RF_CALLS.append(cmd)
    if os.path.basename(cmd[0]) == "rfkill":
        set_soft(cmd[2], 1 if cmd[1] == "block" else 0)
        return 0, "", ""
    return 0, "", ""


AP.RFKILL = RF
AP.RUN = rfkill
es = AP.airplane_mode({"state": "on"})
check("no radios at all", not es.ok and "no wireless radios" in es.message, es.message)

radio(0, "wlan")
radio(1, "bluetooth", soft=1)            # Bluetooth was already off
radio(2, "wwan")
check("status off", AP.is_on() is False and AP.radios_on() == ["wlan", "wwan"], str(AP.radios_on()))
with mock.patch.object(S, "wait", lambda f, t=5, **k: f()):
    es = AP.airplane_mode({"state": "on"})
    check("airplane mode on", es.ok and AP.is_on() is True, es.message)
    u = es.data.get("undo") or {}
    check("Undo restores only the radios that were on", u.get("arguments") == {"state": "off", "restore": ["wlan", "wwan"]}
          and u.get("check") == "airplane", str(u))
    check("check registered", cap_undo._CHECKS.get("airplane") is AP.check_airplane)
    check("check: still on", AP.check_airplane(u["left"]) is None)
    es = AP.airplane_mode({"state": "on"})
    check("already on", es.ok and es.data.get("already"), es.message)
    es = AP.airplane_mode({"state": "status"})
    check("status on", es.ok and es.data == {"on": True}, es.message)
    es = AP.airplane_mode(dict(u["arguments"]))
    check("undo: Wi-Fi and mobile back, Bluetooth stays off", es.ok and AP.radios_on() == ["wlan", "wwan"],
          str(AP.radios_on()))
    check("check: changed again", AP.check_airplane({"on": True}) is not None)
    es = AP.airplane_mode({"state": "off"})
    check("already off", es.ok and es.data.get("already"), es.message)
    AP.airplane_mode({"state": "on"})
    es = AP.airplane_mode({"state": "off"})
    check("plain off: every radio back", es.ok and AP.radios_on() == ["bluetooth", "wlan", "wwan"], str(AP.radios_on()))
    check("off gives Undo back to on", es.data["undo"]["arguments"] == {"state": "on"})

    # rfkill refused: NetworkManager and BlueZ instead
    calls = []

    def refused(cmd, timeout=10, input_=None, c_locale=False):
        calls.append(cmd)
        if os.path.basename(cmd[0]) == "rfkill":
            return 1, "", "Permission denied"
        if cmd[:3] == ["nmcli", "radio", "all"]:
            set_soft("wlan", 1 if cmd[3] == "off" else 0)
            set_soft("wwan", 1 if cmd[3] == "off" else 0)
        return 0, "", ""

    class FakeBt:
        powered = True

        def set_power(self, on):
            FakeBt.powered = on
            set_soft("bluetooth", 0 if on else 1)

        def adapter(self):
            return {"powered": FakeBt.powered}

    AP.RUN = refused
    with mock.patch.object(C, "_bt", lambda: FakeBt()), mock.patch.object(C, "_wifi_radio", lambda: None):
        es = AP.airplane_mode({"state": "on"})
        check("fallback: nmcli and BlueZ", es.ok and ["nmcli", "radio", "all", "off"] in calls and
              FakeBt.powered is False and AP.is_on() is True, es.message)
    AP.RUN = rfkill
    set_soft("all", 0)

# a hardware switch: told, never claimed
radio(0, "wlan", soft=1, hard=1)
radio(1, "bluetooth", soft=1, hard=1)
radio(2, "wwan", soft=1, hard=1)
with mock.patch.object(S, "wait", lambda f, t=5, **k: f()):
    AP.RUN = lambda cmd, timeout=10, **k: (0, "", "")
    with mock.patch.object(C, "_bt", lambda: type("B", (), {"set_power": lambda s, on: None,
                                                            "adapter": lambda s: None})()):
        es = AP.airplane_mode({"state": "off"})
check("hardware switch told", not es.ok and "switch or a key" in es.message, es.message)

print("OK a1 power: %d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
