#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""What goes first when memory runs out (docs/ARCHITECTURE.md, "Memory pressure").

- the background jobs of the user (index, search by meaning, photo
  descriptions) have memory limits and the highest OOM score: earlyoom and
  the kernel stop them before anything the user sees;
- the AI engines come next, the other user services after them;
- no user unit asks for a score below 100: the user's service manager runs
  at 100 and may not go lower, so systemd would ignore it;
- earlyoom's --avoid list names the session's own programs (bar,
  notifications, panels, ZETA, her voice) by their real process names.
"""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
CHROOT = os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot")
UNIT_DIRS = ("usr/lib/systemd/user", "etc/skel/.config/systemd/user")
BACKGROUND = ("zeta-index.service", "zeta-index-first.service", "zeta-index-watch.service",
              "zeta-semantic.service", "zeta-photos-describe.service")
ENGINES = ("zeta-ai-engine.service", "zeta-colibri.service")
SESSION = ("Hyprland", "hyprlock", "Xwayland", "waybar", "mako", "swaybg", "zeta-panels", "zeta-core",
           "zeta-wake", "zeta-switcher", "zeta-minimize", "zeta-workspaces", "zeta-desktop", "zeta-emergency")
USER_MANAGER_SCORE = 100        # OOMScoreAdjust= of user@.service (systemd 250 and later)
failed = 0


def check(name, cond, detail=""):
    global failed
    print(("ok   " if cond else "FAIL ") + name + ("" if cond else ": " + str(detail)))
    if not cond:
        failed += 1


def units():
    out = {}
    for d in UNIT_DIRS:
        folder = os.path.join(CHROOT, d)
        for name in sorted(os.listdir(folder)):
            if name.endswith(".service"):
                with open(os.path.join(folder, name), encoding="utf-8") as f:
                    out[name] = dict(re.findall(r"^(\w+)=(.*)$", f.read(), re.M))
    return out


def size(value):
    """Bytes of a systemd size (512M, 1G); None for a percentage."""
    m = re.fullmatch(r"(\d+)([KMG])", value or "")
    return int(m.group(1)) << {"K": 10, "M": 20, "G": 30}[m.group(2)] if m else None


U = units()
for name, keys in U.items():
    if "OOMScoreAdjust" in keys:
        score = int(keys["OOMScoreAdjust"])
        check("%s: score %d not below the user manager's" % (name, score), USER_MANAGER_SCORE <= score <= 1000)
for name in BACKGROUND:
    keys = U.get(name, {})
    check("%s: background job, stopped first" % name, int(keys.get("OOMScoreAdjust", 0)) >= 800, keys)
    check("%s: has a memory limit" % name, "MemoryMax" in keys, keys)
for name in ENGINES:
    score = int(U.get(name, {}).get("OOMScoreAdjust", 0))
    check("%s: after the background jobs, before the rest" % name, USER_MANAGER_SCORE < score < 800, score)
photos = U["zeta-photos-describe.service"]
check("photo descriptions: MemoryHigh below MemoryMax",
      size(photos.get("MemoryHigh")) and size(photos.get("MemoryHigh")) < size(photos.get("MemoryMax")), photos)

with open(os.path.join(CHROOT, "etc", "default", "earlyoom"), encoding="utf-8") as f:
    args = re.search(r"^EARLYOOM_ARGS=(.*)$", f.read(), re.M).group(1)
avoid = re.search(r"--avoid \^\(([^)]*)\)\$", args).group(1).split("|")
prefer = re.search(r"--prefer \^\(([^)]*)\)\$", args).group(1).split("|")
for name in SESSION:
    check("earlyoom avoids %s" % name, name in avoid)
check("earlyoom: no name both avoided and preferred", not set(avoid) & set(prefer), set(avoid) & set(prefer))
check("earlyoom: no spaces or quotes in the names (systemd does not parse them there)",
      not re.search(r"[\s'\"]", "".join(avoid + prefer)), avoid + prefer)

# The avoided names must be the real process names: a Python program that
# starts itself again (gtk4-layer-shell must be preloaded) through
# "python3 SCRIPT" is named "python3", and earlyoom never matches it (VM run
# of 19 Dec: zeta-panels, zeta-switcher, zeta-minimize and zeta-desktop were
# all "python3"). They re-execute the script itself, whose #! line picks
# the interpreter.
REEXEC = re.compile(r"os\.execv[e]?\(\s*(sys\.executable|\"/usr/bin/python3\")")
PROGRAMS = {"zeta-panels": "usr/local/bin/zeta-panels", "zeta-switcher": "usr/local/bin/zeta-switcher",
            "ui/popup.py (zeta-minimize, zeta-desktop, panels)": "usr/lib/zeta/ui/popup.py",
            "zeta-emergency": "usr/local/bin/zeta-emergency"}
for label, rel in PROGRAMS.items():
    with open(os.path.join(CHROOT, rel), encoding="utf-8") as f:
        src = f.read()
    hits = [ln.strip() for ln in src.splitlines() if REEXEC.search(ln)]
    if rel.endswith("zeta-panels") or rel.endswith("popup.py"):
        # the interpreter only as the fallback, after the script itself
        own = src.find("os.execve(me,") if rel.endswith("zeta-panels") else src.find("os.execve(path, argv")
        check("%s: re-executes itself by its own path first" % label,
              own != -1 and all(src.find(h) > own or "path, argv" in h for h in hits), hits)
    else:
        check("%s: re-executes itself by its own path, never as python3 SCRIPT" % label, not hits, hits)
sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))
import importlib.util  # noqa: E402
spec = importlib.util.spec_from_file_location("popup_t", os.path.join(CHROOT, "usr/lib/zeta/ui/popup.py"))
popup = importlib.util.module_from_spec(spec)
try:
    spec.loader.exec_module(popup)
    me = os.path.abspath(__file__)          # executable test script: run by its own path
    path, argv = popup.self_command([me, "--x"])
    check("popup.self_command: an executable script runs itself",
          (path, argv) == (me, [me, "--x"]) if os.access(me, os.X_OK) else path == sys.executable, (path, argv))
    path, argv = popup.self_command(["/nonexistent/zeta-thing", "a"])
    check("popup.self_command: otherwise the interpreter", path == sys.executable
          and argv == [sys.executable, "/nonexistent/zeta-thing", "a"], (path, argv))
except ImportError as e:                    # ui.theme needs nothing else; tolerate a stripped tree
    check("popup.py imports", False, e)

# an AI engine leaves after its idle time from the last use: a last-use stamp
# in the future (the clock stepped back after the model was loaded, as when
# network time corrects a clock kept in local time) counts as now, or an idle
# model would stay in memory an hour longer (VM-A, VMware, 19 Dec)
import tempfile  # noqa: E402
import time  # noqa: E402
from importlib.machinery import SourceFileLoader  # noqa: E402
for rel in ("usr/libexec/zeta-ai-engine", "usr/libexec/zeta-colibri-engine"):
    name = os.path.basename(rel)
    try:
        loader = SourceFileLoader(name.replace("-", "_") + "_t", os.path.join(CHROOT, rel))
        spec = importlib.util.spec_from_loader(loader.name, loader)
        eng = importlib.util.module_from_spec(spec)
        loader.exec_module(eng)
    except Exception as e:  # noqa: BLE001 - reported as a failure
        check("%s imports" % name, False, e)
        continue
    with tempfile.TemporaryDirectory() as tmp:
        eng.LAST_USE = os.path.join(tmp, "last-use")
        with open(eng.LAST_USE, "w") as f:
            f.write("600")
        future = time.time() + 3600
        os.utime(eng.LAST_USE, (future, future))
        last, idle = eng.idle_limit()
        check("%s: a last use in the future counts as now" % name, abs(last - time.time()) < 5 and idle == 600,
              (last, idle))
        check("%s: and the stamp is set back to now" % name, os.stat(eng.LAST_USE).st_mtime < future - 3000)
        past = time.time() - 900
        os.utime(eng.LAST_USE, (past, past))
        check("%s: a past last use is kept" % name, abs(eng.idle_limit()[0] - past) < 1)

# mako is started by zeta-session (oom_score_adj 0, on earlyoom's avoid list):
# "zeta-appearance apply" runs before it at login and must not call makoctl
# then, or D-Bus starts mako in dbus.service at 200 (VM-A, every run, 19 Dec)
app = open(os.path.join(CHROOT, "usr/local/bin/zeta-appearance"), encoding="utf-8").read()
calls = [m.start() for m in re.finditer(r'_run\(\["makoctl"', app)]
check("zeta-appearance: makoctl only when mako is running",
      calls and all("mako_running()" in app[max(0, c - 300):c] for c in calls), calls)
sess = open(os.path.join(CHROOT, "usr/local/bin/zeta-session"), encoding="utf-8").read()
check("zeta-session: appearance applied before mako is started",
      sess.find("zeta-appearance apply") < sess.find("supervise notifications"))
body = sess[sess.find("notifications() {"):sess.find("supervise notifications")]
check("zeta-session: a new mako gets Do Not Disturb back once it owns its name",
      "do-not-disturb" in body and "NameHasOwner" in body and "zeta-dnd on" in body
      and body.find("NameHasOwner") < body.find("zeta-dnd on"))

print("test_memory_limits: %s" % ("OK" if not failed else "%d FAILED" % failed))
sys.exit(1 if failed else 0)
