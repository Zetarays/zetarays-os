# SPDX-License-Identifier: GPL-3.0-or-later
"""Restore points and the battery charge limit by voice (5.0).

  create_restore_point()      «create a restore point»: starts
                              /usr/libexec/zeta-restore-point now (the
                              administrator password, then a few minutes;
                              a notification says how it went). Nothing to
                              undo: a restore point changes nothing.
  restore_point_choice(day)   «go back to yesterday», «restore the system»: finds
                              the restore point of that day and opens
                              Settings › Backup with it highlighted. It NEVER
                              restores: the user clicks Restore there, reads
                              what happens, and confirms again in Timeshift.
  list_restore_points()       «which restore points do I have?»
  battery_limit(state)        «limit the charge to 80%» (on), «remove the
                              charge limit» (off), «is the charge limited?»
                              (status). Undo puts the previous state back.

In guest mode (intelligence/guest.py) creating, choosing a restore point and
changing the battery limit are refused with guest.refusal(), through each
capability's check; the list and the limit's state can still be read.

The rules: system/restore_points.py and system/battery_limit.py. Words:
i18n-data/safety.json, read by understand(), which understanding.py consults
right after guest mode.
"""
from __future__ import annotations

import datetime
import re
import subprocess

from i18n import language, ntr, tr
from i18n_data import load

from .. import guest
from . import capabilities as C
from .capabilities import Outcome, capabilities

import sys
if "/usr/lib/zeta" not in sys.path:
    sys.path.insert(0, "/usr/lib/zeta")
from system import battery_limit as B  # noqa: E402
from system import restore_points as R  # noqa: E402
from system import snapshots  # noqa: E402

RESTORE_HELPER = R.HELPER
_W = load("safety")


def _pattern(key: str):
    days = sorted(_W["days"], key=len, reverse=True)
    alternatives = "|".join(re.escape(d).replace(re.escape("{N}"), r"\d{1,2}") for d in days)
    p = (_W[key].replace("{NOUN}", _W["rp_noun"]).replace("{PLURAL}", _W["rp_plural"])
         .replace("{DAYS}", "(?:%s)" % alternatives))
    return re.compile(p)


_CREATE, _LIST, _DAY, _ANY, _UPDATE = (_pattern(k) for k in ("create", "list", "restore_day",
                                                             "restore_any", "restore_update"))
_BAT_ON, _BAT_OFF, _BAT_STATUS = (_pattern(k) for k in ("battery_on", "battery_off",
                                                        "battery_status"))


def days_ago(word: str) -> int | None:
    """Days ago for a day expression of safety.json ("yesterday" -> 1, "3
    days ago" -> 3, and the Italian ones), None when unknown."""
    word = " ".join((word or "").split())
    if word in _W["days"] and _W["days"][word] != "N":
        return int(_W["days"][word])
    for key, value in _W["days"].items():
        if value == "N":
            m = re.fullmatch(re.escape(key).replace(re.escape("{N}"), r"(\d{1,2})"), word)
            if m:
                return int(m.group(1))
    return None


# ================================================================ by voice
def understand(t: str):
    """(capability, arguments) for the restore point and battery limit
    sentences; None otherwise. `t` as understanding.py gives it."""
    t = " ".join((t or "").replace("’", "'").split()).strip(" .,:;!?")
    if not t:
        return None
    if _BAT_STATUS.fullmatch(t):
        return "battery_limit", {"state": "status"}
    if _BAT_OFF.fullmatch(t):
        return "battery_limit", {"state": "off"}
    m = _BAT_ON.fullmatch(t)
    if m:
        args = {"state": "on"}
        if m.group("pct"):
            args["percent"] = int(m.group("pct"))
        return "battery_limit", args
    if _CREATE.fullmatch(t):
        return "create_restore_point", {}
    if _LIST.fullmatch(t):
        return "list_restore_points", {}
    m = _DAY.fullmatch(t)
    if m:
        return "restore_point_choice", {"day": days_ago(m.group("day"))}
    if _UPDATE.fullmatch(t):
        return "restore_point_choice", {"before_update": True}
    if _ANY.fullmatch(t):
        return "restore_point_choice", {}
    return None


# ================================================================ restore points
def _yes(value) -> bool:
    return value is True or str(value).strip().lower() in ("true", "1", "yes")


def _when(item, now=None) -> str:
    """«today at 18:02», «yesterday at 9:15», «on 3/12 at 10:00»."""
    when = item.get("time")
    if not isinstance(when, datetime.datetime):
        return item.get("name", "")
    now = now or datetime.datetime.now()
    clock = when.strftime("%H:%M")
    delta = (now.date() - when.date()).days
    if delta == 0:
        return tr("today at {time}").format(time=clock)
    if delta == 1:
        return tr("yesterday at {time}").format(time=clock)
    return tr("on {date} at {time}").format(date=when.strftime("%x"), time=clock)


def _guest_check(args) -> Outcome | None:
    """Guest mode: a guest may not make or pick restore points nor change
    the battery limit (agent.execute runs this before any confirmation);
    reading the list or the limit's state is fine."""
    if guest.active():
        return Outcome(False, guest.refusal(), {"log": "guest mode"})
    return None


def _battery_check(args) -> Outcome | None:
    if str(args.get("state") or "").strip().lower() == "status":
        return None
    return _guest_check(args)


def _not_available() -> Outcome | None:
    if snapshots.is_live():
        return Outcome(False, tr("Restore points need ZETA RAYS installed on the computer."))
    if not snapshots.installed():
        return Outcome(False, tr("Timeshift is not installed, so there are no restore points."))
    return None


