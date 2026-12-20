#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for snap while dragging (6.0), the parts outside Lua:

  - zeta-snap preview: the lines hyprland.lua writes are understood, anything
    else (a line being written, odd names) changes nothing;
  - Settings > Windows & Multitasking: the "snap_drag" switch is saved in
    zeta_windows.lua, an older file without it keeps the default (on);
  - the 6.0 migration block for a hyprland.lua the user changed is exactly the
    /etc/skel block, and the 5.1 file has every name the block needs.

The Lua logic is tested by tools/tests/test-window-snap.lua and
test-hyprland-config.lua.

    python3 tools/tests/test_snap_drag.py
"""
import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
import re
import sys
import tempfile
import types

HERE = os.path.dirname(os.path.abspath(__file__))
INCLUDES = os.path.realpath(os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot"))
SKEL_LUA = os.path.join(INCLUDES, "etc", "skel", ".config", "hypr", "hyprland.lua")
MIGRATION = os.path.join(INCLUDES, "usr", "share", "zeta", "migration")
passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
        print("OK", name)
    else:
        failed += 1
        print("FAIL", name, detail)


# ---------------------------------------------------------------- zeta-snap preview
def load_snap():
    """zeta-snap runs its command line when loaded: "list" prints and exits,
    after every function is defined."""
    path = os.path.join(INCLUDES, "usr", "local", "bin", "zeta-snap")
    loader = importlib.machinery.SourceFileLoader("zeta_snap", path)
    mod = importlib.util.module_from_spec(importlib.util.spec_from_loader("zeta_snap", loader))
    argv = sys.argv
    sys.argv = ["zeta-snap", "list"]
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            loader.exec_module(mod)
    except SystemExit:
        pass
    finally:
        sys.argv = argv
    return mod


Z = load_snap()
check("preview: show", Z.preview_state("show eDP-1 8 40 944 452\n") == ("show", "eDP-1", 8, 40, 944, 452))
check("preview: a screen on the left of the layout", Z.preview_state("show DP-2 -8 0 10 10")[2] == -8)
check("preview: hide", Z.preview_state("hide\n") == ("hide",))
check("preview: end", Z.preview_state("end") == ("end",))
for bad in ("", "sho", "show eDP-1 8 40 944", "show eDP-1 8 40 0 452", "show a;b 1 1 1 1",
            "show eDP-1 8 40 944 452 9", "show eDP-1 x 40 944 452"):
    check("preview: ignored %r" % bad, Z.preview_state(bad) is None)
with tempfile.TemporaryDirectory() as d:
    Z.PREVIEW_FILE = os.path.join(d, "zeta-snap-preview")
    check("preview: no file means the drag is over", Z._read_preview() == ("end",))
    with open(Z.PREVIEW_FILE, "w") as f:
        f.write("show HDMI-A-1 8 8 468 452\n")
    check("preview: read from the file", Z._read_preview() == ("show", "HDMI-A-1", 8, 8, 468, 452))
_argv, sys.argv = sys.argv, ["zeta-snap", "preview"]
check("zeta-snap: preview goes on to the window", Z.cli() is None)
sys.argv = _argv


# ---------------------------------------------------------------- Settings
class _Meta(type):
    def __getattr__(cls, _name):
        return cls


class _Any(metaclass=_Meta):
    def __init__(self, *_a, **_k):
        pass


class _Repo(types.ModuleType):
    def __getattr__(self, _name):
        return _Any


gi = types.ModuleType("gi")
gi.require_version = lambda *_a: None
gi.repository = _Repo("gi.repository")
sys.modules["gi"], sys.modules["gi.repository"] = gi, gi.repository
sys.path.insert(0, os.path.join(INCLUDES, "usr", "lib", "zeta"))
from ui import windows_page as W  # noqa: E402

check("settings: on by default", W.DEFAULTS["snap_drag"] is True)
text = W.lua_text(dict(W.DEFAULTS, snap_drag=False))
check("settings: saved for hyprland.lua", "snap_drag = false," in text, text)
check("settings: on is saved too", "snap_drag = true," in W.lua_text(dict(W.DEFAULTS)))
with tempfile.TemporaryDirectory() as d:
    W.PREFS = os.path.join(d, "windows.json")
    with open(W.PREFS, "w") as f:
        json.dump({"memory": False, "focus_follows_pointer": True}, f)        # written by 5.1
    prefs = W.load()
    check("settings: a 5.1 file keeps its choices", prefs["memory"] is False and prefs["focus_follows_pointer"])
    check("settings: a 5.1 file has snap while dragging on", prefs["snap_drag"] is True)
    with open(W.PREFS, "w") as f:
        json.dump({"snap_drag": "no"}, f)
    check("settings: a wrong value is not taken", W.load()["snap_drag"] is True)


# ---------------------------------------------------------------- migration
skel = open(SKEL_LUA, encoding="utf-8").read()
start = skel.index("-- Snap while dragging: Super + drag")
end_mark = 'description = "zeta-drag:end" })\nend\n'
block = skel[start:skel.index(end_mark, start) + len(end_mark)]
data = json.load(open(os.path.join(MIGRATION, "update-6.0-snap-drag.json"), encoding="utf-8"))
steps = data["steps"]
check("migration: one append step on hyprland.lua", len(steps) == 1 and steps[0]["kind"] == "append"
      and steps[0]["where"] == ["~/.config/hypr/hyprland.lua"])
step = steps[0]
check("migration: skipped by a file that has it", step["unless"] in block and step["unless"] in skel)
check("migration: exactly the /etc/skel block", block in step["text"])
check("migration: scoped in do ... end", "\ndo\n" in block and block.rstrip().endswith("\nend"))
check("migration: runs after 6.0-0-defaults (name order)",
      sorted(["update-6.0-snap-drag.json", "update-6.0-0-defaults.json"])[0] == "update-6.0-0-defaults.json")
base = open(os.path.join(MIGRATION, "base-5.1", "hyprland.lua"), encoding="utf-8").read()
for decl in (r"^local zs_lib\b", r"^local zs_snapper\b", r"^local zg_lib\b", r"^local function zeta_areas\(",
             r"^local function zeta_snapshot\(", r"^local zeta_user\b", r"^local ZG_BAR\b",
             r"^function zeta_snap\("):
    check("migration: the 5.1 file has %s" % decl.strip("^\\b("), re.search(decl, base, re.M) is not None)
check("migration: not in the 5.1 file yet", step["unless"] not in base)

print("%d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
