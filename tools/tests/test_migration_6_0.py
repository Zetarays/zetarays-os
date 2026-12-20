#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for the 6.0 migration of a user's settings (zeta-migrate-user with
usr/share/zeta/migration/update-6.0-*.json), from the 5.1 hyprland.lua
(migration/base-5.1/hyprland.lua, the released file):

  - a hyprland.lua the user never changed becomes the 6.0 one;
  - a changed one keeps every line of the user and gets the new shortcuts
    (Super+Shift+Space: ZETA looks at an area; the Copilot, assistant and
    launch keys talk with ZETA), the NVIDIA include block, the same lines as
    /etc/skel, and the line that runs ZETA's shortcuts changed in Settings;
  - a key the user already bound, also inside the block of an earlier
    release, is never bound twice;
  - running again (also with --force) changes nothing.

No Lua here: the block is compared with the /etc/skel lines.

    python3 tools/tests/test_migration_6_0.py
"""
import glob
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
INCLUDES = os.path.realpath(os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot"))
MIGRATION = os.path.join(INCLUDES, "usr", "share", "zeta", "migration")
SKEL = os.path.join(INCLUDES, "etc", "skel")
REL = ".config/hypr/hyprland.lua"
OLD = open(os.path.join(MIGRATION, "base-5.1", "hyprland.lua"), encoding="utf-8").read()
NEW = open(os.path.join(SKEL, REL), encoding="utf-8").read()
TEXT_KEY = 'hl.bind(mod .. " + SHIFT + SPACE", hl.dsp.exec_cmd("zeta-text-capture --zeta"))'
INCLUDE = "/etc/zeta/hypr/nvidia.lua"
# the Copilot, assistant and launch keys (they talk with ZETA)
TALK_KEYS = ['hl.bind("SUPER + SHIFT + XF86TouchpadOff", hl.dsp.exec_cmd("zeta-core --talk"))',
             'hl.bind("XF86Assistant",        hl.dsp.exec_cmd("zeta-core --talk"))',
             'hl.bind("XF86Launch1",          hl.dsp.exec_cmd("zeta-core --talk"))']
# the line that runs ZETA's shortcuts changed in Settings
SHORTCUTS = 'pcall(dofile, os.getenv("HOME") .. "/.config/hypr/zeta_shortcuts.lua")'
TMP = tempfile.mkdtemp(prefix="zeta-migration-60-")
passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
        print("OK", name)
    else:
        failed += 1
        print("FAIL", name, detail)


def nvidia_block(text):
    """The lines of the NVIDIA include block, stripped, from its comment to
    the last «end» of the if (without the «do» that scopes the appended one)."""
    lines = [x.strip() for x in text.splitlines() if x.strip() != "do"]
    start = next(i for i, x in enumerate(lines) if x.startswith("-- NVIDIA driver installed"))
    out = []
    for x in lines[start:]:
        out.append(x)
        if x == "end" and out.count("end") == 2:
            return out
    return out


# ---------------------------------------------------------------- the data
defaults = json.load(open(os.path.join(MIGRATION, "update-6.0-0-defaults.json"), encoding="utf-8"))
steps = {s["kind"]: s for s in defaults["steps"]}
check("defaults: from 5.1", defaults["description"].startswith("ZETA RAYS 5.1 to 6.0"))
check("defaults: the 5.1 hyprland.lua counts as never changed",
      hashlib.sha256(OLD.encode()).hexdigest() in steps["skel"]["files"].get(REL, []))
check("defaults: lua-append against base-5.1", steps["lua-append"]["base"] ==
      "/usr/share/zeta/migration/base-5.1/hyprland.lua" and steps["lua-append"]["marker"] == "ZETA RAYS 6.0")
nvidia = json.load(open(os.path.join(MIGRATION, "update-6.0-nvidia.json"), encoding="utf-8"))["steps"]
check("nvidia: one append step on hyprland.lua", len(nvidia) == 1 and nvidia[0]["kind"] == "append"
      and nvidia[0]["where"] == ["~/" + REL] and nvidia[0]["unless"] == INCLUDE)
check("nvidia: 6.0-0-defaults runs first (name order)",
      sorted(["update-6.0-nvidia.json", "update-6.0-0-defaults.json"])[0] == "update-6.0-0-defaults.json")
order = sorted(os.path.basename(f) for f in glob.glob(os.path.join(MIGRATION, "update-6.0-*.json")))
check("shortcuts: the loader of the user's own shortcuts runs after every other 6.0 step",
      order[-1] == "update-6.0-z-shortcuts.json", order)
check("skel: Super+Shift+Space is new in 6.0", TEXT_KEY in NEW and TEXT_KEY not in OLD)
check("skel: the NVIDIA block is new in 6.0", INCLUDE in NEW and INCLUDE not in OLD)
block = nvidia[0]["text"]
check("nvidia: the same lines as /etc/skel", nvidia_block(block) == nvidia_block(NEW),
      (nvidia_block(block), nvidia_block(NEW)))
check("nvidia: inside do ... end (its locals stay in the block)",
      "\ndo\n" in block and block.rstrip().splitlines()[-2] == "end")
check("nvidia: its marker is not the lua-append marker", "ZETA RAYS 6.0" not in block)

# ---------------------------------------------------------------- a run
mig_dir = os.path.join(TMP, "migration")
os.makedirs(mig_dir)
shutil.copytree(os.path.join(MIGRATION, "base-5.1"), os.path.join(mig_dir, "base-5.1"))
for fn in glob.glob(os.path.join(MIGRATION, "update-6.0-*.json")):
    t = open(fn, encoding="utf-8").read().replace("/usr/share/zeta/migration", mig_dir)
    open(os.path.join(mig_dir, os.path.basename(fn)), "w", encoding="utf-8").write(t)
src = open(os.path.join(INCLUDES, "usr/libexec/zeta-migrate-user"), encoding="utf-8").read()
src = src.replace('"/etc/skel"', repr(SKEL)).replace('"/usr/share/zeta/migration"', repr(mig_dir))
script = os.path.join(TMP, "zeta-migrate-user")
open(script, "w", encoding="utf-8").write(src)


def home_with(text):
    home = tempfile.mkdtemp(prefix="home-", dir=TMP)
    os.makedirs(os.path.join(home, os.path.dirname(REL)))
    open(os.path.join(home, REL), "w", encoding="utf-8").write(text)
    return home


def migrate(home, *args):
    p = subprocess.run([sys.executable, script] + list(args), capture_output=True, text=True,
                       env=dict(os.environ, HOME=home))
    return p.returncode, p.stdout + p.stderr, open(os.path.join(home, REL), encoding="utf-8").read()


# never changed: the 6.0 file as it is
home = home_with(OLD)
rc, out, lua = migrate(home)
check("untouched: rc 0", rc == 0, out)
check("untouched: becomes the 6.0 hyprland.lua", lua == NEW)
check("untouched: no block added", "ZETA RAYS 6.0" not in lua and lua.count(INCLUDE) == 1)

# changed: the user's lines stay, the new ones come once
MINE = '\n-- my own key\nhl.bind(mod .. " + F12", hl.dsp.exec_cmd("kitty"))\n'
home = home_with(OLD + MINE)
rc, out, lua = migrate(home)
check("changed: rc 0", rc == 0, out)
check("changed: the user's file is kept", lua.startswith(OLD.rstrip("\n")) and MINE.strip() in lua)
check("changed: Super+Shift+Space added once, inside pcall",
      lua.count(TEXT_KEY) == 1 and "pcall(function() %s end)" % TEXT_KEY in lua, lua[-1200:])
check("changed: the NVIDIA block added once", lua.count(INCLUDE) == 1 and nvidia_block(lua) == nvidia_block(NEW))
check("changed: shortcuts block before the NVIDIA block",
      lua.index("ZETA RAYS 6.0") < lua.index("NVIDIA driver settings"))
check("changed: the Copilot, assistant and launch keys added once, inside pcall",
      all(lua.count(k) == 1 and "pcall(function() %s end)" % k in lua for k in TALK_KEYS))
check("changed: ZETA's shortcuts from Settings run once, after the NVIDIA block",
      lua.count(SHORTCUTS) == 1 and lua.index(SHORTCUTS) > lua.index("NVIDIA driver settings"))
check("skel: the same line for ZETA's shortcuts", NEW.count(SHORTCUTS) == 1)
check("changed: a backup of the old file", os.path.isfile(os.path.join(home, ".local/state/zeta/migration-backup", REL)))
check("changed: the new version kept for comparison",
      os.path.isfile(os.path.join(home, ".local/state/zeta/migration-new", REL)))
check("changed: the blocks are scoped (NVIDIA, snap while dragging)",
      lua.count("\ndo\n") == OLD.count("\ndo\n") + 2)
rc, out, again = migrate(home)
check("again: nothing to do", rc == 0 and out.strip() == "" and again == lua, out)
rc, out, forced = migrate(home, "--force")
check("again with --force: the file does not change", rc == 0 and forced == lua, forced[-800:])

# a key the user already bound keeps the user's command
OWN = '\nhl.bind(mod .. " + SHIFT + SPACE", hl.dsp.exec_cmd("my-launcher"))\n'
home = home_with(OLD + OWN)
rc, out, lua = migrate(home)
check("own key: not bound twice", TEXT_KEY not in lua and OWN.strip() in lua, lua[-800:])

# bound in the block of an earlier release (a 4.5 computer that jumped to
# 6.0: update-5.0-0-defaults ran first, against the 6.0 /etc/skel)
EARLIER = ("\n-- >>> ZETA RAYS 5.0: new shortcuts, added when the system was upgraded.\n"
           "pcall(function() %s end)\n-- <<< ZETA RAYS 5.0\n" % TEXT_KEY)
home = home_with(OLD + EARLIER)
rc, out, lua = migrate(home)
check("earlier block: the key is not bound again", lua.count(TEXT_KEY) == 1, lua[-800:])

# a file that already reads the include (the user copied the block)
home = home_with(OLD + "\n-- mine\n" + "\n".join(nvidia_block(NEW)) + "\n")
rc, out, lua = migrate(home)
check("include already there: not added again", lua.count(INCLUDE) == 1)

# the user's own shortcuts from Settings (zeta_shortcuts.lua) are never touched
home = home_with(OLD + MINE)
own = os.path.join(home, ".config/hypr/zeta_shortcuts.lua")
open(own, "w", encoding="utf-8").write('hl.bind("SUPER + F9", hl.dsp.exec_cmd("my-tool"))\n')
rc, out, lua = migrate(home)
check("own shortcuts file untouched", open(own, encoding="utf-8").read() ==
      'hl.bind("SUPER + F9", hl.dsp.exec_cmd("my-tool"))\n')
check("own shortcuts run after every bind of the file", lua.rstrip().count(SHORTCUTS) == 1 and not [
    x for x in lua[lua.index(SHORTCUTS):].splitlines()[1:] if "hl.bind(" in x], lua[-600:])

# a 5.0 user: the 5.1 steps run first, then the 6.0 ones (5.0 sorts before)
REL50 = os.path.join(HERE, "..", "..", ".cache", "published-5.0-config", "includes.chroot", "etc", "skel")
if os.path.isdir(REL50):
    for fn in glob.glob(os.path.join(MIGRATION, "update-5.1-*.json")):
        shutil.copy(fn, mig_dir)
    for rel in (REL, ".config/waybar/config.jsonc"):
        home = tempfile.mkdtemp(prefix="home50-", dir=TMP)
        os.makedirs(os.path.join(home, os.path.dirname(rel)), exist_ok=True)
        shutil.copy(os.path.join(REL50, rel), os.path.join(home, rel))
        p = subprocess.run([sys.executable, script], capture_output=True, text=True, env=dict(os.environ, HOME=home))
        got = open(os.path.join(home, rel), encoding="utf-8").read()
        check("5.0 user: untouched %s becomes the 6.0 one" % rel,
              p.returncode == 0 and got == open(os.path.join(SKEL, rel), encoding="utf-8").read(), p.stdout[-400:])
else:
    print("SKIP: no released 5.0 configuration here (build computer only)")

if os.environ.get("ZETA_TEST_KEEP"):
    print("kept: " + TMP)
else:
    shutil.rmtree(TMP, ignore_errors=True)
print("%d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
