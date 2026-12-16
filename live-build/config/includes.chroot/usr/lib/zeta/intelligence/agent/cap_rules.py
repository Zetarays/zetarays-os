# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA Core capabilities: rules said by voice, run by events (5.1).

  add_rule(sentence)     "when I connect the headphones, set the volume to 30%":
                         the rule is understood again from the sentence
                         (intelligence/rules.py), saved, and for a time
                         rule its user timer is written and enabled
  list_rules()           "what rules do you have?"
  remove_rule(which|id)  "remove the headphones rule", "remove rule 2",
                         "remove all the rules" (Undo puts them back)
  restore_rule(rules)    only for Undo

understand() is called by agent/understanding.py before a sentence is split
at its «and»: a rule's action may hold one. It also passes on the answers
to the routine ZETA proposed (cap_routines.py).
"""
from __future__ import annotations

import threading

from i18n import ntr, tr

from . import capabilities as C
from .capabilities import Outcome, capabilities

_busy = threading.local()          # understand() of a rule's action must not look for a rule again


def _rules():
    from .. import rules
    return rules


def _parse(sentence: str) -> dict:
    from .. import timeparse
    from . import state as S
    from .understanding import understanding
    return _rules().parse(sentence, understand=understanding, find_app=S.find_app,
                          registry=C.REGISTRY, timeparse=timeparse)


def _guarded(fn, *args):
    if getattr(_busy, "on", False):
        return {}
    _busy.on = True
    try:
        return fn(*args)
    finally:
        _busy.on = False


def _not_for_guests(args):
    R = _rules()
    if R.guest_active():
        from .. import guest
        return Outcome(False, guest.refusal(), {"log": "guest mode"})
    return None


@capabilities("add_rule", "Creates a rule that runs by itself on an event: headphones connected or "
              "disconnected, the charger plugged in or out, the battery below a level, an app opening, "
              "or a time of day, e.g. when I connect the headphones set the volume to 30%.",
              {"sentence": "the whole rule as the user said it"}, ["sentence"], check=_not_for_guests)
def add_rule(args):
    R = _rules()
    sentence = str(args.get("sentence") or "")
    parsed = _guarded(_parse, sentence)
    rule = parsed.get("rule")
    if rule is None:
        return Outcome(False, R.problem_text(parsed.get("problem") or "no_trigger"), {"mood": "neutral"})
    rules = R.load_rules()
    if any(R.same(rule, r) for r in rules):
        return Outcome(True, R.problem_text("same") + " " + R.describe(rule), {"already": True})
    if len(rules) >= R.MAX_RULES:
        return Outcome(False, R.problem_text("full"))
    if rule["trigger"]["type"] == "time" and not R.install_timer(rule):
        return Outcome(False, tr("I couldn't set the timer of the rule, so I didn't save it."))
    if not R.save_rules(rules + [rule]):
        if rule["trigger"]["type"] == "time":
            R.remove_timer(rule["id"])
        return Outcome(False, tr("I couldn't save the rule."))
    text = tr("Ok: {rule}.").format(rule=R.describe(rule)[:1].lower() + R.describe(rule)[1:])
    text += " " + tr("Say “what rules do you have?” to see them all.")
    undo = {"capability": "remove_rule", "label": tr("Remove the rule"),
            "arguments": {"id": rule["id"]}}
    return Outcome(True, text, {"rule": rule["id"], "undo": undo})


@capabilities("list_rules", "Lists the rules ZETA runs by herself on events.", {}, risk="read")
def list_rules(args):
    return Outcome(True, _rules().describe_all(_rules().load_rules()))


@capabilities("remove_rule", "Removes a rule (or all of them): by number, or by what it is about, "
              "e.g. the headphones rule.",
              {"which": "the number of the rule or words about it; * for all", "id": "the rule's id (Undo)"})
def remove_rule(args):
    R = _rules()
    rules = R.load_rules()
    if not rules:
        return Outcome(False, tr("You have no rules."), {"mood": "neutral"})
    if args.get("id"):
        chosen, ambiguous = [r for r in rules if r["id"] == args["id"]], False
        if not chosen:
            return Outcome(False, tr("that rule is not there any more"), {"changed": True})
    else:
        chosen, ambiguous = R.pick(rules, str(args.get("which") or ""))
    if ambiguous:
        lines = [tr("Which one?")] + ["%d. %s" % (rules.index(r) + 1, R.describe(r)) for r in chosen]
        return Outcome(False, "\n".join(lines), {"mood": "neutral"})
    if not chosen:
        return Outcome(False, tr("I can't find that rule.") + "\n" + R.describe_all(rules), {"mood": "neutral"})
    ids = {r["id"] for r in chosen}
    if not R.save_rules([r for r in rules if r["id"] not in ids]):
        return Outcome(False, tr("I couldn't save the rules."))
    for r in chosen:
        if (r.get("trigger") or {}).get("type") == "time":
            R.remove_timer(r["id"])
    if len(chosen) == 1:
        text = tr("I removed the rule: {rule}.").format(rule=R.describe(chosen[0]))
    else:
        text = ntr("I removed {n} rule.", "I removed {n} rules.", len(chosen)).format(n=len(chosen))
    undo = {"capability": "restore_rule", "label": tr("Put the rule back"), "arguments": {"rules": chosen}}
    return Outcome(True, text, {"undo": undo})


@capabilities("restore_rule", "Puts back rules that were removed (used by Undo).",
              {"rules": "the rules to put back"}, ["rules"])
def restore_rule(args):
    R = _rules()
    back = [r for r in args.get("rules") or [] if isinstance(r, dict) and R.valid_id(r.get("id"))]
    rules = R.load_rules()
    have = {r["id"] for r in rules}
    back = [r for r in back if r["id"] not in have][:max(0, R.MAX_RULES - len(rules))]
    if not back:
        return Outcome(False, tr("the rules are already there"), {"changed": True})
    if not R.save_rules(rules + back):
        return Outcome(False, tr("I couldn't save the rules."))
    for r in back:
        if (r.get("trigger") or {}).get("type") == "time":
            R.install_timer(r)
    return Outcome(True, ntr("I put back {n} rule.", "I put back {n} rules.", len(back)).format(n=len(back)))


# ================================================================ understanding
def _clean(text):
    """The sentence without polite words and ZETA's name, as written."""
    from . import understanding as U
    lower, orig = U._two_versions(text or "")
    i = 0
    m = U._PREAMBLE.match(lower)
    if m:
        i = m.end()
    m = U._TRAILING.search(lower, i)
    j = m.start() if m else len(lower)
    return orig[i:j].strip(" ,")


def _understand(text):
    R = _rules()
    cleaned = _clean(text)
    if not cleaned:
        return None
    if R.wants_list(cleaned):
        return [("list_rules", {})]
    which = R.removal(cleaned)
    if which is not None:
        return [("remove_rule", {"which": which})]
    from . import cap_routines
    found = cap_routines.understand(cleaned)
    if found:
        return found
    parsed = _parse(cleaned + ("?" if text.rstrip().endswith("?") else ""))
    if parsed.get("rule") or parsed.get("problem"):
        return [("add_rule", {"sentence": cleaned})]
    return None


def understand(text: str):
    """[(capability, arguments)] for the sentences of rules and routines, else None."""
    if getattr(_busy, "on", False):
        return None
    _busy.on = True
    try:
        return _understand(text)
    except Exception:  # noqa: BLE001 - never in the way of other commands
        return None
    finally:
        _busy.on = False
