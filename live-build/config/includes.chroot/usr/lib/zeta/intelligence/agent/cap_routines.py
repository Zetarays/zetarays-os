# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA Core capabilities: the morning routine ZETA proposes (5.1).

  accept_routine()        "yes, make the routine":
                          the scene of the pending proposal (one
                          create_scene call: journal and Undo)
  stop_routines(off)      "stop suggesting routines" (Undo turns the proposals on again)

The proposal itself is made at login by `zeta-nudge login`
(intelligence/routines.py). The words are in i18n-data/nudges.json.
understand() is called by cap_rules.understand.
"""
from __future__ import annotations

from i18n import tr

from .capabilities import Outcome, capabilities


def _routines():
    from .. import routines
    return routines


@capabilities("accept_routine", "Makes the morning routine ZETA proposed into a scene (one word that "
              "opens those apps).", {})
def accept_routine(args):
    ok, text = _routines().accept()
    return Outcome(ok, text, {} if ok else {"mood": "neutral"})


@capabilities("stop_routines", "Stops (or starts again) the routine proposals ZETA makes at login.",
              {"off": "true to stop the proposals, false to have them again"})
def stop_routines(args):
    R = _routines()
    off = args.get("off", True) not in (False, "false", "no", 0)
    before = R.is_off()
    if not R.set_off(off):
        return Outcome(False, tr("I couldn't save the choice."))
    text = tr("Ok, I won't propose routines any more, and I forgot the apps I had noted.") if off else \
        tr("Ok, I'll propose a routine again when I notice the same apps every morning.")
    undo = {"capability": "stop_routines", "label": tr("Put the routine proposals back as they were"),
            "arguments": {"off": before}}
    return Outcome(True, text, {"undo": undo})


def understand(text: str):
    """"yes, make the routine" (only while a proposal waits), "stop suggesting
    routines": [(capability, arguments)] or None. `text` is already without
    polite words."""
    from .. import rules
    R = _routines()
    t = rules.norm(text)
    if R.matches("routine_stop", t):
        return [("stop_routines", {"off": True})]
    if R.matches("routine_start", t):
        return [("stop_routines", {"off": False})]
    if R.matches("routine_accept", t) and R.pending() is not None:
        return [("accept_routine", {})]
    return None
