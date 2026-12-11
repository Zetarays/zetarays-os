# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA's hands on the command line (agent/cap_terminal.py).

Two ways, chosen by what the command does:

  direct     a command that only reads (ls, pwd, df, free, ping, ip a, nmap
             on the home network...): ZETA runs it herself, without a shell,
             with a time limit, and shows what it printed. `cd` changes the
             folder she works in, for as long as the window is open.
  terminal   anything else (sudo, apt, a pipe, a redirection, a program that
             changes things or waits for keys): it opens in a terminal window
             with the exact command in view, once the user has confirmed. A
             password is typed there, by the user, to sudo: ZETA never sees it.

classify() is pure and tested; run() and open_in_terminal() do the work.
"""
from __future__ import annotations

import glob
import ipaddress
import os
import re
import selectors
import shlex
import shutil
import signal
import subprocess
import time

from i18n import tr

MAX_LINES = 80
MAX_CHARS = 8000
MAX_READ = 2 * 1024 * 1024          # cat/head/tail: files up to 2 MB
MAX_CAPTURE = 256 * 1024            # what a command may print before it is stopped
SHELL_SYNTAX = re.compile(r"[|&;<>`]|\$\(|\$\{|\n")
ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b\][^\x07]*\x07")

# commands that only read, run directly; the value is the time limit (s)
READ_ONLY = {
    "ls": 10, "pwd": 5, "whoami": 5, "id": 5, "hostname": 5, "uname": 5, "uptime": 5,
    "date": 5, "df": 10, "free": 5, "lsblk": 10, "lscpu": 10, "lsusb": 10, "lspci": 10,
    "sensors": 10, "which": 5, "ip": 10, "ss": 10, "ping": 25, "tracepath": 60,
    "traceroute": 60, "dig": 15, "host": 15, "nslookup": 15, "nmap": 90, "cat": 5,
    "head": 5, "tail": 5, "wc": 10, "du": 30, "ps": 10, "echo": 5, "stat": 5, "file": 5,
    "systemctl": 10, "fastfetch": 10, "nmcli": 10, "lsof": 20, "last": 10, "groups": 5,
    "env": 5, "printenv": 5, "cal": 5, "w": 5, "who": 5, "dmesg": 10, "journalctl": 20,
}
# what `ip`, `systemctl` and `nmcli` may be asked (the first word that is
# not an option); words that would change something
_IP_OBJECTS = {"a", "addr", "address", "r", "ro", "route", "l", "link", "n", "neigh", "neighbor",
               "neighbour", "-br", "-brief"}
_SYSTEMCTL_VERBS = {"status", "is-active", "is-enabled", "is-failed", "list-units", "list-timers",
                    "list-unit-files", "show"}
_NMCLI_OBJECTS = {"general", "g", "device", "d", "dev", "connection", "c", "con", "radio", "r",
                  "networking", "n"}
# nmcli takes any prefix of its words ("d dis" is "device disconnect"): only
# these exact words after the object are read-only; anything else goes to
# the terminal. "hostname", "logging"... alone show, with a value they set.
_NMCLI_READ = {"show", "status", "list"}
_NMCLI_ALONE = {"permissions", "hostname", "logging", "all", "general", "connectivity"}
# what would print a secret (Wi-Fi passwords): never into ZETA's window
_NMCLI_SECRET = {"-s", "--show-secrets", "show-password"}
# programs that take no arguments here: with arguments they run or write
# something (env runs its arguments; fastfetch can run a configuration)
_NO_ARGS = {"env", "fastfetch"}
_CHANGING = {"add", "del", "delete", "set", "flush", "change", "replace", "append", "prepend",
             "save", "restore", "up", "down", "modify", "connect", "disconnect", "on", "off",
             "reload", "edit", "import", "export", "start", "stop", "restart", "enable", "disable",
             "mask", "unmask", "kill", "isolate", "reboot", "poweroff", "suspend", "rescan", "hotspot"}
_FOLLOW = ("-f", "-F", "--follow")
_NMAP_VALUE = {"-p", "-e", "-S", "-g", "-D", "--top-ports", "--exclude", "--max-retries",
               "--host-timeout", "--source-port", "--min-rate", "--max-rate", "--ttl",
               "--data-length", "--port-ratio", "--version-intensity", "--scan-delay",
               "-oN", "-oX", "-oG", "-oA", "-oS", "-oM", "--script", "--script-args", "--datadir",
               "--resume", "--excludefile", "-iL", "-iR", "--stylesheet", "--exclude-ports"}
_JOURNAL_CHANGES = ("--vacuum", "--rotate", "--flush", "--sync", "--relinquish", "--setup-keys",
                    "--cursor-file")
# nmap run by ZETA herself: only these options (anything else, scripts,
# output files, lists of targets..., goes to the terminal); nmap also takes
# long options with one dash, so they are compared without dashes
_NMAP_DIRECT = {"sn", "sT", "sS", "sU", "sV", "O", "F", "Pn", "n", "v", "vv", "6", "open", "reason",
                "T0", "T1", "T2", "T3", "T4", "T5", "p", "top-ports", "host-timeout", "max-retries",
                "version-light", "traceroute"}
_NMAP_DIRECT_VALUE = {"p", "top-ports", "host-timeout", "max-retries"}


def _home():
    return os.path.expanduser("~")


class Shell:
    """The folder ZETA works in and the last command; one per window."""

    def __init__(self):
        self.cwd = _home()
        self.previous = self.cwd

    def show(self, path=None):
        p = path or self.cwd
        h = _home()
        return "~" + p[len(h):] if p == h or p.startswith(h + os.sep) else p


SHELL = Shell()


def split(command: str):
    """The words of a command, or None when it needs a real shell (pipes,
    redirections, variables, quotes left open)."""
    if SHELL_SYNTAX.search(command or ""):
        return None
    try:
        words = shlex.split(command)
    except ValueError:
        return None
    return words or None


def classify(command: str, scannable=None) -> tuple[str, str]:
    """("direct", "") when ZETA may run it herself, ("cd", "") for cd,
    ("terminal", why) otherwise; `why` is a key for the message.
    `scannable(addr) -> (ip, reason)` checks nmap targets (system/netguard.py)."""
    words = split(command)
    if words is None:
        return "terminal", "shell"
    prog, args = words[0], words[1:]
    if prog == "cd":
        return ("cd", "") if len(args) <= 1 else ("terminal", "shell")
    if prog in ("sudo", "su", "pkexec", "doas"):
        return "terminal", "admin"
    if prog not in READ_ONLY:
        return "terminal", "changes"
    if prog in _NO_ARGS and args:
        return "terminal", "changes"
    verbs = [a for a in args if not a.startswith("-")]
    if prog in ("ip", "systemctl"):
        allowed = {"ip": _IP_OBJECTS, "systemctl": _SYSTEMCTL_VERBS}[prog]
        if not verbs or verbs[0] not in allowed or any(v in _CHANGING for v in verbs):
            return "terminal", "changes"
    if prog == "nmcli":
        # nmcli takes any prefix of an option, with one or two dashes
        if any(a in _NMCLI_SECRET or (a.startswith("-") and len(a.lstrip("-")) >= 1
                                      and "show-secrets".startswith(a.lstrip("-").split("=")[0]))
               for a in args):
            return "terminal", "secret"
        if verbs and not _nmcli_reads(verbs):
            return "terminal", "changes"
    if prog == "systemctl" and any(a.startswith(("-H", "--host", "-M", "--machine")) for a in args):
        return "terminal", "changes"             # it would connect to another computer
    if prog == "ss" and any(a.startswith(("--diag", "--kill")) or
                            (a.startswith("-") and not a.startswith("--") and ("D" in a or "K" in a))
                            for a in args):
        return "terminal", "changes"             # -D writes a file, -K closes connections
    if prog == "file" and any(a.startswith(("-C", "--compile")) for a in args):
        return "terminal", "changes"
    if prog == "ping" and any(a.startswith(("-f", "-l")) for a in args):
        return "terminal", "changes"
    if prog in ("tail", "journalctl", "dmesg") and any(a in _FOLLOW or a == "-w" for a in args):
        return "terminal", "waits"
    if prog == "journalctl" and any(a.startswith(_JOURNAL_CHANGES) for a in args):
        return "terminal", "changes"
    if prog == "dmesg" and any(a in ("-c", "-C", "--clear", "-D", "-E", "-n") for a in args):
        return "terminal", "changes"
    if prog == "nmap":
        if nmap_refused(args, scannable):
            return "refuse", "not_local"
        if not _nmap_simple(args) or not _nmap_targets(args):
            return "terminal", "changes"
    return "direct", ""


def _nmcli_reads(verbs) -> bool:
    """True when the words after `nmcli` only show something."""
    if verbs[0] not in _NMCLI_OBJECTS:
        return False
    rest = verbs[1:]
    if not rest:
        return True
    if rest[0] in _NMCLI_READ:
        return True
    if rest[0] == "wifi":
        return len(rest) == 1 or rest[1] == "list"
    return rest[0] in _NMCLI_ALONE and len(rest) == 1


def _nmap_simple(args) -> bool:
    """True when every nmap option is one ZETA may run herself."""
    skip = False
    for a in args:
        if skip:
            skip = False
            continue
        if not a.startswith("-"):
            continue
        name = a.lstrip("-")
        key, _eq, value = name.partition("=")
        if key in _NMAP_DIRECT:
            skip = key in _NMAP_DIRECT_VALUE and not value
            continue
        if re.fullmatch(r"p[\d,\-TU:]+", name) or re.fullmatch(r"T[0-5]", name):
            continue                       # -p22,80 -T4 written together
        return False
    return True


def _nmap_targets(args):
    targets, skip = [], False
    for a in args:
        if skip:
            skip = False
        elif a in _NMAP_VALUE:
            skip = True                       # the value of an option, not a target
        elif not a.startswith("-"):
            targets.append(a)
    return targets


_OCTETS = re.compile(r"[\d*,-]+(?:\.[\d*,-]+){3}")


def _local_target(t: str, scannable) -> bool:
    """One nmap target inside the local network: an address or a name that
    scannable() accepts, a network (a/n) or an octet range (192.168.1.1-20,
    192.168.1.*) whose first and last address are both local, in the same
    /16, and never wider than a /16 (IPv6: a /112)."""
    if "/" in t:
        try:
            net = ipaddress.ip_network(t, strict=False)
        except ValueError:
            return False
        if net.prefixlen < (16 if net.version == 4 else 112):
            return False
        ends = (str(net.network_address), str(net.broadcast_address))
    elif _OCTETS.fullmatch(t) and any(c in t for c in "*,-"):
        lo, hi = [], []
        for part in t.split("."):
            nums = [0, 255] if part == "*" else [int(n) for n in re.findall(r"\d+", part)]
            if not nums or max(nums) > 255:
                return False
            lo.append(min(nums))
            hi.append(max(nums))
        if lo[:2] != hi[:2]:
            return False
        ends = (".".join(map(str, lo)), ".".join(map(str, hi)))
    else:
        ends = (t,)
    return all(scannable(e)[0] is not None for e in ends)


def _nmap_literal(a: str) -> str:
    """A target that is a host name -> the address scannable() checked."""
    if a.startswith("-") or "/" in a or _OCTETS.fullmatch(a):
        return a
    try:
        ipaddress.ip_address(a)
        return a
    except ValueError:
        pass
    try:
        from system import netguard
        ip, _why = netguard.scannable(a)
    except Exception:  # noqa: BLE001
        return a
    return ip or a


def nmap_refused(args, scannable) -> bool:
    """True when an nmap command line would reach outside the local network:
    random targets (-iR), a list from a file (-iL: it can't be checked), or a
    target that is not local."""
    if scannable is None:
        return False
    if any(a.startswith("-") and a.lstrip("-").startswith(("iR", "iL", "resolve-all")) for a in args):
        return True
    return any(not _local_target(t, scannable) for t in _nmap_targets(args))


def nmap_in_command(command: str, scannable) -> bool:
    """nmap_refused() for every nmap inside a command line (after sudo, in a
    pipe...): a terminal command is checked too."""
    try:
        words = shlex.split(command or "")
    except ValueError:
        words = (command or "").split()
    pieces, cur = [], []
    for w in words:
        if w in ("|", "||", "&&", ";", "&"):
            pieces.append(cur)
            cur = []
        else:
            cur.append(w)
    pieces.append(cur)
    for piece in pieces:
        for i, w in enumerate(piece):
            if os.path.basename(w) == "nmap":
                if nmap_refused(piece[i + 1:], scannable):
                    return True
                break
    return False


def _expand(args, cwd):
    out = []
    for a in args:
        if a.startswith("~"):
            a = os.path.expanduser(a)
        if any(c in a for c in "*?[") and not a.startswith("-"):
            hits = sorted(glob.glob(a if os.path.isabs(a) else os.path.join(cwd, a)))
            if hits:
                out += [os.path.relpath(h, cwd) if not os.path.isabs(a) else h for h in hits]
                continue
        out.append(a)
    return out


def _tidy(text: str) -> str:
    text = ANSI.sub("", text.replace("\r\n", "\n")).rstrip()
    lines = text.split("\n")
    more = 0
    if len(lines) > MAX_LINES:
        more = len(lines) - MAX_LINES
        lines = lines[:MAX_LINES]
    text = "\n".join(lines)
    if len(text) > MAX_CHARS:
        text = text[:MAX_CHARS].rsplit("\n", 1)[0]
        more = max(more, 1)
    if more:
        text += "\n" + tr("(… {n} more lines: run it in the terminal to see everything)").format(n=more)
    return text


def change_dir(target: str | None) -> tuple[bool, str]:
    """cd: (ok, message)."""
    sh = SHELL
    if not target or target == "~":
        path = _home()
    elif target == "-":
        path = sh.previous
    else:
        path = os.path.expanduser(target)
        if not os.path.isabs(path):
            path = os.path.join(sh.cwd, path)
    path = os.path.normpath(path)
    if not os.path.isdir(path):
        return False, tr("There is no folder “{folder}”.").format(folder=target)
    if not os.access(path, os.X_OK):
        return False, tr("I'm not allowed into “{folder}”.").format(folder=sh.show(path))
    sh.previous, sh.cwd = sh.cwd, path
    return True, tr("Now in {folder}.").format(folder=sh.show())


def run(command: str) -> tuple[bool, str]:
    """Runs a command classify() called "direct": (ok, what it printed)."""
    words = split(command)
    prog, args = words[0], _expand(words[1:], SHELL.cwd)
    if shutil.which(prog) is None:
        return False, tr("“{program}” is not installed.").format(program=prog)
    if prog == "ping":                     # a few packets, never an endless ping
        norm = []
        for a in args:
            norm += ["-c", a[2:]] if a.startswith("-c") and len(a) > 2 else [a]
        args = norm if "-c" in norm else ["-c", "4"] + norm
        i = args.index("-c")
        if i + 1 < len(args) and args[i + 1].isdigit():
            args[i + 1] = str(min(10, max(1, int(args[i + 1]))))
    if prog == "nmap":
        # a name is scanned at the address that was checked, never at
        # another address it may also have (or get later)
        args = [_nmap_literal(a) for a in args]
        if not any(a.lstrip("-").startswith("host-timeout") for a in args):
            args = ["--host-timeout", "60s"] + args
    if prog in ("systemctl", "journalctl") and "--no-pager" not in args:
        args = ["--no-pager"] + args
    if prog == "journalctl" and not any(a.startswith(("-n", "--lines")) for a in args):
        args = ["-n", "60"] + args
    if prog in ("cat", "head", "tail", "wc", "file", "stat"):
        for a in args:
            if a.startswith("-"):
                continue
            p = a if os.path.isabs(a) else os.path.join(SHELL.cwd, a)
            if prog in ("cat", "head", "tail", "wc") and os.path.exists(p) and not os.path.isfile(p):
                return False, tr("“{file}” is not a file I can show here.").format(file=a)
            if os.path.isfile(p) and os.path.getsize(p) > MAX_READ and prog == "cat":
                return False, tr("“{file}” is too big to show here: open it with the editor.").format(file=a)
    env = dict(os.environ, TERM="dumb", COLUMNS="100", NO_COLOR="1", SYSTEMD_COLORS="0",
               PAGER="cat", SYSTEMD_PAGER="cat")
    limit = READ_ONLY.get(prog, 10)
    try:
        code, out, why = _capture([prog] + args, SHELL.cwd, env, limit)
    except OSError as e:
        return False, str(e)
    if why == "time":
        return False, _tidy(out + "\n" + tr("(stopped after {n} seconds)").format(n=limit))
    if why == "size":
        return True, _tidy(out) + "\n" + tr("(stopped: it printed too much; run it in the terminal to see everything)")
    text = _tidy(out)
    return code == 0, text or tr("(no output)")


def _capture(argv, cwd, env, limit):
    """Runs argv and reads what it prints (output and errors together) for
    at most `limit` seconds and MAX_CAPTURE bytes: (exit code, text, why),
    why "" / "time" / "size". A command stopped early is killed with its
    children, so nothing keeps running and memory stays small."""
    p = subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT, start_new_session=True)
    data, why = bytearray(), ""
    deadline = time.monotonic() + limit
    with selectors.DefaultSelector() as sel:
        sel.register(p.stdout, selectors.EVENT_READ)
        while True:
            left = deadline - time.monotonic()
            if left <= 0 or not sel.select(left):
                why = "time"
                break
            chunk = os.read(p.stdout.fileno(), 65536)
            if not chunk:
                break
            data += chunk
            if len(data) >= MAX_CAPTURE:
                why = "size"
                break
    if why:
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except OSError:
            pass
    try:
        code = p.wait(timeout=5)
    except subprocess.TimeoutExpired:
        code = -1
    p.stdout.close()
    return code, bytes(data[:MAX_CAPTURE]).decode("utf-8", "replace"), why


def open_in_terminal(command: str) -> bool:
    """The command in a terminal window, in ZETA's folder, the command line
    shown first; the window stays open until Enter."""
    term = shutil.which("foot")
    if term is None:
        return False
    shell = shutil.which("bash") or "/bin/sh"
    script = ('printf "\\033[1m$ %s\\033[0m\\n" "$2"; eval "$2"; '
              'printf "\\n%s" "$1"; read _')
    try:
        subprocess.Popen([term, "--working-directory=" + SHELL.cwd, "-e", shell, "-c", script, "zeta",
                          tr("Press Enter to close."), command],
                         start_new_session=True, stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        return False
    return True
