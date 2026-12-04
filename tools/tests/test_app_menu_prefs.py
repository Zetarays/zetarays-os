#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for usr/lib/zeta/system/app_menu_prefs.py: favorites, the user's
order (drag-and-drop), categories and broken files.

    python3 tools/tests/test_app_menu_prefs.py
"""
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot",
                                "usr", "lib", "zeta"))
from system import app_menu_prefs as P  # noqa: E402

passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
    else:
        failed += 1
        print("FAIL", name, detail)


def shown_order(apps, prefs):
    """The All view: (id, name) sorted as the launcher sorts them."""
    ranks = P.rank(prefs)
    return [a for a, _n in sorted(apps, key=lambda x: P.sort_key(ranks, x[0], x[1].casefold()))]


APPS = [("firefox.desktop", "Firefox"), ("gimp.desktop", "GIMP"), ("calc.desktop", "Calculator"),
        ("zeta.desktop", "ZETA"), ("blender.desktop", "Blender")]

# --- clean / load / save
check("clean none", P.clean(None) == {"favorites": [], "order": []})
check("clean junk", P.clean({"favorites": "x", "order": 3, "extra": 1}) == {"favorites": [], "order": []})
check("clean dups and types",
      P.clean({"favorites": ["a", "a", 3, "", " ", "b"], "order": ["c", None, "c"]})
      == {"favorites": ["a", "b"], "order": ["c"]})
check("clean cap", len(P.clean({"order": ["x%d" % i for i in range(5000)]})["order"]) == P.MAX_IDS)

with tempfile.TemporaryDirectory() as d:
    path = os.path.join(d, "sub", "app-menu.json")
    check("missing file", P.load(path) == {"favorites": [], "order": []})
    os.makedirs(os.path.dirname(path))
    with open(path, "w") as f:
        f.write("{broken json")
    check("broken file", P.load(path) == {"favorites": [], "order": []})
    with open(path, "w") as f:
        f.write("[1, 2]")
    check("wrong type file", P.load(path) == {"favorites": [], "order": []})
    prefs = {"favorites": ["gimp.desktop"], "order": ["zeta.desktop"]}
    check("save changed", P.save(prefs, path) is True)
    check("save same", P.save(prefs, path) is False)
    check("round trip", P.load(path) == prefs)
    check("no temp left", not os.path.exists(path + ".tmp"))
    with open(path) as f:
        check("json on disk", json.load(f) == prefs)

# --- favorites
p = P.clean(None)
p = P.set_favorite(p, "gimp.desktop", True)
p = P.set_favorite(p, "firefox.desktop", True)
p = P.set_favorite(p, "gimp.desktop", True)          # twice: once
check("favorites added in order", p["favorites"] == ["firefox.desktop", "gimp.desktop"],
      p["favorites"])
check("is favorite", P.is_favorite(p, "gimp.desktop") and not P.is_favorite(p, "calc.desktop"))
p = P.set_favorite(p, "firefox.desktop", False)
check("favorite removed", p["favorites"] == ["gimp.desktop"])
check("set_favorite keeps input", P.set_favorite({"favorites": ["a"]}, "b", True)["favorites"] == ["a", "b"])

# --- order
empty = P.clean(None)
alpha = shown_order(APPS, empty)
check("no order = alphabetical", alpha == ["blender.desktop", "calc.desktop", "firefox.desktop",
                                            "gimp.desktop", "zeta.desktop"], alpha)
# drop ZETA on Calculator: ZETA goes right before it
new = P.move_before(alpha, "zeta.desktop", "calc.desktop")
check("move before", new == ["blender.desktop", "zeta.desktop", "calc.desktop",
                             "firefox.desktop", "gimp.desktop"], new)
prefs = P.with_order(empty, new)
check("sorted by user order", shown_order(APPS, prefs) == new)
# drop on itself: nothing changes
check("drop on itself", P.move_before(new, "gimp.desktop", "gimp.desktop") == new)
# move forward: Blender dropped on GIMP
fwd = P.move_before(new, "blender.desktop", "gimp.desktop")
check("move forward", fwd == ["zeta.desktop", "calc.desktop", "firefox.desktop",
                              "blender.desktop", "gimp.desktop"], fwd)
# unknown target: to the end; unknown app: nothing
check("unknown target = end", P.move_before(new, "blender.desktop", "nope")[-1] == "blender.desktop")
check("unknown moved = same", P.move_before(new, "nope", "gimp.desktop") == new)
# a new app installed later: after the ordered ones, alphabetically
more = APPS + [("abiword.desktop", "AbiWord"), ("vlc.desktop", "VLC")]
got = shown_order(more, prefs)
check("new apps after, alphabetical", got == new + ["abiword.desktop", "vlc.desktop"], got)
# an app in the order that is no longer installed: ignored
prefs2 = P.with_order(empty, ["gone.desktop", "gimp.desktop"])
got = shown_order(APPS, prefs2)
check("uninstalled ignored", got[0] == "gimp.desktop" and "gone.desktop" not in got, got)
# reset
check("reset order", P.reset_order(prefs)["order"] == [] and not P.has_custom_order(P.reset_order(prefs)))
check("reset keeps favorites", P.reset_order({"favorites": ["a"], "order": ["b"]})["favorites"] == ["a"])
check("has custom order", P.has_custom_order(prefs))

# --- categories
check("browser = internet", P.groups_of(["Network", "WebBrowser"]) == {"internet"})
check("IDE = development", P.groups_of(["Development", "IDE"]) == {"development"})
check("development not office", "office" not in P.groups_of(["Development"]))
check("game", P.groups_of(["Game", "ArcadeGame"]) == {"games"})
check("science", P.groups_of(["Education", "Science", "Math"]) == {"education"})
check("several", P.groups_of(["Graphics", "Development"]) == {"multimedia", "development"})
check("no category = other", P.groups_of([]) == {"other"} and P.groups_of(None) == {"other"})
check("unknown category = other", P.groups_of(["X-Weird"]) == {"other"})
check("keys", P.CATEGORY_KEYS[-1] == "other" and len(set(P.CATEGORY_KEYS)) == len(P.CATEGORY_KEYS))

print("app_menu_prefs: %d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
