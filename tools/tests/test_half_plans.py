#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for requests with several steps where one piece is not understood
locally: half a plan is never run, and no single action taken from the
whole sentence stands in for it (understanding.understanding,
agent.plan_with_model, agent.half_plan, Assistant.respond). Also «create a
NAME folder» and «a folder for the NAME».

HOME is a temporary folder; no action runs (agent.run_all is replaced by a
recorder), and the model is a fake one.

    python3 tools/tests/test_half_plans.py
"""
import json
import os
import sys
import tempfile
import types

HERE = os.path.dirname(os.path.abspath(__file__))
CHROOT = os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot")
sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))
os.environ.setdefault("ZETA_I18N_DATA", os.path.join(CHROOT, "usr", "share", "zeta", "i18n-data"))
TMP = os.path.realpath(tempfile.mkdtemp(prefix="zeta-half-plans-test-"))
os.environ["HOME"] = TMP
os.environ["XDG_DATA_HOME"] = os.path.join(TMP, ".local", "share")
os.environ["XDG_CONFIG_HOME"] = os.path.join(TMP, ".config")
for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES"):
    os.environ.pop(name, None)
os.environ["LANG"] = "C"
# what the person says in this test is data: tools/tests/data/half-plans.json
with open(os.path.join(HERE, "data", "half-plans.json"), encoding="utf-8") as f:
    DATA = json.load(f)

from intelligence.agent import agent  # noqa: E402
from intelligence.agent import understanding as U  # noqa: E402

FAILS = []


def check(cond, what):
    print(("ok   " if cond else "FAIL ") + what)
    if not cond:
        FAILS.append(what)


# ---- local understanding: never one action from the whole sentence
for said, _missing in DATA["partial"]:
    got = U.understanding(said)
    check(got is None, "%r: nothing understood locally, not one piece of it (%r)" % (said, got))
    check(U.pieces(said) and len(U.pieces(said)) == 2, "%r: still two pieces for the model" % said)
got = U.understanding(DATA["junk_app"])
check(got is None, "no app named after the whole sentence (%r)" % (got,))
for said, cap in DATA["split_by_mistake"]:
    got = U.understanding(said)
    check(got and len(got) == 1 and got[0][0] == cap, "%r split by mistake is still %s (%r)" % (said, cap, got))
for said, cap in DATA["filler_first"]:
    got = U.understanding(said)
    check(got and len(got) == 1 and got[0][0] == cap, "%r: ZETA's name is not a step (%r)" % (said, got))
    check(U.pieces(said) is None, "%r: one piece" % said)
check(U.understanding("open firefox, raise the volume and lock the screen") is not None,
      "a plan understood whole is still a plan")


# ---- «create a NAME folder», «a folder for the NAME»
for said, name, place in DATA["folder_names"]:
    got = U.understanding(said)
    check(got == [("create_folder", {"name": name, "location": place})],
          "%r -> folder %r in %s (%r)" % (said, name, place, got))
for said in DATA["not_folder"]:
    got = U.understanding(said)
    check(not got or got[0][0] != "create_folder", "%r creates no folder (%r)" % (said, got))
for said in DATA["full_plan"]:
    got = U.understanding(said)
    check(got and [n for n, _a in got] == ["create_folder", "set_volume"],
          "%r: both steps understood locally (%r)" % (said, got))


# ---- the model: the whole plan, or nothing and the reason
class NoModel:
    """A model that never finds an action."""

    def __init__(self):
        self.asked = []

    def available(self):
        return True

    def structured(self, messages, schema, n):
        self.asked.append(messages[-1]["content"])
        return {"action": "none"}


class VolumeModel(NoModel):
    """A model that turns every request into «turn up the volume»: the old
    bug, when it was asked about the whole sentence."""

    def structured(self, messages, schema, n):
        self.asked.append(messages[-1]["content"])
        return {"action": "set_volume", "arguments": {"change": 10}} if "set_volume" in schema["properties"][
            "action"]["enum"] else {"action": "none"}


for said, missing in DATA["partial"]:
    report = {}
    check(agent.plan_with_model(said, NoModel(), report=report) is None, "%r: no half plan" % said)
    check(report.get("missing") == missing and report.get("understood") is True,
          "%r: the report names the missing piece (%r)" % (said, report))
    answer = agent.half_plan(report) or ""
    check(missing in answer and "did nothing" in answer, "%r: the answer says so (%r)" % (said, answer))
for said in DATA["chat_steps"]:
    report = {}
    check(agent.plan_with_model(said, NoModel(), report=report) is None, "%r: no plan" % said)
    check(not report.get("understood") and agent.half_plan(report) is None,
          "%r: no step is an action, so it is just a conversation (%r)" % (said, report))
report = {}
check(agent.plan_with_model(", ".join(["lock the screen"] * 7), NoModel(), report=report) is None and
      "at most 6" in (agent.half_plan(report) or ""), "too many steps: refused, and said")


# ---- the whole turn through the Assistant: nothing runs, the reason is said
from intelligence import assistant as A  # noqa: E402

RAN, CHATS = [], []


def fake_run_all(actions, confirm=None, origin="local", on_text=None, stop=None):
    RAN.append(list(actions))
    return "RAN"


REAL_RUN_ALL = agent.run_all
agent.run_all = fake_run_all


class FakeProvider(VolumeModel):
    cancel_token = None
    config = types.SimpleNamespace(system="", context=4096, max_tokens=256)


def turn(said):
    RAN.clear()
    CHATS.clear()
    a = A.Assistant(provider=FakeProvider())
    a.ask = lambda text, **kw: CHATS.append(text) or "CHAT"
    a.memory.save_turn = lambda *x, **kw: None
    return a.respond(said)


for said, missing in DATA["partial"]:
    reply = turn(said)
    check(RAN == [] and not CHATS, "assistant: %r runs nothing (%r)" % (said, RAN))
    check(missing in reply and "did nothing" in reply, "assistant: and says which step (%r)" % reply)
for said in DATA["chat_steps"]:
    reply = turn(said)
    check(RAN == [] and CHATS == [said], "assistant: %r is answered as a conversation (%r %r)" % (said, RAN, reply))
reply = turn(DATA["full_plan"][0])
check(len(RAN) == 1 and [n for n, _a in RAN[0]] == ["create_folder", "set_volume"],
      "assistant: a plan understood whole runs whole (%r)" % RAN)

# ---- 6.0: the plan's card. A plan understood whole shows its card before
# anything runs (refused here: nothing runs); a half plan never gets a card
agent.run_all = REAL_RUN_ALL
CARDS = []


def turn_with_card(said):
    CARDS.clear()
    a = A.Assistant(provider=FakeProvider())
    a.ask = lambda text, **kw: CHATS.append(text) or "CHAT"
    a.memory.save_turn = lambda *x, **kw: None
    return a.respond(said, confirm=lambda r: CARDS.append(r.preview) or False)


reply = turn_with_card(DATA["full_plan"][0])
check(len(CARDS) == 1 and CARDS[0].startswith("A plan of 2 steps:") and "nothing was done" in reply,
      "assistant: the whole plan is shown on one card first, and refused it does nothing (%r)" % CARDS)
for said, _missing in DATA["partial"]:
    turn_with_card(said)
    check(not CARDS, "assistant: %r, a half plan, never shows a card" % said)

print("\n%d failed" % len(FAILS) if FAILS else "\nall passed")
sys.exit(1 if FAILS else 0)
