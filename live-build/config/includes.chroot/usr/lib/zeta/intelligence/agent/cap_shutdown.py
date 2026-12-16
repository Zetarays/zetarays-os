# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA capabilities: a shutdown at a set time, and its cancel.

  schedule_shutdown(when)   «shut down the computer in 10 minutes / at 11
                            pm»: always asks first; a transient user timer
                            (systemd-run --user) powers the computer off at
                            that time, and a second one shows a warning one
                            minute before
  cancel_shutdown           «cancel the shutdown»: stops both timers
  shutdown_status           «when will the computer turn off?»

Nothing waits in ZETA: systemd keeps the two timers (unit names
zeta-shutdown and zeta-shutdown-warn), and they go away by themselves after
firing (--collect). A new schedule replaces the old one. The time comes
from intelligence/timeparse.py, at most 24 hours ahead. Undo cancels it.
Words: i18n-data/shutdown.json.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone

from i18n import ntr, tr
from i18n_data import load

from .. import timeparse as T
from . import state as S
from .capabilities import Outcome, capabilities

_W = load("shutdown")
_SCHEDULE = [re.compile(p) for p in _W["schedule"]]
_CANCEL = re.compile(_W["cancel"])
_STATUS = re.compile(_W["status"])

UNIT = "zeta-shutdown"
WARN_UNIT = "zeta-shutdown-warn"
WARN_BEFORE = 60                 # seconds: the warning comes one minute before
MIN_DELAY = 60
MAX_DELAY = 24 * 3600
RUN = S.run                      # the tests replace it
NOW = datetime.now               # the tests put a fixed clock here


def understand(t: str):
    """(capability, arguments) for these sentences; None otherwise. `t` as
    understanding.py gives it (lowercase, no accents)."""
    t = " ".join((t or "").replace("’", "'").split()).strip(" .,:;!?")
    if not t:
        return None
    if _CANCEL.fullmatch(t):
        return "cancel_shutdown", {}
    if _STATUS.fullmatch(t):
        return "shutdown_status", {}
    for rx in _SCHEDULE:
        m = rx.fullmatch(t)
        if m:
            when = m.group("when").strip()
            r = T.parse(when, NOW().replace(microsecond=0))
            if r.when is not None and r.matched and not r.rest.strip(" ,;:"):
                return "schedule_shutdown", {"when": when}
    return None


# ================================================================ the time
def due_of(when: str, now: datetime):
    """(datetime, None) or (None, the reason it can't be used)."""
    r = T.parse(str(when or ""), now)
    if r.when is None or r.rest.strip(" ,;:"):
        return None, tr("At what time? For example: “in 30 minutes” or “at 11 pm”.")
    left = (r.when - now).total_seconds()
    if left < MIN_DELAY - 1:
        return None, tr("That time has already passed, or it is less than a minute away. "
                        "To shut down now, say “shut down the computer”.")
    if left > MAX_DELAY:
        return None, tr("I can schedule a shutdown within the next 24 hours.")
    return r.when, None


def _in_words(due: datetime, now: datetime) -> str:
    """«at 23:00 (in 1 hour 30 minutes)»."""
    left = int((due - now).total_seconds() + 30) // 60 * 60
    return tr("at {time} (in {left})").format(time=T.clock(due), left=T.describe_duration(max(60, left)))


