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
  «and tomorrow?»,              the weather just told, for another day
  «what about Saturday?»        (within two minutes of the forecast)
  «open it»                     what the last command created, copied or
                                moved (the same rule as «... and then open
                                it» inside one request)
  «no, I meant the Work         5.1: correction() finds what was meant;
  folder»                       cap_learn.py redoes the command and learns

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
_WEATHER_WHEN = re.compile(_W["weather_when"])
_CORRECTION = re.compile(_W["correction"]) if _W.get("correction") else None
_NOT_CORRECTION = re.compile(_W.get("correction_not") or "(?!)")
WITHIN = 300.0                    # seconds: a follow-up refers to a command this recent
ALSO_WITHIN = 120.0               # «also X» is vaguer: only right after the command
# the actions «also X» may repeat with another thing, and which argument X is
ALSO = {"open_application": "app", "close_application": "app", "focus_application": "app",
        "open_folder": "folder", "weather": "place", "search_web": "query",
        "install_package": "package", "remove_package": "package", "is_installed": "app"}
OPENED_APPS = ("open_application", "focus_application")


def weather_when(t: str) -> str:
    """The day of «and tomorrow?», «what about Saturday?» (normalized
    sentence), "" when the sentence is not only that."""
    m = _WEATHER_WHEN.fullmatch((t or "").strip(" .,:;!?"))
    if not m:
        return ""
    thing = m.group("x").strip()
    while _DROP.match(thing):
        thing = _DROP.sub("", thing, count=1).strip()
    return thing if _WHEN.fullmatch(thing) else ""


def correction(text: str) -> str:
    """What the user meant in "no, I meant the Work folder" ("the Work
    folder", as written), or ""."""
    if _CORRECTION is None:
        return ""
    from .understanding import _two_versions
    lower, orig = _two_versions(text or "")
    lower = lower.rstrip(" .!")
    m = _CORRECTION.fullmatch(lower)
    if not m or not m.group("x") or _NOT_CORRECTION.fullmatch(m.group("x").strip(" ,.;:!")):
        return ""                            # «I mean it» is not a correction
    return orig[m.start("x"):m.end("x")].strip(" ,.;:!")


def unwrap(last):
    """The last command with a corrected action (cap_learn.apply_correction)
    in place of its wrapper: «close it» and «do it again» are about what
    was really done."""
    out = []
    for name, args in last or []:
        if name == "apply_correction" and isinstance((args or {}).get("arguments"), dict):
            out.append((args.get("capability"), dict(args["arguments"])))
        else:
            out.append((name, args))
    return out


def understand(t: str):
    """[(capability, arguments)] for a follow-up of the last command, else
    None. `t` is the normalized sentence (lowercase, no accents)."""
    from . import agent
    from . import understanding as U
    t = (t or "").strip(" .,:;!?")
    if not t or len(t) > 60:
        return None
    last = unwrap(agent.previous(WITHIN))
    if not last:
        return None
    if _CLOSE.fullmatch(t):
        apps = [a.get("app") for n, a in last if n in OPENED_APPS and a.get("app")]
        return [("close_application", {"app": x}) for x in apps] or None
    if _AGAIN.fullmatch(t):
        plan = U.Plan(last, [])
        return plan if len(last) > 1 else list(last)
    when = weather_when(t)
    if when and len(last) == 1 and last[0][0] == "weather" and agent.previous(ALSO_WITHIN):
        args = last[0][1]
        return [("weather", {**{k: v for k, v in args.items() if k != "when"}, "when": when})]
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
