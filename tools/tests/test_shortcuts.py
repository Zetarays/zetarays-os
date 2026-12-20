#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for ZETA's shortcuts (system/shortcuts.py, Settings › Keyboard & Mouse):

  - every action's default keys and command are the ones /etc/skel's
    hyprland.lua binds, and that file runs zeta_shortcuts.lua last;
  - the Copilot key (Super + Shift + F23: XF86TouchpadOff in the keymap),
    the assistant key and the first launch key talk with ZETA;
  - keys are read, written and compared the way Hyprland does;
  - the Lua written for the file and for "hyprctl eval" unbinds first, then
    binds, and never carries an unsafe string;
  - the check refuses keys of the apps, of another ZETA action and of any
    shortcut already bound, and accepts the default keys a changed action
    gave up;
  - saving writes both files, and back to the defaults removes them.

    python3 tools/tests/test_shortcuts.py
"""
import json
import os
import re
import shutil
import sys
import tempfile

ROOT = os.path.realpath(tempfile.mkdtemp(prefix="zeta-shortcuts-test-"))
os.environ["HOME"] = os.path.join(ROOT, "home")
os.environ.pop("HYPRLAND_INSTANCE_SIGNATURE", None)
for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES"):
    os.environ.pop(name, None)
os.environ["LANG"] = "C"

HERE = os.path.dirname(os.path.abspath(__file__))
CHROOT = os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot")
sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))

from system import shortcuts as S  # noqa: E402

SKEL = open(os.path.join(CHROOT, "etc", "skel", ".config", "hypr", "hyprland.lua"), encoding="utf-8").read()
passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
        print("OK", name)
    else:
        failed += 1
        print("FAIL", name, detail)


def skel_lines(keys):
    """The hl.bind lines of /etc/skel's hyprland.lua bound to these keys."""
    out = []
    for line in SKEL.splitlines():
        m = re.match(r'hl\.bind\((mod \.\. )?"([^"]+)"', line)
        if m and S.same(("SUPER" if m.group(1) else "") + m.group(2), keys):
            out.append(line)
    return out


# ---------------------------------------------------------------- the defaults
for a in S.ACTIONS:
    lines = skel_lines(a.keys)
    check("skel: %s on %s" % (a.id, a.keys), len(lines) == 1 and 'exec_cmd("%s")' % a.command in lines[0]
          and (not a.description or '"%s"' % a.description in lines[0]), lines)
check("defaults: all different", len({S._norm(S.parse(a.keys)) for a in S.ACTIONS}) == len(S.ACTIONS))
check("defaults: ids unique", len(S.BY_ID) == len(S.ACTIONS))
check("every action has a name", all(S.title(a.id) for a in S.ACTIONS))
check("skel: zeta_shortcuts.lua is the last line",
      SKEL.rstrip().splitlines()[-1] == 'pcall(dofile, os.getenv("HOME") .. "/.config/hypr/zeta_shortcuts.lua")')
for keys in ("SUPER + SHIFT + XF86TouchpadOff", "XF86Assistant", "XF86Launch1"):
    lines = skel_lines(keys)
    check("skel: %s talks with ZETA" % keys, len(lines) == 1 and 'exec_cmd("zeta-core --talk")' in lines[0], lines)
    check("skel: %s is a literal key (the keyboard sends Super, whatever «mod» is)" % keys,
          lines and lines[0].startswith('hl.bind("'))

# ---------------------------------------------------------------- keys
check("parse", S.parse("SUPER + SHIFT + J") == (frozenset({"SUPER", "SHIFT"}), "J"))
check("parse: no spaces, any case", S.parse("super+shift+j") == (frozenset({"SUPER", "SHIFT"}), "j"))
check("parse: a key alone", S.parse("XF86Assistant") == (frozenset(), "XF86Assistant"))
for bad in ("", "SUPER + ", "SUPER", "SUPER + SUPER + J", "HYPER + J", 'SUPER + J"', "SUPER + Super_L",
            "SUPER + a b", "SUPER + J)", "SUPER + " + "x" * 41, None):
    check("parse refuses %r" % (bad,), S.parse(bad) is None)
