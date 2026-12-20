# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA Core: the command line (system/terminal.py does the work).

  run_command       a command that only reads, run by ZETA herself and its
                    output shown in the chat: «ls -la», «run df -h», «ping
                    google.com», «fai un ping a 1.1.1.1», «nmap 192.168.1.1»
                    (devices of the home network only), «cd Documents».
  terminal_command  any other command (sudo, apt, pipes, programs that change
                    things or wait for keys), in a terminal window with the
                    command in view, after a confirmation. sudo asks for the
                    password there: ZETA never sees it.
  update_system     «update the system», «update the computer», «are there
                    updates?»: counts the updates and opens Settings ›
                    Software Update (PackageKit, the password asked by the
                    system, Hyprland kept as it is).

terminal_error() is what «explain this error» reads when nothing is selected
and a terminal is the window in front (intelligence/repair.py find_error):
the last failed command of THAT terminal, read when asked, with no hook
running in the shell: the command and its exit status from atuin's history
(the shell integration of ZETA's terminal), else the last line of the
shell's history file; the lines it printed from the terminal's tmux pane.

Requests, on the sentence as written (a command keeps its case):
understand() runs before the other rules and takes `command`, «$ command»,
«... in the terminal», «run/execute/launch <command>» when the command is a
real one, the updates and the pings; understand_bare() runs after them all
and takes a command typed alone (ls, cd, sudo apt update, free -h...). So
«launch firefox» stays an app, «apt clean» the repair. Words:
i18n-data/terminal.json.

Guest mode: terminal_command is refused (it would act as the owner).
"""
from __future__ import annotations

import os
import re
import shutil
import sqlite3
import subprocess
import time

from i18n import ntr, tr
from i18n_data import load

from system import netguard as N
from system import terminal as T
from . import state as S
from .capabilities import REGISTRY, Outcome, capabilities, guest_check
from .state import fold, norm_request

_W = load("terminal")
_RUN = re.compile(_W["run_prefix"], re.I)
_IN_TERMINAL = re.compile(r"\s*(?:" + _W["in_terminal"] + r")\s*:?\s*", re.I)
_PING = re.compile(_W["ping"])
_REACHABLE = re.compile(_W["reachable"])
_UPDATE = re.compile(_W["update"])

# a sentence that starts with one of these is a command
COMMANDS = {"ls", "pwd", "cd", "ping", "nmap", "df", "uptime", "whoami", "ip", "ss", "sudo", "apt",
            "apt-get", "traceroute", "tracepath", "dig", "nslookup", "lsblk", "lscpu", "lsusb", "lspci",
            "uname", "hostname", "du", "ps", "htop", "btop", "systemctl", "journalctl", "fastfetch",
            "neofetch", "ifconfig", "nmcli", "lsof", "dmesg", "chmod", "chown", "mkdir", "rmdir", "rm",
            "cp", "mv", "ln", "tar", "unzip", "zip", "git", "python3", "pip", "flatpak", "dpkg",
            "ufw", "ssh", "scp", "rsync", "curl", "wget", "sensors", "nano", "vim", "pkexec"}
# ...and these only with something that looks like arguments («free -h», «cat ~/.bashrc»)
WORDS = {"free", "cat", "head", "tail", "which", "date", "file", "top", "echo", "host", "kill",
         "touch", "find", "grep", "less", "more", "man", "sort", "stat", "wc", "who", "w", "env",
         "last", "cal", "groups", "id", "printenv"}
_ARGISH = re.compile(r"^(?:-\S*|[~/.]\S*|\S*/\S*|\S+\.\S+|\d+)$")


# words of a sentence, never of a command line: "ip of the router", "files of
# the last 3 days" are questions, not commands (terminal.json: sentence_words)
_SENTENCE = set(_W["sentence_words"])
# these take free words as arguments («grep error», «man ls»)
_FREE_WORDS = {"grep", "find", "echo", "man", "which", "kill", "host", "cal", "sort", "less", "more"}


def _looks_like_command(cmd: str) -> bool:
    words = cmd.split()
    if not words:
        return False
    first = words[0]
    if not T.SHELL_SYNTAX.search(cmd) and '"' not in cmd and "'" not in cmd and \
            any(w.lower() in _SENTENCE for w in words[1:]):
        return False
    if first in COMMANDS:
        return True
    if first in WORDS:
        if len(words) == 1:
            return first in ("pwd", "date", "who", "w", "id", "groups", "env")
        if first not in _FREE_WORDS and not all(_ARGISH.match(w) for w in words[1:]):
            return False                           # «top 10 film»
        return any(_ARGISH.match(w) for w in words[1:])
    return bool(T.SHELL_SYNTAX.search(cmd)) and shutil.which(first) is not None


def _route(cmd: str):
    """The capability for a command: run_command or terminal_command."""
    kind, _why = T.classify(cmd, N.scannable)
    if kind == "terminal":
        return "terminal_command", {"command": cmd}
    return "run_command", {"command": cmd}


def understand(text: str):
    """[(capability, arguments)] for a terminal request, else None."""
    raw = " ".join((text or "").split()).strip()
    if not raw:
        return None
    t = norm_request(raw)
    if t in ("ip address", "ip addresses", "my ip", "ip"):
        return None                                # network_status answers that in words
    if _UPDATE.fullmatch(t):
        return [("update_system", {})]
    m = _PING.fullmatch(t)
    if m:
        return [("run_command", {"command": "ping -c 4 " + m.group("host")})]
    m = _REACHABLE.fullmatch(t)
    if m:
        return [("run_command", {"command": "ping -c 4 " + (m.group("host") or m.group("host2"))})]
    # `command` or $ command
    m = re.fullmatch(r"`([^`]+)`|\$\s+(.+)", raw)
    if m:
        return [_route((m.group(1) or m.group(2)).strip())]
    # «in the terminal: ...», «run ... in the terminal», «in the terminal run ...»
    explicit = False
    cmd = raw
    m = _RUN.match(cmd)
    if m:
        cmd = cmd[m.end():]
    m2 = _IN_TERMINAL.match(cmd)
    if m2:
        cmd, explicit = cmd[m2.end():], True
        m3 = _RUN.match(cmd)                       # «in the terminal run ls»
        if m3:
            cmd = cmd[m3.end():]
    else:
        tail = re.search(r"\s+(?:" + _W["in_terminal"] + r")$", cmd, re.I)
        if tail:
            cmd, explicit = cmd[:tail.start()], True
    cmd = cmd.strip().strip("«»\"“”")
    if not cmd:
        return None
    if explicit:
        return [("terminal_command", {"command": cmd})] if T.classify(cmd)[0] == "terminal" \
            else [_route(cmd)]
    # «run ls -la», «run sudo apt update»: a real command after the verb
    # («run the file setup.msi» stays a Windows program, «launch firefox» an app)
    if m and cmd.split()[0] in COMMANDS:
        return [_route(cmd)]
    return None


def understand_bare(text: str):
    """A command typed alone («ls -la», «sudo apt update», «free -h»), asked
    only when no other rule took the sentence (understanding.py): «apt clean»
    is the repair that cleans the package cache, not a raw command."""
    raw = " ".join((text or "").split()).strip()
    m = _RUN.match(raw)
    cmd = (raw[m.end():] if m else raw).strip()
    if cmd and norm_request(cmd) not in ("ip address", "ip addresses", "my ip", "ip") and _looks_like_command(cmd):
        return [_route(cmd)]
    return None


# ================================================================ capabilities
def _refusal(cmd):
    kind, why = T.classify(cmd, N.scannable)
    if kind == "refuse" or T.nmap_in_command(cmd, N.scannable):
        return Outcome(False, tr("I only check devices of your own network: scanning computers that are not "
                                 "yours can be against the law."))
    return None


@capabilities("run_command", "Runs a command that only reads (ls, pwd, cd, df, free, ping, ip a, ss, uptime, "
              "nmap on the local network...) and shows its output. Commands that change something go to "
              "terminal_command.", {"command": "the command line, as typed"}, ["command"], risk="read")
def run_command(args):
    cmd = (args.get("command") or "").strip()
    if not cmd:
        return Outcome(False, tr("Which command?"))
    kind, _why = T.classify(cmd, N.scannable)
    if kind == "refuse":
        return _refusal(cmd)
    if kind == "terminal":
        return Outcome(False, tr("“{command}” can change the system: say “run {command} in the terminal” "
                                 "and I'll open it there, in view.").format(command=cmd))
    if kind == "cd":
        words = T.split(cmd)
        ok, msg = T.change_dir(words[1] if len(words) > 1 else None)
        return Outcome(ok, msg, {"form": "folder" if ok else None})
    ok, out = T.run(cmd)
    head = "$ " + cmd + ("" if T.SHELL.cwd == os.path.expanduser("~") else "   (" + T.SHELL.show() + ")")
    return Outcome(ok, head + "\n" + out, {"form": "terminal", "log": "command: %s" % _program(cmd)})


def _terminal_check(args):
    cmd = (args.get("command") or "").strip()
    if not cmd:
        return Outcome(False, tr("Which command?"))
    return guest_check() or _refusal(cmd)


def _program(cmd: str) -> str:
    """Only the program's name goes to the logs: a command line may hold a
    password (nmcli ... password X, curl -u user:pass)."""
    words = (cmd or "").split()
    while words and words[0] in ("sudo", "pkexec", "doas", "env"):
        words = words[1:]
    return os.path.basename(words[0]) if words else "?"


def _terminal_preview(args):
    cmd = (args.get("command") or "").strip()
    text = tr("Open a terminal and run:") + "\n$ " + cmd
    text += "\n" + tr("In the folder: {folder}").format(folder=T.SHELL.show())
    if re.match(r"\s*(?:sudo|pkexec|su)\b", cmd):
        text += "\n" + tr("The administrator password is asked there, in the terminal: I don't see it.")
    return text


@capabilities("terminal_command", "Opens a terminal window and runs a command there, in view (sudo, apt, "
              "pipes, anything that changes the system or needs the keyboard). The user confirms first.",
              {"command": "the command line, as typed"}, ["command"], risk="confirm",
              check=_terminal_check, preview=_terminal_preview)
def terminal_command(args):
    err = _terminal_check(args)
    if err:
        return err
    cmd = args["command"].strip()
    if not T.open_in_terminal(cmd):
        return Outcome(False, tr("The terminal could not be opened"))
    return Outcome(True, tr("Opened in the terminal: {command}").format(command=cmd),
                   {"form": "terminal", "log": "terminal: %s" % _program(cmd)})


def _pending_updates():
    """How many updates apt knows about (no password, a simulation); None if unknown."""
    try:
        p = subprocess.run(["apt-get", "-s", "-o", "Debug::NoLocking=1", "upgrade"], capture_output=True,
                           text=True, timeout=30, env=dict(os.environ, LC_ALL="C"))
    except (OSError, subprocess.SubprocessError):
        return None
    if p.returncode != 0:
        return None
    return sum(1 for line in p.stdout.splitlines() if line.startswith("Inst "))


@capabilities("update_system", "Checks for system updates and opens Software Update to install them "
              "(the system asks for the administrator password).")
def update_system(args):
    from . import capabilities as C
    n = _pending_updates()
    opened = C.open_settings({"page": "updates"})
    if not opened.ok:
        return opened
    if n:
        head = ntr("There is {n} update.", "There are {n} updates.", n).format(n=n)
    elif n == 0:
        head = tr("No updates in the last list I have: Software Update checks again now.")
    else:
        head = tr("Software Update checks what is new.")
    return Outcome(True, head + " " + tr("I opened Software Update: press Install, the system asks for the "
                                         "administrator password."),
                   {"form": "backup", "log": "update system"})


# what is typed on a command line is the user's own (it may hold a password):
# never in actions.log or the journal
REGISTRY["run_command"].private = True
REGISTRY["terminal_command"].private = True


# ================================================================ the last failed command of a terminal
DATA_HOME = os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share")
ATUIN_DB = os.path.join(DATA_HOME, "atuin", "history.db")
HISTORY_FILES = {"bash": os.path.expanduser("~/.bash_history"), "zsh": os.path.expanduser("~/.zsh_history")}
SHELLS = ("bash", "zsh", "fish", "sh", "dash", "ksh", "mksh")
RECENT_COMMAND = 1800            # seconds: an older command is not «the last one»
PANE_LINES = 80                  # lines of the tmux pane read back
OUTPUT_LINES = 25                # of what the command printed, the last ones
HISTORY_TAIL = 64 * 1024         # bytes read from the end of a history file
TMUX_CLIENTS = ["tmux", "list-clients", "-F", "#{client_pid}\t#{pane_id}\t#{pane_pid}"]
PROC = "/proc"


def proc_table(proc: str | None = None) -> dict:
    """{pid: (parent pid, command name, start in clock ticks after boot)}."""
    proc = proc or PROC
    out = {}
    try:
        pids = [p for p in os.listdir(proc) if p.isdigit()]
    except OSError:
        return out
    for pid in pids:
        try:
            with open(os.path.join(proc, pid, "stat"), encoding="utf-8", errors="replace") as f:
                stat = f.read()
        except OSError:
            continue
        head, _sep, rest = stat.rpartition(")")
        fields = rest.split()
        if len(fields) < 20 or "(" not in head:
            continue
        out[int(pid)] = (int(fields[1]), head.split("(", 1)[1], int(fields[19]))
    return out


def descendants(pid: int, table: dict) -> list:
    """The processes under `pid`, nearest first."""
    children = {}
    for p, (parent, _name, _start) in table.items():
        children.setdefault(parent, []).append(p)
    out, todo = [], [pid]
    while todo:
        kids = sorted(children.get(todo.pop(0), []))
        out += kids
        todo += kids
    return out


def started_at(pid: int, table: dict, proc: str | None = None) -> float:
    """When a process started (seconds since the epoch), 0 when unknown."""
    try:
        with open(os.path.join(proc or PROC, "stat"), encoding="utf-8") as f:
            boot = next(int(ln.split()[1]) for ln in f if ln.startswith("btime "))
        return boot + table[pid][2] / os.sysconf("SC_CLK_TCK")
    except (OSError, StopIteration, KeyError, ValueError, IndexError):
        return 0.0


def parse_clients(text: str) -> list:
    """`tmux list-clients` (TMUX_CLIENTS format) -> [(client pid, pane id, pane pid)]."""
    out = []
    for line in (text or "").splitlines():
        parts = line.split("\t")
        if len(parts) == 3 and parts[0].isdigit() and parts[2].isdigit():
            out.append((int(parts[0]), parts[1], int(parts[2])))
    return out


def shell_of(window_pid: int, table: dict, clients) -> tuple:
    """(tmux pane id or None, shell pid) of the terminal window `window_pid`:
    the pane of the tmux client inside it (ZETA's terminal), else the first
    shell started by the window; (None, None) when there is none (also
    for a window with no pid: pid 0 or 1 would take in every process)."""
    if window_pid <= 1:
        return None, None
    under = descendants(window_pid, table)
    for client, pane, pane_pid in clients:
        if client in under:
            return pane, pane_pid
    shell = next((p for p in under if table[p][1] in SHELLS), None)
    return None, shell


def atuin_commands(since: float, path: str | None = None, limit: int = 20) -> list:
    """[(command, exit status or None, folder, when, session)] newest first,
    from atuin's history (only rows written after `since`). The history is
    shared by every shell; `session` tells them apart."""
    path = path or ATUIN_DB
    if not os.path.exists(path):
        return []
    try:
        db = sqlite3.connect("file:%s?mode=ro" % path, uri=True, timeout=3)
        try:
            rows = db.execute("SELECT command, exit, cwd, timestamp, session FROM history WHERE deleted_at IS NULL "
                              "AND timestamp >= ? ORDER BY timestamp DESC LIMIT ?",
                              (int(since * 1e9), limit)).fetchall()
        finally:
            db.close()
    except sqlite3.Error:
        return []
    return [(c, None if e is None or e < 0 else int(e), d or "", t / 1e9, w or "") for c, e, d, t, w in rows if c]


def history_last(kind: str, path: str | None = None) -> tuple:
    """(the last command of a bash or zsh history file, when or None). The
    file is shared by every shell: callers trust only a line with its time."""
    path = path or HISTORY_FILES.get(kind)
    if not path:
        return "", None
    try:
        with open(path, "rb") as f:
            f.seek(max(0, os.path.getsize(path) - HISTORY_TAIL))
            lines = f.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return "", None
    when = None
    for i in range(len(lines) - 1, -1, -1):
        line = lines[i].strip()
        if not line or (kind == "bash" and re.fullmatch(r"#\d+", line)):
            continue
        if kind == "zsh":
            m = re.match(r": (\d+):\d+;(.*)$", line)
            return (m.group(2), float(m.group(1))) if m else (line, None)
        if i > 0 and re.fullmatch(r"#(\d+)", lines[i - 1].strip()):
            when = float(lines[i - 1].strip()[1:])
        return line, when
    return "", None


def output_after(screen: str, command: str) -> str:
    """What `command` printed, from the text of the terminal: the lines after
    the last line that shows it typed, up to the next prompt (a line that
    starts like the command's line did), at most OUTPUT_LINES."""
    first = (command or "").strip().splitlines()[0] if (command or "").strip() else ""
    lines = [ln.rstrip() for ln in (screen or "").splitlines()]
    at = next((i for i in range(len(lines) - 1, -1, -1) if first and lines[i].endswith(first)), None)
    if at is None:
        return ""
    prompt = lines[at][:len(lines[at]) - len(first)].strip()
    out = []
    for ln in lines[at + 1:]:
        if prompt and ln.strip().startswith(prompt):
            break
        out.append(ln)
    if out and at > 0 and lines[at - 1].strip() and out[-1] == lines[at - 1]:
        out.pop()                                # the first line of a two-line prompt
    while out and not out[-1].strip():
        out.pop()
    return "\n".join(out[-OUTPUT_LINES:])


def _is_terminal(window) -> bool:
    from .. import resume
    cls = fold(str(window.get("class") or window.get("initialClass") or ""))
    return cls in resume.TERMINAL_APPS or cls.split(".")[-1] in resume.TERMINAL_APPS


def last_command(window, now=None, table=None, clients=None, run=None) -> dict | None:
    """{"command", "exit" (None: unknown), "output"} of the last command that
    failed in this terminal window (the last one at all when its status is
    unknown), or {"worked": True} when its recent commands all worked; None
    when nothing can be read."""
    now = time.time() if now is None else now
    run = run or S.run
    table = proc_table() if table is None else table
    if clients is None:
        rc, out, _err = run(TMUX_CLIENTS, timeout=3)
        clients = parse_clients(out) if rc == 0 else []
    pane, shell = shell_of(int(window.get("pid") or 0), table, clients)
    if not shell:
        return None
    since = max(started_at(shell, table), now - RECENT_COMMAND)
    try:
        cwd = os.readlink(os.path.join(PROC, str(shell), "cwd"))
    except OSError:
        cwd = ""
    rows = atuin_commands(since)
    here = [r for r in rows if cwd and r[2] == cwd]
    if len({r[4] for r in here}) > 1:
        return None                                  # two shells in this folder: never guess which
    if rows and not here:
        return None                                  # the commands are another terminal's
    if here:
        failed = [r for r in here if r[1]]           # a status other than 0 (None: unknown)
        unknown = [r for r in here if r[1] is None]
        if not (failed or unknown):
            return {"worked": True}
        command, code = (failed or unknown)[0][:2]
    else:
        code = None
        command, when = history_last(table.get(shell, (0, "", 0))[1])
        if not command or when is None or when < since:
            return None                              # no time: maybe a closed shell's line
    output = ""
    if pane:
        rc, screen, _err = run(["tmux", "capture-pane", "-p", "-J", "-t", pane, "-S", "-%d" % PANE_LINES],
                               timeout=3)
        output = output_after(screen, command) if rc == 0 else ""
    return {"command": command, "exit": code, "output": output}


def terminal_error(window=None, now=None) -> dict | None:
    """For «explain this error» with nothing selected: None when the window
    in front is not a terminal; else {"text", "app"} with the last failed
    command, or {"missing": what to do instead} when there is none to read."""
    from .. import reading
    w = reading.target_window() if window is None else window
    if not w or not _is_terminal(w):
        return None
    found = last_command(w, now)
    if found and found.get("worked"):
        return {"missing": tr("The last commands in this terminal worked. If you see an error, select it "
                              "with the mouse while holding Shift, then ask me again.")}
    if not found:
        return {"missing": tr("I can't read the last command of this terminal. Select the error with the "
                              "mouse while holding Shift, then ask me again.")}
    lines = ["$ " + found["command"]]
    if found["exit"] is not None:
        lines.append(tr("(exit code {code})").format(code=found["exit"]))
    if found["output"]:
        lines.append(found["output"])
    return {"text": "\n".join(lines), "app": str(w.get("class") or "")}
