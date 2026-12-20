# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA capabilities: calendar, contacts and photos.

  add_event(text | title + when, duration?)   confirm: "add an event on
                                Thursday at 10, dentist" -> the default
                                calendar of GNOME Calendar (Evolution Data
                                Server) when it is installed, else ZETA's
                                own calendar file (intelligence/agenda.py).
                                Undo removes exactly that event (by UID),
                                only while it is as it was added
  list_reminders(day)           (the existing capability of cap_reminders,
                                wrapped here) also lists the calendar
                                events of that day: "what do I have
                                tomorrow?" reads both
  open_calendar(app)            Calendar or Contacts; when missing, says
                                its size and how to install it
  install_calendar()            confirm: GNOME Calendar, Contacts and
                                Online Accounts (with Evolution Data
                                Server), about 170 MB: installed on demand
                                in a terminal, like install_package
  show_photos(query?)           the Photos app (zeta-photos), searching

understand() holds the local rules (language data: i18n-data/apps.json);
agent/understanding.py calls it on the sentence as written, right after the
reminders, because the title of an event is free text. A missing or
ambiguous time is asked back; the answer is taken from the next sentence
for three minutes (a small file in XDG_RUNTIME_DIR, nothing on disk).
"""
from __future__ import annotations

import json
import os
import re
from datetime import date, datetime, timedelta

from i18n import ntr, tr
from i18n_data import load

from .. import timeparse as T
from ..lazy import lazy_module
from . import state as S
from .capabilities import REGISTRY, Outcome, capabilities

A = lazy_module("..agenda", __package__)  # loaded at the first use
_W = load("apps")
_R = load("reminders")

NOW = datetime.now                  # the tests put a fixed clock here
PENDING_SECONDS = 180
MIN_MINUTES, MAX_MINUTES = 5, 24 * 60
LISTED = 12
LAUNCH = S.launch                   # the tests replace it

_PREAMBLE = re.compile(_R["preamble"])
_TRAILING = re.compile(_R["trailing"])
_QUESTION = re.compile(_R["question_lead"])
_ADD = [re.compile(p) for p in _W["add_event"]]
_NEEDS_TIME = set(_W["event_needs_time"])
_RANGES = [(re.compile(r["pattern"]), r["at"]) for r in _W["range"]]
_DURATION_LEAD = re.compile(r"(?:^|\s)" + _W["duration_lead"] + r"$")
_OPEN = [re.compile(p) for p in _W["open_calendar"]]
_INSTALL = [re.compile(p) for p in _W["install_calendar"]]
_SHOW = [re.compile(p) for p in _W["show_photos"]]
_OPEN_PHOTOS = [re.compile(p) for p in _W["open_photos"]]
_APP_WORDS = _W["app_words"]


def _pending_file() -> str:
    return os.path.join(S.RUNTIME, "zeta-event-pending.json")


# ================================================================ the event in words
def plan_event(text: str, now: datetime, duration_words: str = "", noun: str = "") -> dict:
    """What a sentence (without its lead) asks for:
    {"title", "start", "end", "all_day", "spoken", "problem", "question",
    "time_words"}. start/end are datetimes (dates for an all-day event).
    problem: "" | "no_title" | "no_when" | a timeparse problem (with the
    question to ask back)."""
    out = {"title": "", "start": None, "end": None, "all_day": False, "spoken": "", "problem": "",
           "question": "", "time_words": ""}
    text = " ".join((text or "").split())
    end_hm = None
    norm = T.normalize(text)[0]
    for rx, at in _RANGES:
        m = rx.search(norm)
        if m:
            end_hm = m.group("b")
            # "from 10 to 11" -> "at 10"; the end is read on its own
            text = (text[:m.start()] + at + " " + m.group("a") + text[m.end():]).strip()
            break
    seconds = None
    if duration_words:
        seconds, _left, _taken = T.duration(duration_words)
    r = T.parse(text, now)
    rest = r.rest
    if not seconds:
        s2, left, taken = T.duration(rest)
        if s2 and MIN_MINUTES * 60 <= s2 <= MAX_MINUTES * 60:
            before = rest[:rest.find(taken)] if taken and taken in rest else ""
            if _DURATION_LEAD.search(T.normalize(before)[0] + " ") or not before.strip():
                seconds, rest = s2, left
    out["time_words"] = r.matched
    out["title"] = A.event_text((noun + " " + rest) if noun else rest, _W["connectors"])
    if r.problem == T.NO_TIME and r.day is not None and not r.timed:
        out.update(start=r.day, end=r.day + timedelta(days=1), all_day=True,
                   spoken=T.describe_day(r.day, now))
    elif r.ok:
        start = r.when.replace(second=0)
        end = start + timedelta(seconds=seconds) if seconds else start + timedelta(minutes=A.EVENT_MINUTES)
        if end_hm is not None:
            e = T.parse(end_hm, start, lenient=True)
            if e.ok:
                end = datetime.combine(start.date(), e.when.time())
                if end <= start:
                    end += timedelta(hours=12) if end + timedelta(hours=12) > start else timedelta(days=1)
        out.update(start=start, end=end, spoken=r.spoken)
    elif r.problem in (T.NONE, "") and r.day is None:
        out.update(problem="no_when", question=tr("When? Tell me the day and the time."))
    else:
        out.update(problem=r.problem or "no_when", question=r.question or tr("When? Tell me the day and the time."))
    if not out["title"] and not out["problem"]:
        out.update(problem="no_title", question=tr("What should I call the event?"))
    return out


def describe_event(plan: dict, now: datetime) -> str:
    """"Thursday, December 10 at 10:00 (until 11:00)" or "Friday, December 25 (all day)"."""
    if plan["all_day"]:
        return tr("{day} (all day)").format(day=T.describe_day(plan["start"], now))
    start, end = plan["start"], plan["end"]
    when = T.describe(start, now)
    if end and end.date() == start.date():
        return tr("{when}, until {end}").format(when=when, end=T.clock(end))
    return when


def event_lines(plan: dict, now: datetime | None = None) -> list:
    now = now or NOW()
    return A.vevent(A.new_uid(plan["title"], plan["start"], now), plan["start"], plan["title"],
                    end=plan["end"], created=now)


# ================================================================ the pending question
def _save_pending(text: str, title: str, now: datetime, noun: str = "") -> None:
    try:
        fd = os.open(_pending_file(), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"text": text, "title": title, "noun": noun, "at": now.timestamp()}, f)
    except OSError:
        pass


def _take_pending(now: datetime):
    try:
        with open(_pending_file(), encoding="utf-8") as f:
            p = json.load(f)
    except (OSError, ValueError):
        return None
    if not isinstance(p, dict) or now.timestamp() - float(p.get("at", 0)) > PENDING_SECONDS:
        _clear_pending()
        return None
    return p


def _clear_pending() -> None:
    try:
        os.unlink(_pending_file())
    except OSError:
        pass


# ================================================================ local understanding
def understand(text: str, now: datetime | None = None):
    """[(capability, arguments)] for calendar, contacts and photos
    sentences; None otherwise, and whenever anything goes wrong."""
    try:
        found = _understand(text or "", now or NOW())
    except Exception:  # noqa: BLE001 - never in the way of the other commands
        return None
    return [found] if found else None


def _core(text: str):
    norm, index = T.normalize(text)
    start = 0
    m = _PREAMBLE.match(norm)
    if m:
        start = m.end()
    m = _TRAILING.search(norm, start)
    end = m.start() if m else len(norm)
    core = norm[start:end].strip()
    lead = len(norm[start:end]) - len(norm[start:end].lstrip())

    def orig(a: int, b: int) -> str:
        if a >= b:
            return ""
        return text[index[start + lead + a]:index[start + lead + b - 1] + 1].strip()
    return core, orig


def _understand(text: str, now: datetime):
    core, orig = _core(text)
    if not core:
        return None
    pending = _take_pending(now)
    if pending:
        r = T.parse(text, now, lenient=True, earlier=pending.get("text", ""))
        if r.matched and not r.rest.strip(" ?!.,"):
            _clear_pending()
            return "add_event", {"text": pending.get("text", "") + " " + text.strip(),
                                 "title": pending.get("title", ""), "noun": pending.get("noun", "")}
    for rx in _OPEN_PHOTOS:
        if rx.fullmatch(core):
            return "show_photos", {"query": ""}
    for rx in _SHOW:
        m = rx.fullmatch(core)
        if m:
            return "show_photos", {"query": orig(m.start("q"), m.end("q"))}
    for rx in _INSTALL:
        m = rx.fullmatch(core)
        if m:
            return "install_calendar", {"app": _APP_WORDS.get(m.group("app"), "calendar")}
    for rx in _OPEN:
        m = rx.fullmatch(core)
        if m:
            return "open_calendar", {"app": _APP_WORDS.get(m.group("app"), "calendar")}
    if _QUESTION.match(core):
        return None
    for rx in _ADD:
        m = rx.fullmatch(core)
        if not m:
            continue
        pieces = [orig(m.start(g), m.end(g)) for g in ("body", "body2") if g in rx.groupindex and m.group(g)]
        body = " ".join(p for p in pieces if p)
        if rx.pattern in _NEEDS_TIME:
            r = T.parse(body, now)
            if not r.matched:
                continue                       # "appuntamento con il destino": not ours
        args = {"text": body}
        if "noun" in rx.groupindex and m.group("noun"):
            args["noun"] = orig(m.start("noun"), m.end("noun"))
        return "add_event", args
    return None


# ================================================================ add_event
def _plan(args: dict) -> dict:
    now = NOW().replace(microsecond=0)
    text = str(args.get("text") or "").strip()
    if not text:
        text = " ".join(str(args.get(k) or "") for k in ("when", "title")).strip()
    plan = plan_event(text, now, str(args.get("duration") or ""), str(args.get("noun") or ""))
    if args.get("title") and (not plan["title"] or plan["problem"] == "no_title"):
        plan["title"] = A.event_text(str(args["title"]), _W["connectors"])
        if plan["problem"] == "no_title":
            plan["problem"] = plan["question"] = ""
    return plan


def _check_event(args: dict):
    plan = _plan(args)
    if plan["problem"]:
        now = NOW()
        if plan["problem"] != "no_title":
            _save_pending(str(args.get("text") or args.get("when") or ""), plan["title"], now,
                          str(args.get("noun") or ""))
        return Outcome(False, plan["question"], {"question": True})
    args["_plan"] = plan
    return None


def _preview(args: dict) -> str:
    plan = args.get("_plan") or _plan(args)
    if plan["problem"]:
        return plan["question"]
    return tr("Add to the calendar: {when}, “{title}”").format(
        when=describe_event(plan, NOW()), title=plan["title"])


@capabilities("add_event", "Adds an event (appointment, meeting) to the user's calendar.",
              {"text": "the event as said, with its day and time, e.g. thursday at 10 dentist",
               "title": "what the event is (optional when text is given)",
               "when": "day and time in words (optional when text is given)",
               "duration": "how long, e.g. 2 hours (optional)"},
              risk="confirm", check=_check_event, preview=_preview)
def add_event(args):
    err = _check_event(args)
    if err:
        return err
    plan = args["_plan"]
    now = NOW()
    lines = event_lines(plan, now)
    when = describe_event(plan, now)
    uid = A._uid_of(lines)
    if A.eds_ready():
        got = A.eds_add(lines)
        if got.get("ok"):
            # the calendar's display name is never shown nor logged: for an
            # online account it is often the account's e-mail address
            data = {"calendar": "default"}
            if got.get("fingerprint") and got.get("source"):
                data["undo"] = _undo_data(plan["title"], got.get("uid") or uid, got["fingerprint"],
                                          source=got["source"])
            return Outcome(True, tr("Added to your calendar: {when}, {title}.").format(
                when=when, title=plan["title"]), data)
    try:
        A.add_to_file(A.EVENTS, lines, tr("ZETA events"))
    except OSError as e:
        return Outcome(False, tr("I couldn't save the event: {error}").format(error=e.strerror or e))
    data = {"calendar": "zeta", "undo": _undo_data(plan["title"], uid, A.fingerprint(lines))}
    if A.eds_installed():
        LAUNCH(["/usr/libexec/zeta-calendar-feed"])          # shows the file in GNOME Calendar
        return Outcome(True, tr("Added to ZETA's calendar: {when}, {title}.").format(when=when, title=plan["title"]),
                       data)
    return Outcome(True, tr("Added to ZETA's calendar: {when}, {title}. To see it in a calendar, also with "
                            "your Google or Nextcloud accounts, say “install the calendar”.").format(
                       when=when, title=plan["title"]), data)


# ================================================================ Undo of add_event
def _undo_data(title: str, uid: str, fp: str, source: str = "") -> dict:
    """The undo data of an added event (agent/cap_undo.py, form {"op"}):
    exactly that event, by its UID, while it is as it was added."""
    u = {"op": "remove_event", "uid": uid, "fingerprint": fp, "title": title,
         "label": tr("Remove “{title}” from the calendar").format(title=title)}
    if source:
        u["source"] = source
    return u


def _op_remove_event(u):
    """Undo of add_event: never anything but that one event, in ZETA's file
    or in the EDS calendar it went to."""
    title = u.get("title") or ""
    uid, fp = str(u.get("uid") or ""), str(u.get("fingerprint") or "")
    if not uid or not fp:
        return Outcome(False, tr("I don't know how to undo this."))
    status = A.eds_remove(u["source"], uid, fp) if u.get("source") else A.remove_from_file(A.EVENTS, uid, fp)
    if status == "removed":
        return Outcome(True, tr("I removed “{title}” from the calendar.").format(title=title))
    if status == "changed":
        return Outcome(False, tr("the event “{title}” was changed in the calendar after I added it").format(
            title=title), {"changed": True})
    if status == "gone":
        return Outcome(False, tr("the event “{title}” is no longer in the calendar").format(title=title),
                       {"changed": True})
    return Outcome(False, tr("I couldn't reach the calendar to remove “{title}”. Try again in a moment.").format(
        title=title))


def _register_undo():
    from . import cap_undo
    cap_undo._OPS["remove_event"] = _op_remove_event


_register_undo()


# ================================================================ the day's events
def day_events(day: date) -> list:
    """The calendar events of a day: every EDS calendar when GNOME Calendar
    is installed (ZETA's reminders feed left out: the reminders are listed
    from their store), plus ZETA's own events file when EDS does not show it."""
    events = A.eds_events(day) if A.eds_ready() else None
    # EDS already chose the events that happen on that day, repeats
    # included (monthly «first Monday», old daily series): not filtered again.
    # A repeat edited on its own comes with its series: the edited one wins.
    found, by_uid = [], {}
    for e in events or []:
        by_uid.setdefault(e.get("uid"), []).append(e)
    for uid, same in by_uid.items():
        if len(same) > 1:
            own = [e for e in same if A._day(e["start"]) == day]
            same = own or same[:1]
        found += same
    uids = set(by_uid)
    found += A.on_day([e for e in A.read_file(A.EVENTS) if e.get("uid") not in uids], day)
    return A.sort_events(found)


