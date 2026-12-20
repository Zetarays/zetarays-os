#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""The session without 3D acceleration (usr/local/bin/zeta-installer-x):
matchbox must really start, or the installer window stays small and gets no
keyboard focus (VM-A, 19 Dec: "-theme ZETA RAYS" was two words, matchbox
printed its usage and exited).

    python3 tools/tests/test_installer_x.py
"""
import os
import re
import shlex
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
CHROOT = os.path.realpath(os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot"))
SCRIPT = os.path.join(CHROOT, "usr/local/bin/zeta-installer-x")
# the options matchbox-window-manager 1.2 accepts, each followed by one value
OPTIONS = {"-display", "-theme", "-use_titlebar", "-use_cursor", "-use_lowlight", "-use_dialog_mode",
           "-use_desktop_mode", "-use_super_modal", "-force_dialogs", "-kbdconfig"}

passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
        print("ok   " + name)
    else:
        failed += 1
        print("FAIL " + name + ("  " + str(detail) if detail else ""))


src = open(SCRIPT, encoding="utf-8").read()
lines = [ln.strip() for ln in src.splitlines() if re.match(r"\s*matchbox-window-manager\b", ln)]
check("matchbox is started for the live and the installed system", len(lines) == 2, lines)
for ln in lines:
    words = shlex.split(ln.rstrip("&").strip())[1:]
    pairs = list(zip(words[0::2], words[1::2]))
    check("every option known and followed by one value: " + ln,
          len(words) % 2 == 0 and all(k in OPTIONS and not v.startswith("-") for k, v in pairs), words)
    theme = dict(pairs).get("-theme")
    check("the theme exists: %s" % theme,
          theme is not None and os.path.isfile(os.path.join(CHROOT, "usr/share/themes", theme, "matchbox", "theme.xml")))

print("\n%d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
