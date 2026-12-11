# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA Core capabilities: screen time and parental controls (5.0). Read only.

  screen_time(day?, app?)    «how long have I used the computer today?»,
                             «how long did I use Firefox this week?»
  family_time_left(name?)    «how much time does Luca have left?»; without a
                             name, the person asking (a child account)

Screen time is in system/screentime.py (the files of this user); parental
controls in system/family.py (rules in /etc/zeta/family.json, readable by
everybody, set only in Settings › Users with an administrator's password).
By voice nothing is changed. The words are in i18n-data/family.json;
understand() is called by agent/understanding.py.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import pwd
import re

from i18n import tr
from i18n_data import load

from .capabilities import Outcome, capabilities

_W = load("family")
_SCREEN = [re.compile(p) for p in _W["screen_time"]]
_APP = [re.compile(p) for p in _W["app_time"]]
_OTHER = [re.compile(p) for p in _W["time_left_other"]]
_SELF = [re.compile(p) for p in _W["time_left_self"]]
_YESTERDAY = re.compile(_W["yesterday"])
_WEEK = re.compile(_W["week"])
_NOT_APP = re.compile(_W["not_an_app"])
_COMPUTER = re.compile(_W["computer_words"] + r"$")
_NOT_NAMES = set(_W["not_names"])


def _st():
    from system import screentime
    return screentime


def _fam():
    from system import family
    return family


# ================================================================ understanding
def _day(rest: str) -> str:
    if _WEEK.search(rest or ""):
        return "week"
    if _YESTERDAY.search(rest or ""):
        return "yesterday"
    return "today"


def me() -> str:
    try:
        return pwd.getpwuid(os.getuid()).pw_name
    except KeyError:
        return ""


def children(conf=None) -> list[dict]:
    """[{"user", "full_name", "first"}] of the accounts with parental controls."""
    F = _fam()
    conf = conf if conf is not None else F.load()
    out = []
    for user in sorted(conf["users"]):
        try:
            full = pwd.getpwnam(user).pw_gecos.split(",")[0]
        except KeyError:
            continue
        out.append({"user": user, "full_name": full or user, "first": F.first_name(full, user)})
    return out


def _plain(text: str) -> str:
    import unicodedata
    t = unicodedata.normalize("NFD", (text or "").lower())
    return "".join(c for c in t if unicodedata.category(c) != "Mn")


def find_child(name: str, kids=None) -> dict | None:
    """The child called `name` (user name, first name or full name)."""
    n = _plain(name).strip()
    if not n:
        return None
    for k in kids if kids is not None else children():
        if n in (_plain(k["user"]), _plain(k["first"]), _plain(k["full_name"])):
            return k
    return None


def understand(t: str):
    """(capability, arguments) for screen time and the time left; None otherwise."""
    t = " ".join((t or "").replace("’", "'").split()).strip(" .,:;!?")
    if not t:
        return None
    for r in _SCREEN:
        m = r.fullmatch(t)
        if m:
            return "screen_time", {"day": _day(m.group("rest"))}
    for r in _OTHER:
        m = r.fullmatch(t)
        if m and m.group("name") not in _NOT_NAMES and find_child(m.group("name")):
            return "family_time_left", {"name": m.group("name")}
    for r in _SELF:
        if r.fullmatch(t) and not _NOT_APP.search(t) and me() in _fam().load()["users"]:
            return "family_time_left", {}
    for r in _APP:
        m = r.fullmatch(t)
        if m and not _NOT_APP.search(m.group("app")) and not _COMPUTER.fullmatch(m.group("app")):
            from . import state as S
            if S.find_app(m.group("app")) is not None:
                return "screen_time", {"day": _day(m.group("rest") or ""), "app": m.group("app")}
    return None


# ================================================================ screen time
def _not_for_guests(args):
    from .. import guest
    if guest.active():
        return Outcome(False, guest.refusal(), {"log": "guest mode"})
    return None


def _days_of(day: str, now: float) -> list[str]:
    today = dt.date.fromtimestamp(now)
    if day == "yesterday":
        return [(today - dt.timedelta(days=1)).isoformat()]
    if day == "week":
        return [(today - dt.timedelta(days=i)).isoformat() for i in range(6, -1, -1)]
    return [today.isoformat()]


def tell_screen_time(day: str, totals: dict, names: dict, enabled: bool, app: str = "",
                     app_classes=(), days: int = 1) -> str:
    """The answer, from the numbers (pure: tested)."""
    st = _st()
    if not enabled:
        return tr("Screen time is turned off. You can turn it on in Settings › Screen Time.")
    if app:
        secs = sum(v for k, v in totals["apps"].items() if k.lower() in app_classes or
                   k.lower().rsplit(".", 1)[-1] in app_classes)
        if secs < 60:
            return {"yesterday": tr("Yesterday you did not use {app}."),
                    "week": tr("In the last 7 days you did not use {app}.")}.get(
                day, tr("Today you have not used {app} yet.")).format(app=app)
        return {"yesterday": tr("Yesterday you used {app} for {time}."),
                "week": tr("In the last 7 days you used {app} for {time}.")}.get(
            day, tr("Today you have used {app} for {time}.")).format(app=app, time=st.span(secs))
    total = totals["total"]
    if total < 60:
        return {"yesterday": tr("Yesterday the computer was not used, or screen time was not recorded."),
                "week": tr("In the last 7 days nothing was recorded.")}.get(
            day, tr("Today you have used the computer for less than a minute."))
    text = {"yesterday": tr("Yesterday you used the computer for {time}."),
            "week": tr("In the last 7 days you used the computer for {time}, about {avg} a day.")}.get(
        day, tr("Today you have used the computer for {time}.")).format(
        time=st.span(total), avg=st.span(total / max(1, days)))
    top = st.top_apps(totals["apps"], 3)
    if top:
        items = [tr("{app} ({time})").format(app=names.get(c, c), time=st.span(s)) for c, s in top]
        text += " " + tr("Most of it: {list}.").format(list=", ".join(items))
    return text


@capabilities("screen_time", "Tells how long the computer (or one app) was used today, yesterday or in "
              "the last 7 days, from the screen time recorded on this computer.",
              {"day": "today, yesterday or week (optional)", "app": "an app name (optional)"},
              risk="read", check=_not_for_guests)
def screen_time(args):
    import time
    st = _st()
    day = str(args.get("day") or "today").strip().lower()
    day = day if day in ("today", "yesterday", "week") else "today"
    now = time.time()
    totals = {"total": 0, "apps": {}}
    days = _days_of(day, now)
    for d in days:
        u = st.usage(d, now)
        totals["total"] += u["total"]
        for k, v in u["apps"].items():
            totals["apps"][k] = totals["apps"].get(k, 0) + v
    app, classes = "", ()
    if args.get("app"):
        from . import state as S
        a = S.find_app(str(args["app"]))
        if a is None:
            return Outcome(False, tr("I can't find “{name}” among the installed apps.").format(name=args["app"]))
        app, classes = a.name, set(a.classes)
    names = st.app_names([c for c, _s in st.top_apps(totals["apps"], 3)])
    return Outcome(True, tell_screen_time(day, totals, names, st.enabled(), app, classes, len(days)),
                   {"seconds": totals["total"]})


# ================================================================ parental controls
def _clock(iso: str | None) -> str:
    return iso[11:16] if iso and len(iso) >= 16 else ""


def tell_time_left(status: dict, who: str, self_: bool, now: dt.datetime) -> str:
    """The answer for one child's status (system/family.status) (pure: tested)."""
    st = _st()
    if status["hours"] == "out":
        nxt = status.get("next_start")
        if nxt and nxt[:10] == now.date().isoformat():
            return (tr("Right now you can't use the computer: you can from {time}.") if self_ else
                    tr("Right now {name} can't use the computer: from {time}.")).format(
                name=who, time=_clock(nxt))
        return (tr("You can't use the computer any more today.") if self_ else
                tr("{name} can't use the computer any more today.")).format(name=who)
    left, until = status.get("left"), _clock(status.get("until"))
    if left is not None:
        if left < 60:
            return (tr("Your computer time for today is over.") if self_ else
                    tr("{name}'s computer time for today is over.")).format(name=who)
        hours_end = status["hours"] == "in" and status.get("until") and \
            dt.datetime.fromisoformat(status["until"]) < now + dt.timedelta(seconds=left)
        text = (tr("You have {time} of computer time left today.") if self_ else
                tr("{name} has {time} of computer time left today.")).format(name=who, time=st.span(left))
        if hours_end:
            text += " " + tr("But the allowed hours end at {time}.").format(time=until)
        return text
    if status["hours"] == "in" and until:
        return (tr("You can use the computer until {time} today.") if self_ else
                tr("{name} can use the computer until {time} today.")).format(name=who, time=until)
    return (tr("You have no time limits: only some apps or the web filter are set.") if self_ else
            tr("{name} has no time limits: only some apps or the web filter are set.")).format(name=who)


def _state(user: str) -> dict:
    try:
        with open(os.path.join(_fam().STATE_DIR, user + ".json"), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


@capabilities("family_time_left", "Tells how much computer time a child account with parental controls "
              "has left today (or the person asking, when it is such an account). Read only: the rules "
              "are changed in Settings › Users.", {"name": "the child's name (optional)"}, risk="read")
def family_time_left(args):
    F = _fam()
    conf = F.load()
    kids = children(conf)
    name = str(args.get("name") or "").strip()
    now = dt.datetime.now()
    if not name:
        mine = me()
        if mine in conf["users"]:
            return Outcome(True, tell_time_left(F.status(mine, conf["users"][mine], _state(mine), now),
                                                "", True, now))
        if len(kids) == 1:
            k = kids[0]
        elif not kids:
            return Outcome(True, tr("No account on this computer has parental controls. An administrator "
                                    "can set them in Settings › Users."))
        else:
            return Outcome(False, tr("For whom? Accounts with parental controls: {names}.").format(
                names=", ".join(k["first"] for k in kids)))
    else:
        k = find_child(name, kids)
        if k is None:
            return Outcome(False, tr("{name} has no parental controls on this computer.").format(name=name))
    status = F.status(k["user"], conf["users"][k["user"]], _state(k["user"]), now)
    return Outcome(True, tell_time_left(status, k["first"], k["user"] == me(), now))
