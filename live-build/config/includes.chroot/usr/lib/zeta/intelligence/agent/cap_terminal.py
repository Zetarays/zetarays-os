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
import subprocess
import unicodedata

from i18n import ntr, tr
from i18n_data import load

from system import netguard as N
from system import terminal as T
from .. import guest
from .capabilities import REGISTRY, Outcome, capabilities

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


def _norm(text):
    t = unicodedata.normalize("NFD", (text or "").lower().replace("’", "'"))
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")
    return " ".join(t.split()).strip(" .,:;!?")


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
    t = _norm(raw)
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
    if cmd and _norm(cmd) not in ("ip address", "ip addresses", "my ip", "ip") and _looks_like_command(cmd):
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
    if guest.active():
        return Outcome(False, guest.refusal())
    return _refusal(cmd)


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
