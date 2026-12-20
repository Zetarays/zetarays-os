#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""«ZETA uses the computer» (6.0, W5-C): what ZETA remembers between sessions
(intelligence/agent/computer_memory.py) and its Settings texts.

  - app notes: kept per app, 5 per app and 10 apps at most, only the app
    asked for is read, secrets refused, duplicates ignored, forgotten one by
    one or all, nothing while memory is paused;
  - learned routines from computer.routine_steps traces: the goal as a
    pattern with slots for the texts the user wrote in the goal, every other
    typed text or do argument a placeholder (never in the file), one routine
    per app and pattern, a routine that opens its app works anywhere;
  - match fills the slots from the new goal (as written) and
    computer.replayable accepts the steps; again; used and missed (dropped
    after 3 misses); the limit, rename, delete; the file is 0600; broken
    files load empty;
  - the texts of the Settings rows.

HOME and XDG_RUNTIME_DIR are temporary folders: nothing of the user's is
touched.

    python3 tools/tests/test_computer_memory.py
"""
import os
import stat
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
CHROOT = os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot")
sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))
os.environ.setdefault("ZETA_I18N_DATA", os.path.join(CHROOT, "usr", "share", "zeta", "i18n-data"))
TMP = os.path.realpath(tempfile.mkdtemp(prefix="zeta-computer-memory-test-"))
os.environ["HOME"] = TMP
os.environ["XDG_RUNTIME_DIR"] = os.path.join(TMP, "run")
os.makedirs(os.environ["XDG_RUNTIME_DIR"], exist_ok=True)
for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES"):
    os.environ.pop(name, None)
os.environ["LANG"] = "C"

from intelligence.agent import cap_ui  # noqa: E402
from intelligence.agent import computer as C  # noqa: E402
from intelligence.agent import computer_memory as M  # noqa: E402
from ui import computer_memory_rows as R  # noqa: E402

cap_ui._screen_locked = lambda: False
PATH = os.path.join(TMP, "memory.json")
FAILS = []


def check(cond, what):
    print(("ok   " if cond else "FAIL ") + what)
    if not cond:
        FAILS.append(what)


def fresh():
    for p in (PATH, os.path.join(TMP, ".memory.json.lock")):
        if os.path.exists(p):
            os.unlink(p)
    M._last.clear()


def obs(app, items=(), cls=None):
    return {"window": {"app": app, "class": cls or app.lower(), "title": app},
            "items": [dict(i) for i in items], "hash": str(len(items)), "text": ""}


def item(n, role, name, state=()):
    return {"n": n, "role": role, "name": name, "state": list(state), "box": [10 * n, 10, 8, 8]}


PAUSE = os.path.join(os.environ["XDG_RUNTIME_DIR"], "zeta", "memory-paused")


def paused(on):
    if on:
        os.makedirs(os.path.dirname(PAUSE), exist_ok=True)
        open(PAUSE, "w").close()
    elif os.path.exists(PAUSE):
        os.unlink(PAUSE)


# ================================================================ normalizing
g, where = M.normalized("  Search «Black Cats»   in Firefox! ")
check(g == "search «black cats» in firefox", "normalized: folded, single spaces, no marks at the ends")
check(len(g) == len(where), "normalized: one source index per character")
check(M.normalized("Zürich")[0] == "zurich", "normalized: accents folded")

# ================================================================ app notes
fresh()
check(M.add_note("Firefox", "The Save button is in the ⋮ menu.", PATH), "notes: one kept")
check(not M.add_note("Firefox", "the save button is in the ⋮ menu", PATH), "notes: a duplicate is ignored")
check(not M.add_note("Firefox", "   ", PATH), "notes: an empty note is refused")
check(not M.add_note("Firefox", "Tr0ub4dor&3x", PATH), "notes: a password-like note is refused")
check(not M.add_note("Firefox", "card 4111 1111 1111 1111", PATH), "notes: a card number is refused")
check(M.notes("firefox", PATH) == ["The Save button is in the ⋮ menu."], "notes: the app's key ignores case")
check(M.notes("Files", PATH) == [], "notes: another app reads nothing")
for k in range(7):
    M.add_note("Firefox", "note %d" % k, PATH)
kept = M.notes("Firefox", PATH)
check(len(kept) == M.NOTES_PER_APP and kept[-1] == "note 6" and kept[0] == "note 2",
      "notes: at most 5 per app, the oldest dropped")
for k in range(12):
    M.add_note("App %d" % k, "tip %d" % k, PATH)
apps = [a for a, _n in M.all_notes(PATH)]
check(len(apps) == M.MAX_APPS and "Firefox" not in apps and apps[0] == "App 11",
      "notes: at most 10 apps, the one used longest ago dropped, newest first")
check(M.forget_notes("App 11", 0, PATH) and M.notes("App 11", PATH) == [], "notes: forget the last one")
check(not M.forget_notes("App 10", 5, PATH), "notes: a wrong index forgets nothing")
check(M.forget_notes("App 10", None, PATH) and M.notes("App 10", PATH) == [], "notes: forget all of an app")
check(M.add_note("Long", "x" * 500, PATH) and len(M.notes("Long", PATH)[0]) == M.NOTE_CHARS,
      "notes: cut to 160 characters")
mode = stat.S_IMODE(os.stat(PATH).st_mode)
check(mode == 0o600, "file: private (0600), got %o" % mode)

paused(True)
check(not M.add_note("Paused", "a tip", PATH), "notes: nothing kept while memory is paused")
check(M.notes("Long", PATH) == [], "notes: nothing read while memory is paused")
paused(False)

# ================================================================ patterns
parts, numbers = M.pattern_of("Search black cats in Firefox", ["black cats"])
check(parts == ["search ", 1, " in firefox"] and numbers == {"black cats": 1}, "pattern: the goal's text is a slot")
parts, numbers = M.pattern_of("Search cats in Firefox", ["dogs"])
check(parts == ["search cats in firefox"] and numbers == {}, "pattern: a text not in the goal is no slot")
parts, _n = M.pattern_of("Write to Anna: hello", ["hello", "Anna"])
check(parts == ["write to ", 1, ": ", 2], "pattern: two slots in order")
check(M.pattern_of("cats", ["cats"])[0] == [], "pattern: a goal that is only a slot is not kept")
check(M.pattern_of("search catnip", ["cats"])[0] == ["search catnip"], "pattern: slots are whole words")
check(M._values(["search ", 1, " in firefox"], "Search Black Dogs in Firefox.") == ["Black Dogs"],
      "pattern: the value as the user wrote it")
check(M._values(["search ", 1, " in firefox"], "Search dogs in Chrome") is None, "pattern: another goal does not fit")

# ================================================================ learned routines
GOAL = "Search black cats in Firefox"
FORM = obs("Firefox", [item(1, "push button", "Menu"), item(2, "entry", "Search", ["focused"])], cls="firefox")


def trace(goal, lines, where=FORM):
    out = []
    for line in lines:
        out += C.routine_steps(C.parse_line(line), where, goal)
    return out


fresh()
steps = trace(GOAL, ["press 1", 'type "black cats"', 'type "my secret note 42"', "key Return",
                     'do web_search query="black cats" site="private words"'])
routine = M.record(GOAL, "firefox", steps, PATH)
check(routine is not None and routine["pattern"] == ["search ", 1, " in firefox"], "record: kept with its pattern")
raw = open(PATH, encoding="utf-8").read()
check("my secret note" not in raw and "black cats" not in raw and "private words" not in raw,
      "record: no typed text and no private argument in the file")
kept = routine["steps"]
check(kept[0] == {"line": 'press "Menu"', "app": "firefox"}, "record: press N kept by the element's name: %s" % kept[0])
check(kept[1] == {"line": 'type "{1}"', "app": "firefox", "slots": {"text": 1}}, "record: the goal's text is slot 1")
check(kept[2].get("placeholder") is True and "secret" not in kept[2]["line"], "record: another typed text, a placeholder")
check(kept[3] == {"line": "key Return", "app": "firefox"}, "record: keys as they are")
check(kept[4].get("placeholder") is True and kept[4]["line"] == "do …",
      "record: a do line with an argument the goal does not say, a placeholder")
check(routine["app"] == "firefox" and routine["name"] == "search … in firefox", "record: app key and name")
check(M.record(GOAL, "firefox", [], PATH) is None, "record: no steps, nothing kept")
check(M.record("x", "firefox", trace("x", ["key Return"]), PATH) is None,
      "record: a goal with too few words of its own is not kept")
check(M.record("wait for a very long time", "firefox", [{"line": "wait 1", "app": "firefox"}] * (M.MAX_STEPS + 1),
               PATH) is None, "record: a session too long is not kept")
check(M.record("press any key now", "firefox", [{"line": "fly away", "app": "firefox"}], PATH) is None,
      "record: a line that is no command is not kept")
paused(True)
check(M.record("open the wifi settings", "firefox", [{"line": "key Return", "app": "firefox"}],
               PATH) is None, "record: nothing kept while memory is paused")
check(M.match("Search dogs in Firefox", "firefox", PATH) is None, "match: nothing while memory is paused")
paused(False)

# match: slots filled from the new goal, as the user wrote them
check(M.match("Search dogs in Chrome", "firefox", PATH) is None, "match: another goal, nothing")
check(M.match("Search dogs in Firefox", "org.gnome.Nautilus", PATH) is None, "match: another app in front, nothing")
r = M.match("Search «Wolf Dogs» in Firefox!", "Firefox", PATH)
check(r is not None and r["id"] == routine["id"] and r["steps"][1] == {"line": 'type "«Wolf Dogs»"', "app": "firefox"},
      "match: the slot filled with the new goal's words: %s" % (r and r["steps"][1]))
check(all("slots" not in s for s in r["steps"]), "match: the steps are ready for computer.run")
line, why = C.replayable(r["steps"][1], "Search «Wolf Dogs» in Firefox!")
check(line == 'type "«Wolf Dogs»"' and not why, "match: computer.replayable accepts the filled step")
check(C.replayable(r["steps"][2], "x")[0] is None, "match: computer.replayable refuses the placeholder")
check(M.again(PATH)["id"] == routine["id"] and M.again(PATH)["steps"][1]["line"] == 'type "«Wolf Dogs»"',
      "again: the routine matched last, with its words")

# the same pattern replaces; the user's name stays
M.rename(routine["id"], "Image search", PATH)
second = M.record("Search wolves in Firefox", "firefox", trace("Search wolves in Firefox", ['type "wolves"']), PATH)
check(second["id"] == routine["id"] and second["name"] == "Image search" and len(second["steps"]) == 1,
      "record: the same goal pattern replaces the routine, keeping the user's name")
check(len(M.routines(PATH)) == 1, "record: still one routine")

# a routine that opens its app works from any app
opened = M.record("Open the wifi settings", "org.gnome.Nautilus",
                  [{"line": 'open app "Settings"', "app": "org.gnome.Nautilus"}], PATH)
check(opened["app"] == "", "record: a routine that opens its app has no app")
check(M.match("open the wifi settings", "whatever", PATH)["steps"][0]["line"] == 'open app "Settings"',
      "match: from any app")

# do with the goal's words: slots in its arguments
fresh()
goal = "Set a timer of 5 minutes for the pasta"
kept_do = M.record(goal, "zeta", trace(goal, ['do set_timer minutes="5" label="pasta"']), PATH)
check(kept_do["steps"][0]["slots"] == {"args.minutes": 1, "args.label": 2}, "record: do arguments as slots")
r = M.match("set a timer of 10 minutes for the cake", "zeta", PATH)
check(r["steps"][0]["line"] == 'do set_timer minutes="10" label="cake"', "match: do filled: %s" % r["steps"][0])

# used, missed
rid = kept_do["id"]
for _ in range(M.MAX_MISSES - 1):
    M.missed(rid, PATH)
check(any(x["id"] == rid for x in M.routines(PATH)), "missed: kept below the limit")
M.used(rid, PATH)
info = next(x for x in M.routines(PATH) if x["id"] == rid)
check(info["uses"] == 1, "used: one more use")
M.missed(rid, PATH)
M.missed(rid, PATH)
check(any(x["id"] == rid for x in M.routines(PATH)), "missed: a success reset the count")
M.missed(rid, PATH)
check(not any(x["id"] == rid for x in M.routines(PATH)) and M.again(PATH) is None,
      "missed: dropped after 3 in a row, and again() forgets it")

# routines: limit, rename, delete
fresh()
for k in range(M.MAX_ROUTINES + 3):
    M.record("open the folder number %s" % chr(97 + k), "files", [{"line": "key Return", "app": "files"}], PATH)
listed = M.routines(PATH)
check(len(listed) == M.MAX_ROUTINES, "routines: at most %d" % M.MAX_ROUTINES)
newest = listed[0]
check(M.rename(newest["id"], "  Favourite   folder ", PATH) and M.routines(PATH)[0]["name"] == "Favourite folder",
      "routines: renamed (spaces cleaned)")
check(not M.rename(newest["id"], "   ", PATH), "routines: an empty name is refused")
check(not M.rename("nope", "x", PATH), "routines: an unknown id is not renamed")
check(M.delete(newest["id"], PATH) and len(M.routines(PATH)) == M.MAX_ROUTINES - 1, "routines: deleted")
check(not M.delete(newest["id"], PATH), "routines: deleting twice is no error")

# broken files load empty
with open(PATH, "w") as f:
    f.write('{"notes": [1], "routines": [{"id": 3}, "x", {"id": "a", "pattern": [{}], "steps": []}]}')
check(M.routines(PATH) == [] and M.all_notes(PATH) == [], "file: a broken file loads empty")
with open(PATH, "w") as f:
    f.write("not json")
check(M.routines(PATH) == [], "file: not JSON loads empty")

# ================================================================ Settings texts
check(R.parse_note("Firefox:  the Save button is in the ⋮ menu ") == ("Firefox", "the Save button is in the ⋮ menu"),
      "settings: a note for an app")
check(R.parse_note("no colon here") is None and R.parse_note(": no app") is None and R.parse_note("App:") is None,
      "settings: a note needs the app and the text")
check(R.routine_line({"steps": 1, "app_name": "Firefox"}) == "Firefox, 1 step", "settings: one step")
check(R.routine_line({"steps": 4, "app_name": ""}) == "any app, 4 steps", "settings: any app, steps")
w = R.mcp_warning()
check("Off by default" in w and "online AI" in w and "trust" in w, "settings: the warning names the risk")
check("—" not in w and "–" not in w, "settings: no dashes in the warning")
check("47823" in R.connect_line(47823, "/mcp") and "token" in R.connect_line(47823, "/mcp"),
      "settings: where to connect")

print()
if FAILS:
    print("%d FAILED" % len(FAILS))
    sys.exit(1)
print("ALL OK")