def _calendar(stamp: float) -> str:
    """A systemd calendar time in UTC: a time-zone or daylight-saving change
    in between cannot move it (as reminders.py does)."""
    return datetime.fromtimestamp(stamp, timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def timer_commands(due: float, now: float, title: str, body: str) -> list[list[str]]:
    """The systemd-run commands: the warning (when there is a minute for it)
    and the shutdown itself."""
    base = ["systemd-run", "--user", "--quiet", "--collect", "--timer-property=AccuracySec=1s"]
    out = []
    if due - now > WARN_BEFORE + 5:
        out.append(base + ["--unit=" + WARN_UNIT, "--description=ZETA shutdown warning %d" % int(due),
                           "--on-calendar=" + _calendar(due - WARN_BEFORE),
                           "notify-send", "-a", "ZETA", "-u", "critical", "-i", "system-shutdown", title, body])
    out.append(base + ["--unit=" + UNIT, "--description=ZETA shutdown %d" % int(due),
                       "--on-calendar=" + _calendar(due), "systemctl", "poweroff", "--no-ask-password"])
    return out


def scheduled() -> float | None:
    """The time (epoch) of the scheduled shutdown, or None."""
    rc, out, _e = RUN(["systemctl", "--user", "is-active", UNIT + ".timer"], timeout=5)
    if rc != 0 or out.strip() != "active":
        return None
    _rc, desc, _e = RUN(["systemctl", "--user", "show", "-p", "Description", "--value", UNIT + ".timer"],
                        timeout=5)
    m = re.search(r"(\d{9,})", desc or "")
    return float(m.group(1)) if m else 0.0


def _stop() -> None:
    RUN(["systemctl", "--user", "stop", WARN_UNIT + ".timer", UNIT + ".timer"], timeout=10)


# ================================================================ capabilities
def _check(args):
    now = NOW().replace(microsecond=0)
    due, why = due_of(args.get("when"), now)
    if due is None:
        return Outcome(False, why)
    args["_due"] = due.timestamp()
    args["_now"] = now.timestamp()
    return None


def _preview(args):
    due = datetime.fromtimestamp(float(args.get("_due") or 0))
    now = datetime.fromtimestamp(float(args.get("_now") or NOW().timestamp()))
    return tr("Shut down the computer {when}? Unsaved work in open apps may be lost.").format(
        when=_in_words(due, now))


@capabilities("schedule_shutdown", "Shuts down the computer later, at a time or after a delay the user says "
                                   "(within 24 hours), with a warning one minute before. Always asks first.",
              {"when": "when, in the user's words (in 10 minutes, at 11 pm)"}, ["when"], risk="confirm",
              check=_check, preview=_preview)
def schedule_shutdown(args):
    if "_due" not in args:
        stop = _check(args)
        if stop:
            return stop
    due, now = float(args["_due"]), NOW().timestamp()
    if due - now < 30:
        return Outcome(False, tr("That time has already passed, or it is less than a minute away. "
                                 "To shut down now, say “shut down the computer”."))
    _stop()                              # a new time replaces the old one
    title = tr("The computer turns off in one minute")
    body = tr("Save your work. To keep it on, say “cancel the shutdown” to ZETA.")
    for cmd in timer_commands(due, now, title, body):
        rc, out, err = RUN(cmd, timeout=15)
        if rc != 0:
            _stop()
            return Outcome(False, tr("I couldn't schedule the shutdown: {error}").format(
                error=(err or out or "systemd-run").strip()[:160]))
    if scheduled() is None:
        _stop()
        return Outcome(False, tr("I couldn't schedule the shutdown: the timer did not start."))
    when = _in_words(datetime.fromtimestamp(due), datetime.fromtimestamp(now))
    return Outcome(True, tr("The computer will turn off {when}. I'll warn you one minute before; "
                            "say “cancel the shutdown” to keep it on.").format(when=when),
                   {"due": int(due), "undo": {"capability": "cancel_shutdown", "arguments": {},
                                              "label": tr("Cancel the scheduled shutdown")}})


@capabilities("cancel_shutdown", "Cancels the shutdown scheduled for later.", {})
def cancel_shutdown(args):
    due = scheduled()
    if due is None:
        return Outcome(True, tr("No shutdown is scheduled."), {"already": True})
    _stop()
    if scheduled() is not None:
        return Outcome(False, tr("I couldn't cancel the scheduled shutdown."))
    if due:
        return Outcome(True, tr("Shutdown canceled: the computer stays on (it was going to turn off at {time}).").format(
            time=T.clock(datetime.fromtimestamp(due))))
    return Outcome(True, tr("Shutdown canceled: the computer stays on."))


@capabilities("shutdown_status", "Says whether a shutdown is scheduled and when.", {}, risk="read")
def shutdown_status(args):
    due = scheduled()
    if due is None:
        return Outcome(True, tr("No shutdown is scheduled."))
    if not due:
        return Outcome(True, tr("A shutdown is scheduled."))
    now = NOW()
    minutes = max(1, int((due - now.timestamp() + 30) // 60))
    return Outcome(True, ntr("The computer turns off at {time}, in {n} minute.",
                             "The computer turns off at {time}, in {n} minutes.", minutes).format(
        time=T.clock(datetime.fromtimestamp(due)), n=minutes))
