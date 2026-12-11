#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for ZETA's command line (5.0): system/terminal.py (what runs where,
cd, the output), agent/cap_terminal.py (the requests, the capabilities).

Harmless commands really run (pwd, ls, echo, cd in a temporary folder);
the terminal window and apt are fakes.

    python3 tools/tests/test_terminal.py
"""
import json
import os
import sys
import tempfile
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..", "..")
CHROOT = os.path.join(ROOT, "live-build", "config", "includes.chroot")
sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))
os.environ.setdefault("ZETA_I18N_DATA", os.path.join(CHROOT, "usr", "share", "zeta", "i18n-data"))
for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES"):
    os.environ.pop(name, None)
os.environ["LANG"] = "C"
# what the person says in this test is data: tools/tests/data/terminal.json
with open(os.path.join(HERE, "data", "terminal.json"), encoding="utf-8") as f:
    DATA = json.load(f)

from system import terminal as T  # noqa: E402
from intelligence.agent import understanding as U  # noqa: E402
from intelligence.agent import cap_terminal as CT  # noqa: E402
from intelligence.agent import capabilities as C  # noqa: E402

FAILS = []


def check(cond, what):
    print(("ok   " if cond else "FAIL ") + what)
    if not cond:
        FAILS.append(what)


def local_only(addr):
    return ("192.168.1.1", None) if addr.startswith("192.168.") else (None, "not_local")


# ---- what runs where ----
for cmd, kind in [
        ("ls -la", "direct"), ("pwd", "direct"), ("df -h", "direct"), ("free -h", "direct"),
        ("ping -c 3 google.com", "direct"), ("ip a", "direct"), ("ip -br addr", "direct"),
        ("ip route show", "direct"), ("ss -tulpn", "direct"), ("systemctl status ssh", "direct"),
        ("systemctl --user list-timers", "direct"), ("nmcli device wifi list", "direct"),
        ("nmap 192.168.1.1", "direct"), ("nmap -p 80 192.168.1.0/24", "direct"),
        ("journalctl -n 20", "direct"), ("cd /tmp", "cd"), ("cd", "cd"),
        ("sudo apt update", "terminal"), ("apt upgrade", "terminal"), ("rm -rf x", "terminal"),
        ("ls | grep a", "terminal"), ("echo hi > f", "terminal"), ("echo $(id)", "terminal"),
        ("ip link set eth0 down", "terminal"), ("ip addr add 1.2.3.4 dev eth0", "terminal"),
        ("systemctl restart ssh", "terminal"), ("systemctl", "terminal"),
        ("nmcli connection up home", "terminal"), ("nmcli device wifi connect x", "terminal"),
        ("tail -f /var/log/syslog", "terminal"), ("journalctl -f", "terminal"),
        ("journalctl --vacuum-time=1d", "terminal"), ("dmesg -c", "terminal"), ("ping -f host", "terminal"),
        ("nmap -oN out.txt 192.168.1.1", "terminal"), ("nmap --script vuln 192.168.1.1", "terminal"),
        ("nmap scanme.nmap.org", "refuse"), ("nmap 8.8.8.8", "refuse"), ("cd a b", "terminal"),
        ("top", "terminal"), ("nano notes.txt", "terminal"), ("ls 'unclosed", "terminal"),
        # audit of 10 Dec: programs that run their arguments, wide or random scans,
        # nmcli abbreviations, secrets
        ("env", "direct"), ("env sh -c 'rm -rf x'", "terminal"), ("env touch PWNED", "terminal"),
        ("fastfetch", "direct"), ("fastfetch -c evil.jsonc", "terminal"), ("file -C -m x", "terminal"),
        ("nmap 192.168.1.1/0", "refuse"), ("nmap -sT 192.168.1.1/1", "refuse"),
        ("nmap fd00::1/0", "refuse"), ("nmap -iR 0", "refuse"), ("nmap -iL hosts.txt", "refuse"),
        ("nmap 192.168.1.1-254", "direct"), ("nmap 192.168.1.*", "direct"), ("nmap 192.168.0.0/16", "direct"),
        ("nmap 10-200.0.0.1", "refuse"), ("nmap 192.168.1.0/15", "refuse"),
        ("nmcli d dis wlan0", "terminal"), ("nmcli n of", "terminal"), ("nmcli n off", "terminal"),
        ("nmcli c mod home ipv4.dns 1.1.1.1", "terminal"), ("nmcli c de Home", "terminal"),
        ("nmcli general hostname evil", "terminal"), ("nmcli radio wifi off", "terminal"),
        ("nmcli", "direct"), ("nmcli d", "direct"), ("nmcli c show", "direct"), ("nmcli c show Home", "direct"),
        ("nmcli radio wifi", "direct"), ("nmcli general hostname", "direct"),
        ("nmcli device wifi show-password", "terminal"), ("nmcli -s c show Home", "terminal"),
        # second audit of 10 Dec
        ("nmcli --show c show Home", "terminal"), ("nmcli -show-secrets c show Home", "terminal"),
        ("nmcli --show-s connection show Home", "terminal"),
        ("ss -D thesis.odt", "terminal"), ("ss --diag=x", "terminal"), ("ss -tK", "terminal"), ("ss -tulpn", "direct"),
        ("systemctl --host=u@evil.example status", "terminal"), ("systemctl -Hu@evil status", "terminal"),
        ("systemctl status ssh", "direct"), ("journalctl --cursor-file=x", "terminal"),
        ("nmap -script=brute 192.168.1.10", "terminal"), ("nmap -datadir=/tmp -sV 192.168.1.5", "terminal"),
        ("nmap -sC 192.168.1.5", "terminal"), ("nmap -A 192.168.1.5", "terminal"),
        ("nmap --resolve-all 192.168.1.5", "refuse"), ("nmap -iL=x 192.168.1.5", "refuse"),
        ("nmap -sV -p22,80 -T4 192.168.1.5", "direct"), ("nmap -p 1-1000 --open 192.168.1.0/24", "direct")]:
    got = T.classify(cmd, local_only)[0]
    check(got == kind, "%-36s -> %s (got %s)" % (cmd, kind, got))

# ---- the requests ----
for text, expected in DATA["requests"]:
    got = U.understanding(text)
    if expected is None:
        check(not got or got[0][0] not in ("run_command", "terminal_command"), "%r: not a command" % text)
        continue
    name, cmd = expected
    ok = bool(got) and got[0][0] == name and (cmd is None or got[0][1].get("command") == cmd)
    check(ok, "%r -> %s %s (got %s)" % (text, name, cmd or "", got))

# ---- running ----
with tempfile.TemporaryDirectory() as d:
    os.makedirs(os.path.join(d, "Sub Folder"))
    for i in range(3):
        open(os.path.join(d, "f%d.txt" % i), "w").close()
    T.SHELL.cwd = d
    ok, out = T.run("pwd")
    check(ok and os.path.realpath(out.strip()) == os.path.realpath(d), "pwd runs in ZETA's folder")
    ok, out = T.run("ls *.txt")
    check(ok and out.split() == ["f0.txt", "f1.txt", "f2.txt"], "a * is expanded without a shell")
    ok, msg = T.change_dir("Sub Folder")
    check(ok and T.SHELL.cwd == os.path.join(d, "Sub Folder"), "cd into a folder with a space")
    ok, msg = T.change_dir("..")
    check(ok and T.SHELL.cwd == d, "cd ..")
    ok, msg = T.change_dir("-")
    check(ok and T.SHELL.cwd.endswith("Sub Folder"), "cd - goes back")
    ok, msg = T.change_dir("nowhere")
    check(not ok and "nowhere" in msg and T.SHELL.cwd.endswith("Sub Folder"), "cd to a missing folder: refused, stays")
    ok, msg = T.change_dir(None)
    check(ok and T.SHELL.cwd == os.path.expanduser("~"), "cd alone: home")
check("more lines" in T._tidy("\n".join(str(i) for i in range(200))), "long output is cut, and says so")
check(T._tidy("\x1b[1;32mgreen\x1b[0m") == "green", "terminal colors are removed")


def fake_run(cmd, cwd=None, env=None, limit=None):
    fake_run.cmd = cmd
    return 0, "ok\n", ""


with mock.patch.object(T, "_capture", fake_run), mock.patch.object(T.shutil, "which", lambda p: "/usr/bin/" + p):
    T.run("ping google.com")
    check(fake_run.cmd == ["ping", "-c", "4", "google.com"], "ping: 4 packets by default")
    T.run("ping -c500 google.com")
    check(fake_run.cmd == ["ping", "-c", "10", "google.com"], "ping: at most 10 packets")
    T.run("nmap 192.168.1.1")
    check(fake_run.cmd[:3] == ["nmap", "--host-timeout", "60s"], "nmap: a time limit per device")
    T.run("journalctl")
    check("--no-pager" in fake_run.cmd and "-n" in fake_run.cmd, "journalctl: no pager, last lines only")

# ---- the capabilities ----
with mock.patch.object(CT.N, "scannable", local_only):
    r = C.REGISTRY["run_command"].execute({"command": "nmap 8.8.8.8"})
    check(not r.ok and "law" in r.message, "nmap outside the home network: refused")
    for cmd in ("sudo nmap 8.8.8.8", "nmap 8.8.8.8 | less", "sudo nmap -iR 5"):
        r = C.REGISTRY["terminal_command"].check({"command": cmd})
        check(r is not None and not r.ok and "law" in r.message, "a terminal nmap outside the home network: refused (%s)" % cmd)
    check(C.REGISTRY["terminal_command"].check({"command": "sudo nmap 192.168.1.5"}) is None,
          "a terminal nmap on the home network: allowed")
    r = C.REGISTRY["run_command"].execute({"command": "sudo reboot"})
    check(not r.ok and "in the terminal" in r.message, "run_command never runs a changing command")
    r = C.REGISTRY["run_command"].execute({"command": "echo hello"})
    check(r.ok and r.message.startswith("$ echo hello") and "hello" in r.message.split("\n", 1)[1],
          "run_command: the command line, then what it printed")
    check(r.data.get("form") == "terminal", "the avatar shows the terminal")
cap = C.REGISTRY["terminal_command"]
check(cap.risk == "confirm", "terminal_command always asks first")
check("password" in cap.preview({"command": "sudo apt upgrade"}) and "$ sudo apt upgrade" in
      cap.preview({"command": "sudo apt upgrade"}), "the confirmation shows the command and where the password goes")
with mock.patch.object(CT.guest, "active", lambda: True):
    check(not cap.check({"command": "ls"}).ok, "guest mode: no terminal")
opened = []
with mock.patch.object(CT.T, "open_in_terminal", lambda c: opened.append(c) or True):
    r = cap.execute({"command": "sudo apt update"})
check(r.ok and opened == ["sudo apt update"], "terminal_command opens the terminal with the exact command")
with mock.patch.object(CT, "_pending_updates", lambda: 12), \
        mock.patch.object(C, "open_settings", lambda a: C.Outcome(True, "opened") if a == {"page": "updates"} else None):
    r = C.REGISTRY["update_system"].execute({})
check(r.ok and "12" in r.message and "Install" in r.message, "update_system: how many, then Software Update")
check(C.REGISTRY["run_command"].risk == "read", "run_command only reads")

# ---- the output is capped, a device is not a file (real processes) ----
code, out, why = T._capture([sys.executable, "-c", "import sys\nwhile True: sys.stdout.write('x' * 65536)"],
                            os.getcwd(), dict(os.environ), 20)
check(why == "size" and len(out) <= T.MAX_CAPTURE, "endless output: stopped at the cap (%s, %d)" % (why, len(out)))
code, out, why = T._capture([sys.executable, "-c", "import time; print('a', flush=True); time.sleep(30)"],
                            os.getcwd(), dict(os.environ), 1)
check(why == "time" and out.startswith("a"), "a command that hangs: stopped in time, what it printed kept")
code, out, why = T._capture([sys.executable, "-c", "import sys; print('out'); print('err', file=sys.stderr); sys.exit(3)"],
                            os.getcwd(), dict(os.environ), 10)
check(code == 3 and "out" in out and "err" in out and why == "", "exit code and both streams")
with mock.patch.object(T.shutil, "which", lambda p: "/bin/" + p):
    ok, msg = T.run("cat /dev/zero")
check(not ok and "not a file" in msg, "cat of a device: refused")

# ---- guest mode closes the command line ----
from intelligence import guest  # noqa: E402
from intelligence.agent import agent as A  # noqa: E402
with mock.patch.object(guest, "active", lambda: True), mock.patch.object(T, "run", lambda c: (True, "SECRET")):
    for name in ("run_command", "terminal_command", "update_system"):
        r = A.execute(name, {"command": "cat ~/key"}, confirm=lambda req: True)
        check(not r.ok and "SECRET" not in r.message, "guest mode: %s refused" % name)

print("\n%d failed" % len(FAILS) if FAILS else "\nall passed")
sys.exit(1 if FAILS else 0)