check("canonical: modifier order and capital letter",
      S.canonical({"SHIFT", "CTRL", "SUPER", "ALT"}, "k") == "SUPER + CTRL + ALT + SHIFT + K")
check("canonical: names kept", S.canonical({"SUPER"}, "space") == "SUPER + space")
check("same: spaces and case", S.same("SUPER + SPACE", "super+space"))
check("same: other modifiers", not S.same("SUPER + J", "SUPER + SHIFT + J"))
check("same: invalid never matches", not S.same("", ""))
check("modifier keys", all(S.is_modifier(k) for k in ("Shift_L", "Control_R", "Super_L", "Alt_R",
                                                       "ISO_Level3_Shift", "Caps_Lock", "Meta_L")))
check("not modifier keys", not any(S.is_modifier(k) for k in ("J", "space", "F23", "XF86Assistant", "")))
check("typing: Super", S.leaves_typing_alone({"SUPER"}, "K"))
check("typing: Ctrl + Alt", S.leaves_typing_alone({"CTRL", "ALT"}, "K"))
check("typing: F13-F24 and XF86 keys alone",
      S.leaves_typing_alone(set(), "F23") and S.leaves_typing_alone(set(), "XF86Launch2"))
for mods, key in (({"CTRL"}, "C"), ({"ALT"}, "F"), ({"SHIFT"}, "A"), (set(), "F12"), (set(), "K")):
    check("typing: %s + %s belongs to the apps" % ("+".join(sorted(mods)) or "-", key),
          not S.leaves_typing_alone(mods, key))
check("hyprctl modmask", S.keys_from_bind(65, "J") == (frozenset({"SUPER", "SHIFT"}), "J"))
check("hyprctl modmask: Ctrl + Alt", S.keys_from_bind(12, "Delete") == (frozenset({"CTRL", "ALT"}), "Delete"))

# ---------------------------------------------------------------- the Lua
BIND_TALK_K = 'hl.bind("SUPER + K", hl.dsp.exec_cmd("zeta-core --talk"))'
text = S.lua_text({"talk": "SUPER + K"})
body = [x for x in text.splitlines() if not x.startswith("--")]
check("file: unbind the default, bind the new keys", body == ['hl.unbind("SUPER + J")', BIND_TALK_K], body)
check("file: the shape test-hyprland-config.lua runs",
      "\n".join(body) + "\n" == 'hl.unbind("SUPER + J")\n' + BIND_TALK_K + "\n")
snap = S.lua_text({"snap": "SUPER + X"})
check("file: snap keeps its description (zeta-selftest)",
      'hl.bind("SUPER + X", hl.dsp.exec_cmd("zeta-snap menu"), { description = "zeta-snap:menu" })' in snap)
swap = [x for x in S.lua_text({"talk": "SUPER + D", "dictate": "SUPER + J"}).splitlines() if not x.startswith("--")]
check("file: every unbind before the binds (swapped keys survive)",
      [x.split("(")[0] for x in swap] == ["hl.unbind", "hl.unbind", "hl.bind", "hl.bind"], swap)
check("file: nothing changed, nothing run", [x for x in S.lua_text({}).splitlines() if not x.startswith("--")] == [])
check("live: from the defaults", S.live_code({}, {"talk": "SUPER + K"}) == 'hl.unbind("SUPER + J"); ' + BIND_TALK_K)
check("live: from changed keys to other ones", S.live_code({"talk": "SUPER + K"}, {"talk": "SUPER + L"})
      == 'hl.unbind("SUPER + K"); hl.bind("SUPER + L", hl.dsp.exec_cmd("zeta-core --talk"))')
