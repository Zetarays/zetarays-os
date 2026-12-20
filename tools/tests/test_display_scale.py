#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for usr/local/bin/zeta-display-scale against a fake /sys/class/drm:
one scale per screen (--all, --lua), the main screen's scale unchanged, the
scale chosen by hand in Settings > Appearance respected by --refresh.

    python3 tools/tests/test_display_scale.py
"""
import contextlib
import importlib.machinery
import importlib.util
import io
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
CHROOT = os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot")
SCRIPT = os.path.join(CHROOT, "usr", "local", "bin", "zeta-display-scale")
sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))
loader = importlib.machinery.SourceFileLoader("zeta_display_scale", SCRIPT)
spec = importlib.util.spec_from_loader("zeta_display_scale", loader)
Z = importlib.util.module_from_spec(spec)
loader.exec_module(Z)

passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
    else:
        failed += 1
        print("FAIL", name, detail)


def edid(width_cm):
    data = bytearray(128)
    data[:8] = b"\x00\xff\xff\xff\xff\xff\xff\x00"
    data[21] = width_cm
    return bytes(data)


def connector(root, name, status, mode="", width_cm=None):
    d = os.path.join(root, name)
    os.makedirs(d)
    with open(os.path.join(d, "status"), "w") as f:
        f.write(status + "\n")
    with open(os.path.join(d, "modes"), "w") as f:
        f.write(mode + ("\n" if mode else ""))
    if width_cm is not None:
        with open(os.path.join(d, "edid"), "wb") as f:
            f.write(edid(width_cm))


def run(*argv):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        Z.main(list(argv))
    return out.getvalue()


with tempfile.TemporaryDirectory() as tmp:
    drm = os.path.join(tmp, "drm")
    os.makedirs(drm)
    Z.DRM = drm

    # one laptop screen, 2880x1800 on 30 cm: about 244 DPI, scale 2
    connector(drm, "card0-eDP-1", "connected", "2880x1800", 30)
    check("single screen: main scale", run() == "2\n", repr(run()))
    check("single screen: --all", run("--all") == "eDP-1 2\n", repr(run("--all")))
    check("single screen: --lua", run("--lua") == 'return { scale = 2, outputs = { ["eDP-1"] = 2 } }\n',
          repr(run("--lua")))

    # plus an external 1920x1080 monitor on 53 cm (about 92 DPI): "DP-1"
    # sorts before "eDP-1", so it is the main screen, but the laptop keeps 2
    connector(drm, "card0-DP-1", "connected", "1920x1080", 53)
    connector(drm, "card0-HDMI-A-1", "disconnected")
    connector(drm, "card1-Virtual-1", "connected", "1280x800")          # no EDID: 1
    connector(drm, "card0-Writeback-1", "unknown")
    check("two screens: main scale as before", run() == "1\n", repr(run()))
    check("two screens: --all", run("--all") == "DP-1 1\neDP-1 2\nVirtual-1 1\n", repr(run("--all")))
    lua = run("--lua")
    check("two screens: --lua",
          lua == 'return { scale = 1, outputs = { ["DP-1"] = 1, ["eDP-1"] = 2, ["Virtual-1"] = 1 } }\n',
          repr(lua))

    # a connected screen without modes yet is skipped, not fatal
    connector(drm, "card0-DP-2", "connected", "")
    check("screen without modes skipped", "DP-2" not in run("--all"))

    # nothing connected
    Z.DRM = os.path.join(tmp, "empty")
    check("no screen: main 1", run() == "1\n")
    check("no screen: --lua", run("--lua") == "return { scale = 1, outputs = {  } }\n", repr(run("--lua")))

    # scale chosen by hand (Settings > Appearance): --refresh leaves the file alone
    scale_file = os.path.join(tmp, "scale")
    Z.SCALE_FILE = scale_file
    check("no scale file: automatic", not Z.chosen_by_hand())
    for value, by_hand in (("auto", False), ("1.25", True), ("2", True), ("", False), ("abc", False),
                           (".", False), ("0", False)):
        with open(scale_file, "w") as f:
            f.write(value + "\n")
        check("chosen by hand: %r" % value, Z.chosen_by_hand() == by_hand)
    Z.HYPRCFG = os.path.join(tmp, "hypr")
    with open(scale_file, "w") as f:
        f.write("1.5\n")
    check("refresh by hand: nothing written", Z.refresh() == 0
          and not os.path.exists(os.path.join(Z.HYPRCFG, "zeta_monitor.lua")))

    # connector names: card prefix removed, odd names never reach the Lua file
    check("connector name", Z.connector_name("/sys/class/drm/card12-HDMI-A-2") == "HDMI-A-2")
    check("odd name left out", Z.lua_text([("DP-1", 1.0), ('x"]=1}', 2.0)])
          == 'return { scale = 1, outputs = { ["DP-1"] = 1 } }\n')

print("display scale: %d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
