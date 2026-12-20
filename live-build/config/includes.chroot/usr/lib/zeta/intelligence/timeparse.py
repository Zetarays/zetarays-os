# SPDX-License-Identifier: GPL-3.0-or-later
"""Understand when: "tomorrow at 5 pm", "in 20 minutes", "every Monday at 9".

Pure: the same text and the same `now` always give the same answer; nothing
is read from the clock, the disk (after the language data is loaded) or the
network. English and Italian are understood together, whatever the system
language. Every word and every phrase pattern is language data
(i18n-data/timeparse.json); this file only knows how to combine what the
patterns find:

  relative   in 20 minutes, in an hour and a half
  clock      at 17, at 5:30 pm, half past five
  day        today, tomorrow, Monday, the 15th, January 3, 3/2, 3/2/2027,
             in a month, at the end of the month
  part       this evening (20:00), tomorrow morning (8:00): the table is data
  repeat     every day at 8, every Monday, on weekdays, every month on the 5th,
             every year on May 5 (a date is needed: it is asked back)

The rules that decide what a phrase means:

  - a bare hour from 1 to 12 with no day ("at 5") is the next time the clock
    shows that hour: 05:00 or 17:00, whichever comes first; for an alarm
    clock (prefer_morning) hours 5 to 11 are always the morning ("wake me at
    7" said at 14:00 is tomorrow 07:00), while 1 to 4 and 12 keep the general
    rule (a nap: "wake me at 3" at 14:00 is 15:00);
  - with a day ("tomorrow at 5", "every day at 5") hours 7 to 12 are taken as
    written and hours 1 to 6 are asked back (5 in the morning or 17:00?),
    unless the caller prefers the morning (an alarm clock);
  - a time that has already passed on a day the user named ("today at 9"
    said at 14:00) is asked back, never moved silently; a day without a
    year or a month ("the 15th", "January 3") is the next one to come;
  - a day without a time is asked back ("at what time?");
  - a weekday said with a date ("Friday, December 12") must be that date's
    weekday: when it is not, the user is asked which day they mean, and a
    bare weekday given as the answer ("Saturday") is the day of that name
    in the same week (Monday to Sunday) as the date.

A numeric date ("3/2") is read day first, unless ZETA is answering in English
and the date format of the session (LC_ALL, LC_TIME, LANG) is a month-first
one (en_US): see date_order(). A lead word of a day-first language ("il
3/2") always means day first. This is the only thing read from the
environment.

parse() returns the moment, what was understood in words (for the
confirmation sentence) and the text left once the time words are removed
(what to be reminded of). When something has to be asked back, `problem`
says what and `question` is the sentence to ask.
"""
from __future__ import annotations

import calendar
import os
import re
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from i18n import ntr, speaking_language, tr
from i18n_data import load

_D = load("timeparse")

# problems: what parse() could not decide on its own
NONE = "none"                    # no time expression in the text
NO_TIME = "no_time"              # a day, but no time of day
PAST = "past"                    # a moment that has already passed
AMBIGUOUS_HOUR = "ambiguous_hour"  # 5 in the morning or 17:00?
INVALID = "invalid"              # February 30, 25:00
MISMATCH = "mismatch"            # "Friday, December 12" when the 12th is a Saturday


@dataclass
class Result:
    when: datetime | None = None
    repeat: str = ""             # "", daily, weekdays, weekly:<0-6>, monthly:<1-31>, yearly:<month>-<day>
    problem: str = ""
    question: str = ""           # what to ask back (when there is a problem)
    spoken: str = ""             # what was understood, in words
    rest: str = ""               # the text without the time words
    matched: str = ""            # the time words, as the user wrote them
    day: date | None = None      # the day that was named, even without a time
    relative: bool = False       # "in 20 minutes": counted from now
    seconds: int = 0             # for relative results
    timed: bool = False          # a clock time or a duration was said, not only a day
    hm: tuple | None = None      # the hour and minute as said, before any rule (5, 0)
    certain: bool = True         # False: the hour could be morning or afternoon
    named_day: date | None = None  # the day, only when the user named one

    @property
    def ok(self) -> bool:
        return self.when is not None and not self.problem


