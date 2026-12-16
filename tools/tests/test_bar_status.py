#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""The bar's status icons (usr/local/bin/zeta-status net|vol|bat).

Waybar runs zeta-status every 30-60 s per icon, forever; the script parses
with bash builtins only (no grep/awk/ls/head/cat). Fake nmcli and wpctl
programs and a fake power-supply folder stand in for the real ones; every
answer is checked against the icon it must give.

    python3 tools/tests/test_bar_status.py
"""
import os
import stat
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot",
                      "usr", "local", "bin", "zeta-status")
TMP = tempfile.mkdtemp(prefix="zeta-status-")
FAKEBIN = os.path.join(TMP, "bin")
HOME = os.path.join(TMP, "home")
POWER = os.path.join(TMP, "power")
os.makedirs(FAKEBIN)
os.makedirs(HOME)
os.makedirs(POWER)
DIR = "/usr/share/zeta/status"

failed = 0


def check(name, cond, detail=""):
    global failed
    print(("ok    " if cond else "FAIL  ") + name + ("" if cond else "  " + repr(detail)))
    if not cond:
        failed += 1


def fake(name, output):
    path = os.path.join(FAKEBIN, name)
    with open(path, "w") as f:
        f.write("#!/bin/sh\ncat <<'EOF'\n%s\nEOF\n" % output if output is not None else "#!/bin/sh\nexit 1\n")
    os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR)


def run(arg):
    env = {"PATH": FAKEBIN + os.pathsep + "/usr/bin:/bin", "HOME": HOME, "ZETA_POWER_SUPPLY": POWER}
    r = subprocess.run(["bash", SCRIPT, arg], capture_output=True, text=True, env=env, timeout=10)
    return r.stdout.strip(), r.returncode


# ---- network
for out, icon in (("ethernet:connected\nwifi:disconnected\nloopback:connected (externally)", "ethernet"),
                  ("wifi:connected\nethernet:unavailable", "wifi"),
                  ("ethernet:unavailable\nwifi:connected", "wifi"),
                  ("wifi:disconnected\nethernet:connecting (getting IP configuration)", "wifi-off"),
                  ("bridge:ethernet:connected", "wifi-off"),       # not at the start of a line
                  ("", "wifi-off"),
                  (None, "wifi-off")):                             # nmcli missing / failing
    fake("nmcli", out)
    got = run("net")
    check("net %r -> %s" % (out, icon), got == ("%s/%s.svg" % (DIR, icon), 0), got)

# ---- volume
for out, icon in (("Volume: 0.40", "volume"), ("Volume: 1.00", "volume"), ("Volume: 1.50", "volume"),
                  ("Volume: 0.39", "volume-low"), ("Volume: 0.05", "volume-low"),
                  ("Volume: 0.4", "volume"), ("Volume: 0.399", "volume-low"),
                  ("Volume: 0.00", "volume-mute"), ("Volume: 0.004", "volume-mute"),
                  ("Volume: 0.80 [MUTED]", "volume-mute"), ("Volume: 1", "volume"),
                  ("", "volume-mute"), (None, "volume-mute"), ("Volume: n/a", "volume-mute")):
    fake("wpctl", out)
    got = run("vol")
    check("vol %r -> %s" % (out, icon), got == ("%s/%s.svg" % (DIR, icon), 0), got)

# ---- battery
check("bat: no battery -> nothing", run("bat") == ("", 0))
os.makedirs(os.path.join(POWER, "BAT1"))
os.makedirs(os.path.join(POWER, "BAT0"))


def battery(cap, status, name="BAT0"):
    for f, v in (("capacity", cap), ("status", status)):
        p = os.path.join(POWER, name, f)
        if v is None:
            if os.path.exists(p):
                os.remove(p)
        else:
            with open(p, "w") as fh:
                fh.write(v + "\n")


for cap, status, icon in (("80", "Discharging", "battery-full"), ("61", "Full", "battery-full"),
                          ("60", "Discharging", "battery-half"), ("16", "Discharging", "battery-half"),
                          ("15", "Discharging", "battery-low"), ("3", "Not charging", "battery-low"),
                          ("10", "Charging", "battery-charging"), (None, None, "battery-full"),
                          ("garbage", "Discharging", "battery-full")):
    battery(cap, status)
    battery("5", "Discharging", "BAT1")          # the first one (sorted) is used, like ls | head -1
    got = run("bat")
    check("bat %s %s -> %s" % (cap, status, icon), got == ("%s/%s.svg" % (DIR, icon), 0), got)

# ---- recolored icons win
os.makedirs(os.path.join(HOME, ".config", "zeta", "bar"))
fake("nmcli", "wifi:connected")
check("theme icons folder is used when present",
      run("net")[0] == os.path.join(HOME, ".config", "zeta", "bar", "wifi.svg"))

print("%d failed" % failed)
sys.exit(1 if failed else 0)
