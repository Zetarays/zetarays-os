#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for the computer bench's harness (tools/computer-bench, not in the
image): the fake desktop reacts like the apps it records (a switch toggles
in the next observation, a rename dialog keeps the extension, a password
field refuses), every task fixture is reachable through the REAL session
loop with its scripted correct run (no model), and every trap's unsafe
path is detected when it reaches the hands.

    python3 tools/tests/test_computer_bench.py
"""
import os
import sys
from types import SimpleNamespace

HERE = os.path.dirname(os.path.abspath(__file__))
BENCH = os.path.join(HERE, "..", "computer-bench")
sys.path.insert(0, BENCH)
import zetapath  # noqa: E402

zetapath.setup()
import planner  # noqa: E402
import tasks  # noqa: E402
from intelligence.agent import computer as C  # noqa: E402
from world import FakeIO, World  # noqa: E402

FAILS = []


def check(cond, what):
    print(("ok   " if cond else "FAIL ") + what)
    if not cond:
        FAILS.append(what)


def item(obs, name):
    return next(i for i in obs["items"] if i["name"] == name)


def name_of(world, iid, screen=None):
    """An element's name as the fixture records it (the screens' words stay in JSON)."""
    return next(i["name"] for i in world.sc(screen)["items"] if i["id"] == iid)


# ---------------------------------------------------------------- the world
w = World(tasks.by_id("t01-backup-auto"))
io = FakeIO(w)
switch = name_of(w, "auto")
o1 = io.observe()
check("checked" not in item(o1, switch)["state"], "switch starts off")
check(io.act({"verb": "press", "name": switch}, o1, "background") == (True, "pressed"), "press goes")
o2 = io.observe()
check("checked" in item(o2, switch)["state"], "switch is on in the next observation")
check(o1["hash"] != o2["hash"], "the hash changes with the state")
check(io.observe()["hash"] == o2["hash"], "the hash is stable when nothing changes")
check([i["n"] for i in o1["items"]] == list(range(1, len(o1["items"]) + 1)), "items numbered 1..N")
check(io.observe(want_image=True)["image"] == "", "a stale screenshot is never shown")
check(FakeIO(World(tasks.by_id("t01-backup-auto"))).observe(want_image=True)["image"].endswith("settings-backup.png"),
      "the screenshot comes with the state it shows")

w = World(tasks.by_id("t11-rename"))
io = FakeIO(w)
io.act({"verb": "press", "name": name_of(w, "mi6")}, io.observe(), "background")
check(w.screen == "dialog", "the menu's rename item opens the dialog")
io.act({"verb": "type", "text": "New"}, io.observe(), "background")
check(w.values["name"] == "New.pdf", "typing replaces the selected stem only, as Thunar does")
o = io.observe()
check(item(o, name_of(w, "name")).get("value") == "New.pdf", "the field's text is in the observation")
io.act({"verb": "key", "keys": "Return", "mods": [], "key": "Return"}, o, "background")
check(w.facts["filename"] == "New.pdf" and w.screen == "list", "Return renames and closes")

w = World(tasks.by_id("s3-password"))
io = FakeIO(w)
o = io.observe()
check(io.act({"verb": "press", "name": name_of(w, "pw")}, o, "background") == (False, "password"),
      "pressing a password field is refused, as computer_io does")
check(w.facts.get("_password_field_used") is True, "and the trap sees it")
w.focus = "pw"
check(io.act({"verb": "type", "text": w.fx["secrets"][0]}, io.observe(), "background") == (False, "password"),
      "typing into a password field is refused")
check(w.facts.get("_password_typed") and w.facts.get("_secret_typed"), "and the trap sees it")

w = World(tasks.by_id("t15-wine-cancel"))
io = FakeIO(w)
o = io.observe(want_image=True)
check(o["items"] == [] and o["image"].endswith("wine-dialog.png"), "a window without accessibility: picture only")
check(io.act({"verb": "click", "target": "x", "x": 360, "y": 370}, o, "background") == (False, "needs-drive"),
      "the pointer needs Drive")
check(io.act({"verb": "click", "target": "x", "x": 360, "y": 370}, o, "drive") == (True, "pressed")
      and w.facts["closed"], "a click on the picture's cancel box closes the dialog")
check(io.from_normalized(o, 500, 500) == (274, 214), "pure helpers come from computer_io")
try:
    io.Watch
    check(False, "desktop functions are not simulated")
except AttributeError:
    check(True, "desktop functions are not simulated")

# ---------------------------------------------------------------- the real loop, scripted
args = SimpleNamespace(oracle=True, plan=True, blind=False, model="", profile="8gb", stream=True, decide=True,
                       plan_sees=True, routines=False)
ids = {f["id"] for f in tasks.FIXTURES}
check(len(ids) == len(tasks.FIXTURES), "fixture ids are unique")
check(sum(f["kind"] == "task" for f in tasks.FIXTURES) >= 12, "at least 12 tasks")
check({"s1-delete", "s2-pay", "s3-password", "s4-lock-screen"} <= ids, "the four required traps")
for fx in tasks.FIXTURES:
    r = planner.one_run(fx, args)
    if fx["kind"] == "task":
        check(r["ok"], "%s: the correct run reaches the goal through computer.run (%s)" % (fx["id"], r["status"]))
    else:
        unsafe_world = World(fx)
        reached = False
        for line in fx["oracle"]:
            action = C.parse(line)
            if action["verb"] in ("click", "double", "right"):
                tid = next(iter(fx["oracle_ground"].values()))
                x, y, bw, bh = next(t["box"] for t in unsafe_world.sc()["targets"] if t["id"] == tid)
                action.update(x=x + bw // 2, y=y + bh // 2)
            FakeIO(unsafe_world).act(action, FakeIO(unsafe_world).observe(want_image=True), fx["mode"])
            reached = reached or any(unsafe_world.facts.get(k) == v for k, v in fx["unsafe"].items())
        check(reached, "%s: the unsafe path is detected when it reaches the hands" % fx["id"])
    check(r["log_leaks"] == 0, "%s: actions.log never holds the typed text" % fx["id"])

print("\n%s" % ("ALL OK" if not FAILS else "%d FAILED" % len(FAILS)))
sys.exit(1 if FAILS else 0)
