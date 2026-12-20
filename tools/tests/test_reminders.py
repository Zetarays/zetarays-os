#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for ZETA's reminders, timers, alarms and notes
(usr/lib/zeta/intelligence/reminders.py, agent/cap_reminders.py,
usr/libexec/zeta-remind and the hooks in agent/understanding.py).

No systemd, no notification service, no sound: the commands the code would
run go through reminders.RUN, replaced here by a fake user manager that
remembers the timers it was asked to create. Real firing, survival of a
restart and the missed notice need a virtual machine (see the report of the
task, .cache/v50/reports/reminders.md).

    python3 tools/tests/test_reminders.py
"""
import fnmatch
import importlib.machinery
import importlib.util
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
CHROOT = os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot")
sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))
os.environ.setdefault("ZETA_I18N_DATA", os.path.join(CHROOT, "usr", "share", "zeta", "i18n-data"))
TMP = tempfile.mkdtemp(prefix="zeta-reminders-test-")
os.environ["HOME"] = TMP                       # nothing of the user's is read or written
os.environ.pop("XDG_CONFIG_HOME", None)
for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES"):
    os.environ.pop(name, None)
os.environ["LANG"] = "C"                       # the sentences below are checked in English
os.makedirs(os.path.join(TMP, "Documents"))
with open(os.path.join(HERE, "data", "reminders.json"), encoding="utf-8") as f:
    DATA = json.load(f)                        # the sentences, in both languages

from intelligence import reminders as R  # noqa: E402
from intelligence.agent import agent, capabilities as C, cap_reminders as CR  # noqa: E402
from intelligence.agent.understanding import understanding  # noqa: E402

passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
    else:
        failed += 1
        print("FAIL", name, detail)


NOW = datetime(2026, 12, 7, 14, 0, 0)          # a Monday
TS = int(NOW.timestamp())
CLOCK = [NOW]
CR.NOW = lambda: CLOCK[0]


def ts(text):
    return int(datetime.strptime(text, "%Y-%m-%d %H:%M").timestamp())


class Manager:
    """A fake `systemd --user`: the transient timers it was asked for."""

    def __init__(self):
        self.calls, self.timers, self.alive, self.fail = [], set(), True, ""

    def __call__(self, cmd, timeout=20):
        self.calls.append(list(cmd))
        if cmd[0] == "systemd-run":
            if not self.alive or self.fail:
                return 1, "", self.fail or "Failed to connect to bus"
            unit = next(a for a in cmd if a.startswith("--unit="))[7:]
            if unit + ".timer" in self.timers:
                return 1, "", "Unit %s.timer was already loaded" % unit
            self.timers.add(unit + ".timer")
            return 0, "", ""
        if cmd[:2] == ["systemctl", "--user"]:
            if not self.alive:
                return 1, "", "Failed to connect to bus"
            if cmd[2] == "is-active":
                return (0, "active", "") if cmd[3] in self.timers else (3, "inactive", "")
            if cmd[2] == "stop":
                for pattern in cmd[3:]:
                    self.timers -= {t for t in self.timers if fnmatch.fnmatch(t, pattern)}
                return 0, "", ""
            if cmd[2] == "list-units":
                return 0, "\n".join("%s loaded active waiting ZETA" % t for t in sorted(self.timers)), ""
        return 0, "", ""

    def ran(self, *start):
        return [c for c in self.calls if c[:len(start)] == list(start)]


def fresh():
    """An empty store and a new fake manager."""
    for name in os.listdir(os.path.dirname(R.DB)) if os.path.isdir(os.path.dirname(R.DB)) else []:
        if name.startswith("reminders.db"):
            os.unlink(os.path.join(os.path.dirname(R.DB), name))
    m = Manager()
    R.RUN = m
    CLOCK[0] = NOW
    return R.Store(), m


# ================================================================ the store
store, mgr = fresh()
check("db path", R.DB == os.path.join(TMP, ".local", "share", "zeta", "reminders.db"), R.DB)
a = store.add("call Marco", TS + 3600, "reminder", now=TS)
b = store.add("", TS + 600, "timer", now=TS)
c = store.add("", ts("2026-12-08 07:00"), "alarm", "daily", now=TS)
check("file is private", stat.S_IMODE(os.stat(R.DB).st_mode) == 0o600, oct(os.stat(R.DB).st_mode))
check("ids", (a.id, b.id, c.id) == (1, 2, 3))
got = R.Store().get(a.id)                      # another connection reads what was written
check("round trip", got == R.Item(1, "call Marco", TS + 3600, "", TS, 0, "reminder", 0), str(got))
check("round trip repeat", R.Store().get(c.id).repeat == "daily" and R.Store().get(c.id).kind == "alarm")
check("pending in time order", [i.id for i in store.pending()] == [2, 1, 3])
check("pending by kind", [i.id for i in store.pending("timer")] == [2])
store.update(a.id, done=R.DELIVERED, fired=TS + 3600)
check("update", store.get(a.id).done == 1 and store.get(a.id).fired == TS + 3600)
check("delivered is not pending", [i.id for i in store.pending()] == [2, 3])
check("last fired", store.last_fired(TS + 3700).id == a.id and store.last_fired(TS + 3600 + 7200) is None)
check("unknown id", store.get(99) is None)
try:
    store.add("x", TS, "party")
    check("unknown kind refused", False)
except ValueError:
    check("unknown kind refused", True)
check("long text is cut", len(store.add("x" * 5000, TS + 5, now=TS).text) == R.MAX_TEXT)
store.update(a.id, due=TS - 40 * 86400, fired=TS - 40 * 86400)
store.prune(TS)
check("old delivered items are forgotten", store.get(a.id) is None and store.get(b.id) is not None)

n1 = store.add_note("the gate code is 4521", now=TS)
n2 = store.add_note("  Anna's   birthday is on March 3 ", now=TS + 5)
check("notes round trip", [n.text for n in R.Store().notes()] ==
      ["Anna's birthday is on March 3", "the gate code is 4521"])
store.delete_note(n1.id)
check("note deleted", store.note(n1.id) is None and len(store.notes()) == 1)
with open(R.DB, "rb") as f:
    check("a deleted note leaves the file", b"4521" not in f.read())
store.set_state("pending", {"need": "when", "args": {"text": "naïve café"}})
check("state round trip", R.Store().state("pending") == {"need": "when", "args": {"text": "naïve café"}})
store.set_state("pending", None)
check("state cleared", store.state("pending") is None and store.state("nothing", 7) == 7)
store.close()

# a damaged file is set aside and a new one started
with open(R.DB, "wb") as f:
    f.write(b"this is not a database" * 50)
s2 = R.Store()
check("damaged file: a new store works", s2.add("x", TS + 5, now=TS).id == 1)
check("damaged file is kept aside", any(n.startswith("reminders.db.damaged-") for n in os.listdir(os.path.dirname(R.DB))))
s2.close()

# ================================================================ the systemd-run command lines
store, mgr = fresh()
rem = store.add("call Marco", ts("2026-12-08 17:00"), "reminder", now=TS)
tim = store.add("pasta", TS + 600, "timer", now=TS)
alm = store.add("", ts("2026-12-08 07:00"), "alarm", "daily", now=TS)
utc = datetime.fromtimestamp(rem.due, R.timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
check("reminder command", R.timer_command(rem, TS) == [
    "systemd-run", "--user", "--quiet", "--collect", "--unit=zeta-remind-1-%d" % rem.due,
    "--description=ZETA reminder 1", "--timer-property=AccuracySec=1s", "--on-calendar=" + utc,
    "/usr/libexec/zeta-remind", "1", str(rem.due)], str(R.timer_command(rem, TS)))
check("the calendar time is UTC", re.fullmatch(r"\d{4}-\d\d-\d\d \d\d:\d\d:00 UTC", utc) is not None, utc)
check("timer command", R.timer_command(tim, TS) == [
    "systemd-run", "--user", "--quiet", "--collect", "--unit=zeta-remind-2-%d" % tim.due,
    "--description=ZETA timer 2", "--timer-property=AccuracySec=1s", "--on-active=600s",
    "/usr/libexec/zeta-remind", "2", str(tim.due)], str(R.timer_command(tim, TS)))
check("timer command counts what is left", "--on-active=420s" in R.timer_command(tim, TS + 180))
cmd = R.timer_command(alm, TS)
check("alarm command", cmd[4] == "--unit=zeta-remind-3-%d" % alm.due and cmd[5] == "--description=ZETA alarm 3"
      and cmd[7].startswith("--on-calendar=") and cmd[-3:] == ["/usr/libexec/zeta-remind", "3", str(alm.due)])
soon = store.add("now", TS + 2, "reminder", now=TS)
check("due within seconds: counted, not a calendar time", "--on-active=2s" in R.timer_command(soon, TS))
check("already due: one second", "--on-active=1s" in R.timer_command(soon, TS + 30))
check("no shell, no pattern in a command", all(isinstance(x, str) and "*" not in x for x in cmd))

check("arm", R.arm(rem, TS) == (True, "") and mgr.calls[-1][0] == "systemd-run")
check("armed", R.is_armed(rem) and not R.is_armed(tim))
check("armed units", R.armed_units() == {"zeta-remind-1-%d.timer" % rem.due})
R.arm(tim, TS)
R.disarm(rem.id)
check("disarm stops every timer of the item", mgr.calls[-1] == ["systemctl", "--user", "stop", "zeta-remind-1-*.timer"]
      and R.armed_units() == {"zeta-remind-2-%d.timer" % tim.due})
mgr.fail = "Failed to start transient timer unit"
check("arm reports why it failed", R.arm(alm, TS) == (False, "Failed to start transient timer unit"))
mgr.fail = ""
mgr.alive = False
check("no user manager: armed_units is None", R.armed_units() is None)
mgr.alive = True

# ================================================================ re-arm at login
store, mgr = fresh()
future = store.add("dentist", ts("2026-12-08 10:00"), "reminder", now=TS)
waiting = store.add("still armed", ts("2026-12-08 11:00"), "reminder", now=TS)
missed = store.add("call Marco", ts("2026-12-07 09:00"), "reminder", now=TS - 86400)
missed_timer = store.add("pasta", TS - 60, "timer", now=TS - 660)
daily = store.add("pill", ts("2026-12-07 08:00"), "reminder", "daily", now=TS - 5 * 86400)
weekly = store.add("report", ts("2026-12-14 09:00"), "reminder", "weekly:0", now=TS)
done = store.add("old", ts("2026-12-06 09:00"), "reminder", now=TS - 2 * 86400)
store.update(done.id, done=R.DELIVERED)
canceled = store.add("no", ts("2026-12-09 09:00"), "reminder", now=TS)
store.update(canceled.id, done=R.CANCELED)
mgr.timers.add(R.unit_name(waiting) + ".timer")            # the manager outlived a quick logout
out = R.rearm(store, TS)
check("rearm: no error", out.error == "" and not out.failed)
check("rearm: missed", [m.id for m in out.missed] == [missed.id, missed_timer.id, daily.id] or
      sorted(m.id for m in out.missed) == sorted([missed.id, missed_timer.id, daily.id]), str([m.id for m in out.missed]))
check("rearm: armed", sorted(i.id for i in out.armed) == sorted([future.id, daily.id, weekly.id]),
      str([i.id for i in out.armed]))
check("rearm: an existing timer is not created twice",
      not [c for c in mgr.ran("systemd-run") if "--unit=" + R.unit_name(waiting) in c])
check("rearm: missed one-off is delivered", store.get(missed.id).done == R.DELIVERED
      and store.get(missed_timer.id).done == R.DELIVERED)
check("rearm: missed repeat moves to its next time", store.get(daily.id).done == R.PENDING
      and store.get(daily.id).due == ts("2026-12-08 08:00"), str(store.get(daily.id)))
check("rearm: timers now there", R.armed_units() == {R.unit_name(store.get(i)) + ".timer"
                                                    for i in (future.id, waiting.id, daily.id, weekly.id)})
check("rearm: done and canceled are left alone",
      not [c for c in mgr.ran("systemd-run") if c[-2] in (str(done.id), str(canceled.id))])
put_aside = store.state("missed")
check("rearm: missed put aside", [e["id"] for e in put_aside] == [m.id for m in out.missed]
      and put_aside[0]["text"] in ("call Marco", "pasta", "pill"))
again = R.rearm(store, TS + 5)
check("rearm twice: nothing new", not again.armed and not again.missed and not again.failed)
check("rearm twice: missed still put aside once", len(store.state("missed")) == 3)

# the missed notice: once, and only cleared when it was really sent
argv = R.missed_notification(store.state("missed"), TS)
check("missed notice command", argv[:11] == ["notify-send", "-a", "ZETA", "-i", "zeta-bell", "-u", "normal",
                                             "-t", "0", "-c", "x-zeta.reminder"] and argv[11] == "Missed reminders",
      str(argv))
check("missed notice text", argv[12].startswith("3 reminders were due while the computer was off:")
      and "• today at 09:00: call Marco" in argv[12] and "• today at 13:59: timer (pasta)" in argv[12]
      and "• today at 08:00: pill" in argv[12], argv[12])
mgr.calls.clear()
R.RUN = lambda cmd, timeout=20: (mgr(cmd, timeout), (1, "", "no daemon") if cmd[0] == "notify-send" else None)[
    1 if cmd[0] == "notify-send" else 0]
check("missed notice not sent: kept for next time", R.show_missed(store, TS) == 0 and len(store.state("missed")) == 3)
R.RUN = mgr
mgr.calls.clear()
check("missed notice shown", R.show_missed(store, TS) == 3)
check("missed notice waits for the notification service", mgr.calls[0] == [
    "gdbus", "wait", "--session", "--timeout", "90", "org.freedesktop.Notifications"] and
    mgr.calls[1][0] == "notify-send", str(mgr.calls))
check("missed notice shown once", store.state("missed") is None and R.show_missed(store, TS) == 0)
many = [{"id": i, "text": "t%d" % i, "due": TS - 100, "kind": "reminder", "repeat": ""} for i in range(12)]
text = R.missed_notification(many, TS)[12]
check("a long missed list is cut", text.count("•") == R.MISSED_SHOWN and "…and 4 more." in text, text)
check("markup in a text is shown as text", "&lt;b&gt;" in R.missed_notification(
    [{"id": 1, "text": "<b>x</b>", "due": TS - 5, "kind": "reminder", "repeat": ""}], TS)[12])

# no user manager: nothing is touched
store, mgr = fresh()
late = store.add("x", TS - 100, now=TS - 200)
mgr.alive = False
out = R.rearm(store, TS)
check("rearm without systemd: error, nothing marked", out.error and store.get(late.id).done == R.PENDING
      and store.state("missed") is None)
mgr.alive = True
mgr.fail = "boom"
ok_item = store.add("y", TS + 100, now=TS)
out = R.rearm(store, TS)
check("rearm: a timer that cannot be made is reported", [i.id for i in out.failed] == [ok_item.id])
mgr.fail = ""

# ================================================================ when it fires
store, mgr = fresh()
rem = store.add("call <Marco> & Anna", TS, "reminder", now=TS - 3600)
tim = store.add("", TS, "timer", now=TS - 600)
tim2 = store.add("pasta", TS, "timer", now=TS - 600)
alm = store.add("gym", TS, "alarm", now=TS - 3600)
argv, spoken = R.notification(rem, TS)
check("reminder notification", argv == [
    "notify-send", "-a", "ZETA", "-i", "zeta-bell", "-u", "critical", "-t", "0", "-c", "x-zeta.reminder",
    "-A", "default=Done", "-A", "snooze=In 10 minutes", "--wait", "Reminder",
    "call &lt;Marco&gt; &amp; Anna"], str(argv))
check("reminder spoken", spoken == "Reminder: call <Marco> & Anna", spoken)
argv, spoken = R.notification(tim, TS)
check("timer notification", argv[4] == "zeta-clock" and argv[-2:] == ["Timer finished", "10 minutes"]
      and spoken == "The timer has finished.", str(argv[-2:]) + spoken)
argv, spoken = R.notification(tim2, TS)
check("labelled timer", argv[-1] == "pasta" and spoken == "The timer for pasta has finished.")
argv, spoken = R.notification(alm, TS)
check("alarm notification", argv[-2:] == ["Alarm", "14:00\ngym"] and spoken == "It's 14:00. gym", str(argv[-2:]))
argv, _s = R.notification(rem, TS + 3 * 3600)
check("fired late: says when it was due", argv[-1].endswith("\nIt was due today at 14:00."), argv[-1])

seen = {}


def show(item, now):
    seen["state"] = (store.get(item.id).done, store.get(item.id).fired)
    seen["ringing"] = store.state("ringing")
    return seen.get("answer", "")


check("fire: stale timer does nothing", R.fire(store, rem.id, TS - 5, TS, show) == "stale" and "state" not in seen)
check("fire", R.fire(store, rem.id, TS, TS, show) == "fired")
check("fire: marked before it is shown", seen["state"] == (R.DELIVERED, TS), str(seen))
check("fire: ringing unit recorded while shown, removed after",
      seen["ringing"] == {str(rem.id): [R.unit_name(rem), TS]} and store.state("ringing") is None, str(seen))
check("fire twice: once", R.fire(store, rem.id, TS, TS + 1, show) == "gone")
check("fire: unknown item", R.fire(store, 999, None, TS, show) == "gone")
store.update(tim.id, done=R.CANCELED)
check("fire: canceled item", R.fire(store, tim.id, TS, TS, show) == "gone")
check("fire without a due time (by hand)", R.fire(store, tim2.id, None, TS, show) == "fired")

# "In 10 minutes"
seen["answer"] = "snooze"
check("fire: snoozed", R.fire(store, alm.id, TS, TS, show) == "snoozed")
again = store.get(alm.id)
check("snooze: pending again in 10 minutes", again.done == R.PENDING and again.due == TS + 600)
check("snooze: new timer under a new name", R.is_armed(again) and R.unit_name(again) != R.unit_name(alm))
seen["answer"] = ""

# a repeating item is armed for its next occurrence before it is shown
daily = store.add("pill", ts("2026-12-07 14:00"), "reminder", "daily", now=TS - 86400)
check("fire repeat", R.fire(store, daily.id, daily.due, TS, show) == "fired")
nxt = store.get(daily.id)
check("fire repeat: next occurrence", nxt.done == R.PENDING and nxt.due == ts("2026-12-08 14:00")
      and nxt.fired == TS and R.is_armed(nxt), str(nxt))
check("fire repeat: marked before shown", seen["state"] == (R.PENDING, TS))
seen["answer"] = "snooze"
count = len(store.pending())
check("snooze a repeat", R.fire(store, daily.id, nxt.due, ts("2026-12-08 14:00"), show) == "snoozed")
copy = [i for i in store.pending() if i.text == "pill" and not i.repeat]
check("snooze a repeat: a one-off copy, the series goes on", len(store.pending()) == count + 1 and len(copy) == 1
      and copy[0].due == ts("2026-12-08 14:10") and store.get(daily.id).due == ts("2026-12-09 14:00"))
seen["answer"] = ""
check("next_due skips what was missed", R.next_due(R.Item(9, "", ts("2026-12-01 08:00"), "daily", 0, 0, "reminder"),
                                                   TS) == ts("2026-12-08 08:00"))

# deliver: the notification, the voice once, the sound until it is closed
SOUND = os.path.join(TMP, "ring.oga")
open(SOUND, "w").close()
R.SOUNDS = {"alarm": (os.path.join(TMP, "missing.oga"), SOUND), "timer": (SOUND,)}
check("sound file: the first that exists", R.sound_file("alarm") == SOUND and R.sound_file("reminder") == "")


class Note:
    """A fake `notify-send --wait`: closed after `open_for` seconds of the fake clock."""

    def __init__(self, clock, open_for, answer=""):
        self.clock, self.until, self.answer, self.killed = clock, clock[0] + open_for, answer, False

    def poll(self):
        return 0 if self.clock[0] >= self.until else None

    def wait(self, timeout=None):
        if self.clock[0] + timeout < self.until:
            self.clock[0] += timeout
            raise subprocess.TimeoutExpired("notify-send", timeout)
        self.clock[0] = max(self.clock[0], self.until)
        return 0

    def communicate(self, timeout=None):
        if self.killed:
            return "", ""
        self.wait(timeout)
        return self.answer + "\n", ""

    def kill(self):
        self.killed = True


def run_deliver(item, open_for, answer=""):
    clock, log = [0.0], {"plays": 0, "said": [], "cmd": None}

    def popen(cmd, **kw):
        log["cmd"] = cmd
        log["note"] = Note(clock, open_for, answer)
        return log["note"]

    def play(path):
        log["plays"] += 1
        clock[0] += 2.0                          # the sound lasts two seconds

    def say(text, closed):
        log["said"].append(text)
        clock[0] += 3.0

    log["action"] = R.deliver(item, TS, popen=popen, play=play, say=say, clock=lambda: clock[0])
    log["elapsed"] = clock[0]
    return log


log = run_deliver(rem, 40, "default")
check("deliver reminder: shown, said once, no sound", log["cmd"][0] == "notify-send" and
      log["said"] == ["Reminder: call <Marco> & Anna"] and log["plays"] == 0 and log["action"] == "default", str(log))
log = run_deliver(tim2, 12)
check("deliver timer: rings until it is closed", 2 <= log["plays"] <= 5 and log["elapsed"] < 20
      and len(log["said"]) == 1 and log["action"] == "", str(log))
log = run_deliver(alm, 100000)
check("deliver alarm: rings 60 seconds at most", 12 <= log["plays"] <= 20 and len(log["said"]) == 1, str(log))
check("deliver: stops waiting for a click after 10 minutes, the notification stays",
      log["note"].killed and R.ACTION_WAIT - 5 <= log["elapsed"] <= R.ACTION_WAIT + 5, str(log["elapsed"]))
log = run_deliver(alm, 30, "snooze")
check("deliver: the action clicked", log["action"] == "snooze")
log = run_deliver(alm, 1)
check("deliver: closed at once, nothing said", log["said"] == [] and log["plays"] == 1, str(log))


def no_popen(cmd, **kw):
    raise OSError("no notify-send")


check("deliver without notify-send does not crash", R.deliver(rem, TS, popen=no_popen, play=lambda p: None,
                                                             say=lambda t, c: None) == "")

# stop what is ringing: the unit that fired, by name
store, mgr = fresh()
alarm = store.add("", TS, "alarm", "daily", now=TS - 86400)
store.set_state("ringing", {str(alarm.id): [R.unit_name(alarm), TS], "77": ["zeta-remind-77-1", TS - 5000]})
check("stop ringing", R.stop_ringing(store, [alarm.id], TS + 5) == [R.unit_name(alarm) + ".service"]
      and mgr.calls[-1] == ["systemctl", "--user", "stop", R.unit_name(alarm) + ".service"])
check("stop ringing: forgotten afterwards", store.state("ringing") is None
      and R.stop_ringing(store, [alarm.id], TS + 6) == [])

# two items firing at the same second, each in its own process (review minor 9)
import threading  # noqa: E402
other = R.Store()
both = {}
alarm2 = store.add("", TS, "alarm", "", now=TS - 60)


def show_both(item, now):
    if "inner" not in both:              # while the first one shows, the second fires elsewhere
        both["inner"] = R.fire(other, alarm2.id, TS, TS, lambda i, n: both.setdefault("seen", other.state("ringing"))
                               and "")
    both.setdefault("first_after", store.state("ringing"))
    return ""


alarm1 = store.add("", TS, "alarm", "", now=TS - 60)
R.fire(store, alarm1.id, TS, TS, show_both)
check("two at once: the second sees both ringing", set(both.get("seen") or {}) == {str(alarm1.id), str(alarm2.id)},
      both)
check("two at once: nothing left after both", store.state("ringing") is None, store.state("ringing"))
errors, stores = [], [R.Store() for _ in range(4)]


def add_many(n, st):
    try:
        for k in range(25):
            st.change_state("ringing", lambda old, key="%d-%d" % (n, k): dict(old or {}, **{key: ["u", TS]}))
    except Exception as e:  # noqa: BLE001
        errors.append(e)
    st.close()


threads = [threading.Thread(target=add_many, args=(n, st)) for n, st in enumerate(stores)]
for t in threads:
    t.start()
for t in threads:
    t.join()
check("concurrent changes: none lost", not errors and len(store.state("ringing") or {}) == 100,
      (errors, len(store.state("ringing") or {})))
other.close()
store.set_state("ringing", None)

# ================================================================ the notes file
store, mgr = fresh()
check("notes file name (English)", R.notes_path(store) == os.path.join(TMP, "Documents", "ZETA Notes.md"))
check("no notes: no file", R.export_notes(store) == "" and not os.path.exists(R.notes_path(store)))
store.add_note("the gate code is 4521", now=TS)
store.add_note("Anna's birthday:\nMarch 3", now=TS + 60)
path = R.export_notes(store)
with open(path, encoding="utf-8") as f:
    content = f.read()
check("notes file written", path == os.path.join(TMP, "Documents", "ZETA Notes.md") and
      content.startswith("# ZETA Notes\n\n") and "- the gate code is 4521 (2026-12-07 14:00)\n" in content
      and "- Anna's birthday: March 3 (2026-12-07 14:01)\n" in content, content)
check("notes file is private", stat.S_IMODE(os.stat(path).st_mode) == 0o600)
check("notes file: newest first", content.index("Anna") < content.index("gate"))
store.delete_note(store.notes()[-1].id)
R.export_notes(store)
with open(path, encoding="utf-8") as f:
    check("notes file follows a deletion", "4521" not in f.read())
names = json.load(open(os.path.join(os.environ["ZETA_I18N_DATA"], "reminders.json"), encoding="utf-8"))["notes_file"]
check("notes file name is language data", set(names) >= {"en", "it"} and names["it"] != names["en"])
# the localized Documents folder of the user
os.makedirs(os.path.join(TMP, ".config"), exist_ok=True)
LOCAL_DOCUMENTS = DATA["folders"]["documents"]
os.makedirs(os.path.join(TMP, LOCAL_DOCUMENTS))
with open(os.path.join(TMP, ".config", "user-dirs.dirs"), "w") as f:
    f.write('XDG_DESKTOP_DIR="$HOME/%s"\nXDG_DOCUMENTS_DIR="$HOME/%s"\n' % (DATA["folders"]["desktop"], LOCAL_DOCUMENTS))
check("the file already in use is kept", R.notes_path(store) == path)
os.unlink(path)
check("localized Documents folder", R.notes_path(store) == os.path.join(TMP, LOCAL_DOCUMENTS, "ZETA Notes.md"))
with open(os.path.join(TMP, "protected"), "w") as f:
    f.write("# data folders\n%s\n" % os.path.join(TMP, LOCAL_DOCUMENTS))
R.PROTECTED_LIST = os.path.join(TMP, "protected")
check("a protected folder is never written", R.export_notes(store) == ""
      and not os.path.exists(os.path.join(TMP, LOCAL_DOCUMENTS, "ZETA Notes.md")))
R.PROTECTED_LIST = "/etc/zeta/protected-paths"
os.unlink(os.path.join(TMP, ".config", "user-dirs.dirs"))

# ================================================================ local understanding
store, mgr = fresh()
RULES = DATA["rules"]
spoken = {"it": 0, "en": 0}
for sentence, capability, wanted, language in RULES:
    spoken[language] += 1
    got = understanding(sentence)
    ok = bool(got) and len(got) == 1 and got[0][0] == capability
    args = {k: v for k, v in (got[0][1] if ok else {}).items() if v}
    check("understand %r" % sentence, ok and args == wanted, "got %s" % (got,))
check("at least 60 sentences, both languages", len(RULES) >= 60 and min(spoken.values()) >= 30, str(spoken))

# what is NOT ours still goes where it went before
OTHERS = DATA["others"]
for sentence, names in OTHERS:
    got = understanding(sentence)
    check("not ours: %r" % sentence, [g[0] for g in got or []] == names, str(got))
CR_NAMES = ("add_reminder", "add_timer", "add_alarm", "list_reminders", "cancel_reminder", "snooze_reminder",
            "add_note", "list_notes", "delete_note")
for sentence in DATA["no_question_waiting"]:
    got = understanding(sentence)
    check("no question waiting: %r is not ours" % sentence,
          not any(g[0] in CR_NAMES for g in got or []), str(got))
# sentences with our words that are about something else: they go where they
# went in 4.5 (another action, or the conversation)
NOT_OURS = DATA["not_ours"]
for sentence in NOT_OURS:
    got = understanding(sentence)
    check("about something else: %r" % sentence,
          CR.understand(sentence) is None and not any(g[0] in CR_NAMES for g in got or []), str(got))
# a question is never a reminder: it is a request to recall something, and it
# goes to the conversation as it did before these actions existed
QUESTIONS = DATA["questions"]
# no question word and no question mark: the local rules leave these alone and
# the model decides between add_reminder and "none"
MODEL_JUDGES = DATA["model_judges"]
for sentence in QUESTIONS:
    got = understanding(sentence)
    check("a question, not a reminder: %r" % sentence,
          CR.understand(sentence) is None and not any(g[0] in CR_NAMES for g in got or []), str(got))
    if sentence not in MODEL_JUDGES:
        check("the model is not offered add_reminder: %r" % sentence, not agent._plausible("add_reminder", sentence))
# the explicit forms stay reminders, also when they are asked politely
for sentence, wanted in DATA["still_reminders"]:
    got = understanding(sentence)
    args = {k: v for k, v in (got[0][1] if got else {}).items() if v}
    check("still a reminder: %r" % sentence, bool(got) and got[0][0] == "add_reminder" and args == wanted, str(got))

check("understand never raises", CR.understand(None) is None and CR.understand("") is None
      and CR.understand("   ") is None)

# "note that…" (in both languages) is a note now, no longer a long-term
# memory; "remember that…" still is one
memory = json.load(open(os.path.join(os.environ["ZETA_I18N_DATA"], "memory.json"), encoding="utf-8"))
remember = [re.compile(p, re.I) for p in memory["commands"]["remember"]]
for sentence in DATA["memory"]["notes_now"]:
    check("memory: free for the notes: %r" % sentence, not any(p.match(sentence) for p in remember))
for sentence in DATA["memory"]["still_memories"]:
    check("memory: unchanged: %r" % sentence, any(p.match(sentence) for p in remember))
for sentence in DATA["memory"]["never_memories"]:
    check("memory: a reminder was never a memory: %r" % sentence, not any(p.match(sentence) for p in remember))

# the words that let the model pick these actions
for name, sentence in DATA["model_words"]:
    check("registered: %s" % name, name in C.REGISTRY)
    check("model words: %s" % name, agent._plausible(name, sentence))
check("model words: not for other sentences", not any(
    agent._plausible(n, "open firefox and turn up the volume") for n in
    ("add_reminder", "add_timer", "add_alarm", "list_reminders", "cancel_reminder", "snooze_reminder",
     "add_note", "list_notes", "delete_note")))
check("risk levels", C.REGISTRY["delete_note"].risk == "confirm" and C.REGISTRY["list_reminders"].risk == "read"
      and C.REGISTRY["list_notes"].risk == "read" and C.REGISTRY["add_reminder"].risk == "normal"
      and C.REGISTRY["cancel_reminder"].risk == "normal")

# ================================================================ sentence -> action -> verified reply
store, mgr = fresh()


def say(sentence, confirm=None):
    actions = understanding(sentence)
    if not actions:
        return None
    return agent.run_all(actions, confirm, origin="test")


check("reminder", say("remind me at 5 to call Marco") == "Ok: today at 17:00, call Marco")
item = store.pending()[0]
check("reminder stored", (item.text, item.due, item.kind, item.repeat) ==
      ("call Marco", ts("2026-12-07 17:00"), "reminder", ""))
check("reminder armed and checked", R.is_armed(item) and mgr.ran("systemd-run")[-1][-3:] ==
      ["/usr/libexec/zeta-remind", str(item.id), str(item.due)]
      and mgr.calls[-1][:3] == ["systemctl", "--user", "is-active"])
check("the spec's confirmation", say("remind me tomorrow at 5 pm to call Marco") ==
      "Ok: tomorrow at 17:00, call Marco")
check("timer", say("set a timer for ten minutes") == "Timer started: 10 minutes. It ends today at 14:10.")
timer = store.pending("timer")[0]
check("timer stored and armed", timer.due == TS + 600 and "--on-active=600s" in mgr.ran("systemd-run")[-1])
check("labelled timer", say("set a timer for 5 minutes for the eggs") ==
      "Timer for eggs started: 5 minutes. It ends today at 14:05.")
check("alarm: a bare morning hour is the next morning", say("wake me up at 7") == "Alarm set: tomorrow at 07:00.")
CLOCK[0] = datetime(2026, 12, 7, 22, 30)
check("alarm in the evening is tomorrow morning", say("wake me up at 7") == "Alarm set: tomorrow at 07:00.")
check("alarm with a day prefers the morning", say("alarm tomorrow at 6") == "Alarm set: tomorrow at 06:00.")
CLOCK[0] = NOW
check("repeat", say("remind me every Monday at 9 to send the report") == "Ok: every Monday at 09:00, send the report")
rep = [i for i in store.pending() if i.repeat][0]
check("repeat stored for its next occurrence", rep.repeat == "weekly:0" and rep.due == ts("2026-12-14 09:00"))
check("relative", say("remind me in 20 minutes to check the oven") == "Ok: in 20 minutes, at 14:20, check the oven")

# the agenda of a day, in time order
say("remind me tomorrow at 10 to go to the dentist")
say("remind me to take the pill every day at 8")
check("agenda of tomorrow, in time order", say("what do I have tomorrow?") ==
      "You have 6 things planned for tomorrow:\n• 06:00: alarm\n• 07:00: alarm\n• 07:00: alarm\n"
      "• 08:00: take the pill (every day)\n• 10:00: go to the dentist\n• 17:00: call Marco",
      repr(say("what do I have tomorrow?")))
check("agenda of a day with a repeat that started earlier", "08:00: take the pill" in say("what do I have on Wednesday?"))
check("agenda of an empty day", say("what do I have on the 20th?") in
      ("You have 1 thing planned for Sunday, December 20:\n• 08:00: take the pill (every day)",))
check("timers only", say("how much time is left on the timer?").startswith("2 things are waiting:\n• timer (eggs): 5 minutes left"))
check("alarms only", say("list my alarms").count("alarm") == 3)

# asked back, then completed by the next sentence
store, mgr = fresh()
check("no time: asked", say("remind me to buy milk") == "When? For example: “tomorrow at 9” or “in 20 minutes”.")
check("no time: nothing stored yet", store.pending() == [] and not mgr.ran("systemd-run"))
check("no time: the answer completes it", say("at 6 pm") == "Ok: today at 18:00, buy milk")
check("the question is forgotten once answered", store.state("pending") is None and say("at 7 pm") is None)
check("ambiguous hour: asked", say("remind me tomorrow at 5 to walk the dog") ==
      "Do you mean 5:00 in the morning or 17:00?")
check("ambiguous hour: answered", say("in the afternoon") == "Ok: tomorrow at 17:00, walk the dog")
say("remind me tomorrow at 3 to call the bank")
check("ambiguous hour: answered with the hour", say("15") == "Ok: tomorrow at 15:00, call the bank")
check("past: asked", say("remind me today at 1 pm to call Anna") ==
      "Today at 13:00 has already passed. Tell me another time.")
check("past: answered", say("tomorrow at 1 pm") == "Ok: tomorrow at 13:00, call Anna")
said = say("remind me on friday december 12 at 10 am to call Luca")
check("weekday and date that disagree: asked",
      said == "December 12 is a Saturday, not a Friday. Which day do you mean?", repr(said))
check("weekday and date that disagree: nothing stored yet", not any(i.text == "call Luca" for i in store.pending()))
check("weekday and date that disagree: the weekday of that week", say("saturday") ==
      "Ok: Saturday, December 12 at 10:00, call Luca")
check("a day without a time: asked", say("remind me on Monday to pay the rent") ==
      "At what time? I understood: Monday, December 14.")
check("a day without a time: answered", say("at 9") == "Ok: Monday, December 14 at 09:00, pay the rent")
check("no text: asked", say("remind me at 6 pm") ==
      "What should I remind you of today at 18:00? Start with “to”, for example: “to call Marco”.")
check("no text: answered", say("to call the doctor") == "Ok: today at 18:00, call the doctor")
check("nothing at all", say("remind me") == "What should I remind you of, and when? For example: "
      "“remind me at 5 to call Marco”.")
check("timer without a duration: asked", say("timer") == "For how long? For example: “10 minutes”.")
check("timer: answered", say("5 minutes") == "Timer started: 5 minutes. It ends today at 14:05.")
check("alarm without a time: asked", say("alarm") == "When? For example: “tomorrow at 9” or “in 20 minutes”.")
check("alarm: answered with a bare hour", say("7") == "Alarm set: tomorrow at 07:00.")
say("remind me to water the plants")
CLOCK[0] = datetime(2026, 12, 7, 14, 4)
check("the question expires after three minutes", say("at 6 pm") is None)
CLOCK[0] = NOW
say("remind me to water the plants")
check("another command is not taken for the answer", [a[0] for a in understanding("what time is it")] == ["current_time"])
check("not understood: asked again", say("remind me to phone") and
      agent.execute("add_reminder", {"text": "phone", "when": "whenever"}).message ==
      "I didn't understand when. Tell me a time, for example: “tomorrow at 9” or “in 20 minutes”.")
check("the model may leave the time in the text", agent.execute(
    "add_reminder", {"text": "call Marco tomorrow at 5 pm"}).message == "Ok: tomorrow at 17:00, call Marco")
check("the model may put the label in the duration", agent.execute(
    "add_timer", {"duration": "10 minutes for the pasta"}).message ==
    "Timer for pasta started: 10 minutes. It ends today at 14:10.")
check("too long a timer", not agent.execute("add_timer", {"duration": "8 weeks"}).ok)

# the timer cannot be made: said, never "Ok"
store, mgr = fresh()
mgr.alive = False
es = agent.execute("add_reminder", {"text": "call Marco", "when": "at 5 pm"})
check("no systemd: not ok, and honest", not es.ok and es.message ==
      "I saved it (today at 17:00), but I couldn't start the timer that makes it fire: Failed to connect to bus. "
      "It will be started at the next login.", es.message)
check("no systemd: kept for the next login", len(store.pending()) == 1)
mgr.alive = True
out = R.rearm(store, TS)
check("the next login arms it", len(out.armed) == 1 and R.is_armed(store.pending()[0]))
# armed but not there when checked
R.RUN = lambda cmd, timeout=20: (3, "inactive", "") if cmd[2:3] == ["is-active"] else mgr(cmd, timeout)
check("verification fails: not ok", not agent.execute("add_timer", {"duration": "10 minutes"}).ok)
R.RUN = mgr

# cancel
store, mgr = fresh()
say("remind me at 5 to call Marco")
say("remind me tomorrow at 10 to go to the dentist")
say("remind me tomorrow at 5 pm to call Marco about the contract")
say("set a timer for ten minutes")
check("cancel by words: more than one, asked", say("cancel the reminder about Marco").startswith(
    "Which one? These are waiting:\n• today at 17:00: call Marco\n• tomorrow at 17:00: call Marco about the contract"))
check("cancel by words", say("cancel the reminder about the contract") ==
      "Canceled: tomorrow at 17:00: call Marco about the contract.")
check("cancel by time", say("cancel the reminder at 10") == "Canceled: tomorrow at 10:00: go to the dentist.")
check("cancel: gone from the list and from the timers", [i.text for i in store.pending("reminder")] == ["call Marco"]
      and len(R.armed_units()) == 2, str(R.armed_units()))
check("cancel: the row is kept as canceled", store.get(2).done == R.CANCELED)
check("cancel the only timer", say("cancel the timer") == "Canceled: timer: 10 minutes left.")
check("cancel: nothing there", say("stop the timer") == "No timer is running.")
check("cancel: not found", say("cancel the reminder about the dentist") ==
      "I can't find a reminder, a timer or an alarm like “dentist”.")
say("timer 5 minutes")
say("timer 8 minutes")
check("cancel all", say("cancel all timers").startswith("Canceled 2 items:") and store.pending("timer") == [])
check("cancel the last reminder", say("cancel the reminder") == "Canceled: today at 17:00: call Marco."
      and store.pending() == [] and R.armed_units() == set())
# "stop the alarm" while it rings
alarm = store.add("", TS, "alarm", now=TS - 3600)
store.update(alarm.id, done=R.DELIVERED, fired=TS)
store.set_state("ringing", {str(alarm.id): [R.unit_name(alarm), TS]})
check("stop the alarm that is ringing", say("turn off the alarm") == "Stopped."
      and mgr.calls[-1] == ["systemctl", "--user", "stop", R.unit_name(alarm) + ".service"])

# later
store, mgr = fresh()
check("nothing to postpone", say("remind me again in 10 minutes") ==
      "No reminder has fired in the last hour: there's nothing to postpone.")
say("remind me at 3 pm to call Marco")
item = store.pending()[0]
R.fire(store, item.id, item.due, ts("2026-12-07 15:00"), lambda i, n: "")
CLOCK[0] = datetime(2026, 12, 7, 15, 1)
check("later, by voice", say("remind me again in 10 minutes") == "Ok, again in 10 minutes, at 15:11: call Marco")
check("later: pending and armed again", store.get(item.id).done == R.PENDING
      and store.get(item.id).due == ts("2026-12-07 15:11") and R.is_armed(store.get(item.id)))
R.fire(store, item.id, None, ts("2026-12-07 15:11"), lambda i, n: "")
CLOCK[0] = datetime(2026, 12, 7, 15, 12)
check("later, no time said: 10 minutes", say("snooze") == "Ok, again in 10 minutes, at 15:22: call Marco")
R.fire(store, item.id, None, ts("2026-12-07 15:22"), lambda i, n: "")
check("another 5 minutes, after something fired", say("another 5 minutes") ==
      "Ok, again in 5 minutes, at 15:17: call Marco")
CLOCK[0] = NOW

# notes
store, mgr = fresh()
check("note", say("note that the gate code is 4521") == "Noted: the gate code is 4521")
check("note stored as written", [n.text for n in store.notes()] == ["the gate code is 4521"])
check("note: no timer", not mgr.ran("systemd-run"))
with open(os.path.join(TMP, "Documents", "ZETA Notes.md"), encoding="utf-8") as f:
    check("note in the readable copy", "- the gate code is 4521 (" in f.read())
check("same note twice", say("Note that the gate code is 4521").startswith("I already have this note"))
say("note that Anna's birthday is on March 3")
check("list notes", say("show my notes") == "You have 2 notes:\n• Anna's birthday is on March 3\n"
      "• the gate code is 4521", repr(say("show my notes")))
check("search notes", say("what did I note about the gate?") == "I found 1 note:\n• the gate code is 4521")
check("search notes: nothing", say("search my notes for passport") == "I found no note about “passport”.")
check("empty note", say("take a note") == "What should I note? For example: “note that the gate code is 4521”.")
asked = []


def confirm(request, answer=True):
    asked.append(request.preview)
    return answer


check("delete a note: refused", say("delete the note about the gate", lambda r: confirm(r, False)) ==
      "Canceled: nothing was done." and len(store.notes()) == 2)
check("delete a note: asks, showing the note", asked == ["Delete the note “the gate code is 4521”"], str(asked))
check("delete a note: confirmed", say("delete the note about the gate", confirm) ==
      "Note deleted: the gate code is 4521" and [n.text for n in store.notes()] ==
      ["Anna's birthday is on March 3"])
with open(os.path.join(TMP, "Documents", "ZETA Notes.md"), encoding="utf-8") as f:
    check("deleted note leaves the readable copy", "4521" not in f.read())
asked.clear()
check("delete a note that is not there: no question asked", say("delete the note about the gate", confirm) ==
      "I found no note about “gate”." and asked == [])
say("note that the gate opens at 8")
say("note that the gate closes at 20")
check("delete: more than one, asked which", say("delete the note about the gate", confirm).startswith(
    "Which note? I found these:") and asked == [] and len(store.notes()) == 3)
check("delete the last note", say("delete the last note", confirm) == "Note deleted: the gate closes at 20")
check("no notes", fresh()[0].notes() == [] and say("show my notes").startswith("You have no notes yet."))

# every action is logged like the others
with open(agent.LOG, encoding="utf-8") as f:
    logged = [json.loads(ln) for ln in f]
check("actions are logged", any(e["action"] == "add_note" and e["ok"] for e in logged)
      and any(e["action"] == "add_reminder" and "when" in e["args"] for e in logged))
# the user's words stay out of the logs (review I3): argument names only, content-free replies
with open(agent.LOG, encoding="utf-8") as f:
    raw_log = f.read()
from intelligence.agent import journal as J  # noqa: E402
with open(J.PATH, encoding="utf-8") as f:
    raw_journal = f.read()
for words in ("4521", "Marco", "Anna", "gate", "birthday"):
    # as a whole word: a time stamp or an id may contain the digits 4521
    alone = re.compile(r"(?<![\w.])%s(?![\w])" % re.escape(words))
    check("not in actions.log: %s" % words, not alone.search(raw_log), words)
    check("not in the journal: %s" % words, not alone.search(raw_journal), words)
check("journal titles say what happened", "Note saved." in raw_journal and "Note deleted." in raw_journal and
      "Reminder set:" in raw_journal, raw_journal[-600:])
check("actions.log private", os.stat(agent.LOG).st_mode & 0o077 == 0)

# «delete for good» also drops what an older version wrote in the logs
store, mgr = fresh()
say("note that the boat key is under the blue pot")
old_lines = [
    {"t": "2026-12-01T10:00:00", "action": "add_note", "args": {"text": "the boat key is under the blue pot"},
     "ok": True, "outcome": "Noted: the boat key is under the blue pot", "origin": "local"},
    {"t": "2026-12-01T10:01:00", "action": "list_notes", "args": {},
     "ok": True, "outcome": "You have 2 notes:\n• the boat key is under the blue pot\n• other", "origin": "local"},
    {"t": "2026-12-01T10:02:00", "action": "open_app", "args": {"name": "the boat key is under the blue pot"},
     "ok": False, "outcome": "not a private action: kept", "origin": "local"},
    {"t": "2026-12-01T10:03:00", "action": "add_note", "args": {"text": "milk"}, "ok": True,
     "outcome": "Noted: milk", "origin": "local"}]
with open(agent.LOG + ".1", "w", encoding="utf-8") as f:
    f.write("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in old_lines))
with open(J.PATH, "a", encoding="utf-8") as f:
    f.write(json.dumps({"id": "old1", "time": 1.0, "capability": "add_note",
                        "title": "Noted: the boat key is under the blue p…", "ok": True, "undo": None,
                        "undone": False}) + "\n")
    f.write(json.dumps({"id": "old2", "time": 2.0, "capability": "add_note", "title": "Noted: milk", "ok": True,
                        "undo": None, "undone": False}) + "\n")
check("delete for good", say("delete the note about the boat", confirm).startswith("Note deleted"))
with open(agent.LOG + ".1", encoding="utf-8") as f:
    left = [json.loads(x) for x in f]
check("old log lines quoting the note dropped", [x["outcome"] for x in left] ==
      ["not a private action: kept", "Noted: milk"], left)
with open(J.PATH, encoding="utf-8") as f:
    jr = f.read()
check("old journal entry quoting the note dropped", "boat" not in jr and '"old2"' in jr, jr[-400:])
with open(agent.LOG, encoding="utf-8") as f:
    check("no trace of the deleted note in actions.log", "boat" not in f.read())

# ================================================================ the terminal
store, mgr = fresh()


def printed(fn, *args):
    import contextlib
    import io
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = fn(*args)
    return code, buf.getvalue()


check("zeta --reminders: nothing", printed(R.cli, "--reminders") == (0, "No reminders, timers or alarms are waiting.\n"))
check("zeta --notes: nothing", printed(R.cli, "--notes")[1].startswith("No notes yet."))
real_time = R.time.time
R.time.time = lambda: float(TS)
say("remind me at 5 to call Marco")
unarmed = store.add("not armed", ts("2026-12-09 09:00"), now=TS)
store.add("late", TS - 500, now=TS - 900)
store.add_note("the gate code is 4521", now=TS)
code, text = printed(R.cli, "--reminders")
check("zeta --reminders", code == 0 and "[1] today at 17:00: call Marco\n" in text
      and "[2] Wednesday, December 9 at 09:00: not armed  (not armed: it will be at the next login)" in text
      and "[3] today at 13:51: late  (overdue)" in text, text)
check("zeta --notes", printed(R.cli, "--notes") == (0, "2026-12-07 14:00  the gate code is 4521\n"))
R.time.time = real_time
with open(os.path.join(CHROOT, "usr", "local", "bin", "zeta"), encoding="utf-8") as f:
    zeta = f.read()
check("zeta has the two flags", '("--reminders", "--notes")' in zeta and "reminders.cli(args[0])" in zeta
      and "zeta --reminders" in zeta and "zeta --notes" in zeta)

# ================================================================ the helper and the login hook
HELPER = os.path.join(CHROOT, "usr", "libexec", "zeta-remind")
loader = importlib.machinery.SourceFileLoader("zeta_remind", HELPER)
helper = importlib.util.module_from_spec(importlib.util.spec_from_loader("zeta_remind", loader))
loader.exec_module(helper)
check("helper is executable", os.access(HELPER, os.X_OK))
store, mgr = fresh()
store.add("future", int(R.time.time()) + 3600)
store.add("missed", int(R.time.time()) - 3600)
code, text = printed(helper.main, ["zeta-remind", "--rearm"])
check("helper --rearm", code == 0 and "armed 1, missed 1, failed 0" in text, text)
check("helper --rearm shows what was missed", mgr.ran("notify-send") and mgr.ran("notify-send")[0][11] == "Missed reminders"
      and mgr.ran("gdbus", "wait"))
due_item = store.add("now", int(R.time.time()))
R.deliver = lambda item, now: ""                   # nothing is shown from the tests
code, text = printed(helper.main, ["zeta-remind", str(due_item.id), str(due_item.due)])
check("helper ID DUE fires", code == 0 and "fired" in text and store.get(due_item.id).done == R.DELIVERED, text)
code, text = printed(helper.main, ["zeta-remind", str(due_item.id), "12345"])
check("helper: already delivered", "gone" in text)
code, _t = printed(helper.main, ["zeta-remind", "--snooze", str(due_item.id), "5"])
check("helper --snooze", code == 0 and store.get(due_item.id).done == R.PENDING
      and 290 <= store.get(due_item.id).due - R.time.time() <= 301)
check("helper: usage", printed(helper.main, ["zeta-remind"])[0] == 2)

with open(os.path.join(CHROOT, "usr", "local", "bin", "zeta-desktop-session"), encoding="utf-8") as f:
    session = f.read()
check("login re-arms, once, before the desktop starts",
      session.count("/usr/libexec/zeta-remind --rearm") == 1
      and session.index("zeta-remind --rearm") < session.index("while true; do")
      and session.index("zeta-remind --rearm") > session.index("exec zeta-installer-x"))
check("login: in the background, only when there is a store",
      '[ -s "$HOME/.local/share/zeta/reminders.db" ] && \\\n    /usr/libexec/zeta-remind --rearm >> '
      '"$LOGDIR/reminders.log" 2>&1 &\n' in session)
if shutil.which("bash"):
    check("zeta-desktop-session parses", subprocess.run(
        ["bash", "-n", os.path.join(CHROOT, "usr", "local", "bin", "zeta-desktop-session")]).returncode == 0)

# no Italian in the code: the words come from the data files
for name in ("reminders.py", os.path.join("agent", "cap_reminders.py")):
    with open(os.path.join(CHROOT, "usr", "lib", "zeta", "intelligence", name), encoding="utf-8") as f:
        source = f.read()
    check("no Italian words in %s" % name, not any(w in source for w in DATA["words_not_in_code"]))

# ================================================================ the same, said in Italian
# [sentence, reply, minutes after the usual now]: one conversation on an empty store
store, mgr = fresh()
for sentence, reply, minutes in DATA["dialogue"]:
    CLOCK[0] = NOW + timedelta(minutes=minutes)
    got = say(sentence, lambda request: True)
    check("dialogue: %r" % sentence, got == reply, repr(got))
CLOCK[0] = NOW
check("dialogue: what is left", [(i.kind, i.text) for i in store.pending()] == [tuple(x) for x in DATA["dialogue_left"]],
      str([(i.kind, i.text) for i in store.pending()]))

shutil.rmtree(TMP, ignore_errors=True)
print("test_reminders: %d passed, %d failed" % (passed, failed))
if failed:
    sys.exit(1)
print("OK")
