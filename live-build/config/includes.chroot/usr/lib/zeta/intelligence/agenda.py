# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA's calendar side: events, the reminders feed, GNOME Calendar.

Two iCalendar files (RFC 5545) of ZETA, in ~/.local/share/zeta/calendar/:

  reminders.ics   ZETA's reminders and alarms (not the timers), written from
                  the reminders store by write_feed(). Read only: the store
                  stays the truth, the feed only shows it. reminders.Store
                  calls refresh_feed() on a thread after each successful
                  add or change (add, cancel, done, snooze), so nothing
                  waits and nothing of ZETA runs in between;
                  /usr/libexec/zeta-calendar-feed does the same by hand
                  (after installing the calendar, or to repair the file).
  events.ics      events ZETA created while GNOME Calendar was not
                  installed ("add an event on Thursday at 10, dentist").

Why a file and not only an Evolution Data Server calendar: GNOME Calendar,
Contacts and Online Accounts weigh about 170 MB with their libraries
(measured on Debian 13, see the report), so they are installed on demand,
and ZETA must keep its agenda without them. A file is also what any
calendar program reads (Thunderbird can subscribe to it). When EDS is
installed the two files are registered as EDS calendars ("On this
computer" sources with a custom file), so GNOME Calendar shows them next to
the Google, Nextcloud or CalDAV accounts; the EDS file backend reloads a
custom file when it changes. New events then go to the default EDS
calendar (eds_add), which the user chose in GNOME Calendar and which may be
an online one, and "what do I have tomorrow?" reads every enabled EDS
calendar (eds_events), skipping ZETA's reminders feed because the reminders
are listed from their store.

Times are floating local times (no time zone), as RFC 5545 allows: "every
day at 9" stays at 9 across daylight saving time, like the reminders. Lines
are folded at 75 octets without cutting a UTF-8 character; text values are
escaped (backslash, semicolon, comma, new line).

Everything except the eds_* functions is pure and tested
(tools/tests/test_apps.py); the eds_* functions use the introspection data
of EDS (gir1.2-ecal-2.0, installed with the calendar) and are tested in a VM.
"""
from __future__ import annotations

import calendar as _cal
import hashlib
import os
import re
import sqlite3
from datetime import date, datetime, timedelta, timezone

FOLDER = os.path.expanduser("~/.local/share/zeta/calendar")
FEED = os.path.join(FOLDER, "reminders.ics")
EVENTS = os.path.join(FOLDER, "events.ics")
REMINDERS_DB = os.path.expanduser("~/.local/share/zeta/reminders.db")
EDS_SOURCES = os.path.expanduser("~/.config/evolution/sources")
FEED_UID = "zeta-reminders"
EVENTS_UID = "zeta-events"
PRODID = "-//ZETA RAYS//ZETA 5.0//EN"
COLOR = "#7C3AED"
FEED_KINDS = ("reminder", "alarm")       # a timer is a countdown, not an appointment
FEED_MAX = 500
EVENT_MINUTES = 60
REMINDER_MINUTES = 15
WEEKDAYS = ("MO", "TU", "WE", "TH", "FR", "SA", "SU")
CALENDAR_PACKAGES = ("gnome-calendar", "gnome-contacts", "gnome-online-accounts",
                     "evolution-data-server", "gir1.2-ecal-2.0")
CALENDAR_APP = "org.gnome.Calendar.desktop"
CONTACTS_APP = "org.gnome.Contacts.desktop"


# ================================================================ writing iCalendar
def escape(text: str) -> str:
    """A TEXT value (RFC 5545 3.3.11)."""
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    text = "".join(c for c in text if c == "\n" or c == "\t" or ord(c) >= 32 and c != "\x7f")
    return text.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def unescape(text: str) -> str:
    out, i = [], 0
    while i < len(text):
        c = text[i]
        if c == "\\" and i + 1 < len(text):
            n = text[i + 1]
            out.append("\n" if n in "nN" else n)
            i += 2
            continue
        out.append(c)
        i += 1
    return "".join(out)


def fold(line: str, limit: int = 75) -> str:
    """One content line folded at `limit` octets (RFC 5545 3.1): CRLF and a
    space start each continuation, never inside a UTF-8 character."""
    data = line.encode("utf-8")
    if len(data) <= limit:
        return line
    pieces, start, room = [], 0, limit
    while start < len(data):
        end = min(start + room, len(data))
        while end < len(data) and (data[end] & 0xC0) == 0x80:
            end -= 1                         # do not cut a character in two
        pieces.append(data[start:end].decode("utf-8"))
        start, room = end, limit - 1         # the leading space counts
    return "\r\n ".join(pieces)


def unfold(text: str) -> list:
    """The content lines of an iCalendar text (continuations joined)."""
    lines: list = []
    for raw in re.split(r"\r\n|\n|\r", text or ""):
        if raw[:1] in (" ", "\t") and lines:
            lines[-1] += raw[1:]
        elif raw:
            lines.append(raw)
    return lines


def stamp(when: datetime) -> str:
    return when.strftime("%Y%m%dT%H%M%S")


def utc_stamp(when: datetime) -> str:
    """A UTC time (DTSTAMP must be UTC); `when` is local."""
    return datetime.fromtimestamp(when.timestamp(), timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def rrule(repeat: str) -> str:
    """The RRULE of a ZETA repeat ("", daily, weekdays, weekly:<0-6>,
    monthly:<1-31>). A monthly day past the end of a short month falls on
    its last day, as in the reminders: {day, last day}, the first of them."""
    kind, _s, arg = (repeat or "").partition(":")
    if kind == "daily":
        return "FREQ=DAILY"
    if kind == "weekdays":
        return "FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR"
    if kind == "weekly" and arg.isdigit() and 0 <= int(arg) <= 6:
        return "FREQ=WEEKLY;BYDAY=%s" % WEEKDAYS[int(arg)]
    if kind == "monthly" and arg.isdigit() and 1 <= int(arg) <= 31:
        d = int(arg)
        return "FREQ=MONTHLY;BYMONTHDAY=%d" % d if d <= 28 else "FREQ=MONTHLY;BYMONTHDAY=%d,-1;BYSETPOS=1" % d
    if kind == "yearly" and re.fullmatch(r"\d{1,2}-\d{1,2}", arg):      # 5.1: birthdays
        month, day = (int(x) for x in arg.split("-"))
        return "FREQ=YEARLY;BYMONTH=%d;BYMONTHDAY=%d" % (month, day)
    return ""


def vevent(uid: str, start, summary: str, end=None, minutes: int = EVENT_MINUTES, description: str = "",
           location: str = "", rule: str = "", created: datetime | None = None, categories: str = "") -> list:
    """The lines of one VEVENT (not folded). `start` a datetime, or a date
    for an all-day event (then `end` is the next day)."""
    created = created or datetime.now()
    lines = ["BEGIN:VEVENT", "UID:" + uid, "DTSTAMP:" + utc_stamp(created)]
    if isinstance(start, datetime):
        end = end or start + timedelta(minutes=minutes)
        lines += ["DTSTART:" + stamp(start), "DTEND:" + stamp(end)]
    else:
        end = end or start + timedelta(days=1)
        lines += ["DTSTART;VALUE=DATE:" + start.strftime("%Y%m%d"), "DTEND;VALUE=DATE:" + end.strftime("%Y%m%d")]
    if rule:
        lines.append("RRULE:" + rule)
    lines.append("SUMMARY:" + escape(summary))
    if description:
        lines.append("DESCRIPTION:" + escape(description))
    if location:
        lines.append("LOCATION:" + escape(location))
    if categories:
        lines.append("CATEGORIES:" + escape(categories))
    lines.append("TRANSP:" + ("TRANSPARENT" if categories else "OPAQUE"))
    lines.append("END:VEVENT")
    return lines


def vcalendar(events: list, name: str = "", read_only: bool = False) -> str:
    """A whole iCalendar text: CRLF line ends, every line folded."""
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:" + PRODID, "CALSCALE:GREGORIAN"]
    if name:
        lines.append("X-WR-CALNAME:" + escape(name))
    for ev in events:
        lines += ev
    lines.append("END:VCALENDAR")
    return "\r\n".join(fold(line) for line in lines) + "\r\n"


# ================================================================ the reminders feed
def feed_events(items, label=None, now: datetime | None = None) -> list:
    """VEVENT lines of the pending reminders and alarms. `items`: objects
    or dicts with id, text, due, repeat, kind, done, created."""
    out = []
    for it in items:
        get = it.get if isinstance(it, dict) else (lambda k, _i=it: getattr(_i, k))
        if get("kind") not in FEED_KINDS or get("done") != 0:
            continue
        start = datetime.fromtimestamp(int(get("due")))
        title = label(it) if label else (get("text") or get("kind"))
        created = datetime.fromtimestamp(int(get("created") or get("due")))
        out.append(vevent("zeta-%s-%d@zetarays" % (get("kind"), int(get("id"))), start, title,
                          minutes=REMINDER_MINUTES, rule=rrule(get("repeat") or ""), created=created,
                          categories="ZETA"))
        if len(out) >= FEED_MAX:
            break
    return out


def read_reminders(db: str | None = None) -> list:
    """The pending items of the reminders store, opened read-only (the
    feed never changes the store)."""
    db = db or REMINDERS_DB
    if not os.path.exists(db):
        return []
    try:
        con = sqlite3.connect("file:%s?mode=ro" % db, uri=True, timeout=5)
        try:
            rows = con.execute("SELECT id, text, due, repeat, created, done, kind FROM reminders "
                               "WHERE done = 0 ORDER BY due, id").fetchall()
        finally:
            con.close()
    except sqlite3.Error:
        return []
    keys = ("id", "text", "due", "repeat", "created", "done", "kind")
    return [dict(zip(keys, r)) for r in rows]


def write_if_changed(path: str, text: str) -> bool:
    """Atomic write (0600), only when the content changed: the file monitor
    of the calendar then reloads only real changes."""
    try:
        with open(path, encoding="utf-8", newline="") as f:
            if f.read() == text:
                return False
    except OSError:
        pass
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    from system import atomic_file
    with atomic_file(path, 0o600, newline="") as f:
        f.write(text)
    return True


def write_feed(name: str, label=None, db: str | None = None, out: str | None = None) -> bool:
    """Rewrite reminders.ics from the store; True when it changed."""
    return write_if_changed(out or FEED, vcalendar(feed_events(read_reminders(db), label), name, True))


def reminder_label(item) -> str:
    """The title of a reminder or alarm in the calendar."""
    from i18n import tr
    text = (item.get("text") or "").strip()
    if item.get("kind") == "alarm":
        return tr("Alarm: {text}").format(text=text) if text else tr("Alarm")
    return text or tr("Reminder")


def refresh_feed(db: str | None = None) -> bool:
    """Rewrite reminders.ics from the store and, with GNOME Calendar
    installed, make sure ZETA's calendars are registered with it. True when
    the feed changed."""
    from i18n import tr
    changed = write_feed(tr("ZETA reminders"), reminder_label, db)
    if eds_installed():
        register_sources(tr("ZETA reminders"), tr("ZETA events"))
    return changed


# ================================================================ reading iCalendar
def _value_dt(prop: str, value: str):
    """(datetime or date, all_day) of a DTSTART/DTEND line; UTC becomes local."""
    value = value.strip()
    if "VALUE=DATE" in prop.upper() or re.fullmatch(r"\d{8}", value):
        return datetime.strptime(value[:8], "%Y%m%d").date(), True
    m = re.fullmatch(r"(\d{8})T(\d{6})(Z?)", value)
    if not m:
        raise ValueError(value)
    when = datetime.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M%S")
    if m.group(3):
        when = when.replace(tzinfo=timezone.utc).astimezone().replace(tzinfo=None)
    return when, False


def parse(text: str) -> list:
    """The VEVENTs of an iCalendar text: [{"uid", "summary", "start", "end",
    "all_day", "rrule", "exdates", "location"}]. Unreadable events are left
    out. A TZID is read as local time (good for this computer's own events)."""
    out, ev = [], None
    for line in unfold(text):
        name, _c, value = line.partition(":")
        key = name.split(";", 1)[0].upper()
        if key == "BEGIN" and value.upper() == "VEVENT":
            ev = {"uid": "", "summary": "", "start": None, "end": None, "all_day": False, "rrule": "",
                  "exdates": set(), "location": "", "status": ""}
        elif key == "END" and value.upper() == "VEVENT" and ev is not None:
            if ev["start"] is not None and ev["status"] != "CANCELLED":
                if ev["end"] is None:
                    ev["end"] = ev["start"] + (timedelta(days=1) if ev["all_day"] else timedelta(0))
                out.append(ev)
            ev = None
        elif ev is None:
            continue
        elif key == "UID":
            ev["uid"] = value.strip()
        elif key == "SUMMARY":
            ev["summary"] = unescape(value)
        elif key == "LOCATION":
            ev["location"] = unescape(value)
        elif key == "STATUS":
            ev["status"] = value.strip().upper()
        elif key in ("DTSTART", "DTEND"):
            try:
                when, all_day = _value_dt(name, value)
            except ValueError:
                continue
            if key == "DTSTART":
                ev["start"], ev["all_day"] = when, all_day
            else:
                ev["end"] = when
        elif key == "RRULE":
            ev["rrule"] = value.strip()
        elif key == "EXDATE":
            for v in value.split(","):
                try:
                    d, _a = _value_dt(name, v)
                    ev["exdates"].add(d if isinstance(d, date) and not isinstance(d, datetime) else d.date())
                except ValueError:
                    pass
    return out


def _rule(text: str) -> dict:
    return dict(p.split("=", 1) for p in (text or "").upper().split(";") if "=" in p)


def _day(value) -> date:
    return value if not isinstance(value, datetime) else value.date()


def _byday_days(byday: str, year: int, month: int) -> list | None:
    """The days of a month named by a MONTHLY BYDAY ("1MO", "-1FR", "TU");
    None when the rule names none."""
    last = _cal.monthrange(year, month)[1]
    days, named = [], False
    for v in byday.split(","):
        m = re.fullmatch(r"([+-]?\d{1,2})?(MO|TU|WE|TH|FR|SA|SU)", v.strip().upper())
        if not m:
            continue
        named = True
        wd = WEEKDAYS.index(m.group(2))
        those = [d for d in range(1, last + 1) if date(year, month, d).weekday() == wd]
        if m.group(1):
            n = int(m.group(1))
            if n and -len(those) <= (n - 1 if n > 0 else n) < len(those):
                days.append(those[n - 1 if n > 0 else n])
        else:
            days += those
    return days if named else None


def _monthly_days(rule: dict, year: int, month: int, first: date) -> list:
    last = _cal.monthrange(year, month)[1]
    byday = _byday_days(rule.get("BYDAY", ""), year, month)
    if byday is not None and not rule.get("BYMONTHDAY"):
        days = sorted(set(byday))
        if "BYSETPOS" in rule and days:
            try:
                pos = int(rule["BYSETPOS"])
                days = [days[pos - 1 if pos > 0 else pos]]
            except (ValueError, IndexError):
                days = []
        return days
    days = []
    for v in (rule.get("BYMONTHDAY") or str(first.day)).split(","):
        try:
            n = int(v)
        except ValueError:
            continue
        d = n if n > 0 else last + 1 + n
        if 1 <= d <= last and d not in days:
            days.append(d)
    if byday is not None:                      # BYMONTHDAY and BYDAY: the days that are both
        weekdays = {date(year, month, d).weekday() for d in _byday_days(
            ",".join(v.strip()[-2:] for v in rule["BYDAY"].split(",")), year, month) or []}
        days = [d for d in days if date(year, month, d).weekday() in weekdays]
    days.sort()
    if "BYSETPOS" in rule and days:
        try:
            pos = int(rule["BYSETPOS"])
            days = [days[pos - 1 if pos > 0 else pos]]
        except (ValueError, IndexError):
            pass
    return days


def span_days(ev: dict) -> int:
    """How many days after its first day an event still lasts (0: one day).
    The end is exclusive: an all-day event ending on the 11th ends on the
    10th, a party from 21:00 to 01:00 touches the next day."""
    s, e = ev["start"], ev["end"]
    if ev["all_day"]:
        return max(0, (_day(e) - _day(s)).days - 1)
    if not isinstance(e, datetime) or e <= s:
        return 0
    return ((e - timedelta(seconds=1)).date() - s.date()).days


def occurs_on(ev: dict, day: date, limit: int = 3660) -> bool:
    """Does the event happen on `day` (also as one of its repeats)? The
    common RRULEs: DAILY, WEEKLY with BYDAY, MONTHLY with BYMONTHDAY (and
    BYSETPOS), YEARLY; INTERVAL, COUNT, UNTIL. A multi-day event counts on
    each of its days."""
    first = _day(ev["start"])
    length = span_days(ev)

    def covers(start_day: date) -> bool:
        return start_day <= day <= start_day + timedelta(days=length) and start_day not in ev["exdates"]
    if not ev.get("rrule"):
        return covers(first)
    if day < first:
        return False
    rule = _rule(ev["rrule"])
    freq = rule.get("FREQ", "")
    interval = max(1, int(rule.get("INTERVAL", "1") or 1)) if rule.get("INTERVAL", "1").isdigit() else 1
    count = int(rule["COUNT"]) if rule.get("COUNT", "").isdigit() else None
    until = None
    if rule.get("UNTIL"):
        try:
            until = _day(_value_dt("", rule["UNTIL"])[0])
        except ValueError:
            until = None
    bydays = [WEEKDAYS.index(d[-2:]) for d in rule.get("BYDAY", "").split(",") if d[-2:] in WEEKDAYS]
    n = 0
    cursor = first
    if count is None and freq in ("DAILY", "WEEKLY"):
        # no count to keep: start near `day`, so an old series is not cut by `limit`
        step = interval if freq == "DAILY" else 7 * interval
        base = first if freq == "DAILY" else first - timedelta(days=first.weekday())
        skip = max(0, ((day - base).days - length - 7) // step)
        cursor = base + timedelta(days=skip * step) if skip else first
    for _ in range(limit):
        if until and cursor > until or cursor > day:
            return False
        starts = []
        if freq == "DAILY":
            starts = [cursor]
            nxt = cursor + timedelta(days=interval)
        elif freq == "WEEKLY":
            monday = cursor - timedelta(days=cursor.weekday())
            for wd in sorted(bydays or [first.weekday()]):
                s = monday + timedelta(days=wd)
                if s >= first:
                    starts.append(s)
            nxt = monday + timedelta(weeks=interval)
        elif freq == "MONTHLY":
            starts = [date(cursor.year, cursor.month, d) for d in _monthly_days(rule, cursor.year, cursor.month, first)]
            starts = [s for s in starts if s >= first]
            m = cursor.month - 1 + interval
            nxt = date(cursor.year + m // 12, m % 12 + 1, 1)
        elif freq == "YEARLY":
            try:
                starts = [date(cursor.year, first.month, first.day)]
            except ValueError:
                starts = []
            nxt = date(cursor.year + interval, 1, 1)
        else:
            return covers(first)
        for s in starts:
            if until and s > until:
                return False
            n += 1
            if count is not None and n > count:
                return False
            if covers(s):
                return True
            if s > day:
                return False
        cursor = nxt
    return False


def on_day(events: list, day: date) -> list:
    """The events of a day, timed ones by their start time, all-day first."""
    return sort_events([e for e in events if occurs_on(e, day)])


def sort_events(events: list) -> list:
    """All-day events first, then the timed ones by their time of day."""
    return sorted(events, key=lambda e: (not e["all_day"], e["start"].time() if isinstance(e["start"], datetime)
                                         else datetime.min.time(), e["summary"]))


def read_file(path: str) -> list:
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return parse(f.read())
    except OSError:
        return []


# ================================================================ ZETA's own events file
def new_uid(summary: str, start, now: datetime | None = None) -> str:
    now = now or datetime.now()
    h = hashlib.sha1(("%s|%s|%s" % (summary, start, now.timestamp())).encode()).hexdigest()[:16]
    return "zeta-event-%s@zetarays" % h


def add_to_file(path: str, lines: list, name: str = "") -> None:
    """Add one VEVENT to an iCalendar file of ZETA (created when missing)."""
    try:
        with open(path, encoding="utf-8", newline="") as f:
            old = f.read()
    except OSError:
        old = ""
    block = "\r\n".join(fold(line) for line in lines) + "\r\n"
    if "END:VCALENDAR" in old:
        i = old.rindex("END:VCALENDAR")
        text = old[:i] + block + old[i:]
    else:
        text = vcalendar([lines], name)
    write_if_changed(path, text)


# ================================================================ Undo of an added event
# An added event can be undone (agent/cap_calendar.py): it is removed only
# while it is exactly as ZETA added it. Its fingerprint covers every line of
# the event except the time stamps and the X- extensions that calendar
# programs rewrite by themselves; an edit in GNOME Calendar (title, time,
# an alarm, one occurrence moved) changes it.
_VOLATILE = ("DTSTAMP", "LAST-MODIFIED", "CREATED")


def event_blocks(lines: list, uid: str) -> list:
    """(first, last) indexes in unfolded `lines` of each VEVENT whose UID is
    `uid` (more than one when an occurrence was edited on its own)."""
    out, start, depth, found = [], None, 0, False
    for i, line in enumerate(lines):
        name, _c, value = line.partition(":")
        key = name.split(";", 1)[0].upper()
        if key == "BEGIN":
            if value.strip().upper() == "VEVENT" and start is None:
                start, depth, found = i, 0, False
            elif start is not None:
                depth += 1
        elif key == "END" and start is not None:
            if depth:
                depth -= 1
            elif value.strip().upper() == "VEVENT":
                if found:
                    out.append((start, i))
                start = None
        elif key == "UID" and start is not None and depth == 0 and value.strip() == uid:
            found = True
    return out


def fingerprint(lines: list) -> str:
    """The fingerprint of one event's unfolded lines."""
    kept = sorted(line for line in lines
                  if line.split(":", 1)[0].split(";", 1)[0].upper() not in _VOLATILE
                  and not line.upper().startswith("X-"))
    return hashlib.sha256("\n".join(kept).encode("utf-8")).hexdigest()[:32]


def event_fingerprint(text: str, uid: str) -> str | None:
    """The fingerprint of event `uid` in an iCalendar text; None when it is
    missing, "" when it is there more than once (an occurrence edited)."""
    lines = unfold(text)
    blocks = event_blocks(lines, uid)
    if not blocks:
        return None
    if len(blocks) > 1:
        return ""
    a, b = blocks[0]
    return fingerprint(lines[a:b + 1])


def remove_from_file(path: str, uid: str, expected: str) -> str:
    """Remove event `uid` from an iCalendar file of ZETA, only if its
    fingerprint is still `expected`: "removed", "gone" or "changed"."""
    try:
        with open(path, encoding="utf-8", newline="") as f:
            text = f.read()
    except OSError:
        return "gone"
    found = event_fingerprint(text, uid)
    if found is None:
        return "gone"
    if found != expected:
        return "changed"
    lines = unfold(text)
    a, b = event_blocks(lines, uid)[0]
    kept = lines[:a] + lines[b + 1:]
    write_if_changed(path, "\r\n".join(fold(line) for line in kept) + "\r\n")
    return "removed"


# ================================================================ parsing a spoken event
def event_text(rest: str, connectors=()) -> str:
    """The title of the event: what is left after the time words, without
    a connector left alone at its start or end ("for", "the", "at"...);
    "at the dentist" stays as it is, it reads well as a title. First
    letter in upper case."""
    words = (rest or "").strip(" ,.;:-!?").split()
    low = {c.lower() for c in connectors}
    while words and words[0].lower() in low:
        words.pop(0)
    while words and words[-1].lower() in low:
        words.pop()
    text = " ".join(words).strip(" ,.;:-")
    return text[:1].upper() + text[1:] if text else ""


# ================================================================ GNOME Calendar (Evolution Data Server)
def source_text(name: str, ics_path: str, writable: bool, color: str = COLOR) -> str:
    """An EDS source key file: an "On this computer" calendar that shows an
    iCalendar file of ours (ESourceLocal: CustomFile, Writable). No alarms
    from it: ZETA already notifies its reminders."""
    from urllib.parse import quote
    uri = "file://" + quote(os.path.abspath(ics_path), safe="/!$&'()*+,:=@")
    return "\n".join([
        "[Data Source]", "DisplayName=" + name.replace("\n", " "), "Enabled=true", "Parent=local-stub", "",
        "[Calendar]", "BackendName=local", "Color=" + color, "Selected=true", "",
        "[Alarms]", "IncludeMe=false", "",
        "[Local Backend]", "CustomFile=" + uri, "Writable=" + ("true" if writable else "false"), ""])


def eds_installed() -> bool:
    return os.path.exists("/usr/libexec/evolution-source-registry")


def calendar_installed() -> bool:
    return os.path.exists("/usr/share/applications/" + CALENDAR_APP) and eds_installed()


def contacts_installed() -> bool:
    return os.path.exists("/usr/share/applications/" + CONTACTS_APP)


def register_sources(feed_name: str, events_name: str, folder: str | None = None) -> list:
    """Write ZETA's two EDS source files (only with EDS installed; never
    overwrites a changed name or color: only a missing file is written).
    The source registry notices new files in its folder by itself."""
    folder = folder or EDS_SOURCES
    written = []
    wanted = [(FEED_UID, feed_name, FEED, False)]
    if os.path.exists(EVENTS):
        wanted.append((EVENTS_UID, events_name, EVENTS, True))
    for uid, name, ics, writable in wanted:
        path = os.path.join(folder, uid + ".source")
        if os.path.exists(path):
            continue
        os.makedirs(folder, mode=0o700, exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(source_text(name, ics, writable))
        written.append(path)
    return written


def _eds():
    import gi
    gi.require_version("EDataServer", "1.2")
    gi.require_version("ECal", "2.0")
    gi.require_version("ICalGLib", "3.0")
    from gi.repository import ECal, EDataServer, ICalGLib
    return EDataServer, ECal, ICalGLib


def eds_ready() -> bool:
    if not eds_installed():
        return False
    try:
        _eds()
        return True
    except (ImportError, ValueError):
        return False


def _uid_of(lines: list) -> str:
    return next((line[4:] for line in lines if line.upper().startswith("UID:")), "")


def eds_add(lines: list, timeout: int = 20) -> dict:
    """Create a VEVENT in the default EDS calendar: {"ok", "calendar" (its
    name), "source" (its EDS uid), "fingerprint" (of the event as EDS
    stored it, read back; "" when it could not be read), "error"}."""
    try:
        EDataServer, ECal, ICalGLib = _eds()
        registry = EDataServer.SourceRegistry.new_sync(None)
        source = registry.ref_default_calendar()
        client = ECal.Client.connect_sync(source, ECal.ClientSourceType.EVENTS, timeout, None)
        comp = ICalGLib.Component.new_from_string("\r\n".join(lines))
        result = client.create_object_sync(comp, ECal.OperationFlags.NONE, None)
        ok = result[0] if isinstance(result, tuple) else bool(result)
        out = {"ok": bool(ok), "calendar": source.get_display_name(), "source": source.get_uid(),
               "fingerprint": "", "error": ""}
        if ok:
            uid = (result[1] if isinstance(result, tuple) and len(result) > 1 and result[1] else _uid_of(lines))
            try:
                _got, stored = client.get_object_sync(uid, None, None)
                out["fingerprint"] = event_fingerprint(stored.as_ical_string(), uid) or ""
                out["uid"] = uid
            except Exception:  # noqa: BLE001 - no Undo then, the event is added all the same
                pass
        return out
    except Exception as e:  # noqa: BLE001 - GLib errors, a missing service: the caller falls back
        return {"ok": False, "calendar": "", "source": "", "fingerprint": "", "error": str(e)}


def eds_remove(source_uid: str, uid: str, expected: str, timeout: int = 20) -> str:
    """Remove event `uid` from an EDS calendar only if it is still as it was
    added: "removed", "gone", "changed" or "error"."""
    try:
        EDataServer, ECal, _ICal = _eds()
        from gi.repository import GLib
        registry = EDataServer.SourceRegistry.new_sync(None)
        source = registry.ref_source(source_uid)
        if source is None:
            return "gone"
        client = ECal.Client.connect_sync(source, ECal.ClientSourceType.EVENTS, timeout, None)
        try:
            _got, stored = client.get_object_sync(uid, None, None)
        except GLib.Error as e:
            if e.matches(ECal.client_error_quark(), ECal.ClientError.OBJECT_NOT_FOUND):
                return "gone"
            return "error"
        found = event_fingerprint(stored.as_ical_string(), uid)
        if found is None:
            return "gone"
        if found != expected:
            return "changed"
        client.remove_object_sync(uid, None, ECal.ObjModType.ALL, ECal.OperationFlags.NONE, None)
        return "removed"
    except Exception:  # noqa: BLE001 - EDS missing or offline: nothing is removed
        return "error"


def eds_events(day: date, timeout: int = 10, skip=(FEED_UID,)) -> list | None:
    """The events of every enabled EDS calendar that touch `day`, parsed
    like parse() with "calendar" added; None when EDS cannot be asked."""
    try:
        EDataServer, ECal, _ICal = _eds()
        registry = EDataServer.SourceRegistry.new_sync(None)
        start = datetime(day.year, day.month, day.day)
        sexp = '(occur-in-time-range? (make-time "%s") (make-time "%s"))' % (
            utc_stamp(start), utc_stamp(start + timedelta(days=1)))
        out = []
        for source in registry.list_enabled(EDataServer.SOURCE_EXTENSION_CALENDAR):
            if source.get_uid() in skip:
                continue
            try:
                client = ECal.Client.connect_sync(source, ECal.ClientSourceType.EVENTS, timeout, None)
                ok, comps = client.get_object_list_sync(sexp, None)
            except Exception:  # noqa: BLE001 - an account offline: the others still count
                continue
            for comp in comps or []:
                for ev in parse("BEGIN:VCALENDAR\r\n" + comp.as_ical_string() + "\r\nEND:VCALENDAR\r\n"):
                    ev["calendar"] = source.get_display_name()
                    out.append(ev)
        return out
    except Exception:  # noqa: BLE001
        return None
