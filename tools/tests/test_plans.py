#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for plans and follow-ups (5.0, phase 2): several actions from one
request (agent.run_all, understanding.Plan, agent.plan_with_model), the
plan's card (6.0: every plan of 2+ steps; one confirmation when it changes
something, shown at once when it only reads), live ticks, stop, one Undo for the whole plan
and «undo only the second» (journal.undo_plan, journal.undo_step), and the
follow-ups of the last command (agent/followup.py).

HOME is a temporary folder; the actions are fake capabilities registered
for the test, so nothing on this computer is touched.

    python3 tools/tests/test_plans.py
"""
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
CHROOT = os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot")
sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))
os.environ.setdefault("ZETA_I18N_DATA", os.path.join(CHROOT, "usr", "share", "zeta", "i18n-data"))
TMP = os.path.realpath(tempfile.mkdtemp(prefix="zeta-plans-test-"))
os.environ["HOME"] = TMP
os.environ["XDG_DATA_HOME"] = os.path.join(TMP, ".local", "share")
for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES"):
    os.environ.pop(name, None)
os.environ["LANG"] = "C"
# what the person says in this test is data: tools/tests/data/plans.json
with open(os.path.join(HERE, "data", "plans.json"), encoding="utf-8") as f:
    DATA = json.load(f)

from intelligence.agent import agent, capabilities as C, journal as J  # noqa: E402
from intelligence.agent import understanding as U  # noqa: E402
from intelligence.agent.capabilities import Outcome  # noqa: E402

J.PATH = os.path.join(TMP, "journal.jsonl")
FAILS = []


def check(cond, what):
    print(("ok   " if cond else "FAIL ") + what)
    if not cond:
        FAILS.append(what)


# ---- a fake world: three switches and their capabilities
WORLD = {"a": 0, "b": 0, "c": 0}
RAN = []


@C.capabilities("t_set", "test: set a switch", {"name": "", "value": ""})
def t_set(args):
    k, v = args["name"], int(args["value"])
    old = WORLD[k]
    WORLD[k] = v
    RAN.append(k)
    return Outcome(True, "%s is %d" % (k, v),
                   {"undo": {"capability": "t_set", "arguments": {"name": k, "value": old}}})


@C.capabilities("t_danger", "test: needs confirmation", {"name": ""}, risk="confirm",
                preview=lambda a: "Erase %s for good" % a.get("name"))
def t_danger(args):
    RAN.append("danger")
    WORLD[args["name"]] = -1
    return Outcome(True, "erased %s" % args["name"])


@C.capabilities("t_fail", "test: always fails", {})
def t_fail(args):
    RAN.append("fail")
    return Outcome(False, "it broke")


@C.capabilities("t_look", "test: only reads", {"name": ""}, risk="read")
def t_look(args):
    RAN.append("look")
    return Outcome(True, "%s is %d" % (args["name"], WORLD[args["name"]]))


def reset():
    WORLD.update(a=0, b=0, c=0)
    RAN.clear()


# ---- a plan of normal steps: the card and one confirmation, ticks live, one undo
reset()
asked, chunks = [], []
plan = U.Plan([("t_set", {"name": "a", "value": 1}), ("t_set", {"name": "b", "value": 2}),
               ("t_set", {"name": "c", "value": 3})], ["set a", "set b", "set c"])
out = agent.run_all(plan, confirm=lambda r: asked.append(r) or not RAN, on_text=chunks.append)
check(len(asked) == 1, "steps that change something: one confirmation for the plan (%d)" % len(asked))
card = asked[0].preview if asked else ""
check(card.splitlines()[:4] == ["A plan of 3 steps:", "1. set a", "2. set b", "3. set c"],
      "the card lists every step before anything runs (%r)" % card)
check("“undo” undoes all of it" in card, "the card says one undo undoes the plan")
check(WORLD == {"a": 1, "b": 2, "c": 3}, "every step ran, in order")
check(out.splitlines()[:3] == ["✓ 1. a is 1", "✓ 2. b is 2", "✓ 3. c is 3"], "one tick line per step (%r)" % out)
check("".join(chunks) == out, "the ticks were sent live, and add up to the answer")
check("undo" in out.splitlines()[-1].lower(), "the answer says «undo» undoes all of it")
entries = J.plan_entries(J.latest_plan())
check([e.step for e in entries] == [1, 2, 3] and len({e.plan for e in entries}) == 1, "the journal keeps the steps together")

# «undo only the second»
got = U.understanding(DATA["undo_second"])
check(got == [("undo_step", {"number": 2})], "the Italian 'undo only the second' -> undo_step 2 (%s)" % got)
check(U.understanding("undo step 3") == [("undo_step", {"number": 3})], "«undo step 3»")
# 14 Dec: the English one needs no noun after the ordinal, like the Italian one
for said in ("undo only the second", "undo just the second one", "undo the second"):
    check(U.understanding(said) == [("undo_step", {"number": 2})], "«%s» -> undo_step 2 (%s)" % (said, U.understanding(said)))
check(U.understanding("undo the last one") == [("undo_last", {})], "«undo the last one» is still the last action")
check(U.understanding("undo that") == [("undo_last", {})], "«undo that» is still the last action")
check(U.understanding(DATA["undo_only_last"]) == [("undo_step", {"number": 0})],
      "the Italian 'undo only the last one': the last step")
r = agent.execute("undo_step", {"number": 2})
check(r.ok and WORLD == {"a": 1, "b": 0, "c": 3}, "only step 2 was undone (%s)" % WORLD)
r = agent.execute("undo_step", {"number": 2})
check(not r.ok and "already" in r.message, "a step is undone once")
# «undo»: the rest of the plan, newest first
r = agent.execute("undo_last", {})
check(r.ok and WORLD == {"a": 0, "b": 0, "c": 0}, "«undo» undoes the whole plan (%s)" % WORLD)
check(r.message.startswith("I undid 2 steps of the plan:") and "Step 3" in r.message.splitlines()[1],
      "the newest step first, and each one told (%r)" % r.message)

# ---- a plan with a step that needs confirmation: one card, then no other question
reset()
asked = []
plan = U.Plan([("t_set", {"name": "a", "value": 5}), ("t_danger", {"name": "b"})], ["set a", "erase b"])
out = agent.run_all(plan, confirm=lambda r: asked.append(r) or True)
check(len(asked) == 1, "one confirmation for the whole plan")
card = asked[0].preview if asked else ""
check("1. set a" in card and "2. erase b" in card and "⚠ Erase b for good" in card,
      "the card lists every step, the dangerous one with its own line (%r)" % card)
check(WORLD["a"] == 5 and WORLD["b"] == -1, "after the one Allow both steps ran")
reset()
out = agent.run_all(plan, confirm=lambda r: False)
check(RAN == [] and "nothing was done" in out, "refused: no step at all ran")

# ---- a read-only plan: the card at once, no question, the steps tick under it
reset()
WORLD.update(a=4, b=5)
asked, chunks = [], []
plan = U.Plan([("t_look", {"name": "a"}), ("t_look", {"name": "b"})], ["look at a", "look at b"])
out = agent.run_all(plan, confirm=lambda r: asked.append(r) or True, on_text=chunks.append)
check(not asked, "read-only steps: no confirmation asked")
check(out.splitlines() == ["A plan of 2 steps:", "1. look at a", "2. look at b", "✓ 1. a is 4", "✓ 2. b is 5"],
      "the card first, then one tick per step, no undo line (%r)" % out)
check("".join(chunks) == out and chunks[0].startswith("A plan of 2 steps:"),
      "the card is sent before the first step runs (%r)" % chunks[:1])
check(RAN == ["look", "look"], "both read-only steps ran")
check(agent.changes_something([("t_look", {}), ("t_set", {})]) and not agent.changes_something([("t_look", {})]),
      "a plan changes something when one step is not read-only")
check(agent.changes_something([("no_such_action", {})]), "an unknown action counts as one that changes")
reset()
out = agent.run_all(U.Plan([("t_look", {"name": "a"}), ("t_set", {"name": "b", "value": 1})]),
                    confirm=lambda r: False)
check(RAN == [] and "nothing was done" in out, "read + change, refused: not even the read step ran")

# ---- the first failure ends the plan
reset()
plan = U.Plan([("t_set", {"name": "a", "value": 1}), ("t_fail", {}), ("t_set", {"name": "c", "value": 1})])
out = agent.run_all(plan, confirm=lambda r: True)
check(RAN == ["a", "fail"] and WORLD["c"] == 0, "a failed step stops the plan")
check("✗ 2. it broke" in out and "didn't do the remaining" in out, "and says so (%r)" % out)

# ---- stop between two steps
reset()
calls = []


def stop():
    calls.append(1)
    return len(calls) > 1          # stop pressed after the first step


out = agent.run_all(U.Plan([("t_set", {"name": "a", "value": 1}), ("t_set", {"name": "b", "value": 1})]),
                    confirm=lambda r: True, stop=stop)
check(RAN == ["a"] and "Stopped" in out, "the stop button stops before the next step (%r)" % out)

# ---- too many steps
reset()
out = agent.run_all([("t_set", {"name": "a", "value": 1})] * 7)
check(RAN == [] and "at most 6" in out, "more than 6 steps: refused, nothing done")

# ---- understanding: the comma separates steps, and the user's words are kept
got = U.understanding(DATA["three_steps"])
check([n for n, _a in got] == ["open_application", "set_volume", "lock_screen"],
      "open an app, raise the volume, lock the screen, in Italian: three steps (%s)" % got)
check(getattr(got, "said", None) == DATA["three_steps_said"], "each step keeps its words")
got = U.understanding("open firefox, raise the volume and lock the screen")
check([n for n, _a in got] == ["open_application", "set_volume", "lock_screen"], "the same in English")
check(len(U.understanding(DATA["shopping_list"]) or []) <= 1, "a list of things is not a plan")


# ---- the model fills in only the pieces it must
class FakeModel:
    def __init__(self):
        self.asked = []

    def available(self):
        return True

    def structured(self, messages, schema, n):
        self.asked.append(messages[-1]["content"])
        return {"action": "search_web", "arguments": {"query": DATA["model_query"]}}


m = FakeModel()
got = agent.plan_with_model(DATA["mixed_plan"], m)
check(got is not None and [n for n, _a in got] == ["open_application", "search_web"],
      "local piece + model piece -> one plan (%s)" % got)
check(m.asked == [DATA["model_piece"]], "the model saw only the piece it had to understand (%s)" % m.asked)


class NoModel(FakeModel):
    def structured(self, messages, schema, n):
        return {"action": "none"}


check(agent.plan_with_model(DATA["mixed_plan"], NoModel()) is None,
      "a piece nobody understands: no half plan")

# ---- follow-ups of the last command
agent.remember([("open_application", {"app": "firefox"})])
check(U.understanding(DATA["close_it"]) == [("close_application", {"app": "firefox"})],
      "the Italian 'close it' closes what was opened")
check(U.understanding("close it") == [("close_application", {"app": "firefox"})], "«close it»")
from unittest import mock  # noqa: E402
from intelligence.agent import state as _ST  # noqa: E402
_installed = {"thunderbird", "gimp"}
with mock.patch.object(_ST, "find_app", lambda t, roles=True: t if t in _installed else None):
    check(U.understanding(DATA["also_app"]) == [("open_application", {"app": "thunderbird"})],
          "the Italian 'thunderbird too'")
    check(U.understanding("gimp too") == [("open_application", {"app": "gimp"})], "«gimp too»")
    # second audit of 10 Dec: a chat sentence is never taken for an app
    for t in DATA["chat_not_app"]:
        check(U.understanding(t) is None, "%r is not an app to open" % t)
check(U.understanding(DATA["redo"]) == [("open_application", {"app": "firefox"})], "the Italian 'do it again' repeats it")
check(U.understanding(DATA["me_too"]) in (None, []) or U.understanding(DATA["me_too"])[0][0] != "open_application",
      "the Italian 'me too' is not an app")
agent.remember([("weather", {"place": DATA["weather_place"]})])
check(U.understanding(DATA["also_tomorrow"]) == [("weather", {"place": DATA["weather_place"], "when": DATA["tomorrow"]})],
      "the Italian 'and tomorrow too?': the day")
check(U.understanding(DATA["also_place"][0]) == [("weather", {"place": DATA["also_place"][1]})],
      "the Italian 'in Milan too': the place")
# 14 Dec: the bare «and tomorrow?» right after a forecast is the forecast of that day
for said, day in DATA["weather_when"]:
    agent.remember([("weather", {"place": DATA["weather_place"], "when": "today"})])
    got = U.understanding(said)
    check(got == [("weather", {"place": DATA["weather_place"], "when": day})], "%r after the weather (%r)" % (said, got))
for said in DATA["weather_not_when"]:
    agent.remember([("weather", {"place": DATA["weather_place"]})])
    got = U.understanding(said)
    check(not got or got[0][0] != "weather", "%r is not a day for the weather (%r)" % (said, got))
from intelligence.agent import followup as _FU  # noqa: E402
check(_FU.weather_when("and tomorrow") == "tomorrow" and _FU.weather_when("tomorrow") == "",
      "weather_when: only the follow-up form")
agent.remember([("open_application", {"app": "firefox"})])
got = U.understanding(DATA["weather_when"][0][0])
check(not got or got[0][0] != "weather", "«and tomorrow?» after another command is not the weather (%r)" % got)
agent.remember([("create_folder", {"name": DATA["folder_name"], "location": "desktop"})])
got = U.understanding(DATA["open_it"])
check(got and got[0][0] == "open_folder" and got[0][1]["folder"].endswith(DATA["folder_name"]),
      "the Italian 'open it' opens the folder just made")
agent._previous["at"] -= 3600
check(U.understanding(DATA["close_it"]) is None, "an hour later, no follow-up")

# audit of 10 Dec: «the last one» is the last action; accents and quotes kept in the steps
for t, want in DATA["undo_last_words"]:
    got = U.understanding(t)
    check(got and got[0][0] == want, "%s -> %s (%r)" % (t, want, got))
said, field, text = DATA["accents_plan"]
got = U.understanding(said)
check(got and got[-1] == ("fill_ui", {"field": field, "text": text}), "a plan keeps the accents of what is typed (%r)" % got)
said, field, text = DATA["quoted"]
got = U.understanding(said)
check(got == [("fill_ui", {"field": field, "text": text})], "never split inside quotes (%r)" % got)

# ---- 10 Dec: "and go to …" starts a step; the time in a city; who made ZETA
for t in DATA["go_to_site"]:
    got = U.understanding(t)
    check(got == [("open_application", {"app": "firefox"}), ("open_url", {"url": "wikipedia.org"})],
          "%s -> app, then the site (%r)" % (t, got))
for t, place in DATA["time_in"]:
    got = U.understanding(t)
    check(got == [("current_time", {"place": place} if place else {})], "%s -> current_time %s (%r)" % (t, place, got))
for place, ok in DATA["time_places"]:
    out = C.current_time({"place": place})
    check(out.ok == ok and ((":" in out.message) == ok), "the time in %s: %r" % (place, out.message))
check(C.current_time({"place": "new york"}).message.startswith("New York:"), "a city name keeps its capitals")
for t in DATA["creator"]:
    got = U.understanding(t)
    check(got == [("about_creator", {})], "%s -> about_creator (%r)" % (t, got))
check(C.REGISTRY["about_creator"].risk == "read", "the creator answer runs nothing")
for t in DATA["not_creator"]:
    got = U.understanding(t)
    check(not got or got[0][0] != "about_creator", "%s is not about ZETA (%r)" % (t, got))
# 10 Dec: "what is my name?" is answered from memory, never by the model
from intelligence.agent import cap_memory as CM
for t in DATA["name_question"]:
    got = CM.understand(t)
    check(got == [("user_name", {})], "%s -> user_name (%r)" % (t, got))
for t in DATA["not_name_question"]:
    got = CM.understand(t)
    check(not got or got[0][0] != "user_name", "%s is not the name question (%r)" % (t, got))
check(C.REGISTRY["user_name"].risk == "read", "the name answer runs nothing")

print("\n%d failed" % len(FAILS) if FAILS else "\nall passed")
sys.exit(1 if FAILS else 0)
