# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA Core 5.0: what the user says next about the command ZETA just ran
(agent.previous(): the last request's actions, kept in memory for a few
minutes, never on disk).

  «close it», «close them»      closes the apps the last command opened
  «do it again», «once more»    runs the last command again (a plan: all of
                                it, with its one confirmation if it had one)
  «also Thunderbird»,           the same action with something else: open,
  «in Milan too», «X too»       close, focus an app, open a folder, the
                                weather of a place, a web search, install
  «open it»                     what the last command created, copied or
                                moved (the same rule as «... and then open
                                it» inside one request)

Words: i18n-data/followup.json. Anything else, or nothing done recently:
None, and the sentence goes on to the other rules.
"""
from __future__ import annotations

import re

from i18n_data import load

_W = load("followup")
_CLOSE = re.compile(_W["close"])
_AGAIN = re.compile(_W["again"])
_ALSO = re.compile(_W["also"])
_DROP = re.compile(_W["drop"])
_NOT = re.compile(_W["not_a_thing"])
_WHEN = re.compile(_W["when_words"])
WITHIN = 300.0                    # seconds: a follow-up refers to a command this recent
ALSO_WITHIN = 120.0               # «also X» is vaguer: only right after the command
# the actions «also X» may repeat with another thing, and which argument X is
ALSO = {"open_application": "app", "close_application": "app", "focus_application": "app",
        "open_folder": "folder", "weather": "place", "search_web": "query",
        "install_package": "package", "remove_package": "package", "is_installed": "app"}
OPENED_APPS = ("open_application", "focus_application")


def understand(t: str):
    """[(capability, arguments)] for a follow-up of the last command, else
    None. `t` is the normalized sentence (lowercase, no accents)."""
    from . import agent
    from . import understanding as U
    t = (t or "").strip(" .,:;!?")
    if not t or len(t) > 60:
        return None
    last = agent.previous(WITHIN)
    if not last:
        return None
    if _CLOSE.fullmatch(t):
        apps = [a.get("app") for n, a in last if n in OPENED_APPS and a.get("app")]
        return [("close_application", {"app": x}) for x in apps] or None
    if _AGAIN.fullmatch(t):
        plan = U.Plan(last, [])
        return plan if len(last) > 1 else list(last)
    opened = U.pronoun(t, last)
    if opened:
        return [opened]
    m = _ALSO.fullmatch(t)
    if m and len(last) == 1 and agent.previous(ALSO_WITHIN):
        name, args = last[0]
        key = ALSO.get(name)
        thing = next((g for g in m.groups() if g), "").strip()
        while key and _DROP.match(thing):
            thing = _DROP.sub("", thing, count=1).strip()
        if name == "weather" and _WHEN.fullmatch(thing):
            return [("weather", {**{k: v for k, v in args.items() if k != "when"}, "when": thing})]
        if key and thing and len(thing.split()) <= 4 and not _NOT.fullmatch(thing):
            if key == "app":
                # «I like it too», «now too»: only a real app, never a
                # piece of a chat sentence taken for one
                from .state import find_app
                if find_app(thing) is None:
                    return None
            new = {k: v for k, v in args.items() if k == key or k not in ("item", "location")}
            new[key] = thing
            return [(name, new)]
    return None