# ------------------------------------------------------------ text
def normalize(text: str):
    """(text in lowercase without accents and with single spaces, the index
    in `text` of each of its characters). The second value lets a piece found
    in the normalized text be cut out of the original one."""
    out, index, space = [], [], True
    for i, ch in enumerate(text or ""):
        if ch in "’‘`´":
            ch = "'"
        base = "".join(c for c in unicodedata.normalize("NFD", ch)
                       if unicodedata.category(c) != "Mn") or ch
        for b in base.lower():
            if b.isspace():
                if space:
                    continue
                space, b = True, " "
            else:
                space = False
            out.append(b)
            index.append(i)
    while out and out[-1] == " ":
        out.pop()
        index.pop()
    return "".join(out), index


def _alt(words) -> str:
    """Regex alternatives of a word table, longest first."""
    return "|".join(re.escape(w) for w in sorted(words, key=lambda w: (-len(w), w)))


_NUMBERS = _D["numbers"]
_ARTICLES = _D["articles"]
_ORDINALS = _D["ordinals"]
_UNITS = _D["units"]
_SPECIAL = _D["duration_special"]
_FRACTION_BEFORE = _D["fraction_before"]
_FRACTION_AFTER = _D["fraction_after"]
_MINUTE_WORDS = _D["minute_words"]
_DIRECTION = _D["direction"]
_NAMED = _D["named_times"]
_AMPM = _D["ampm"]
_PARTS = _D["parts"]
_PART_PHRASES = _D["part_phrases"]
_DAYS = _D["days"]
_DAY_PARTS = _D["day_parts"]
_WEEKDAYS = _D["weekdays"]
_MONTHS = _D["months"]
PART_TIMES = {k: (int(v[:2]), int(v[3:])) for k, v in _D["part_times"].items()}
_MONTH_FIRST = set(_D.get("month_first_locales", ()))

_WORD = "(?:%s)" % _alt(_NUMBERS)
_N = r"(?:\d{1,2}|%s)" % _alt(_NUMBERS)
_NA = r"(?:\d{1,4}|%s)" % _alt(list(_NUMBERS) + list(_ARTICLES))
_UNIT = "(?:%s)" % _alt(_UNITS)
# one piece of a duration: "half an hour", "2 hours", "an hour and a half",
# "one and a half hours"
_ITEM = (r"(?:(?P<sp>%s)|(?P<n>%s)(?: (?P<fb>%s))? ?(?P<u>%s)(?![a-z0-9])(?: (?P<fa>%s)(?![a-z0-9]))?)"
         % (_alt(_SPECIAL), _NA, _alt(_FRACTION_BEFORE), _UNIT, _alt(_FRACTION_AFTER)))
_ITEM_PLAIN = re.sub(r"\?P<\w+>", "?:", _ITEM)
_DUR = r"%s(?:(?:,? (?:%s) |, | )%s)*" % (_ITEM_PLAIN, _alt(_D["duration_join"]), _ITEM_PLAIN)
_ITEM_RE = re.compile(_ITEM)

_TABLES = {
    "n": _N, "word": _WORD, "dur": _DUR, "unit": _alt(_UNITS), "month": _alt(_MONTHS),
    "weekday": _alt(_WEEKDAYS), "day": _alt(_DAYS), "daypart": _alt(_DAY_PARTS),
    "part": _alt(_PARTS), "partphrase": _alt(_PART_PHRASES), "ampm": _alt(_AMPM),
    "named": _alt(_NAMED), "minute": _alt(_MINUTE_WORDS), "ordinal": _alt(_ORDINALS),
    "direction": _alt(_DIRECTION),
}


def _compile(pattern: str):
    body = re.sub(r"@(\w+)@", lambda m: _TABLES[m.group(1)], pattern)
    return re.compile(r"(?:%s)(?![a-z0-9])" % body)


_PATTERNS = [dict(p, rx=_compile(p["re"])) for p in _D["patterns"]]
_STRICT = [p for p in _PATTERNS if not p.get("lenient")]
_LENIENT = [p for p in _PATTERNS if p.get("lenient")]
_DUR_RE = re.compile(r"(?:%s)(?![a-z0-9])" % _DUR)