def event_line(ev: dict) -> str:
    if ev["all_day"]:
        text = tr("all day: {title}").format(title=ev["summary"] or tr("(no title)"))
    else:
        start = ev["start"]
        end = ev["end"]
        if isinstance(end, datetime) and end.date() == start.date() and end > start:
            text = tr("{start}–{end}: {title}").format(start=T.clock(start), end=T.clock(end),
                                                       title=ev["summary"] or tr("(no title)"))
        else:
            text = "%s: %s" % (T.clock(start), ev["summary"] or tr("(no title)"))
    # no calendar name: for an online account it is often an e-mail address
    return text


def _with_calendar(execute):
    """list_reminders with the calendar events of the day asked about."""
    def run(args):
        out = execute(args)
        day_words = str(args.get("day") or "").strip()
        if not day_words or not out.ok:
            return out
        now = NOW().replace(microsecond=0)
        try:
            r = T.parse(day_words, now, lenient=True)
            if r.day is None:
                return out
            events = day_events(r.day)
        except Exception:  # noqa: BLE001 - the reminders' answer stays
            return out
        if not events:
            return out
        day_name = T.describe_day(r.day, now)
        lines = "\n".join("• " + event_line(e) for e in events[:LISTED])
        n = len(events)
        data = dict(out.data or {}, events=[e.get("uid") for e in events])
        if (out.data or {}).get("items"):
            return Outcome(True, out.message + "\n" + ntr("And {n} event in the calendar:",
                                                          "And {n} events in the calendar:", n).format(n=n)
                           + "\n" + lines, data)
        return Outcome(True, ntr("In the calendar for {day} you have {n} event:",
                                 "In the calendar for {day} you have {n} events:", n).format(day=day_name, n=n)
                       + "\n" + lines, data)
    return run