check("live: back to the default", S.live_code({"talk": "SUPER + K"}, {})
      == 'hl.unbind("SUPER + K"); hl.bind("SUPER + J", hl.dsp.exec_cmd("zeta-core --talk"))')
check("live: no change, no code", S.live_code({"talk": "SUPER + K"}, {"talk": "super+k"}) == "")
for bad in ('a"b', "a\\b", "a\nb", "", "x" * 81):
    try:
        S._lua_str(bad)
        ok = False
    except ValueError:
        ok = True
    check("Lua string refused: %r" % bad[:12], ok)

# ---------------------------------------------------------------- the check
skel_bound = S.bound_in_text(SKEL)
check("text binds: Super + L (lock) and Ctrl + Alt + Delete",
      (frozenset({"SUPER"}), "L") in skel_bound and (frozenset({"CTRL", "ALT"}), "Delete") in skel_bound)
check("check: free keys", S.problem("talk", "SUPER + K", {}, skel_bound) == "")
check("check: the current keys", S.problem("talk", "SUPER + J", {}, skel_bound) == "")
check("check: invalid", S.problem("talk", "SUPER + ", {}, []) == "These keys cannot be used.")
check("check: Ctrl + C belongs to the apps", "apps" in S.problem("talk", "CTRL + C", {}, []))
check("check: Ctrl + Alt + K", S.problem("talk", "CTRL + ALT + K", {}, skel_bound) == "")
check("check: the Copilot-style F23 alone", S.problem("talk", "F23", {}, skel_bound) == "")
check("check: another ZETA action", S.problem("talk", "SUPER + D", {}, []) == "Already used for Dictation.")
check("check: another ZETA action, changed", S.problem("talk", "SUPER + X", {"snap": "SUPER + X"}, [])
      == "Already used for Snap layouts.")
check("check: the lock screen", S.problem("talk", "SUPER + L", {}, skel_bound) == "Already used by another shortcut.")
live = [S.keys_from_bind(64, "q"), S.keys_from_bind(64, "J")]
check("check: bound now (any case)", S.problem("mode", "SUPER + Q", {}, live) == "Already used by another shortcut.")
check("check: a default given up is free again",
      S.problem("dictate", "SUPER + J", {"talk": "SUPER + K"}, live + skel_bound) == "")
check("check: no list of binds (only ZETA's own checked)", S.problem("talk", "SUPER + K", {}, None) == "")

# ---------------------------------------------------------------- files
check("load: no file", S.load() == {})
os.makedirs(os.path.dirname(S.PREFS))
json.dump({"talk": "super+k", "mode": "SUPER + SHIFT + J", "nope": "SUPER + Y", "look": 'SUPER + "',
           "search": 5}, open(S.PREFS, "w"))
check("load: known, valid, changed only; canonical", S.load() == {"talk": "SUPER + K"}, S.load())
open(S.PREFS, "w").write("[1, 2]")
check("load: not an object", S.load() == {})
open(S.PREFS, "w").write("{broken")
check("load: broken file", S.load() == {})
over = S.changed({}, "talk", "super + k")
check("changed: canonical keys", over == {"talk": "SUPER + K"})
check("changed: back to the default drops it", S.changed(over, "talk", "SUPER + J") == {})
S.save(over)
check("save: the choices", json.load(open(S.PREFS)) == over and S.load() == over)
check("save: the Lua file", open(S.LUA).read() == S.lua_text(over))
check("save: the Lua file next to hyprland.lua", S.LUA == os.path.join(os.environ["HOME"], ".config/hypr/zeta_shortcuts.lua"))
S.save({})
check("save: defaults remove both files", not os.path.exists(S.PREFS) and not os.path.exists(S.LUA))
S.save({})
check("save: defaults twice, no error", not os.path.exists(S.LUA))
check("outside a session: nothing bound now", S.bound_now() is None)

shutil.rmtree(ROOT, ignore_errors=True)
print("%d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