def _number(word: str):
    if word.isdigit():
        return int(word)
    if word in _NUMBERS:
        return _NUMBERS[word]
    return _ARTICLES.get(word)


def _seconds(piece: str) -> int:
    """The seconds of a duration already matched by _DUR."""
    total = 0.0
    for m in _ITEM_RE.finditer(piece):
        if m.group("sp"):
            total += _SPECIAL[m.group("sp")]
            continue
        unit = _UNITS[m.group("u")]
        total += (_number(m.group("n")) or 0) * unit
        for table, group in ((_FRACTION_BEFORE, "fb"), (_FRACTION_AFTER, "fa")):
            if m.group(group):
                total += table[m.group(group)] * unit
    return int(round(total))


# ------------------------------------------------------------ what a pattern found
@dataclass
class _Found:
    kind: str
    value: dict
    start: int
    end: int


def _minutes(word):
    if word is None:
        return None
    if word in _MINUTE_WORDS:
        return _MINUTE_WORDS[word]
    return _number(word)


def date_order() -> str:
    """"md" when a numeric date is written month first (US English), "dm"
    otherwise: from the language ZETA is answering in, then from the region
    of the date format of the session."""
    lang = speaking_language()
    if lang and lang != "en":
        return "dm"
    for var in ("LC_ALL", "LC_TIME", "LANG"):
        value = os.environ.get(var, "")
        if value:
            return "md" if value.split(".")[0].split("@")[0] in _MONTH_FIRST else "dm"
    return "dm"


def _add_months(day: date, months: int) -> date:
    """The same day `months` later (the last day of a shorter month)."""
    year, month = divmod(day.month - 1 + months, 12)
    year, month = day.year + year, month + 1
    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