if "list_reminders" in REGISTRY and not getattr(REGISTRY["list_reminders"].execute, "_calendar", False):
    REGISTRY["list_reminders"].execute = _with_calendar(REGISTRY["list_reminders"].execute)
    REGISTRY["list_reminders"].execute._calendar = True


# ================================================================ calendar and contacts apps
def _sizes():
    from .. import winapps
    try:
        return winapps.sizes(list(A.CALENDAR_PACKAGES))
    except Exception:  # noqa: BLE001
        return {"known": False}


def _size_words(s: dict) -> str:
    from ..repair import size_text
    if not s.get("known") or not s.get("installed"):
        return tr("about 170 MB")
    return size_text(s["installed"])


def _installed(app: str) -> bool:
    return A.contacts_installed() if app == "contacts" else A.calendar_installed()


@capabilities("open_calendar", "Opens the calendar or the contacts app.",
              {"app": "calendar or contacts"})
def open_calendar(args):
    app = "contacts" if str(args.get("app") or "").lower() in ("contacts", "contatti", "rubrica") else "calendar"
    if not _installed(app):
        return Outcome(False, tr("Calendar and Contacts aren't installed yet: together they take {size} "
                                 "and let you add your Google, Nextcloud or other accounts. Say "
                                 "“install the calendar” and I'll install them.").format(size=_size_words(_sizes())),
                       {"missing": app})
    LAUNCH(["gnome-contacts" if app == "contacts" else "gnome-calendar"])
    return Outcome(True, tr("I opened Contacts.") if app == "contacts" else tr("I opened the Calendar."))


