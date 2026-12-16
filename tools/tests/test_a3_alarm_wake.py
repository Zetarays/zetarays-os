#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for waking a suspended computer for an alarm (5.1):
/usr/libexec/zeta-alarm-wake (the strict checks of the root half, the
transient timer it asks for, the next alarm of the user half) and the
system and user units, tmpfiles entry and links around it.

No root, RTC or systemd is needed: the spool folder is temporary and the
checks are pure functions.

    python3 tools/tests/test_a3_alarm_wake.py
"""
import importlib.machinery
import importlib.util
import os
import stat
import sys
import tempfile
import time
import types

HERE = os.path.dirname(os.path.abspath(__file__))
CHROOT = os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot")
HELPER = os.path.join(CHROOT, "usr", "libexec", "zeta-alarm-wake")
loader = importlib.machinery.SourceFileLoader("zeta_alarm_wake", HELPER)
spec = importlib.util.spec_from_loader("zeta_alarm_wake", loader)
W = importlib.util.module_from_spec(spec)
loader.exec_module(W)

FAILED = []


def check(name, cond, detail=""):
    if cond:
        print("ok   " + name)
    else:
        FAILED.append(name)
        print("FAIL " + name + ("  " + repr(detail) if detail else ""))


NOW = 1_800_000_000.0
UID = 1000


def st(uid=UID, mode=stat.S_IFREG | 0o644, size=11, nlink=1):
    return types.SimpleNamespace(st_uid=uid, st_mode=mode, st_size=size, st_nlink=nlink)


good = b"%d\n" % (NOW + 3600)
check("valid", W.valid_time("1000", st(), good, now=NOW) == NOW + 3600)
check("name must be the owner", W.valid_time("1001", st(), good, now=NOW) is None)
check("root files refused", W.valid_time("0", st(uid=0), good, now=NOW) is None)
check("system users refused", W.valid_time("999", st(uid=999), good, now=NOW) is None)
check("odd names refused", W.valid_time("../1000", st(), good, now=NOW) is None
      and W.valid_time("1000.tmp", st(), good, now=NOW) is None)
check("links refused", W.valid_time("1000", st(mode=stat.S_IFLNK | 0o777), good, now=NOW) is None)
check("fifo refused", W.valid_time("1000", st(mode=stat.S_IFIFO | 0o644), good, now=NOW) is None)
check("hard links refused", W.valid_time("1000", st(nlink=2), good, now=NOW) is None)
check("too big refused", W.valid_time("1000", st(size=100), good + b"x" * 90, now=NOW) is None)
for bad in (b"", b"abc", b"1800003600; reboot", b"-1800003600", b"1800003600 1800003700",
            b"$(id)", b"1800003600\n\n", b"18000036OO"):
    check("content refused %r" % bad, W.valid_time("1000", st(), bad, now=NOW) is None)
check("past refused", W.valid_time("1000", st(), b"%d" % (NOW - 10), now=NOW) is None)
check("too soon refused", W.valid_time("1000", st(), b"%d" % (NOW + 10), now=NOW) is None)
check("too far refused", W.valid_time("1000", st(), b"%d" % (NOW + 9 * 86400), now=NOW) is None)

# the folder: only this test's own uid can own files here
spool = tempfile.mkdtemp(prefix="zeta-a3-wake-")
me = os.getuid()
if me < 1000:                     # a Mac (501): the same checks with this uid allowed
    strict = W.valid_time
    W.valid_time = lambda name, s, data, uid_min=W.FIRST_UID, now=None: strict(name, s, data, me, now)
if me > 0:
    t1, t2 = int(time.time()) + 7200, int(time.time()) + 3600
    open(os.path.join(spool, str(me)), "w").write("%d\n" % t1)
    open(os.path.join(spool, "4242"), "w").write("%d\n" % t2)        # not owned by uid 4242
    os.symlink("/etc/passwd", os.path.join(spool, "4243"))
    open(os.path.join(spool, ".%d.1.tmp" % me), "w").write("%d\n" % t2)
    check("earliest: only the valid file", W.earliest(spool) == t1, W.earliest(spool))
    if me < 1000:
        W.valid_time = strict
else:
    print("skip earliest (running as a system user)")
check("empty folder", W.earliest(tempfile.mkdtemp()) is None)
check("missing folder", W.earliest(os.path.join(spool, "nope")) is None)

cmd = W.timer_command(int(NOW) + 3600)
check("timer: fixed program", cmd[-1] == "/bin/true" and cmd[0] == "systemd-run")
check("timer: wakes the system", "--timer-property=WakeSystem=yes" in cmd)
check("timer: before the alarm", any(c.startswith("--on-calendar=") and c.endswith("UTC") for c in cmd))
when = [c for c in cmd if c.startswith("--on-calendar=")][0].split("=", 1)[1]
check("timer: WAKE_EARLY seconds before",
      time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime(NOW + 3600 - W.WAKE_EARLY)) == when, when)
check("timer: one unit", "--unit=zeta-alarm-wakeup" in cmd)

I = types.SimpleNamespace
items = [I(kind="alarm", due=NOW + 5000), I(kind="alarm", due=NOW + 900), I(kind="reminder", due=NOW + 100),
         I(kind="alarm", due=NOW + 5)]
check("next alarm: alarms only, not too soon", W.next_alarm(items, NOW) == NOW + 900)
check("no alarm", W.next_alarm([I(kind="timer", due=NOW + 900)], NOW) is None)
import sqlite3  # noqa: E402
db = os.path.join(tempfile.mkdtemp(), "reminders.db")
con = sqlite3.connect(db)
con.execute("CREATE TABLE reminders(id INTEGER PRIMARY KEY, text TEXT, due INTEGER, repeat TEXT, created INTEGER, "
            "done INTEGER, kind TEXT, fired INTEGER)")
con.executemany("INSERT INTO reminders(text, due, repeat, created, done, kind, fired) VALUES (?,?,?,?,?,?,?)",
                [("", int(NOW) + 900, "", 0, 0, "alarm", 0), ("", int(NOW) + 300, "", 0, 1, "alarm", 0),
                 ("", int(NOW) + 100, "", 0, 0, "reminder", 0)])
con.commit()
con.close()
before = os.stat(db).st_mtime_ns
found = W.pending_alarms(db)
check("pending alarms from the database", [int(i.due) for i in found] == [int(NOW) + 900], found)
check("database not written", os.stat(db).st_mtime_ns == before and not os.path.exists(db + "-journal"))
check("no database", W.pending_alarms(db + ".none") == [])
check("apply refuses a user", W.apply(run=lambda *a, **k: None) == 2 if os.geteuid() else True)

# ---------------------------------------------------------------- units
SYS = os.path.join(CHROOT, "etc", "systemd", "system")
svc = open(os.path.join(SYS, "zeta-alarm-wake.service")).read()
for key in ("ProtectSystem=strict", "ProtectHome=yes", "PrivateNetwork=yes", "NoNewPrivileges=yes",
            "CapabilityBoundingSet=\n", "RestrictAddressFamilies=AF_UNIX",
            "ExecStart=/usr/bin/python3 -I /usr/libexec/zeta-alarm-wake apply"):
    check("service hardened: " + key.strip(), key in svc)
path = open(os.path.join(SYS, "zeta-alarm-wake.path")).read()
check("path watches the spool", "PathChanged=/var/lib/zeta/wake" in path)
for unit in ("zeta-alarm-wake.path", "zeta-alarm-wake.service"):
    check("enabled " + unit, os.readlink(os.path.join(SYS, "multi-user.target.wants", unit)) ==
          "/etc/systemd/system/" + unit)
tmpf = open(os.path.join(CHROOT, "etc", "tmpfiles.d", "zeta-alarm-wake.conf")).read()
check("spool 1733 root", "d /var/lib/zeta/wake 1733 root root -" in tmpf)
U = os.path.join(CHROOT, "usr", "lib", "systemd", "user")
sync = open(os.path.join(U, "zeta-alarm-sync.path")).read()
check("user path watches reminders.db", "PathModified=%h/.local/share/zeta/reminders.db" in sync)
check("user service syncs", "ExecStart=/usr/libexec/zeta-alarm-wake sync" in
      open(os.path.join(U, "zeta-alarm-sync.service")).read())
UW = os.path.join(CHROOT, "etc", "systemd", "user", "default.target.wants")
for unit in ("zeta-alarm-sync.path", "zeta-alarm-sync.service"):
    check("user enabled " + unit, os.readlink(os.path.join(UW, unit)) == "/usr/lib/systemd/user/" + unit)
check("helper executable", os.access(HELPER, os.X_OK))
src = open(HELPER).read()
check("helper: stdlib only, no shell", "shell=True" not in src and "os.system" not in src and "import gi" not in src)

print("FAILED: %d" % len(FAILED) if FAILED else "OK")
sys.exit(1 if FAILED else 0)