def _read(p, m):
    """What the match of pattern `p` means, or None when it is not a time
    after all (hour 30, minute 75)."""
    g = m.groupdict()
    kind = p["kind"]
    if p.get("numeric"):
        # "3/2", "3/2/2027": the order of day and month is the locale's,
        # unless only one order makes a date ("12/15")
        a, b = int(g["a"]), int(g["b"])
        d, mon = (b, a) if (p.get("order") or date_order()) == "md" else (a, b)
        if mon > 12 and d <= 12:
            d, mon = mon, d
        if not (1 <= mon <= 12 and 1 <= d <= 31):
            return None
        v = {"d": d, "mon": mon}
        if g.get("y"):
            v["y"] = int(g["y"]) + (2000 if len(g["y"]) == 2 else 0)
        return v
    if kind == "months":
        n = _number(g["n"])
        return {"months": n} if n and 0 < n <= 24 else None
    if kind == "eom":
        return {"eom": True}
    if kind == "repeat":
        v = {"repeat": p["value"]}
        if g.get("wd"):
            v["repeat"] = "weekly:%d" % _WEEKDAYS[g["wd"]]
        if g.get("d"):
            if not 1 <= int(g["d"]) <= 31:
                return None
            v["repeat"] = "monthly:%d" % int(g["d"])
        if g.get("part"):
            v["part"] = _PARTS[g["part"]]
        return v
    if kind == "relative":
        seconds = _seconds(g["dur"])
        return {"seconds": seconds} if seconds > 0 else None
    if kind == "daypart":
        day, part = _DAY_PARTS[g["dp"]]
        return {"day": day, "part": part}
    if kind == "day":
        return {"day": _DAYS[g["day"]]}
    if kind == "weekday":
        return {"wd": _WEEKDAYS[g["wd"]]}
    if kind in ("date", "dom"):
        d = g["d"]
        d = int(d) if d.isdigit() else _ORDINALS[d]
        if not 1 <= d <= 31:
            return None
        v = {"d": d}
        if g.get("mon"):
            v["mon"] = _MONTHS[g["mon"]]
        if g.get("y"):
            v["y"] = int(g["y"])
        return v
    if kind == "part":
        return {"part": _PART_PHRASES[g["pp"]] if g.get("pp") else _PARTS[g["part"]]}
    # clock
    v = {"ap": _AMPM.get(g.get("ap") or ""), "part": _PART_PHRASES.get(g.get("pp") or ""),
         "named": False, "explicit": False}
    if g.get("named"):
        total = _NAMED[g["named"]] + (_minutes(g.get("mw")) or 0)
        v.update(h=total // 60, m=total % 60, named=True)
        return v
    h = _number(g["h"])
    if h is None or h > 24:
        return None
    v["explicit"] = g["h"].isdigit() and len(g["h"]) == 2 and g["h"][0] == "0"
    minute = 0
    if g.get("dir"):
        minute = _minutes(g.get("mw"))
        if minute is None or not 0 < minute < 60:
            return None
        if _DIRECTION[g["dir"]] < 0:
            h, minute = (h - 1) % 24, 60 - minute
    elif g.get("mminus"):
        minute = _minutes(g["mminus"])
        if minute is None or not 0 < minute < 60:
            return None
        h, minute = (h - 1) % 24, 60 - minute
    else:
        for name in ("m", "mw", "m2"):
            if g.get(name):
                minute = _minutes(g[name].replace("oh ", ""))
                break
        if minute is None or minute > 59:
            return None
    v.update(h=h, m=minute)
    return v


def _scan(norm: str, lenient: bool):
    """The time expressions of the text, left to right, never overlapping."""
    found, i, n = [], 0, len(norm)
    while i < n:
        if i and (norm[i - 1].isalnum() or not norm[i].isalnum()):
            i += 1
            continue
        hit = None
        for p in _STRICT:
            m = p["rx"].match(norm, i)
            if not m or m.end() == i:
                continue
            if p.get("adjacent") and not (found and not norm[found[-1].end:i].strip()):
                continue
            value = _read(p, m)
            if value is not None:
                hit = _Found(p["kind"], value, i, m.end())
                break
        if hit:
            found.append(hit)
            i = hit.end
        else:
            i += 1
    if lenient:
        # a short answer ("7", "half past seven", "20 minutes"): what is
        # left, taken as a whole, may be a time without its usual lead-in
        left, start = _leftover(norm, found)
        if left and not any(f.kind in ("clock", "relative") for f in found):
            for p in _LENIENT:
                m = p["rx"].fullmatch(left)
                if m:
                    value = _read(p, m)
                    if value is not None:
                        found.append(_Found(p["kind"], value, start, start + len(left)))
                        found.sort(key=lambda f: f.start)
                        break
    return _pair_weekdays(norm, found)


def _pair_weekdays(norm: str, found):
    """A weekday right next to a date ("friday, december 12", "december 12,
    friday", "friday the 12th") becomes one piece: the date, carrying the
    weekday that was said (value "said_wd") so that parse() can check it."""
    out = []
    for f in found:
        prev = out[-1] if out else None
        if (prev is not None and {prev.kind, f.kind} & {"weekday"} and {prev.kind, f.kind} & {"date", "dom"}
                and prev.kind != f.kind and not norm[prev.end:f.start].strip(" ,")):
            date_f, wd_f = (f, prev) if f.kind != "weekday" else (prev, f)
            out[-1] = _Found(date_f.kind, dict(date_f.value, said_wd=wd_f.value["wd"]), prev.start, f.end)
        else:
            out.append(f)
    return out


_FILLER = re.compile(r"^[ ,;:.!?-]+|[ ,;:.!?-]+$")


def _leftover(norm: str, found):
    """The single run of text not covered by `found` (and where it starts),
    or ("", 0) when there is none or more than one."""
    pieces, pos = [], 0
    for f in found + [_Found("", {}, len(norm), len(norm))]:
        chunk = norm[pos:f.start]
        stripped = _FILLER.sub("", chunk)
        if stripped:
            lead = len(chunk) - len(chunk.lstrip(" ,;:.!?-"))
            pieces.append((stripped, pos + lead))
        pos = f.end
    return pieces[0] if len(pieces) == 1 else ("", 0)


def _cut(text: str, index, found):
    """(the text without the pieces found, the pieces themselves)."""
    keep, taken, pos = [], [], 0
    for f in found:
        a, b = index[f.start], index[f.end - 1] + 1
        keep.append(text[pos:a])
        taken.append(text[a:b])
        pos = b
    keep.append(text[pos:])
    rest = re.sub(r"\s+", " ", " ".join(keep))
    rest = re.sub(r"\s+([,;:.!?])", r"\1", rest)
    rest = re.sub(r"([,;:])(?:\s*[,;:])+", r"\1", rest)         # "Marco, <tomorrow at 9>, for..."
    rest = re.sub(r"^[\s,;:.!?-]+|[\s,;:-]+$", "", rest)
    return rest, " ".join(t.strip() for t in taken)


# ------------------------------------------------------------ words for the answer
def weekday_name(d) -> str:
    return (tr("Monday"), tr("Tuesday"), tr("Wednesday"), tr("Thursday"), tr("Friday"),
            tr("Saturday"), tr("Sunday"))[d.weekday()]


def month_name(d) -> str:
    return (tr("January"), tr("February"), tr("March"), tr("April"), tr("May"), tr("June"),
            tr("July"), tr("August"), tr("September"), tr("October"), tr("November"),
            tr("December"))[d.month - 1]


def clock(when) -> str:
    return "%02d:%02d" % (when.hour, when.minute)


def describe_day(day: date, now: datetime) -> str:
    """"today", "tomorrow", "Monday, December 14" (with the year when it is
    not this one)."""
    delta = (day - now.date()).days
    if delta == 0:
        return tr("today")
    if delta == 1:
        return tr("tomorrow")
    if delta == -1:
        return tr("yesterday")
    if day.year != now.year:
        return tr("{weekday}, {month} {day}, {year}").format(
            weekday=weekday_name(day), month=month_name(day), day=day.day, year=day.year)
    return tr("{weekday}, {month} {day}").format(weekday=weekday_name(day), month=month_name(day), day=day.day)


def describe_repeat(repeat: str) -> str:
    kind, _sep, arg = repeat.partition(":")
    if kind == "daily":
        return tr("every day")
    if kind == "weekdays":
        return tr("Monday to Friday")
    if kind == "weekly":
        return tr("every {weekday}").format(weekday=weekday_name(date(2024, 1, 1 + int(arg))))
    if kind == "monthly":
        return tr("day {day} of every month").format(day=int(arg))
    if kind == "yearly":
        month, day = _yearly(arg)
        if month:
            return tr("every year on {month} {day}").format(month=month_name(date(2024, month, 1)), day=day)
    return ""


def describe(when: datetime, now: datetime, repeat: str = "") -> str:
    """The moment in words: "tomorrow at 17:00", "every Monday at 09:00"."""
    day = describe_repeat(repeat) if repeat else describe_day(when.date(), now)
    return tr("{day} at {time}").format(day=day, time=clock(when))


def describe_duration(seconds: int) -> str:
    """"10 minutes", "1 hour and 30 minutes": the two largest units."""
    seconds = max(0, int(seconds))
    days, left = divmod(seconds, 86400)
    hours, left = divmod(left, 3600)
    minutes, secs = divmod(left, 60)
    pieces = []
    if days:
        pieces.append(ntr("{n} day", "{n} days", days).format(n=days))
    if hours:
        pieces.append(ntr("{n} hour", "{n} hours", hours).format(n=hours))
    if minutes:
        pieces.append(ntr("{n} minute", "{n} minutes", minutes).format(n=minutes))
    if secs or not pieces:
        pieces.append(ntr("{n} second", "{n} seconds", secs).format(n=secs))
    if len(pieces) == 1:
        return pieces[0]
    return tr("{first} and {second}").format(first=pieces[0], second=pieces[1])


def capital(text: str) -> str:
    return text[:1].upper() + text[1:]


# ------------------------------------------------------------ dates and repeats
def _month_with_day(year: int, month: int, day: int, tries: int = 24):
    """The first (year, month) from the given one that has that day."""
    for _ in range(tries):
        if day <= calendar.monthrange(year, month)[1]:
            return year, month
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return None


def _yearly(arg: str) -> tuple:
    """(month, day) of a yearly repeat ("5-5"), or (0, 0)."""
    try:
        month, day = (int(x) for x in arg.split("-"))
    except ValueError:
        return 0, 0
    return (month, day) if 1 <= month <= 12 and 1 <= day <= 31 else (0, 0)


def next_occurrence(repeat: str, hour: int, minute: int, after: datetime) -> datetime | None:
    """The first moment of the series strictly after `after`."""
    base = after.replace(hour=hour, minute=minute, second=0, microsecond=0)
    kind, _sep, arg = repeat.partition(":")
    if kind == "daily":
        return base if base > after else base + timedelta(days=1)
    if kind == "weekdays":
        when = base if base > after else base + timedelta(days=1)
        while when.weekday() >= 5:
            when += timedelta(days=1)
        return when
    if kind == "weekly":
        when = base + timedelta(days=(int(arg) - base.weekday()) % 7)
        return when if when > after else when + timedelta(days=7)
    if kind == "monthly":
        year, month = after.year, after.month
        for _ in range(14):
            # a month too short for that day gives its last day
            day = min(int(arg), calendar.monthrange(year, month)[1])
            when = datetime(year, month, day, hour, minute)
            if when > after:
                return when
            year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    if kind == "yearly":
        month, day = _yearly(arg)
        if not month:
            return None
        for year in range(after.year, after.year + 3):
            # February 29 in a year without it is the 28th
            when = datetime(year, month, min(day, calendar.monthrange(year, month)[1]), hour, minute)
            if when > after:
                return when
    return None


def _resolve_day(f: _Found, today: date):
    """(day, roll): roll says how the day moves forward when its time has
    passed ("month", "year") or None when the user named that very day."""
    v = f.value
    if "day" in v:
        return today + timedelta(days=v["day"]), None
    if "months" in v:
        return _add_months(today, v["months"]), None
    if "eom" in v:
        return date(today.year, today.month, calendar.monthrange(today.year, today.month)[1]), None
    if "wd" in v:
        # the next one to come: said on a Monday, "Monday" is next week
        return today + timedelta(days=(v["wd"] - today.weekday()) % 7 or 7), None
    if "mon" in v:
        year = v.get("y") or today.year
        try:
            day = date(year, v["mon"], v["d"])
        except ValueError:
            if "y" in v or (v["mon"], v["d"]) != (2, 29):
                return None, None
            while not calendar.isleap(year):
                year += 1
            day = date(year, 2, 29)
        if "y" in v:
            return day, None
        if day < today:
            try:
                day = date(year + 1, v["mon"], v["d"])
            except ValueError:
                return None, None
        return day, "year"
    ym = _month_with_day(today.year, today.month, v["d"])
    if ym is None:
        return None, None
    day = date(ym[0], ym[1], v["d"])
    if day < today:
        y, m = (today.year + 1, 1) if today.month == 12 else (today.year, today.month + 1)
        y, m = _month_with_day(y, m, v["d"])
        day = date(y, m, v["d"])
    return day, "month"


def _roll(day: date, roll: str):
    if roll == "year":
        year = day.year + 1
        while True:
            try:
                return date(year, day.month, day.day)
            except ValueError:
                year += 1
    y, m = (day.year + 1, 1) if day.month == 12 else (day.year, day.month + 1)
    y, m = _month_with_day(y, m, day.day)
    return date(y, m, day.day)


def _with_part(hour: int, part: str) -> int:
    """The hour on the 24-hour clock once the part of the day is known."""
    if hour > 12:
        return hour % 24
    if part in ("am", "morning"):
        return 0 if part == "am" and hour == 12 else hour
    if part in ("pm", "afternoon"):
        return 12 if hour == 12 else hour + 12
    if part == "evening":
        return 0 if hour == 12 else hour + 12
    # night: 9 at night is 21:00, 2 at night is 02:00
    return 0 if hour == 12 else hour if hour < 6 else hour + 12


def _ask_hour(hour: int, minute: int) -> str:
    return tr("Do you mean {early} in the morning or {late}?").format(
        early="%d:%02d" % (hour, minute), late="%02d:%02d" % (hour + 12, minute))


# ------------------------------------------------------------ the whole thing
def parse(text: str, now: datetime, lenient: bool = False, prefer_morning: bool = False,
          earlier: str = "") -> Result:
    """The moment a sentence talks about.

    lenient: the text is known to be only a time ("7", "half past seven",
    "20 minutes", "afternoon"), so a bare hour, duration or part of the day
    counts.
    prefer_morning: with a day, hours 1 to 6 are the morning (alarm clocks)
    instead of a question.
    earlier: the time words of the sentence this one answers ("tomorrow at
    5", then "in the afternoon"): what `text` says wins over them."""
    now = now.replace(microsecond=0)
    norm, index = normalize(text)
    found = _scan(norm, lenient)
    res = Result()
    res.rest, res.matched = _cut(text or "", index, found)
    if earlier:
        before = _scan(normalize(earlier)[0], True)
        shift = max([f.end for f in before] or [0]) + 1
        found = before + [_Found(f.kind, f.value, f.start + shift, f.end + shift) for f in found]
    if not found:
        res.problem = NONE
        return res

    last = {}
    for f in found:
        if f.kind in ("day", "weekday", "date", "dom", "months", "eom"):
            last["day"] = f
        elif f.kind == "daypart":
            last["day"] = last["part"] = f
        elif f.kind == "repeat":
            last["repeat"] = f
            if "part" in f.value:
                last["part"] = f
        else:
            last[f.kind] = f
    rel, rep, dayf, clk = last.get("relative"), last.get("repeat"), last.get("day"), last.get("clock")
    partf = last.get("part")
    part = partf.value["part"] if partf else None
    today = now.date()
    res.timed = bool(rel or clk)

    # --- "in 20 minutes" ---------------------------------------------------
    day, roll, named_day = None, None, False
    if rel and not rep:
        seconds = rel.value["seconds"]
        later = [f for f in (dayf, clk, partf) if f is not None and f.start > rel.start]
        if seconds % 86400 == 0 and (clk or partf) and not dayf:
            day = today + timedelta(days=seconds // 86400)       # "in 2 days at 10"
        elif not later:
            res.when = now + timedelta(seconds=seconds)
            res.relative, res.seconds = True, seconds
            res.day = res.when.date()
            if res.when.date() == today:
                res.spoken = tr("in {duration}, at {time}").format(
                    duration=describe_duration(seconds), time=clock(res.when))
            else:
                res.spoken = tr("in {duration}: {when}").format(
                    duration=describe_duration(seconds), when=describe(res.when, now))
            return res

    # --- the day -----------------------------------------------------------
    if dayf and not rep:
        day, roll = _resolve_day(dayf, today)
        named_day = True
        if day is None:
            res.problem = INVALID
            res.question = tr("That date doesn't exist. Tell me another one.")
            return res
        said_wd = dayf.value.get("said_wd")
        if said_wd is not None:
            roll = None                      # a weekday and a date: that very day, never moved
            if day.weekday() != said_wd:
                res.day, res.problem = day, MISMATCH
                res.question = tr("{date} is a {weekday}, not a {said}. Which day do you mean?").format(
                    date=capital(tr("{month} {day}").format(month=month_name(day), day=day.day)),
                    weekday=weekday_name(day), said=weekday_name(date(2024, 1, 1 + said_wd)))
                return res
        elif dayf.kind == "weekday":
            # the answer to that question: "Saturday" is the one of the date's week
            paired = [f for f in found if f.start < dayf.start and "said_wd" in f.value]
            if paired:
                first, _r = _resolve_day(paired[-1], today)
                if first is not None:
                    day = first + timedelta(days=dayf.value["wd"] - first.weekday())
        res.named_day = day
        if day < today:
            res.day, res.problem = day, PAST
            res.question = tr("{when} has already passed. Tell me another time.").format(
                when=capital(describe_day(day, now)))
            return res
    res.day = day

    # --- the time of day ---------------------------------------------------
    hm, certain = None, True
    if clk:
        v = clk.value
        marker = v["ap"] or v["part"] or (None if v["named"] else part)
        if v["named"]:
            hm = (v["h"] % 24, v["m"])
        elif marker:
            hm = (_with_part(v["h"], marker), v["m"])
        elif v["h"] >= 12 or v["h"] == 0 or v["explicit"]:
            hm = (v["h"] % 24, v["m"])               # 13-24, 0, "07:30"; "at 12" is noon
        else:
            hm, certain = (v["h"], v["m"]), False
    elif part:
        hm = PART_TIMES[part]
    elif dayf is not None and "months" in dayf.value and not rep:
        hm = (now.hour, now.minute)                  # "in a month": at this same time
    res.hm, res.certain = hm, certain

    # --- every ... ---------------------------------------------------------
    if rep:
        res.repeat = rep.value["repeat"]
        if res.repeat == "yearly":
            # every year: on the date said with it ("May 5 every year"); a
            # year said with it is the first one, not a limit
            if dayf is None or "mon" not in dayf.value:
                res.problem = NO_TIME
                res.question = tr("On which day of the year? For example: “every year on May 5”.")
                return res
            month, day = dayf.value["mon"], dayf.value["d"]
            if day > calendar.monthrange(2024, month)[1]:
                res.problem = INVALID
                res.question = tr("That date doesn't exist. Tell me another one.")
                return res
            res.repeat = "yearly:%d-%d" % (month, day)
        if hm is None:
            res.problem = NO_TIME
            res.question = tr("At what time? I understood: {day}.").format(day=describe_repeat(res.repeat))
            return res
        if not certain and hm[0] <= 6 and not prefer_morning:
            res.problem = AMBIGUOUS_HOUR
            res.question = _ask_hour(*hm)
            return res
        res.when = next_occurrence(res.repeat, hm[0] % 24, hm[1], now)
        res.day = res.when.date()
        res.spoken = describe(res.when, now, res.repeat)
        return res

    if hm is None:
        if day is None:
            res.problem = NONE
            return res
        res.problem = NO_TIME
        res.question = tr("At what time? I understood: {day}.").format(day=describe_day(day, now))
        return res

    def at(d, h, m):
        return datetime(d.year, d.month, d.day, h % 24, m)

    # --- a time with no day: the next time the clock shows it --------------
    if day is None:
        hours = [hm[0] % 24] if certain else [hm[0] % 12, hm[0] % 12 + 12]
        if prefer_morning and not certain and 5 <= hm[0] <= 11:
            hours = [hm[0]]                  # "wake me at 7" said in the afternoon: tomorrow 07:00
        res.when = min(w for w in (at(d, h, hm[1]) for d in (today, today + timedelta(days=1))
                                   for h in hours) if w > now)
        res.day = res.when.date()
        res.spoken = describe(res.when, now)
        return res

    # --- a day and a time --------------------------------------------------
    when = None
    if not certain and day == today:
        ahead = [w for w in (at(day, hm[0] % 12, hm[1]), at(day, hm[0] % 12 + 12, hm[1])) if w > now]
        if ahead:
            when = ahead[0]
        elif roll:
            day = _roll(day, roll)
        else:
            res.problem = PAST
    if when is None and not res.problem:
        if not certain and hm[0] <= 6 and not prefer_morning:
            res.problem = AMBIGUOUS_HOUR
            res.question = _ask_hour(*hm)
            return res
        when = at(day, hm[0], hm[1])
        if clk and clk.value["named"] and hm == (0, 0) and named_day:
            when += timedelta(days=1)        # "tomorrow at midnight": the one that ends the day
        elif (clk and (clk.value["part"] or part) == "night" and hm[0] < 6 and day == today
              and when <= now):
            when += timedelta(days=1)        # "tonight at 2": the night that is coming
        if when <= now and roll:
            when = at(_roll(day, roll), hm[0], hm[1])
        if when <= now:
            res.problem = PAST
    if res.problem == PAST:
        passed = when or at(day, hm[0] if certain else hm[0] % 12 + 12, hm[1])
        res.question = tr("{when} has already passed. Tell me another time.").format(
            when=capital(describe(passed, now)))
        return res
    res.when = when
    res.day = when.date()
    res.spoken = describe(when, now)
    return res


def duration(text: str):
    """(seconds, the text without the duration words, those words): "10
    minutes for the pasta" -> (600, "for the pasta", "10 minutes");
    (None, text, "") when there is none."""
    norm, index = normalize(text)
    i, n = 0, len(norm)
    while i < n:
        if not i or (not norm[i - 1].isalnum() and norm[i].isalnum()):
            m = _DUR_RE.match(norm, i)
            if m and m.end() > i:
                seconds = _seconds(m.group(0))
                if seconds > 0:
                    rest, taken = _cut(text, index, [_Found("relative", {}, i, m.end())])
                    return seconds, rest, taken
        i += 1
    return None, (text or "").strip(), ""