def _check_install(args):
    if A.calendar_installed() and A.contacts_installed():
        return Outcome(True, tr("Calendar and Contacts are already installed."))
    args["_sizes"] = _sizes()
    return None


def apt_terminal_script() -> str:
    """apt in a terminal for several packages (pkexec asks the password);
    then a notification says how it went. $1 title, $2 press Enter, $3/$4
    done, $5/$6 failed, then the packages."""
    return r'''
t="$1"; e="$2"; ok_t="$3"; ok_c="$4"; no_t="$5"; no_c="$6"; shift 6
foot -e sh -c 'printf "\033[1;34m%s\033[0m\n\n" "$1"; shift; e="$1"; shift; pkexec apt-get install -y -- "$@"; printf "\n%s" "$e"; read _' _ "$t" "$e" "$@"
st=ok; for p in "$@"; do dpkg-query -W -f='${Status}' "$p" 2>/dev/null | grep -q "install ok installed" || st=no; done
if [ "$st" = ok ]; then /usr/libexec/zeta-calendar-feed; notify-send -a ZETA -i zeta-ai "$ok_t" "$ok_c";
else notify-send -a ZETA -i dialog-warning "$no_t" "$no_c"; fi
'''


@capabilities("install_calendar", "Installs the Calendar and Contacts apps (with online accounts); asks first.",
              {"app": "calendar or contacts (optional)"}, risk="confirm", check=_check_install,
              preview=lambda a: tr("Install Calendar and Contacts ({size}, password required)").format(
                  size=_size_words(a.get("_sizes") or _sizes())))
def install_calendar(args):
    err = _check_install(args)
    if err:
        return err
    LAUNCH(["sh", "-c", apt_terminal_script(), "_",
            tr("ZETA: installing Calendar and Contacts"), tr("Press Enter to close."),
            tr("Calendar and Contacts are installed"),
            tr("Your ZETA reminders and events are in the calendar. To add Google, Nextcloud or other "
               "accounts: Calendar › Online Accounts."),
            tr("Calendar and Contacts were not installed"), tr("The installation failed or was canceled.")]
           + list(A.CALENDAR_PACKAGES))
    return Outcome(True, tr("Installation started in the terminal: it will ask for your password, and a "
                            "notification will tell you whether it succeeded."), {"in_progress": True})


# ================================================================ photos
@capabilities("show_photos", "Opens the Photos app, optionally searching (a month, a place, what is in them).",
              {"query": "what to look for, e.g. october, beach (optional)"}, risk="read")
def show_photos(args):
    query = " ".join(str(args.get("query") or "").split())[:200]
    LAUNCH(["zeta-photos"] + (["--search", query] if query else []))
    if query:
        return Outcome(True, tr("I opened Photos and searched for “{query}”.").format(query=query))
    return Outcome(True, tr("I opened Photos."))
