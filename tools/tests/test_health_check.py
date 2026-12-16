#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""The five-minute health check (usr/local/libexec/zeta-health): what it
starts on every run.

  - the kernel journal is read once (GPU and "blocked for more than" checks)
  - the Python verdict on failed services runs only when systemd lists a
    failed service (or systemctl itself fails), and its lines still reach
    the report

Fake systemctl, journalctl, loginctl, python3... record their calls; the
script runs on a copy whose state folder and report are in a temporary
folder. No root, no systemd needed.

    python3 tools/tests/test_health_check.py
"""
import os
import stat
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot",
                      "usr", "local", "libexec", "zeta-health")
TMP = tempfile.mkdtemp(prefix="zeta-health-")
BIN = os.path.join(TMP, "bin")
STATE = os.path.join(TMP, "state")
REPORT = os.path.join(TMP, "zeta-health.txt")
CALLS = os.path.join(TMP, "calls")
os.makedirs(BIN)

failed = 0


def check(name, cond, detail=""):
    global failed
    print(("ok    " if cond else "FAIL  ") + name + ("" if cond else "  " + repr(detail)))
    if not cond:
        failed += 1


def fake(name, body):
    path = os.path.join(BIN, name)
    with open(path, "w") as f:
        f.write("#!/bin/sh\necho \"%s $*\" >> '%s'\n%s\n" % (name, CALLS, body))
    os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR)


with open(SCRIPT) as f:
    src = f.read()
src = src.replace("STATE_DIR=/var/lib/zeta-health", "STATE_DIR='%s'" % STATE)
src = src.replace("> /run/zeta-health.txt", "> '%s'" % REPORT)
src = src.replace("find /home/*/.cache/hyprland", "find '%s/none'" % TMP)
COPY = os.path.join(TMP, "zeta-health")
with open(COPY, "w") as f:
    f.write(src)

KERNEL = ("i915 0000:00:02.0: [drm] GPU HANG: ecode 12:1:85dffffb, in Hyprland [1234]\n"
          "INFO: task kworker:1 blocked for more than 120 seconds.\n"
          "INFO: task kworker:2 blocked for more than 120 seconds.")
for name, body in (
        ("journalctl", "case \"$*\" in *-k*) cat <<'EOF'\n%s\nEOF\n;; esac" % KERNEL),
        ("loginctl", ""), ("logger", ""), ("nproc", "echo 4"), ("ps", ""), ("df", ""),
        ("findmnt", ""), ("upower", ""), ("runuser", ""), ("notify-send", ""),
        ("python3", "printf 'error\\tbroken.service\\t1700000000\\tBroken service\\tIt stopped.\\n'")):
    fake(name, body)


def run(systemctl_body):
    fake("systemctl", systemctl_body)
    if os.path.exists(CALLS):
        os.remove(CALLS)
    env = {"PATH": BIN + os.pathsep + "/usr/bin:/bin", "HOME": TMP, "LANG": "C"}
    r = subprocess.run(["bash", COPY], capture_output=True, text=True, env=env, timeout=60)
    calls = open(CALLS).read().splitlines() if os.path.exists(CALLS) else []
    report = open(REPORT).read() if os.path.exists(REPORT) else ""
    return r.returncode, calls, report


# a healthy computer: no failed service
rc, calls, report = run("case \"$1\" in list-units) exit 0 ;; *) exit 1 ;; esac")
check("healthy: the check ends normally", rc == 0, rc)
check("healthy: the kernel journal is read once",
      sum(1 for c in calls if c.startswith("journalctl") and " -k " in c + " ") == 1, calls)
check("healthy: no Python verdict started", not any(c.startswith("python3") for c in calls), calls)
check("healthy: systemd asked once for failed services",
      sum(1 for c in calls if c.startswith("systemctl list-units --state=failed")) == 1, calls)
check("the GPU hang is still found", "GPU" in report, report)
check("the stuck tasks are still counted (2)", "saw 2 processes" in report, report)
check("healthy: no service line in the report", "Broken service" not in report, report)

# a failed service: the verdict runs and its line reaches the report
rc, calls, report = run("case \"$1\" in list-units) echo 'broken.service loaded failed failed Broken';"
                        " exit 0 ;; *) exit 1 ;; esac")
check("failed service: the Python verdict runs", any(c.startswith("python3 -I") for c in calls), calls)
check("failed service: its line is in the report", "Broken service: It stopped." in report, report)

# systemctl cannot answer: the verdict runs anyway (it has its own fallbacks)
rc, calls, report = run("exit 1")
check("systemctl failing: the verdict still runs", any(c.startswith("python3 -I") for c in calls), calls)

print("%d failed" % failed)
sys.exit(1 if failed else 0)
