# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA Core: «what did I miss today?» (6.0).

  daily_summary   read: one card, short enough to be spoken in under 30
                  seconds, built from what ZETA already knows, on this
                  computer:
                    - unread mail and who sent it (intelligence/inbox.py,
                      the mail Thunderbird downloaded);
                    - today's reminders and alarms (the greeting's agenda)
                      and calendar events (cap_calendar.day_events);
                    - the notifications that arrived since the screen was
                      last unlocked (mako, merged with the saved history of
                      system/notifications.py; the unlock time from screen
                      time's day file);
                    - the downloads finished today (the Downloads folder;
                      partial downloads left out);
                    - the updates Software Update found at its last check
                      (no new check: that takes the network and seconds);
                    - how many things ZETA did today (the journal).

Each source is read on its own and may be missing: a missing one is left
out, never guessed. Nothing is written and nothing leaves the computer.
Guest mode: refused (the owner's mail and day). Words: i18n-data/summary.json.
"""
from __future__ import annotations

import os
import re
import time
from dataclasses import dataclass, field
from datetime import datetime

from i18n import and_list, ntr, tr
from i18n_data import load

from .capabilities import Outcome, capabilities, guest_check
from .state import norm_request

_W = load("summary")
_ASK = re.compile(_W["ask"])
SPOKEN_WORDS = 75                # about 30 seconds at a calm speaking pace
NAMES = 3                        # senders, apps, files, events named at most
UPDATES_FRESH = 7 * 86400        # an older update count is not told
MAIL_LOOKED_AT = 60              # newest messages looked at for the unread ones


@dataclass
class Day:
    """What the summary tells; None: that source could not be read."""
    unread: int | None = None
    senders: list = field(default_factory=list)
    agenda: list | None = None   # «10:00: dentist» lines, reminders then events
    notifications: int | None = None
    apps: list = field(default_factory=list)
    downloads: list | None = None
    updates: int | None = None
    security: int = 0
    actions: int | None = None


def understand(t: str):
    """("daily_summary", {}) for «what did I miss today?», else None. `t` as
    understanding.py gives it (lowercase, no accents)."""
    t = norm_request(t)
    return ("daily_summary", {}) if t and _ASK.fullmatch(t) else None


# ================================================================ telling it
def _join(names) -> str:
    return and_list(list(names)[:NAMES])


def _lines(day: Day, named: bool) -> list[str]:
    """The card's lines; `named`: with the names (senders, apps, files)."""
    out = []
    if day.unread:
        line = ntr("{n} unread email", "{n} unread emails", day.unread).format(n=day.unread)
        if named and day.senders:
            line = tr("{what}, from {names}").format(what=line, names=_join(day.senders))
        out.append(line + ".")
    if day.agenda:
        n = len(day.agenda)
        line = ntr("{n} thing planned today", "{n} things planned today", n).format(n=n)
        if named:
            line += ": " + "; ".join(day.agenda[:NAMES])
        out.append(line + ".")
    if day.notifications:
        n = day.notifications
        line = ntr("{n} notification since you unlocked", "{n} notifications since you unlocked", n).format(n=n)
        if named and day.apps:
            line = tr("{what}, from {names}").format(what=line, names=_join(day.apps))
        out.append(line + ".")
    if day.downloads:
        n = len(day.downloads)
        line = ntr("{n} download finished", "{n} downloads finished", n).format(n=n)
        if named:
            line += ": " + _join(day.downloads)
        out.append(line + ".")
    if day.updates:
        line = ntr("{n} update to install", "{n} updates to install", day.updates).format(n=day.updates)
        if day.security:
            line = tr("{what}, {n} for security").format(what=line, n=day.security)
        out.append(line + ".")
    if day.actions:
        out.append(ntr("I did {n} thing on the computer.", "I did {n} things on the computer.",
                       day.actions).format(n=day.actions))
    return out


def compose(day: Day) -> str:
    """The card: the names when the whole card stays within SPOKEN_WORDS
    words (under 30 seconds spoken), else the counts alone."""
    tail = [tr("Say “what did you do today?” for the list of my actions.")] if day.actions else []
    for named in (True, False):
        lines = _lines(day, named)
        if not lines:
            return tr("Nothing you missed today: no unread email, nothing planned, no new notifications.")
        text = "\n".join([tr("Today so far:")] + ["• " + ln for ln in lines] + tail)
        if len(text.split()) <= SPOKEN_WORDS:
            break
    return text


# ================================================================ the sources
def _start_of_day(now: float) -> float:
    return datetime.fromtimestamp(now).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()


def mail():
    """(unread count, [first names of the senders]); (None, []) without mail."""
    from .. import inbox
    mails = inbox.recent(MAIL_LOOKED_AT)
    if not mails:
        return None, []
    unread = [m for m in mails if m.unread]
    names = []
    for m in unread:
        who = (m.name.split()[0] if m.name else m.address) or ""
        if who and who not in names:
            names.append(who)
    return len(unread), names


def agenda(now: float) -> list:
    """Today's reminders and alarms, then today's calendar events."""
    from core import greeting
    from . import cap_calendar
    when = datetime.fromtimestamp(now)
    lines = list(greeting._agenda(when))
    lines += [cap_calendar.event_line(e) for e in cap_calendar.day_events(when.date())]
    return lines


def last_unlock(now: float) -> float:
    """When the screen was last unlocked today (screen time's day file),
    else the start of the day."""
    from system import screentime
    day = screentime.day_key(now)
    times = [t for t, kind, _v in screentime.read_day(day) if kind == "unlock" and t <= now]
    return float(max(times)) if times else _start_of_day(now)


MAKO_PID = ["busctl", "--user", "call", "org.freedesktop.DBus", "/org/freedesktop/DBus",
            "org.freedesktop.DBus", "GetConnectionUnixProcessID", "s", "org.freedesktop.Notifications"]


def mako():
    """(mako's notifications, its process id): the shown ones and its
    history, read the way «explain this error» reads them (repair.py)."""
    from system import notifications as N
    from .. import repair
    texts = [repair.run(argv, timeout=3)[1] for argv in repair.NOTIFICATIONS]
    _rc, out = repair.run(MAKO_PID, timeout=3)
    m = re.match(r"u (\d+)", out.strip())
    return N.busctl_items(texts), int(m.group(1)) if m else 0


def notifications_since(since: float, now: float, live=None, pid: int = 0, stored=None):
    """(how many notifications arrived since `since`, [their apps]). `live`:
    mako's notifications; the ones the saved history does not know yet are
    new now. Nothing is saved (the panel saves when it is opened)."""
    from system import notifications as N
    stored = N.load_history() if stored is None else stored
    entries = N.merge_history(stored, N.not_cleared(live or [], pid), pid, now)
    fresh = [e for e in entries if e["time"] >= since]
    apps = []
    for e in fresh:
        if e["app"] and e["app"] not in apps:
            apps.append(e["app"])
    return len(fresh), apps


def downloads_today(folder: str | None, now: float) -> list | None:
    """Names of the files finished in Downloads today, newest first; None
    without a Downloads folder."""
    from .. import tidy
    try:
        entries = list(os.scandir(folder)) if folder else None
    except OSError:
        return None
    if entries is None:
        return None
    names = {e.name for e in entries}
    start, found = _start_of_day(now), []
    for e in entries:
        if e.name.startswith(".") or tidy.is_partial(e.name, names):
            continue
        try:
            if e.is_file() and start <= e.stat().st_mtime <= now:
                found.append((e.stat().st_mtime, e.name))
        except OSError:
            continue
    return [n for _t, n in sorted(found, reverse=True)]


def updates(now: float, state=None):
    """(updates found at the last check, of them for security); (None, 0)
    when the last check is older than UPDATES_FRESH or never ran."""
    if state is None:
        from system import software_update
        state = software_update.load_state()
    checked = state.get("last_check") or 0
    if not isinstance(state.get("available"), int) or not 0 <= now - checked <= UPDATES_FRESH:
        return None, 0
    return state["available"], int(state.get("security") or 0)


def actions_today(now: float) -> int:
    from . import journal
    return len(journal.today(now))


def gather(now: float | None = None) -> Day:
    """Every source, each on its own: one that fails is left out."""
    from . import capabilities as C
    now = time.time() if now is None else now
    day = Day()

    def read(fill):
        try:
            fill()
        except Exception:  # noqa: BLE001 - a missing source is left out, never guessed
            pass

    def fill_mail():
        day.unread, day.senders = mail()

    def fill_agenda():
        day.agenda = agenda(now)

    def fill_notifications():
        live, pid = mako()
        day.notifications, day.apps = notifications_since(last_unlock(now), now, live, pid)

    def fill_downloads():
        day.downloads = downloads_today(C.folder_of("downloads"), now)

    def fill_updates():
        day.updates, day.security = updates(now)

    def fill_actions():
        day.actions = actions_today(now)

    for fill in (fill_mail, fill_agenda, fill_notifications, fill_downloads, fill_updates, fill_actions):
        read(fill)
    return day


# ================================================================ the capability
@capabilities("daily_summary",
              "Tells what the user missed today: unread emails, today's reminders and events, notifications "
              "since the last unlock, finished downloads, available updates and what ZETA did. Read only.",
              {}, risk="read", check=guest_check)
def daily_summary(args):
    day = gather()
    return Outcome(True, compose(day), {"form": "text", "log": "daily summary"})
