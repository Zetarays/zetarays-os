#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for the hyprbars patch of hook 0400 (6.0): a title-bar drag snaps.

hyprbars takes the mouse button events of its title bar, so the Lua mouse
binds of hyprland.lua never see those drags. Hook 0400 patches the plugin
(hyprbars/barDeco.cpp) so that the start and the end of a title-bar drag run
zeta_drag_begin() and zeta_drag_end() of the Lua config. Checked here,
without the plugin source and without a compiler:

  - the patch embedded in the hook is a well-formed unified diff (hunk
    counts, order, offsets), so git apply reads it as written;
  - the hook applies it after the covered title bars fix and before make,
    fails the build if it does not apply, and leaves no file behind;
  - the patch calls only the two Lua globals, guarded, and both exist in
    /etc/skel's hyprland.lua and in the 6.0 migration block;
  - Settings describes the drag by the title bar.

Applying it to the real v0.55.0 source happens in the build (git apply
refuses any context that differs).

    python3 tools/tests/test_hyprbars_patch.py
"""
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG = os.path.realpath(os.path.join(HERE, "..", "..", "live-build", "config"))
HOOK = os.path.join(CONFIG, "hooks", "normal", "0400-zeta-hyprbars.hook.chroot")
INCLUDES = os.path.join(CONFIG, "includes.chroot")
SKEL_LUA = os.path.join(INCLUDES, "etc", "skel", ".config", "hypr", "hyprland.lua")
MIGRATION = os.path.join(INCLUDES, "usr", "share", "zeta", "migration", "update-6.0-snap-drag.json")
WINDOWS_PAGE = os.path.join(INCLUDES, "usr", "lib", "zeta", "ui", "windows_page.py")
HUNK = re.compile(r"^@@ -(\d+),(\d+) \+(\d+),(\d+) @@")
passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
        print("OK", name)
    else:
        failed += 1
        print("FAIL", name, detail)


def hunks(patch):
    """[(old start, old count, new start, new count, body lines)]."""
    out = []
    for line in patch.splitlines()[2:]:
        m = HUNK.match(line)
        if m:
            out.append(tuple(int(g) for g in m.groups()) + ([],))
        elif out:
            out[-1][4].append(line)
    return out


hook = open(HOOK, encoding="utf-8").read()
m = re.search(r"cat > \"\$DRAG_PATCH\" <<'EOF'\n(.*?)\nEOF\n", hook, re.S)
check("hook: the patch is embedded", m is not None)
patch = m.group(1) + "\n" if m else ""
lines = patch.splitlines()
check("patch: one file, hyprbars/barDeco.cpp",
      lines[:2] == ["--- a/hyprbars/barDeco.cpp", "+++ b/hyprbars/barDeco.cpp"], lines[:2])

found = hunks(patch)
check("patch: five hunks", len(found) == 5, len(found))
offset, end = 0, 0
for i, (a, alen, b, blen, body) in enumerate(found, 1):
    kinds = [x[:1] for x in body]
    check("hunk %d: only context, - and + lines" % i, set(kinds) <= {" ", "-", "+"}, set(kinds))
    check("hunk %d: old count" % i, kinds.count(" ") + kinds.count("-") == alen)
    check("hunk %d: new count" % i, kinds.count(" ") + kinds.count("+") == blen)
    check("hunk %d: after the previous one" % i, a > end, (a, end))
    check("hunk %d: new start follows the lines added before" % i, b == a + offset, (a, b, offset))
    check("hunk %d: adds only (nothing of hyprbars removed)" % i, "-" not in kinds)
    check("hunk %d: three lines of context each side" % i, kinds[:3] == [" "] * 3 and kinds[-3:] == [" "] * 3)
    offset += blen - alen
    end = a + alen - 1

added = "\n".join(x[1:] for _a, _b, _c, _d, body in found for x in body if x.startswith("+"))
calls = re.findall(r'zetaLua\("([^"]*)"\)', added)
check("patch: begin once, end twice (release, and a press after a lost release)",
      sorted(calls) == ["if zeta_drag_begin then zeta_drag_begin() end"] + 2 * ["if zeta_drag_end then zeta_drag_end() end"],
      calls)
check("patch: Lua runs only with the Lua config manager", "Config::CONFIG_LUA" in added)
check("patch: the config's error list is kept", "auto errors = LUA->m_errors" in added
      and "LUA->m_errors = std::move(errors)" in added)
check("patch: the Lua config manager header", "#include <hyprland/src/config/lua/ConfigManager.hpp>" in added)
check("patch: no tab, no trailing space in added lines",
      not re.search(r"\t| $", added, re.M))
context = "\n".join(x[1:] for _a, _b, _c, _d, body in found for x in body if x.startswith(" "))
check("patch: begin after the plugin starts the move", "changeMouseBindMode(MBIND_MOVE);" in context)
check("patch: end after the plugin ends the move", "changeMouseBindMode(MBIND_INVALID);" in context
      and '("0movewindow")' in context)
check("patch: independent of the covered title bars fix", "WINDOWATCURSOR" not in patch)

chain = hook[hook.index("if git clone"):hook.index("then\n", hook.index("if git clone"))]
steps = [s.strip() for s in chain.split("&&")]
apply_at = next((i for i, s in enumerate(steps) if s.startswith("git -C /tmp/hyprland-plugins apply")), -1)
check("hook: git apply in the build chain", apply_at > 0, steps)
check("hook: after the covered title bars fix", apply_at > next(i for i, s in enumerate(steps) if s.startswith("sed -i")))
check("hook: before make", apply_at < next(i for i, s in enumerate(steps) if s.startswith("make ")))
check("hook: checks the patched source", any("grep -q 'zeta_drag_begin'" in s for s in steps[apply_at:]))
check("hook: the patch file is removed", 'rm -rf /tmp/hyprland-plugins "$DRAG_PATCH"' in hook)

skel = open(SKEL_LUA, encoding="utf-8").read()
step = json.load(open(MIGRATION, encoding="utf-8"))["steps"][0]["text"]
for name in ("zeta_drag_begin", "zeta_drag_end"):
    check("hyprland.lua: global %s" % name, re.search(r"^    function %s\(\)" % name, skel, re.M) is not None)
    check("migration: global %s" % name, re.search(r"^    function %s\(\)" % name, step, re.M) is not None)

page = open(WINDOWS_PAGE, encoding="utf-8").read()
check("Settings: the drag by the title bar", 'tr("Drag a window by its title bar, or anywhere while holding Super' in page)

# build.sh stops when the hook's success line is missing: the two must agree
build = open(os.path.join(HERE, "..", "..", "build.sh"), encoding="utf-8").read()
import re as _re
_m = _re.search(r'grep -q "([^"]*title bars[^"]*)" "\$LOG"', build)
check("build.sh checks the hook's success line", _m is not None and _m.group(1) in hook, _m and _m.group(1))
print("%d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
