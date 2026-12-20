#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for ZETA's command line (5.0): system/terminal.py (what runs where,
cd, the output), agent/cap_terminal.py (the requests, the capabilities),
and 6.0's «explain this error» in a terminal: the shell of the window in
front (a fake /proc and tmux), its last failed command from atuin's history
or the history file, what it printed (a fake tmux pane), and how
repair.find_error uses it.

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
from intelligence import guest as GUEST  # noqa: E402
with mock.patch.object(GUEST, "active", lambda: True):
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

# ---- 6.0: «explain this error» reads the last failed command of the terminal in front ----
import sqlite3  # noqa: E402
import time  # noqa: E402
TMP = tempfile.mkdtemp(prefix="zeta-term-test-")
PROC = os.path.join(TMP, "proc")


def fake_proc(pid, ppid, name, start=1000):
    os.makedirs(os.path.join(PROC, str(pid)), exist_ok=True)
    with open(os.path.join(PROC, str(pid), "stat"), "w") as f:
        f.write("%d (%s) S %d 1 1 0 -1 4194304 0 0 0 0 0 0 0 0 20 0 1 0 %d 0 0\n" % (pid, name, ppid, start))


fake_proc(100, 1, "foot")
fake_proc(101, 100, "tmux: client")
fake_proc(200, 1, "tmux: server")
fake_proc(201, 200, "bash", start=5000)
fake_proc(300, 1, "foot")
fake_proc(301, 300, "zsh")
fake_proc(302, 301, "sleep")
with open(os.path.join(PROC, "stat"), "w") as f:
    f.write("cpu  1 2 3\nbtime 1700000000\n")
table = CT.proc_table(PROC)
check(table[201] == (200, "bash", 5000) and table[101][1] == "tmux: client", "proc table: parent, name, start (%r)" % (table.get(201),))
check(CT.descendants(300, table) == [301, 302], "descendants, nearest first")
clients = CT.parse_clients("101\t%3\t201\nbad line\n")
check(clients == [(101, "%3", 201)], "tmux clients parsed")
check(CT.shell_of(100, table, clients) == ("%3", 201), "a tmux terminal: its pane's shell")
check(CT.shell_of(300, table, clients) == (None, 301), "a plain terminal: its shell")
check(CT.shell_of(999, table, clients) == (None, None), "no shell")
CT.PROC = PROC
check(CT.started_at(201, table) == 1700000000 + 5000 / os.sysconf("SC_CLK_TCK"), "when the shell started")

ATUIN = os.path.join(TMP, "history.db")
db = sqlite3.connect(ATUIN)
db.execute("CREATE TABLE history (id TEXT PRIMARY KEY, timestamp INTEGER, duration INTEGER, exit INTEGER, "
           "command TEXT, cwd TEXT, session TEXT, hostname TEXT, deleted_at INTEGER)")
NOW = time.time()
rows = [("1", NOW - 4000, 0, "ls", "/home/u"), ("2", NOW - 60, 100, "make", "/home/u/src"),
        ("3", NOW - 30, 0, "ls", "/home/u/src"), ("4", NOW - 20, 1, "cat nothing", "/home/u"),
        ("5", NOW - 10, -1, "vim", "/home/u")]
db.executemany("INSERT INTO history VALUES (?, ?, 0, ?, ?, ?, 's', 'h', NULL)",
               [(i, int(t * 1e9), e, c, d) for i, t, e, c, d in rows])
db.commit()
db.close()
got = CT.atuin_commands(NOW - 1800, ATUIN)
check([r[0] for r in got] == ["vim", "cat nothing", "ls", "make"] and got[0][1] is None and got[1][1] == 1,
      "atuin: newest first, -1 is unknown, older rows left out (%r)" % got)
check(CT.atuin_commands(0, os.path.join(TMP, "none.db")) == [], "no atuin history")

BASH = os.path.join(TMP, "bash_history")
with open(BASH, "w") as f:
    f.write("#1700000000\nls\n#1700000100\napt install foo\n\n")
check(CT.history_last("bash", BASH) == ("apt install foo", 1700000100.0), "bash history: the last command and its time")
ZSH = os.path.join(TMP, "zsh_history")
with open(ZSH, "w") as f:
    f.write(": 1700000000:0;ls\n: 1700000200:3;make all\n")
check(CT.history_last("zsh", ZSH) == ("make all", 1700000200.0), "zsh history")
check(CT.history_last("fish") == ("", None), "fish: no history file read")

SCREEN = "~/src\n❯ ls\na.c  b.c\n~/src\n❯ make\ncc a.c\na.c:3: error: expected ';'\nmake: *** [all] Error 1\n~/src\n❯ "
check(CT.output_after(SCREEN, "make") == "cc a.c\na.c:3: error: expected ';'\nmake: *** [all] Error 1",
      "the output of the command, up to the next prompt (two-line prompt)")
check(CT.output_after("$ cat nothing\ncat: nothing: No such file or directory\n$ ", "cat nothing") ==
      "cat: nothing: No such file or directory", "one-line prompt")
