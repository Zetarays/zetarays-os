#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""The login screen (SDDM theme zeta): the wallpaper is really drawn, and
the user is shown by the full name.

A child with a negative z is painted under its parent's own color, so the
wallpaper behind the login stayed invisible from 3.5 to 6.0 (VM-A, 19 Dec).
The screen showed the login name ("zeta") instead of the full name ("Anna",
VM-A): it shows SDDM's RealNameRole when set, and signs in with the login
name. realNameOf() is also run in node with a fake userModel when node is
there (skipped otherwise: the plain CI container has none).
"""
import json
import os
import re
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
THEME = os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot",
                     "usr", "share", "sddm", "themes", "zeta")
FAILS = []


def check(ok, name):
    print(("ok   " if ok else "FAIL ") + name)
    if not ok:
        FAILS.append(name)


qml = open(os.path.join(THEME, "Main.qml"), encoding="utf-8").read()
conf = open(os.path.join(THEME, "theme.conf"), encoding="utf-8").read()
check(not re.search(r"\bz:\s*-", qml), "no item with a negative z (it would hide under the root's black)")
first = qml.index("Image {")
check(qml.index("id: wallpaper") > first and not re.search(r"^\s{4}\w+\s*\{", qml[:first].split("Rectangle {", 1)[1], re.M),
      "the wallpaper is the root's first child (drawn first, under the rest)")
m = re.search(r"^background=(\S+)", conf, re.M)
image = m and os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot", m.group(1).lstrip("/"))
check(bool(image) and os.path.isfile(image), "theme.conf background names a wallpaper in the image")

# --- the name on the screen: the full name, the login with the login name -------
check(re.search(r"property string userLabel:\s*realNameOf\(root\.userName\)", qml) is not None,
      "the name shown follows the user chosen (userLabel from userName)")
name_text = re.search(r"Text \{[^{}]*visible: !root\.otherUser[^{}]*\}", qml)
check(bool(name_text) and "text: root.userLabel" in name_text.group(0)
      and "elide: Text.ElideRight" in name_text.group(0),
      "the name under the picture is the full name, cut when long")
check(re.search(r"sddm\.login\(root\.userName,", qml) is not None and "sddm.login(root.userLabel" not in qml,
      "signing in uses the login name, never the full name")
fn = re.search(r"\n    function realNameOf\(name\) \{\n.*?\n    \}\n", qml, re.S)
check(bool(fn) and "Qt.UserRole + 2" in fn.group(0), "realNameOf reads SDDM's RealNameRole (UserRole + 2)")
node = shutil.which("node")
if fn and node:
    users = [["zeta", "Anna"], ["luca", ""], ["mario", "  "]]
    script = """
const Qt = {UserRole: 256};
const users = %s;
const userModel = {count: users.length, index: (i, c) => i,
                   data: (i, role) => role === Qt.UserRole + 1 ? users[i][0] : users[i][1]};
%s
console.log(JSON.stringify(["zeta", "luca", "mario", "root"].map(realNameOf)));
""" % (json.dumps(users), fn.group(0))
    out = subprocess.run([node, "-e", script], capture_output=True, text=True, timeout=30)
    got = json.loads(out.stdout or "null") if out.returncode == 0 else out.stderr
    check(got == ["Anna", "luca", "mario", "root"],
          "realNameOf: the full name, else the login name (none, blank, not listed): %s" % (got,))
else:
    print("skip realNameOf in node (no node here)")
print("\n%d failed" % len(FAILS) if FAILS else "\nall passed")
sys.exit(1 if FAILS else 0)
