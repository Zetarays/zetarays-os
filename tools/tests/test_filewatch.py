#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for usr/lib/zeta/security/filewatch.py (event-driven tail used by
zeta-watch and zeta-watch-notify): rotation, truncation, a file missing at
start, partial lines; plus zeta-watch's audit reader and zeta-watch-notify's
reader on temporary files.

    python3 tools/tests/test_filewatch.py

On Linux the inotify path is exercised; elsewhere (macOS) Watch falls back
to short naps and the same reading logic is tested.
"""
import importlib.machinery
import importlib.util
import os
import struct
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
CHROOT = os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot")
sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))
from security import filewatch as FW  # noqa: E402

passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
    else:
        failed += 1
        print("FAIL", name, detail)


def append(path, text):
    with open(path, "a", encoding="utf-8") as f:
        f.write(text)


def load_script(name):
    path = os.path.join(CHROOT, "usr", "libexec", name)
    loader = importlib.machinery.SourceFileLoader(name.replace("-", "_"), path)
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


tmp = tempfile.mkdtemp(prefix="zeta-filewatch-")
log = os.path.join(tmp, "audit.log")

# --- existing file: start at the end, then only new whole lines
append(log, "old line\n")
f = FW.Follower(log, from_end=True, fallback=0.05)
check("starts at the end", f.read_available() == [])
append(log, "one\ntwo\n")
check("appended lines", f.read_available() == ["one", "two"])
append(log, "half")
check("partial line held back", f.read_available() == [])
append(log, " done\n")
check("partial line completed", f.read_available() == ["half done"])

# --- rotation: the old file is moved away, a new one is created
append(log, "last of old\nunfinished")
os.rename(log, log + ".1")
check("moved away, nothing new yet", f.read_available() == ["last of old", "unfinished"])
append(log, "first of new\n")
check("new file read from its start", f.read_available() == ["first of new"])

# rotation where the new file already exists when we look
append(log, "before rotate\n")
os.rename(log, log + ".2")
append(log, "after rotate\n")
check("rotation in one step", f.read_available() == ["before rotate", "after rotate"])

# --- truncation in place (copytruncate)
append(log, "x" * 50 + "\n")
f.read_available()
with open(log, "w", encoding="utf-8") as t:
    t.write("short\n")
check("truncated file read again from the top", f.read_available() == ["short"])

# --- deleted, then recreated
os.remove(log)
check("deleted: nothing", f.read_available() == [])
append(log, "recreated\n")
check("recreated file", f.read_available() == ["recreated"])
f.close()

# --- missing at start (and its directory missing too)
deep = os.path.join(tmp, "later", "dir", "eve.json")
g = FW.Follower(deep, from_end=True, fallback=0.05)
check("missing file: nothing", g.read_available() == [])
os.makedirs(os.path.dirname(deep))
append(deep, '{"a": 1}\n')
check("file created later is read from the start", g.read_available() == ['{"a": 1}'])

# --- lines(): waits for a writer, and gives up after the timeout
t0 = time.monotonic()
check("timeout returns empty", g.lines(timeout=0.3) == [])
check("timeout respected", 0.25 <= time.monotonic() - t0 < 2.5, time.monotonic() - t0)
threading.Timer(0.3, append, (deep, "late\n")).start()
t0 = time.monotonic()
got = g.lines(timeout=5)
check("woken by a write", got == ["late"] and time.monotonic() - t0 < 3, (got, time.monotonic() - t0))
# rotation while waiting
def rotate():
    os.rename(deep, deep + ".1")
    append(deep, "after wait rotate\n")
threading.Timer(0.3, rotate).start()
got = g.lines(timeout=5)
check("woken by a rotation", got == ["after wait rotate"], got)
if sys.platform.startswith("linux"):
    check("inotify used on Linux", g.watch.event_driven)
g.close()

# --- inotify event buffer parsing
buf = struct.pack("iIII", 1, FW.IN_MODIFY, 0, 16) + b"audit.log".ljust(16, b"\0")
buf += struct.pack("iIII", 1, FW.IN_Q_OVERFLOW, 0, 0)
check("parse events", FW.parse_events(buf) == [(1, FW.IN_MODIFY, "audit.log"), (1, FW.IN_Q_OVERFLOW, "")])

# --- zeta-watch: the audit reader still turns records into alerts
watch = load_script("zeta-watch")
audit = os.path.join(tmp, "var-log-audit", "audit.log")
os.makedirs(os.path.dirname(audit))
append(audit, "type=DAEMON_START msg=audit(1.0:1): old\n")
watch.AUDIT_LOG = audit


class Collect:
    def __init__(self):
        self.events = []

    def emit(self, e):
        self.events.append(e)


writer, stop = Collect(), threading.Event()
reader = threading.Thread(target=watch.follow_audit, args=(writer, stop), daemon=True)
reader.start()
time.sleep(0.3)
event = [
    'type=SYSCALL msg=audit(1764150000.123:4242): arch=c00000b7 syscall=56 success=yes exit=3 a0=ffffff9c '
    'items=2 ppid=900 pid=901 auid=1000 uid=0 gid=0 euid=0 comm="tee" exe="/usr/bin/tee" subj=unconfined '
    'key="zeta-privilege"',
    'type=CWD msg=audit(1764150000.123:4242): cwd="/home/zeta"',
    'type=PATH msg=audit(1764150000.123:4242): item=0 name="/etc/sudoers.d/" inode=1 nametype=PARENT',
    'type=PATH msg=audit(1764150000.123:4242): item=1 name="/etc/sudoers.d/99-evil" inode=2 nametype=CREATE',
]
append(audit, "\n".join(event) + "\n")
for _ in range(100):                 # no PROCTITLE: sent after AUDIT_GATHER seconds
    if writer.events:
        break
    time.sleep(0.1)
check("audit event without PROCTITLE still alerts",
      [e["code"] for e in writer.events] == ["file_changed"], writer.events)
# auditd rotates: audit.log -> audit.log.1, then a new audit.log
os.rename(audit, audit + ".1")
append(audit, "\n".join(l.replace("4242", "4243").replace("99-evil", "98-evil") for l in event)
       + '\ntype=PROCTITLE msg=audit(1764150000.123:4243): proctitle=746565\n')
for _ in range(50):
    if len(writer.events) > 1:
        break
    time.sleep(0.1)
check("audit alert after rotation", len(writer.events) == 2 and
      writer.events[1]["params"].get("path") == "/etc/sudoers.d/98-evil", writer.events)
stop.set()

check("suricata alert", watch.suricata_event(
    '{"event_type": "alert", "src_ip": "1.2.3.4", "alert": {"severity": 1, "signature": "X"}}')["code"]
    == "ids_alert")
check("suricata low severity ignored", watch.suricata_event(
    '{"event_type": "alert", "alert": {"severity": 3}}') is None)
check("suricata bad lines ignored", watch.suricata_event("[1]") is None and watch.suricata_event("{") is None)

# --- zeta-watch-notify: rotation by zeta-watch (rename to .1) loses nothing
notify = load_script("zeta-watch-notify")
events = os.path.join(tmp, "events.jsonl")
notify.EVENTS = events
append(events, '{"n": 1}\n')
lines, ino, off = notify.new_lines(None, 0)
check("notify first read", lines == ['{"n": 1}'])
append(events, '{"n": 2}\n')
os.replace(events, events + ".1")
append(events, '{"n": 3}\n')
lines, ino, off = notify.new_lines(ino, off)
check("notify reads the end of the rotated file, then the new one", lines == ['{"n": 2}', '{"n": 3}'], lines)
os.truncate(events, 0)
append(events, '"5"\n')
lines, ino, off = notify.new_lines(ino, off)
check("notify after truncation", lines == ['"5"'], lines)
append(events, '{"n": 6')
lines, ino2, off2 = notify.new_lines(ino, off)
check("notify waits for whole lines", lines == [] and off2 == off)

print("filewatch: %d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