check(CT.output_after("nothing here", "make") == "", "the command is not on the screen")


def fake_run(cmd, timeout=10, **kw):
    if cmd[:2] == ["tmux", "capture-pane"]:
        return 0, SCREEN, ""
    return 1, "", ""


os.makedirs(os.path.join(PROC, "201"), exist_ok=True)
os.symlink("/home/u/src", os.path.join(PROC, "201", "cwd"))
with mock.patch.object(CT, "ATUIN_DB", ATUIN), mock.patch.dict(CT.HISTORY_FILES, {"bash": os.path.join(TMP, "none")}):
    got = CT.last_command({"pid": 100}, now=NOW, table=table, clients=clients, run=fake_run)
    check(got == {"command": "make", "exit": 100, "output": "cc a.c\na.c:3: error: expected ';'\nmake: *** [all] Error 1"},
          "the last failed command in this terminal's folder, with what it printed (%r)" % got)
    os.remove(os.path.join(PROC, "201", "cwd"))
    os.symlink("/elsewhere", os.path.join(PROC, "201", "cwd"))
    got = CT.last_command({"pid": 100}, now=NOW, table=table, clients=clients, run=fake_run)
    check(got is None, "F3: commands only in other folders are another terminal's: never reported (%r)" % got)
    got = CT.last_command({"pid": 100}, now=NOW + 1795, table=table, clients=clients, run=fake_run)
    check(got is None, "half an hour later: nothing recent (%r)" % got)
with mock.patch.object(CT, "ATUIN_DB", os.path.join(TMP, "none.db")), \
        mock.patch.dict(CT.HISTORY_FILES, {"zsh": ZSH}):
    got = CT.last_command({"pid": 300}, now=1700000300, table=table, clients=clients, run=fake_run)
    check(got == {"command": "make all", "exit": None, "output": ""}, "no atuin: the history file, status unknown (%r)" % got)
    check(CT.last_command({"pid": 300}, now=1700009000, table=table, clients=clients, run=fake_run) is None,
          "no atuin: an old history line is not the last command")
ok_db = os.path.join(TMP, "ok.db")
db = sqlite3.connect(ok_db)
db.execute("CREATE TABLE history (id TEXT, timestamp INTEGER, duration INTEGER, exit INTEGER, command TEXT, "
           "cwd TEXT, session TEXT, hostname TEXT, deleted_at INTEGER)")
db.execute("INSERT INTO history VALUES ('1', ?, 0, 0, 'ls', '/elsewhere', 's', 'h', NULL)", (int((NOW - 5) * 1e9),))
db.commit()
db.close()
with mock.patch.object(CT, "ATUIN_DB", ok_db):
    check(CT.last_command({"pid": 100}, now=NOW, table=table, clients=clients, run=fake_run) == {"worked": True},
          "every recent command worked")
TERM = {"class": "foot", "pid": 100}
with mock.patch.object(CT, "last_command", lambda w, now=None: {"command": "make", "exit": 2, "output": "boom"}):
    got = CT.terminal_error(TERM)
    check(got == {"text": "$ make\n(exit code 2)\nboom", "app": "foot"}, "the error text for repair (%r)" % got)
    check(CT.terminal_error({"class": "firefox-esr", "pid": 5}) is None, "not a terminal: nothing")
with mock.patch.object(CT, "last_command", lambda w, now=None: None):
    check("Shift" in CT.terminal_error(TERM)["missing"], "nothing to read: how to select it")
with mock.patch.object(CT, "last_command", lambda w, now=None: {"worked": True}):
    check("worked" in CT.terminal_error(TERM)["missing"], "it all worked: said so")

from intelligence import repair as R  # noqa: E402
err = R.find_error("explain this error", selection="", notification={"app": "Mail", "summary": "x", "body": ""},
                   terminal={"text": "$ make\n(exit code 2)\nboom", "app": "foot"})
check(err == {"text": "$ make\n(exit code 2)\nboom", "origin": "terminal", "app": ""},
      "repair: with nothing selected, the terminal's last failed command (%r)" % err)
err = R.find_error("explain this error", selection="E: broken", terminal={"text": "$ make", "app": "foot"})
check(err["origin"] == "selection", "repair: a selection still comes first")
err = R.find_error("explain the last notification", selection="",
                   notification={"app": "Mail", "summary": "Failed", "body": ""}, terminal={"text": "$ make", "app": "foot"})
check(err["origin"] == "notification", "repair: «the notification» is the notification")
rep = R.diagnose("error", "explain this error", selection="", notification={}, terminal={"missing": "Select it."})
check(rep.missing == "Select it.", "repair: no error, the terminal's hint (%r)" % rep.missing)
facts = R.facts({"topic": "error", "error": {"text": "$ make", "origin": "terminal", "app": ""}})
check(facts and "the last command in the terminal" in facts[0].text, "repair: the fact says where the error is from")
import shutil  # noqa: E402
shutil.rmtree(TMP, ignore_errors=True)

print("\n%d failed" % len(FAILS) if FAILS else "\nall passed")
sys.exit(1 if FAILS else 0)