@capabilities("create_restore_point", "Creates a restore point of the system files now (Timeshift; "
              "asks for the administrator password, takes a few minutes).", {}, check=_guest_check)
def create_restore_point(args):
    refused = _not_available()
    if refused:
        return refused
    try:
        subprocess.Popen([RESTORE_HELPER, "now"], start_new_session=True,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL)
    except OSError:
        return Outcome(False, tr("I couldn't start the restore point."))
    return Outcome(True, tr("I'm creating a restore point of the system: type the administrator "
                            "password when asked, then it takes a few minutes. A notification "
                            "tells you when it's ready."))


@capabilities("list_restore_points", "Says which restore points of the system exist.", {}, risk="read")
def list_restore_points(args):
    refused = _not_available()
    if refused:
        return refused
    found = snapshots.listing()
    if not found:
        return Outcome(True, tr("There are no restore points yet. Say “create a restore point” to "
                                "make one."))
    newest = ", ".join(_when(s) for s in found[:3])
    return Outcome(True, ntr("You have {n} restore point: {list}.",
                             "You have {n} restore points, the newest: {list}.",
                             len(found)).format(n=len(found), list=newest))


@capabilities("restore_point_choice", "Opens the list of restore points to bring the system back to "
              "how it was on a day (never restores by itself).",
              {"day": "days ago (1 = yesterday), optional",
               "before_update": "true for the newest one made before an update, optional"},
              check=_guest_check)
def restore_point_choice(args):
    refused = _not_available()
    if refused:
        return refused
    found = snapshots.listing()
    if not found:
        return Outcome(False, tr("There are no restore points yet, so I can't bring the system back."))
    day = args.get("day")
    try:
        day = int(day) if day is not None and str(day).strip() != "" else None
    except ValueError:
        day = None
    automatic = [s for s in found if s.get("auto")]
    if day is not None:
        chosen = R.for_day(found, day)
    elif _yes(args.get("before_update")) and automatic:
        chosen = automatic[0]
    else:
        chosen = found[0]
    if chosen is not None:
        try:
            R.write_choice(chosen["name"])      # before the page opens: it reads the choice when shown
        except OSError:
            pass
    opened = C.open_settings({"page": "backup"})
    if not opened.ok:
        R.take_choice()                          # not left for a later, unrelated opening
        return opened
    if chosen is None:
        return Outcome(True, tr("I opened Settings › Backup. There is no restore point that old: the "
                                "oldest is from {when}.").format(when=_when(found[-1])))
    return Outcome(True, tr("I opened Settings › Backup: the restore point from {when} is "
                            "highlighted. Nothing changes until you click Restore and confirm; "
                            "the computer then restarts. Your personal files stay as they are.")
                   .format(when=_when(chosen)))


# ================================================================ battery limit
def _set_limit(on: bool) -> tuple[bool, str]:
    try:
        r = subprocess.run(["pkexec", B.HELPER, "--lang=%s" % language(), "set",
                            str(B.LIMIT) if on else "off"],
                           capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.SubprocessError) as e:
        return False, str(e)
    if r.returncode in (126, 127) and not r.stdout.strip():
        return False, tr("Canceled: the administrator password was not given.")
    return r.returncode == 0, ""


def check_battery(left) -> str | None:
    """cap_undo's check "battery_limit": None when the limit is still the
    one the change left."""
    if bool(B.is_limited()) == bool((left or {}).get("limited")):
        return None
    return tr("the battery limit was changed again after that")


@capabilities("battery_limit", "Keeps the battery at 80% (state on), charges it to 100% again "
              "(off), or says whether the limit is on (status). Only on laptops that support it.",
              {"state": "on, off or status", "percent": "optional, only 80 is offered"}, ["state"],
              check=_battery_check)
def battery_limit(args):
    state = str(args.get("state") or "").strip().lower()
    if not B.supported():
        return Outcome(False, tr("This computer doesn't let me limit the battery charge."))
    limited = B.is_limited()
    if state == "status":
        if limited:
            return Outcome(True, tr("Yes: charging stops at {n}%.").format(n=B.current()))
        return Outcome(True, tr("No: the battery charges to 100%."))
    if state not in ("on", "off"):
        return Outcome(False, tr("Should I limit the charge or remove the limit?"))
    on = state == "on"
    note = ""
    try:
        percent = int(args.get("percent")) if args.get("percent") not in (None, "") else None
    except (TypeError, ValueError):
        percent = None
    if on and percent is not None and percent != B.LIMIT:
        note = " " + tr("I can only use {n}%, the value that protects the battery best.").format(
            n=B.LIMIT)
    if on == limited and (not on or B.current() == B.LIMIT):
        return Outcome(True, (tr("The battery is already kept at {n}%.").format(n=B.LIMIT) if on
                              else tr("There is no charge limit: the battery charges to 100%."))
                       + note)
    ok, error = _set_limit(on)
    now = B.is_limited()
    if not ok or now != on:
        return Outcome(False, error or tr("I couldn't change the battery limit."))
    undo = {"capability": "battery_limit", "arguments": {"state": "off" if on else "on"},
            "label": (tr("Charge to 100% again") if on else
                      tr("Keep the battery at {n}% again").format(n=B.LIMIT)),
            "check": "battery_limit", "left": {"limited": on}}
    return Outcome(True, (tr("Done: charging stops at {n}%, so the battery lasts longer. It stays "
                             "like this after a restart.").format(n=B.LIMIT) if on
                          else tr("Done: the battery charges to 100% again."))
                   + note, {"undo": undo})


def _register_check():
    from . import cap_undo
    cap_undo._CHECKS["battery_limit"] = check_battery


_register_check()
