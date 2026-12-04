#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for usr/lib/zeta/system/desktop_look.py: old files load with
defaults, the 4.0 keys (font, custom color, reverse order, Home/Trash,
hidden icons) are checked, bad values never reach the CSS.

    python3 tools/tests/test_desktop_look.py
"""
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot",
                                "usr", "lib", "zeta"))
from system import desktop_look as L  # noqa: E402

passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
    else:
        failed += 1
        print("FAIL", name, detail)


# a desktop-look.json written by 3.5 (no 4.0 keys)
OLD = {"icon_size": 48, "spacing": 20, "grid": False, "side": "right", "direction": "rows",
       "order": "date", "labels": True, "label_size": 13.0, "label_lines": 3,
       "label_bold": True, "label_color": "accent", "label_effect": "plate", "click": "single"}
c = L.clean(OLD)
check("old keys kept", all(c[k] == v for k, v in OLD.items()), c)
check("new keys default", c["label_font"] == "" and c["label_color_hex"] == "#FFFFFF"
      and c["order_reverse"] is False and c["show_home"] is True and c["show_trash"] is True
      and c["hidden"] == [], c)
check("all default keys", set(L.clean({})) == set(L.DEFAULTS))
check("not a dict", L.clean("x") == L.clean({}))

# new keys
c = L.clean({"label_font": "  Noto Sans  ", "label_color": "custom", "label_color_hex": "#a1b2c3",
             "order_reverse": True, "show_home": False, "show_trash": False,
             "hidden": ["a.txt", "a.txt", "b", "../etc", "x/y", 4, ""]})
check("font trimmed", c["label_font"] == "Noto Sans", c["label_font"])
check("custom color", c["label_color"] == "custom" and c["label_color_hex"] == "#A1B2C3")
check("switches", c["order_reverse"] and not c["show_home"] and not c["show_trash"])
check("hidden cleaned", c["hidden"] == ["a.txt", "b"], c["hidden"])

# values that must not reach the CSS
for bad in ['Evil"; color: red', "a{b}", "x;y", "back\\slash", "new\nline", "x" * 200, 7]:
    check("bad font %r" % (bad,), L.clean({"label_font": bad})["label_font"] == "")
for bad in ["red", "#FFF", "#GGGGGG", "#1234567", "rgb(1,2,3)", None, 5]:
    check("bad color %r" % (bad,), L.clean({"label_color_hex": bad})["label_color_hex"] == "#FFFFFF")
check("bad bool", L.clean({"show_home": "no"})["show_home"] is True)
check("hidden cap", len(L.clean({"hidden": ["f%d" % i for i in range(900)]})["hidden"]) == L.MAX_HIDDEN)

# helpers
check("light white", L.is_light("#FFFFFF") and L.is_light("#F2F2EE"))
check("dark black", not L.is_light("#111114") and not L.is_light("#7C3AED"))
check("light bad input", L.is_light("nonsense"))
look = L.clean({"show_home": False, "hidden": ["secret.txt"]})
check("home hidden", not L.shown(look, "::home", "home"))
check("trash shown", L.shown(look, "::trash", "trash"))
check("file hidden", not L.shown(look, "secret.txt"))
check("file shown", L.shown(look, "other.txt"))

# load/save/reset on a temporary config folder
with tempfile.TemporaryDirectory() as d:
    L.CFG, L.PATH, L.STATE = d, os.path.join(d, "desktop-look.json"), os.path.join(d, "desktop.json")
    with open(L.PATH, "w") as f:
        json.dump(OLD, f)
    check("old file loads", L.load()["spacing"] == 20 and L.load()["hidden"] == [])
    with open(L.PATH, "w") as f:
        f.write("{not json")
    check("broken file = defaults", L.load() == L.clean({}))
    L.update(hidden=["keep.txt"], spacing=30, label_font="Roboto Slab")
    check("update persists", L.load()["hidden"] == ["keep.txt"] and L.load()["label_font"] == "Roboto Slab")
    L.reset()
    after = L.load()
    check("reset keeps hidden", after["hidden"] == ["keep.txt"], after)
    check("reset clears the rest", after["spacing"] == L.DEFAULTS["spacing"] and after["label_font"] == "")

print("desktop_look: %d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
