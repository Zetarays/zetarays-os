# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA capability «compute»: exact answers worked out by code (6.0; it
contains exact_answer of 5.1).

Small models get numbers wrong, so the number never comes from the model:

  arithmetic       15 times 23, (3+4)^2, 1.000,5 + 1,000.5, square root of
                   144, «twenty times three» (search/answers.py's parser, no eval)
  percentages      15% of 80, what percent is 30 of 120, from 80 to 100,
                   increase 200 by 10%; VAT added or removed, a discount, a
                   tip, a bill split between people (to the cent)
  units            length, weight, volume, area, speed, temperature
                   (search/answers.py); data sizes in decimal and binary
                   units; cups and spoons of flour, sugar... in grams, with
                   the convention said
  dates            days until Christmas, weekday of a date, days between two
                   dates, a date plus or minus N days/weeks/months/years, the
                   age of someone born on a day
  time zones       15:00 in Rome is what time in Tokyo, the time difference
                   (local tzdata; «what time is it in Tokyo» stays
                   current_time)
  numbers          in words (Italian, English) and back, roman numerals; the
                   greatest common divisor and least common multiple, whether a
                   number is prime (with its factors), a leap year; a sum of
                   fractions also as an exact fraction («1/3 + 1/4 = 7/12»),
                   a fraction of an amount («2/3 of 90»)
  chance           a coin, dice, a random number, a new password or PIN
                   (secrets; shown once, never logged, never in the history)
  currency         the ECB daily reference rates (sources/rates.py, only
                   with the web_lookup switch on; the rate date is said)
  physics          a falling object, kinetic and potential energy, Ohm's law,
                   power... with units (calc/physics.py, CODATA constants)
  algebra          equations and systems, derivatives, integrals, limits,
                   sums, simplify, expand, factor (calc/symbolic.py: SymPy
                   in a separate process with limits)

parse() reads a question and keeps it only when it is clearly computable:
understand() claims a sentence only then, so everything else goes on to the
other rules and the model. The answers are written with tr() templates; the
model may talk around them but does not do the arithmetic. Every word and
pattern is language data (i18n-data/compute.json).
"""
from __future__ import annotations

import datetime as _dt
import functools
import math
import os
import re
import secrets
import string
import time
from fractions import Fraction

from i18n import decimal_mark, language, ntr, speaking_language, tr
from i18n_data import load

from search import answers as A

from .. import timeparse
from ..calc import numwords, physics, symbolic
from .capabilities import Outcome, _time_zone, capabilities

_W = load("compute")
NOW = time.time                       # the tests put a fixed clock here
RANDOM = secrets.SystemRandom()       # the tests put a seeded random.Random here
CLAIM = Outcome(True, "")             # understand(): computable, not computed yet
_NUM = r"[-+]?(?:\d[\d.,]*\d|\d)"
_BARE_NUMBER = re.compile(r"[\d.,\s]*%?")
_MATH_SIGN = re.compile(r"[\d+\-*/^=|(√π]")      # what makes «e^2» maths and «e» a word
_YEAR = re.compile(r"\b(?:1[89]|20)\d\d\b")
_UNIT_POWER = re.compile(r"\b(mm|cm|dm|m|km|in|ft|yd|mi)\^([23])\b")
_SYMBOL_FIRST = re.compile(r"([€$£¥]) ?(\d[\d.,]*)")
FACTORIAL_SIGN = re.compile(r"(?<=\d)!(?!=)")
_US_KITCHEN = frozenset(("cup", "tbsp", "tsp", "fl oz", "pt", "qt", "gal"))
_DATA_FACTORS = {"bit": 0.125, "B": 1, "kB": 1e3, "MB": 1e6, "GB": 1e9, "TB": 1e12, "PB": 1e15,
                 "KiB": 2 ** 10, "MiB": 2 ** 20, "GiB": 2 ** 30, "TiB": 2 ** 40,
                 "kbit": 125, "Mbit": 125e3, "Gbit": 125e6}
_BINARY_TWIN = {"kB": "KiB", "MB": "MiB", "GB": "GiB", "TB": "TiB"}
_PASSWORD = {"password": (16, 8, 128), "pin": (6, 4, 12)}       # default, shortest, longest
_SYMBOLS = "!#$%&*+-=?@_"
_LETTERS = "".join(c for c in string.ascii_letters if c not in "IlO")
_DIGITS = "23456789"


def _fold(text: str) -> str:
    return A.fold(text)


def _by_word(table: dict) -> dict:
    return {_fold(w): key for key, words in table.items() for w in words}


_CURRENCY = _by_word(_W["currencies"])
_DATA_UNITS = _by_word(_W["data_units"])
_KITCHEN = _by_word(_W["kitchen_units"])
_INGREDIENTS = _by_word({k: v["words"] for k, v in _W["ingredients"].items()})
_DATE_UNITS = _by_word(_W["date_units"])
_DATE_AGO = re.compile(_W["date_ago"])
_NUMBER_WORDS = numwords.tables(_W["number_words"])


def _alternation(words) -> str:
    return "|".join(re.escape(w) for w in sorted(set(words), key=len, reverse=True))


def _words_rx(words) -> str:
    """Words of the data as a group: «(?:the |on |...)», each one followed by a space."""
    return "(?:%s)" % "|".join(re.escape(w) + (" " if not w.endswith("'") else "")
                                for w in sorted(set(words), key=len, reverse=True))


_SPLIT_WORDS = _W["split_words"]
_MINUS = _words_rx(_W["minus_words"])
_DATE_ARTICLE = re.compile("^" + _words_rx(_W["date_articles"]))
_SLOTS = {
    "{pre}": _W["pre"],
    "{a}": "(?P<a>%s)" % _NUM, "{b}": "(?P<b>%s)" % _NUM, "{x}": "(?P<x>%s)" % _NUM,
    "{y}": "(?P<y>%s)" % _NUM, "{r}": "(?P<r>%s) ?%%" % _NUM, "{n}": r"(?P<n>\d{1,6})",
    "{lo}": r"(?P<lo>-?\d{1,12})", "{hi}": r"(?P<hi>-?\d{1,12})",
    "{m}": "(?: ?(?:%s))?" % _alternation(_fold(w) for w in _W["money_words"]),
    "{c1}": "(?P<c1>%s)" % _alternation(_CURRENCY), "{c2}": "(?P<c2>%s)" % _alternation(_CURRENCY),
    "{d}": "(?P<d>.+?)", "{d1}": "(?P<d1>.+?)", "{d2}": "(?P<d2>.+?)",
    "{u}": "(?P<u>%s)" % _alternation(_DATE_UNITS),
    "{t}": r"(?P<t>\d{1,2}(?:[:.]\d{2})?(?: ?(?:am|pm|a\.m\.|p\.m\.))?)",
    "{p1}": r"(?P<p1>[a-z][a-z' .-]*?)", "{p2}": r"(?P<p2>[a-z][a-z' .-]*?)",
    "{e}": "(?P<e>.+?)", "{lo_e}": r"(?P<lo>\S+)", "{hi_e}": r"(?P<hi>\S+)",
    "{to_e}": r"(?P<to>(?:-|%s)?\S+?)" % _MINUS,
    "{rom}": r"(?P<rom>[ivxlcdm]+)",
    "{vu}": "(?P<vu>%s)" % _alternation(_KITCHEN), "{ing}": "(?P<ing>%s)" % _alternation(_INGREDIENTS),
    "{du1}": "(?P<du1>%s)" % _alternation(_DATA_UNITS), "{du2}": "(?P<du2>%s)" % _alternation(_DATA_UNITS),
    "{split}": r"(?:,? (?:(?:%s)(?: (?:%s))?|%s) (?P<n>\d{1,3})(?: (?:%s))?)?" % (
        _alternation(_SPLIT_WORDS["verbs"]), _alternation(_SPLIT_WORDS["prepositions"]),
        _alternation(_SPLIT_WORDS["prepositions"]), _alternation(_SPLIT_WORDS["who"])),
}


def _compile(pattern: str):
    """A pattern of compute.json with its slots filled in; a slot used twice
    gets numbered groups (r, r_2): see _groups()."""
    for slot, rx in _SLOTS.items():
        count = 0
        while slot in pattern:
            count += 1
            piece = rx if count == 1 else re.sub(r"\(\?P<(\w+)>", r"(?P<\g<1>_%d>" % count, rx)
            pattern = pattern.replace(slot, piece, 1)
    return re.compile(pattern)




@functools.lru_cache(maxsize=None)
def _patterns() -> dict:
    """kind -> compiled patterns: compiled at the first question, not when
    ZETA starts (about 50 ms)."""
    return {kind: [_compile(p) for p in rows] for kind, rows in _W["patterns"].items()
            if isinstance(rows, list)}

_LEAD = re.compile(_W["ask"]["lead"])
_TAIL = re.compile(_W["ask"]["tail"])
_ARTICLE = re.compile(_W["ask"]["article"])
_PERCENT = re.compile(_W["percent_words"])
_PASSWORD_LENGTH = re.compile(_W["patterns"]["password_length"])
_PASSWORD_PLAIN = re.compile(_W["patterns"]["password_plain"])
_SPLIT = re.compile(_W["symbolic_split"])
_PHYS = _W["physics"]
_FORMULAS = {k: [re.compile(p) for p in v] for k, v in _PHYS["formulas"].items()}
_CONSTANTS = {k: [re.compile(p) for p in v] for k, v in _PHYS["constants"].items()}
_CONSTANT_LEAD = re.compile(_PHYS["constant_question"])
_FIN = {k: re.compile(v) for k, v in _W["finance"].items() if not k.startswith("_")}
_CONSTANT_WORDS = _by_word(_W["constants"])
_MATH_CONSTANTS = {"pi": ("π", math.pi), "e": ("e", math.e), "phi": ("φ", (1 + math.sqrt(5)) / 2)}
MAX_PLACES = 15                       # a float has 15 sure decimals
MAX_EXACT_FACTORIAL = 40              # longer ones are written as a × 10^n


# ================================================================ reading
def question_of(t: str) -> str:
    """The sum, conversion or date of a request, without the question
    words around it («how much is 2 plus 2» -> «2 plus 2»)."""
    t = " ".join((t or "").replace("’", "'").split()).strip(" .,:;!?=")
    m = _LEAD.match(t)
    if m:
        t = t[m.end():]
    t = _TAIL.sub("", t).strip(" .,:;!?=")
    return _ARTICLE.sub("", t, count=1)


def clean(text: str, words: bool = True) -> str:
    """The question as the patterns read it: lowercase, no accents, no
    question words, «22 per cento» -> «22%», «€50» -> «50 €», number words
    as digits (unless `words` is false), powers as ^ («x²» -> «x^2»)."""
    t = FACTORIAL_SIGN.sub(" factorial", str(text or ""))
    for sign, plain in (("²", "^2"), ("³", "^3")):
        t = t.replace(sign, plain)
    t = question_of(_fold(t))
    t = _SYMBOL_FIRST.sub(r"\2 \1", t)
    t = " ".join(re.sub(r"(?<=\d) %", "%", _PERCENT.sub("%", t)).split())
    if not words:
        return t
    # «twenty per cent» said in Italian: the number words make it «20 per 100»
    return re.sub(r"(?<=\d) per 100\b", "%", " ".join(numwords.digits_in(t, _NUMBER_WORDS).split()))


def _units_text(q: str) -> str:
    """«m^2» back to «m2», the way the unit names are written."""
    return _UNIT_POWER.sub(r"\1\2", q)


def _number(token):
    if token is None:
        return None
    value = A.parse_number(token.lstrip("+-"), decimal_mark())
    if value is None:
        return None
    return -value if token.startswith("-") else value


def _groups(m) -> dict:
    """The groups of a match, a numbered one (r_2: its slot was used twice
    in the pattern) under its plain name when that one found nothing."""
    groups = m.groupdict()
    for key, value in list(groups.items()):
        base, _sep, number = key.rpartition("_")
        if base and number.isdigit() and value is not None and groups.get(base) is None:
            groups[base] = value
    return groups


# ================================================================ writing numbers
def num(x, places: int | None = None) -> str:
    """A number as people read it: no float noise, the decimal mark of the
    language, thousands grouped from 10 000 («12.345,6» in Italian)."""
    mark = decimal_mark()
    if places is not None:
        x = round(float(x), places) + 0.0
        text = str(int(x)) if x == int(x) else "%.*f" % (places, x)
    else:
        text = A.format_number(x, ".")
    if "e" in text:
        return text.replace(".", mark)
    sign, text = ("-", text[1:]) if text.startswith("-") else ("", text)
    whole, _dot, fraction = text.partition(".")
    if len(whole) > 4:
        whole = "{:,}".format(int(whole)).replace(",", "." if mark == "," else ",")
    return sign + whole + (mark + fraction if fraction else "")


def money(x) -> str:
    return num(x, 2)


def sig(x: float, digits: int = 4) -> str:
    """`digits` significant digits; very large or small values as a × 10^n."""
    if x == 0:
        return "0"
    if 1e-3 <= abs(x) < 1e9:
        return num(float("%.*g" % (digits, x)))
    mantissa, exponent = ("%.*e" % (digits - 1, x)).split("e")
    return "%s × 10^%d" % (num(float(mantissa)), int(exponent))


# ================================================================ dates
def date_words(d: _dt.date) -> str:
    """«Friday 25 December 2026», in the language ZETA is answering in."""
    return tr("{weekday} {day} {month} {year}").format(weekday=timeparse.weekday_name(d), day=d.day,
                                                      month=timeparse.month_name(d), year=d.year)


def _day_first() -> bool:
    return timeparse.date_order() == "dm"


def _vocabulary():
    return A._vocabulary(None)


def _strip_article(expr: str) -> str:
    return _DATE_ARTICLE.sub("", expr.strip(" ,?"))


def _day(expr: str, today: _dt.date, past: bool = False):
    expr = _strip_article(expr)
    voc = _vocabulary()
    if expr in voc["days"]:
        return today + _dt.timedelta(days=voc["days"][expr])
    return A.parse_day(expr, today, voc, past, _day_first())


def _day_this_year(expr: str, today: _dt.date):
    """A day of a span («between 1 March and 25 December»): without a year,
    the one of this year."""
    expr = _strip_article(expr)
    if expr in _vocabulary()["days"] or _YEAR.search(expr):
        return _day(expr, today), True
    return _day(expr, _dt.date(today.year, 1, 1)), False


def _shift(day: _dt.date, n: int, unit: str):
    if unit == "days":
        return day + _dt.timedelta(days=n)
    if unit == "weeks":
        return day + _dt.timedelta(weeks=n)
    return timeparse._add_months(day, n * (12 if unit == "years" else 1))


def _span(n: int, unit: str) -> str:
    return {"days": ntr("{n} day", "{n} days", n), "weeks": ntr("{n} week", "{n} weeks", n),
            "months": ntr("{n} month", "{n} months", n),
            "years": ntr("{n} year", "{n} years", n)}[unit].format(n=num(n))


def _date_sentence(question: str, now: float) -> str | None:
    """«how many days until Christmas», «what day is 3 March», said in words
    (the patterns and parse_day of search/answers.py)."""
    voc = _vocabulary()
    today = _dt.date.fromtimestamp(now)
    plain = A.fold(question).strip(" ?!.")
    for rx in voc["days_until"]:
        m = rx.match(plain)
        day = A.parse_day(m.group(1), today, voc, day_first=_day_first()) if m else None
        if day is None:
            continue
        n = (day - today).days
        if n > 0:
            return ntr("{n} day left until {date}.", "{n} days left until {date}.", n).format(
                n=n, date=date_words(day))
        if n == 0:
            return tr("That's today: {date}.").format(date=date_words(day))
        return ntr("That was {n} day ago: {date}.", "That was {n} days ago: {date}.", -n).format(
            n=-n, date=date_words(day))
    for name, past in (("weekday_was", True), ("weekday_of", False)):
        for rx in voc[name]:
            m = rx.match(plain)
            day = A.parse_day(m.group(1), today, voc, past, _day_first()) if m else None
            if day is not None:
                return timeparse.capital(date_words(day)) + "."
    return None


def _age(g, q, now, live):
    today = _dt.date.fromtimestamp(now)
    expr = _strip_article(g["d"])
    year = re.fullmatch(_W["year_only"], expr)
    if year:
        born = int(year.group(1))
        if born > today.year:
            return None
        older = today.year - born
        return Outcome(True, tr("Born in {year}: {older} years old, or {younger} if the birthday hasn't "
                                "come yet this year.").format(year=born, older=older, younger=max(0, older - 1)))
    if not _YEAR.search(expr):
        return None
    born = _day(expr, today, past=True)
    if born is None:
        return None
    if born > today:
        return Outcome(False, tr("{date} hasn't come yet.").format(date=date_words(born)))
    years = today.year - born.year - ((today.month, today.day) < (born.month, born.day))
    text = ntr("Born on {date}: {n} year old today.", "Born on {date}: {n} years old today.", years).format(
        date=date_words(born), n=years)
    birthday = timeparse._add_months(born, 12 * (years + 1))
    days = (birthday - today).days
    if days < 366:
        text += " " + ntr("The next birthday is in {n} day.", "The next birthday is in {n} days.",
                          days).format(n=days)
    return Outcome(True, text, {"value": years, "kind": "date"})


def _between(g, q, now, live):
    today = _dt.date.fromtimestamp(now)
    first, _year1 = _day_this_year(g["d1"], today)
    second, year2 = _day_this_year(g["d2"], today)
    if first is None or second is None:
        return None
    if second < first and not year2:
        second = timeparse._add_months(second, 12)
    days = abs((second - first).days)
    unit = _DATE_UNITS.get(g.get("u") or "", "days")
    text = ntr("{n} day between {first} and {second}.", "{n} days between {first} and {second}.",
               days).format(n=num(days), first=date_words(first), second=date_words(second))
    if unit == "weeks" or (unit == "days" and days >= 14):
        weeks, rest = divmod(days, 7)
        text += " " + (tr("That is {weeks}.").format(weeks=_span(weeks, "weeks")) if not rest else
                       tr("That is {weeks} and {days}.").format(weeks=_span(weeks, "weeks"),
                                                                days=_span(rest, "days")))
    elif unit in ("months", "years"):
        low, high = min(first, second), max(first, second)
        months = (high.year - low.year) * 12 + high.month - low.month - (high.day < low.day)
        if unit == "years":
            text += " " + tr("That is {years} full.").format(years=_span(months // 12, "years"))
        else:
            text += " " + tr("That is {months} full.").format(months=_span(months, "months"))
    return Outcome(True, text, {"value": days, "kind": "date"})


def _offset_today(g, q, now, live):
    n = int(g["n"])
    unit = _DATE_UNITS[g["u"]]
    back = bool(_DATE_AGO.search(q))
    today = _dt.date.fromtimestamp(now)
    try:
        day = _shift(today, -n if back else n, unit)
    except (OverflowError, ValueError):
        return None
    line = tr("{span} ago: {date}.") if back else tr("{span} from today: {date}.")
    return Outcome(True, timeparse.capital(line.format(span=_span(n, unit), date=date_words(day))),
                   {"value": day.isoformat(), "kind": "date"})


def _offset_date(g, q, now, live):
    n = int(g["n"])
    unit = _DATE_UNITS[g["u"]]
    back = g.get("sign") in _W["date_minus"]
    start = _day(g["d"], _dt.date.fromtimestamp(now))
    if start is None:
        return None
    try:
        day = _shift(start, -n if back else n, unit)
    except (OverflowError, ValueError):
        return None
    line = tr("{span} before {date}: {result}.") if back else tr("{span} after {date}: {result}.")
    return Outcome(True, timeparse.capital(line.format(span=_span(n, unit), date=date_words(start),
                                               result=date_words(day))),
                   {"value": day.isoformat(), "kind": "date"})


# ================================================================ time zones
def _place(name: str) -> str:
    small = load("capabilities").get("lowercase_name_words", [])
    return " ".join(w if w in small else w[:1].upper() + w[1:] for w in name.split())


def _zones(g):
    from zoneinfo import ZoneInfo
    p1, p2 = g["p1"].strip(), g["p2"].strip()
    z1, z2 = _time_zone(p1), _time_zone(p2)
    if not z1 or not z2:
        return None
    return (p1, ZoneInfo(z1)), (p2, ZoneInfo(z2))


def _clock(text: str):
    m = re.fullmatch(r"(\d{1,2})(?:[:.](\d{2}))?(?: ?([ap])\.?m\.?)?", text.strip())
    if not m:
        return None
    hour, minute = int(m.group(1)), int(m.group(2) or 0)
    if m.group(3):
        if not 1 <= hour <= 12:
            return None
        hour = hour % 12 + (12 if m.group(3) == "p" else 0)
    return (hour, minute) if hour < 24 and minute < 60 else None


def _time_convert(g, q, now, live):
    zones, clock = _zones(g), _clock(g["t"])
    if not zones or not clock:
        return None
    (p1, z1), (p2, z2) = zones
    here = _dt.datetime.fromtimestamp(now, z1)
    there = here.replace(hour=clock[0], minute=clock[1], second=0, microsecond=0).astimezone(z2)
    text = tr("When it's {time1} in {place1}, it's {time2} in {place2}.").format(
        time1="%02d:%02d" % clock, place1=_place(p1), time2=timeparse.clock(there), place2=_place(p2))
    shift = (there.date() - here.date()).days
    if shift:
        text += " " + (tr("(The next day there.)") if shift > 0 else tr("(The day before there.)"))
    return Outcome(True, text, {"value": timeparse.clock(there), "kind": "time"})


def _hours(minutes: int) -> str:
    hours, rest = divmod(abs(minutes), 60)
    if not rest:
        return ntr("{n} hour", "{n} hours", hours).format(n=hours)
    return tr("{hours} h {minutes} min").format(hours=hours, minutes=rest)


def _time_difference(g, q, now, live):
    zones = _zones(g)
    if not zones:
        return None
    (p1, z1), (p2, z2) = zones
    t1, t2 = _dt.datetime.fromtimestamp(now, z1), _dt.datetime.fromtimestamp(now, z2)
    minutes = int((t2.utcoffset() - t1.utcoffset()).total_seconds() // 60)
    if not minutes:
        return Outcome(True, tr("{place1} and {place2} have the same time right now ({time}).").format(
            place1=_place(p1), place2=_place(p2), time=timeparse.clock(t1)))
    line = tr("{place2} is {hours} ahead of {place1} right now: {time2} there, {time1} in {place1}.") \
        if minutes > 0 else \
        tr("{place2} is {hours} behind {place1} right now: {time2} there, {time1} in {place1}.")
    return Outcome(True, line.format(place1=_place(p1), place2=_place(p2), hours=_hours(minutes),
                                     time1=timeparse.clock(t1), time2=timeparse.clock(t2)),
                   {"value": minutes / 60, "kind": "time"})


# ================================================================ chance
def _password(g, q, now, live):
    kind = g["kind"]
    default, shortest, longest = _PASSWORD[kind]
    m = _PASSWORD_LENGTH.search(g.get("opts") or "")
    length = int(m.group(1) or m.group(2)) if m else default
    if not shortest <= length <= longest:
        return Outcome(False, tr("It can be from {shortest} to {longest} characters long.").format(
            shortest=shortest, longest=longest))
    if not live:
        return CLAIM
    from .. import memory
    if kind == "pin":
        secret = "".join(RANDOM.choice(string.digits) for _ in range(length))
        text = tr("Here is a new PIN of {n} digits: {secret}").format(n=length, secret=secret)
    else:
        classes = [_LETTERS, _DIGITS] if _PASSWORD_PLAIN.search(g.get("opts") or "") else \
            [_LETTERS, _DIGITS, _SYMBOLS]
        alphabet = "".join(classes)
        secret = ""
        while not all(any(c in group for c in secret) for group in classes):
            secret = "".join(RANDOM.choice(alphabet) for _ in range(length))
        text = tr("Here is a new password of {n} characters: {secret}").format(n=length, secret=secret)
    memory.shown_once(secret)
    text += "\n" + tr("I haven't kept it anywhere, not even in our conversation: copy it now.")
    return Outcome(True, text, {"log": tr("A new password was made and shown once (not kept)."),
                                "kind": "secret"})


def _coin(g, q, now, live):
    if not live:
        return CLAIM
    return Outcome(True, tr("Heads!") if RANDOM.random() < 0.5 else tr("Tails!"), {"kind": "random"})


def _dice(g, q, now, live):
    count = int(g["n"]) if (g.get("n") or "").isdigit() else 1
    sides = int(g["s"]) if g.get("s") else 6
    if not 1 <= count <= 20 or not 2 <= sides <= 1000:
        return None
    if not live:
        return CLAIM
    rolls = [RANDOM.randint(1, sides) for _ in range(count)]
    if count == 1:
        return Outcome(True, tr("It came up {value}.").format(value=rolls[0]), {"value": rolls[0], "kind": "random"})
    return Outcome(True, tr("They came up {rolls}: {total} in total.").format(
        rolls=", ".join(str(r) for r in rolls), total=sum(rolls)), {"value": sum(rolls), "kind": "random"})


def _random_number(g, q, now, live):
    low, high = sorted((int(g["lo"]), int(g["hi"])))
    if high - low > 10 ** 12 or high == low:
        return None
    if not live:
        return CLAIM
    value = RANDOM.randint(low, high)
    return Outcome(True, tr("{value} (picked at random from {low} to {high}).").format(
        value=num(value), low=num(low), high=num(high)), {"value": value, "kind": "random"})


# ================================================================ currency
def _currency(g, q, now, live):
    source, target = _CURRENCY.get(g["c1"]), _CURRENCY.get(g["c2"])
    amount = _number(g.get("a")) if g.get("a") else 1
    if not source or not target or source == target or amount is None:
        return None
    if not live:
        return CLAIM
    from ..sources import online, rates
    if not online():
        return Outcome(False, tr("Looking online is turned off, so I can't get today's exchange rates. "
                                 "To turn it on: Settings › AI › “Search the web for current information”."))
    try:
        found = rates.get()
    except rates.RatesError as e:
        return Outcome(False, tr("I can't get the exchange rates: {reason}").format(reason=e))
    rate = rates.rate(source, target, found)
    if rate is None:
        missing = source if source not in found.per_euro else target
        return Outcome(False, tr("The {service} doesn't publish a rate for {code}.").format(
            service=rates.service(), code=missing))
    text = tr("{amount} {source} = {result} {target}.").format(
        amount=money(amount), source=source, result=money(amount * rate), target=target)
    text += " " + tr("Reference rate of the {service} for {date}: 1 {source} = {rate} {target}.").format(
        service=rates.service(), date=date_words(found.day), source=source, rate=num(float("%.5g" % rate)),
        target=target)
    if found.stale:
        text += " " + tr("These are the latest rates I have: I can't reach the {service} right now.").format(
            service=rates.service())
    return Outcome(True, text, {"value": round(amount * rate, 2), "kind": "currency",
                                "rate_date": found.day.isoformat()})


# ================================================================ numbers
def _words_table():
    lang = speaking_language() or language()
    tables = _W["number_words"]
    return numwords.Words(tables.get(lang) or tables["en"])


def _to_roman(g, q, now, live):
    n = int(g["num"])
    roman = numwords.to_roman(n)
    if roman is None:
        return Outcome(False, tr("Roman numerals go from 1 to 3999."))
    return Outcome(True, tr("{number} in roman numerals is {roman}.").format(number=n, roman=roman),
                   {"value": roman, "kind": "roman"})


def _from_roman(g, q, now, live):
    value = numwords.from_roman(g["rom"])
    if value is None:
        return None
    return Outcome(True, tr("{roman} is {number}.").format(roman=g["rom"].upper(), number=value),
                   {"value": value, "kind": "roman"})


def _to_words(g, q, now, live):
    token = g["a"]
    value = _number(token)
    if value is None:
        return None
    words = _words_table()
    if isinstance(value, int):
        said = words.write(value)
    else:
        whole, _mark, fraction = ("%.12g" % abs(value)).partition(".")
        said = words.write_decimal(int(whole), fraction)
        said = (words.t["minus"] + " " + said) if said and value < 0 else said
    if not said:
        return None
    return Outcome(True, tr("{number} in words: {words}.").format(number=num(value), words=said),
                   {"value": said, "kind": "words"})


def _to_digits(g, q, now, live):
    tokens = _fold(g["w"]).split()
    for words in _NUMBER_WORDS:
        value = words.read(tokens)
        if value is not None:
            return Outcome(True, tr("“{words}” is {number}.").format(words=g["w"], number=num(value)),
                           {"value": value, "kind": "words"})
    return None


# ================================================================ money and percentages
def _country() -> str:
    for var in ("LC_ALL", "LC_MONETARY", "LANG"):
        m = re.match(r"[a-z]{2,3}_([A-Z]{2})", os.environ.get(var, "") or "")
        if m:
            return m.group(1)
    return _W["language_country"].get(speaking_language() or language(), "")


def _rate(g, table: str):
    """(rate, said by the user) or (default of the region, False) or (None, False)."""
    said = _number(g.get("r"))
    if said is not None:
        return said, True
    rates = _W[table]
    value = rates.get(_country(), rates.get("default"))
    return value, False


def _vat(g, q, now, live, remove=False):
    amount = _number(g["a"])
    rate, said = _rate(g, "vat_rates")
    if amount is None:
        return None
    if rate is None:
        return Outcome(False, tr("Which VAT rate? For example: “add 22% VAT to 100”."))
    if not 0 <= rate <= 100:
        return None
    if remove:
        net = amount / (1 + rate / 100)
        text = tr("{gross} with {rate}% VAT included: {net} before VAT, VAT {vat}.").format(
            gross=money(amount), rate=num(rate), net=money(net), vat=money(amount - net))
        value = round(net, 2)
    else:
        gross = amount * (1 + rate / 100)
        text = tr("{net} + {rate}% VAT ({vat}) = {gross}.").format(
            net=money(amount), rate=num(rate), vat=money(gross - amount), gross=money(gross))
        value = round(gross, 2)
    if not said:
        text += " " + tr("I used the standard VAT rate here, {rate}%: tell me if you need another one.").format(
            rate=num(rate))
    return Outcome(True, text, {"value": value, "kind": "money"})


def _discount(g, q, now, live):
    amount, rate = _number(g["a"]), _number(g.get("r"))
    if amount is None or rate is None or not 0 <= rate <= 100:
        return None
    final = amount * (1 - rate / 100)
    return Outcome(True, tr("{price} with a {rate}% discount: {final} (you save {saved}).").format(
        price=money(amount), rate=num(rate), final=money(final), saved=money(amount - final)),
        {"value": round(final, 2), "kind": "money"})


def _shares(total: float, people: int):
    """(each, how many pay one cent more, that amount): the cents add up."""
    cents = int(round(total * 100))
    each, extra = divmod(cents, people)
    return each / 100, extra, (each + 1) / 100


def _split_text(total: float, people: int, amount: float | None = None) -> str:
    each, extra, more = _shares(total, people)
    if amount is None:
        text = tr("Split between {n}: {each} each.").format(n=people, each=money(each))
    else:
        text = tr("{amount} split between {n}: {each} each.").format(amount=money(amount), n=people,
                                                                    each=money(each))
    if extra:
        text += " " + ntr("{k} person pays {more} so that the cents add up.",
                          "{k} people pay {more} so that the cents add up.", extra).format(k=extra, more=money(more))
    return text


def _tip(g, q, now, live):
    amount = _number(g["a"])
    rate, said = _rate(g, "tip_rates")
    people = int(g["n"]) if g.get("n") else 1
    if amount is None or rate is None or not 0 <= rate <= 100 or not 1 <= people <= 1000:
        return None
    tip = amount * rate / 100
    text = tr("A {rate}% tip on {amount} is {tip}: {total} in total.").format(
        rate=num(rate), amount=money(amount), tip=money(tip), total=money(amount + tip))
    if not said:
        text += " " + tr("({rate}% is the usual tip here.)").format(rate=num(rate))
    if people > 1:
        text += " " + _split_text(amount + tip, people)
    return Outcome(True, text, {"value": round(amount + tip, 2), "kind": "money"})


def _split(g, q, now, live):
    amount, people = _number(g["a"]), int(g["n"])
    if amount is None or not 2 <= people <= 1000:
        return None
    return Outcome(True, _split_text(amount, people, amount),
                   {"value": _shares(amount, people)[0], "kind": "money"})


def _percent_of(g, q, now, live):
    part, whole = _number(g["x"]), _number(g["y"])
    if part is None or not whole:
        return None
    return Outcome(True, tr("{part} is {percent}% of {whole}.").format(
        part=num(part), percent=num(round(part / whole * 100, 4)), whole=num(whole)),
        {"value": part / whole * 100, "kind": "math"})


def _percent_change(g, q, now, live):
    old, new = _number(g["x"]), _number(g["y"])
    if old is None or new is None or old == 0:
        return None
    change = (new - old) / abs(old) * 100
    shown = ("+" if change > 0 else "") + num(round(change, 4))
    return Outcome(True, tr("From {old} to {new}: {change}%.").format(old=num(old), new=num(new), change=shown),
                   {"value": change, "kind": "math"})


def _percent_move(g, q, now, live, down=False):
    value, rate = _number(g["x"]), _number(g.get("r"))
    if value is None or rate is None:
        return None
    result = value * (1 - rate / 100) if down else value * (1 + rate / 100)
    line = tr("{value} decreased by {rate}%: {result}.") if down else tr("{value} increased by {rate}%: {result}.")
    return Outcome(True, line.format(value=num(value), rate=num(rate), result=num(round(result, 10))),
                   {"value": result, "kind": "math"})


# ================================================================ units
def _data_size(g, q, now, live):
    value = _number(g["a"])
    source, target = _DATA_UNITS.get(g["du1"]), _DATA_UNITS.get(g["du2"])
    if value is None or not source or not target or source == target:
        return None
    result = value * _DATA_FACTORS[source] / _DATA_FACTORS[target]
    text = "%s %s = %s %s." % (num(value), source, num(float("%.6g" % result)), target)
    if source in _BINARY_TWIN and target in _BINARY_TWIN:
        b1, b2 = _BINARY_TWIN[source], _BINARY_TWIN[target]
        binary = value * _DATA_FACTORS[b1] / _DATA_FACTORS[b2]
        text = tr("{line} Counted in powers of 1000, as disk makers do. In powers of 1024, as many programs "
                  "count: {value} {b1} = {result} {b2}.").format(
            line=text, value=num(value), b1=b1, result=num(float("%.6g" % binary)), b2=b2)
    return Outcome(True, text, {"value": result, "kind": "unit"})


def _volume(symbol: str) -> float:
    return next(factor for family, s, factor in A._UNITS if s == symbol and family == "volume")


def _kitchen_convention() -> str:
    return tr("US cup of {cup} ml, tablespoon {tbsp} ml, teaspoon {tsp} ml").format(
        cup=num(round(_volume("cup") * 1e6, 1)), tbsp=num(round(_volume("tbsp") * 1e6, 1)),
        tsp=num(round(_volume("tsp") * 1e6, 1)))


def _cooking(g, q, now, live):
    amount = _number(g["a"])
    measure = _KITCHEN.get(g["vu"])
    ingredient = _W["ingredients"][_INGREDIENTS[g["ing"]]]
    if amount is None or amount <= 0 or not measure:
        return None
    per_measure = ingredient["grams_per_cup"] * _volume(measure) / _volume("cup")
    to_grams = re.match(r"^%s (?:%s) " % (re.escape(g["a"]), _alternation(_W["gram_words"])), q) is None
    if to_grams:
        grams = amount * per_measure
        text = tr("{amount} {measure} of {ingredient} ≈ {grams} g.").format(
            amount=num(amount), measure=g["vu"], ingredient=g["ing"], grams=num(round(grams)))
        value = round(grams)
    else:
        measures = amount / per_measure
        text = tr("{grams} g of {ingredient} ≈ {amount} {measure}.").format(
            grams=num(amount), ingredient=g["ing"], amount=num(round(measures, 2)), measure=g["vu"])
        value = round(measures, 2)
    text += " " + tr("Convention: {convention}; {grams} g of {ingredient} in a level cup.").format(
        convention=_kitchen_convention(), grams=num(ingredient["grams_per_cup"]), ingredient=g["ing"])
    return Outcome(True, text, {"value": value, "kind": "unit"})


# ================================================================ physics
def _physics_units():
    return physics.unit_table(_vocabulary()["units"], {k: [_fold(w) for w in v]
                                                       for k, v in _PHYS["units"].items()})


def _constant_answer(q: str):
    if re.search(r"\d", q):
        return None
    rest = _CONSTANT_LEAD.sub("", q, count=1)
    for key, patterns in _CONSTANTS.items():
        for rx in patterns:
            m = rx.search(rest)
            if m and m.start() <= 4 and len(rest) - m.end() <= 12:
                symbol, value, unit, exact = physics.CONSTANTS[key]
                note = tr("exact, by definition of the SI") if exact else physics.SOURCE
                return Outcome(True, tr("{symbol} = {value} {unit} ({note}).").format(
                    symbol=symbol, value=sig(value, 10), unit=unit, note=note),
                    {"value": value, "kind": "physics"})
    return None


def _physics(q: str):
    text = _units_text(q)
    found = physics.quantities(text, _physics_units(), _number_token)
    if not found:
        return _constant_answer(q)
    for kind, patterns in _FORMULAS.items():
        if not any(rx.search(text) for rx in patterns):
            continue
        result = physics.solve(kind, found)
        if result is not None:
            return _physics_outcome(result)
    return None


def _number_token(token: str):
    return A.parse_number(token, decimal_mark())


def _physics_outcome(r: physics.Result) -> Outcome:
    shown = []
    for name, value in r.inputs:
        if isinstance(value, physics.Quantity):
            shown.append("%s = %s" % (name, value.said))
        else:
            symbol, number, unit, _exact = physics.CONSTANTS[value]
            shown.append("%s = %s %s" % (symbol, sig(number, 10), unit))
    exact = float("%.4g" % r.value) == r.value
    result = "%s %s %s %s" % (r.symbol, "=" if exact else "≈", sig(r.value), r.unit)
    if r.unit == "m/s":
        result += " (%s km/h)" % sig(r.value * 3.6)
    elif r.unit == "s" and r.value >= 120:
        result += " (%s min)" % sig(r.value / 60)
    text = tr("{formula}, with {values}: {result}.").format(formula=r.formula, values=", ".join(shown),
                                                            result=result)
    if r.note == "no_air":
        text += " " + tr("Without air resistance.")
    if any(not isinstance(v, physics.Quantity) for _n, v in r.inputs):
        text += " " + tr("Constants: {source}.").format(source=physics.SOURCE)
    return Outcome(True, text, {"value": r.value, "kind": "physics", "unit": r.unit})


# ================================================================ algebra
def _expression(text: str) -> str:
    """Operator words as signs («x squared plus 1» -> «x ^2 + 1»)."""
    return A._math_text(text, _vocabulary()).strip()


def _tree(text: str):
    try:
        return symbolic.parse(_expression(text), decimal_mark(), _W["symbolic_words"], _W["symbolic_stop"])
    except symbolic.Unreadable:
        return None


def _symbolic(kind: str, g, q, now, live):
    request = _symbolic_request(kind, g, q)
    if request is None:
        return None
    if not live:
        return CLAIM if symbolic.available() else None
    return _run_request(request)


def _symbolic_request(kind: str, g, q):
    op = kind.replace("symbolic_", "")
    var = g.get("v") or g.get("v2")
    if op == "solve":
        parts = [p for p in _SPLIT.split(g["e"]) if p.strip()]
        trees = [_tree(p) for p in parts]
        if not trees or any(t is None for t in trees) or not any(symbolic.has_equation(t) for t in trees):
            return None
        if not set().union(*(symbolic.symbols(t) for t in trees)):
            return None
        return {"op": "solve", "trees": trees, "vars": [var] if var else [], "said": g["e"]}
    tree = _tree(g["e"])
    if tree is None or symbolic.has_equation(tree):
        return None
    request = {"op": op, "trees": [tree], "said": g["e"]}
    if op in ("simplify", "expand", "factor") and not symbolic.symbols(tree):
        return None
    if op in ("diff", "integrate", "limit", "sum"):
        names = symbolic.symbols(tree)
        if not var and len(names) != 1 and "x" not in names:
            return None
        request["var"] = var or ("x" if "x" in names else next(iter(names)))
    if op == "diff":
        request["order"] = _W["symbolic_order"].get((g.get("order") or "").strip(), 1)
    for key in ("lo", "hi"):
        if g.get(key):
            bound = _tree(g[key])
            if bound is None:
                return None
            request["low" if key == "lo" else "high"] = bound
    if op == "sum" and ("low" not in request or "high" not in request):
        return None
    if op == "limit":
        to = re.sub("^" + _MINUS, "-", g["to"])
        side = _W["symbolic_side"].get((g.get("side") or "").strip())
        if to.endswith(("+", "-")) and len(to) > 1:
            side, to = to[-1], to[:-1]
        target = _tree(to)
        if target is None:
            return None
        request.update(to=target, side=side)
    return request


def _bare_symbolic(q: str):
    """An equation or a system typed alone («2x + 3 = 7»)."""
    if "=" not in q:
        return None
    return _symbolic_request("symbolic_solve", {"e": q}, q)


def _evaluate_request(q: str):
    """sin(pi/6), e^2, ln(10): functions and constants with no variable,
    only when maths is written (a digit, an operator, a bracket) and never a
    constant alone: «e», «i» and a short reply like «and so?» are words of
    a conversation (in Italian the first two are words too)."""
    if not _MATH_SIGN.search(q):
        return None
    tree = _tree(q)
    if tree is None or tree[0] == "const" or symbolic.symbols(tree) or symbolic.has_equation(tree):
        return None
    flat = str(tree)
    if "'fn'" not in flat and "'const'" not in flat:
        return None
    return {"op": "evaluate", "trees": [tree], "said": q}


def _symbolic_failure(kind: str) -> str:
    return {
        "missing": tr("I can't do algebra on this computer: the python3-sympy package is missing."),
        "timeout": tr("That calculation takes too long: I stopped it."),
        "no_closed_form": tr("I can't find an exact result for that."),
        "too_long": tr("The exact result is too long to read here."),
    }.get(kind, tr("I can't work that out exactly."))


def _with_mark(text: str) -> str:
    """A decimal result written with the decimal mark of the language."""
    return re.sub(r"(?<=\d)\.(?=\d)", decimal_mark(), text) if decimal_mark() == "," else text


def _value_text(value: dict) -> str:
    exact, approx = _with_mark(value["exact"]), value.get("approx")
    return exact if not approx else "%s ≈ %s" % (exact, _with_mark(approx))


def _solutions_text(answer: dict) -> str:
    rows = []
    for row in answer["solutions"]:
        rows.append(", ".join("%s = %s" % (name, _value_text(v)) for name, v in sorted(row.items())))
    return tr(" or ").join(rows)


def _symbolic_text(request: dict, answer: dict) -> str:
    said, op = request["said"], request["op"]
    if op == "solve":
        names = ", ".join(answer.get("vars") or [])
        if answer["result"] == "identity":
            return tr("It holds for every value of {var}.").format(var=names)
        steps = []
        for kind, value in answer.get("steps") or []:
            value = _with_mark(value)
            steps.append({"zero": tr("Everything on one side: {expr} = 0"),
                          "factor": tr("Factored: {expr} = 0"),
                          "discriminant": tr("Discriminant: Δ = {expr}")}.get(kind, "{expr}").format(expr=value))
        if answer["result"] == "none":
            end = tr("No solution.")
        else:
            end = tr("Solution: {solutions}.").format(solutions=_solutions_text(answer))
            if answer.get("complex"):
                end += " " + tr("(Some solutions are complex numbers.)")
        return "\n".join(steps + [end])
    if answer.get("result") == "sides":
        return tr("The limit doesn't exist: from the left it is {left}, from the right {right}.").format(
            left=_with_mark(answer["left"]), right=_with_mark(answer["right"]))
    result = _value_text({"exact": answer["result"], "approx": answer.get("approx")})
    var = request.get("var", "")
    if op == "diff":
        order = request.get("order", 1)
        line = tr("The derivative of {expr} with respect to {var} is {result}.") if order == 1 else \
            tr("The derivative of order {n} of {expr} with respect to {var} is {result}.")
        return line.format(expr=said, var=var, result=result, n=order)
    if op == "integrate":
        if "low" in request:
            return tr("The integral of {expr} from {low} to {high} is {result}.").format(
                expr=said, low=_tree_text(request["low"]), high=_tree_text(request["high"]), result=result)
        return tr("The integral of {expr} with respect to {var} is {result} + C.").format(
            expr=said, var=var, result=result)
    if op == "limit":
        return tr("The limit of {expr} as {var} tends to {to} is {result}.").format(
            expr=said, var=var, to=_tree_text(request["to"]), result=result)
    if op == "sum":
        return tr("The sum of {expr} for {var} from {low} to {high} is {result}.").format(
            expr=said, var=var, low=_tree_text(request["low"]), high=_tree_text(request["high"]), result=result)
    return "%s = %s" % (said, result)


def _tree_text(tree) -> str:
    """A bound as it reads: a number, ∞, -∞, π."""
    if tree[0] == "num":
        return _with_mark(tree[1])
    if tree[0] == "const":
        return {"oo": "∞", "pi": "π", "E": "e", "I": "i"}[tree[1]]
    if tree[0] == "neg":
        return "-" + _tree_text(tree[1])
    return "…"


# ================================================================ more units, roots, loans
def _units_question(g, q, now, live):
    """«how many cups is 1.5 liters», «how many seconds are in a day»:
    the conversion asked the other way round («1.5 liters in cups»)."""
    candidate = "%s %s in %s" % (g.get("a") or "1", g["src"].strip(), g["dst"].strip())
    found = _general(candidate, now)[1]
    if found is None or found.kind != "unit":
        return None
    return _general_outcome(candidate, now, live)


def _length_unit(word: str):
    """(symbol, metres) of «cm», «metres»...; ("cm", 0.01) when none is said."""
    family, symbol, factor = _vocabulary()["units"].get(_fold(word or "cm"), (None, "cm", 0.01))
    return (symbol, factor) if family == "length" else None


def _feet_inches(g, q, now, live):
    feet, inches = _number(g["ft"]), _number(g.get("inch") or "0")
    unit = _length_unit(g.get("to"))
    if feet is None or inches is None or not 0 <= inches < 12 or unit is None:
        return None
    metres = (feet * 12 + inches) * 0.0254
    symbol, factor = unit
    return Outcome(True, tr("{feet} ft {inches} in = {value} {unit} (1 ft = 12 in, 1 in = 2.54 cm).").format(
        feet=num(feet), inches=num(inches), value=num(round(metres / factor, 2)), unit=symbol),
        {"value": metres / factor, "kind": "unit"})


def _to_feet_inches(g, q, now, live):
    value, unit = _number(g["a"]), _length_unit(g["from"])
    if value is None or value <= 0 or unit is None:
        return None
    feet, inches = divmod(round(value * unit[1] / 0.0254, 1), 12)
    return Outcome(True, tr("{value} {unit} = {feet} ft {inches} in (1 ft = 12 in, 1 in = 2.54 cm).").format(
        value=num(value), unit=unit[0], feet=num(int(feet)), inches=num(round(inches, 1))),
        {"value": "%d ft %s in" % (feet, num(round(inches, 1))), "kind": "unit"})


def _factorial(g, q, now, live):
    n = int(g["n"])
    if n > 1000:
        return None
    value = math.factorial(n)
    shown = num(value) if n <= MAX_EXACT_FACTORIAL else sig(float(value), 6) if n <= 170 else \
        "%s × 10^%d" % (num(int(str(value)[:6]) / 1e5), len(str(value)) - 1)
    text = tr("{n}! = {value}").format(n=n, value=shown)
    if n > MAX_EXACT_FACTORIAL:
        text += " " + ntr("({digits} digit)", "({digits} digits)", len(str(value))).format(digits=len(str(value)))
    text += " " + tr("(n! = 1 × 2 × … × n).")
    return Outcome(True, text, {"value": value if n <= MAX_EXACT_FACTORIAL else str(value), "kind": "math"})


def _root(g, q, now, live):
    order = g.get("k") or g.get("k2") or "∛"
    k = _W["root_orders"].get(order) or (int(re.match(r"\d+", order).group()) if order[:1].isdigit() else None)
    x = _number(g["x"])
    if not k or k < 2 or x is None or (x < 0 and k % 2 == 0):
        return None
    value = math.copysign(abs(x) ** (1 / k), x)
    whole = round(value)
    exact = whole ** k == x
    result = num(whole) if exact else num(float("%.12g" % value))
    symbol = {2: "√", 3: "∛"}.get(k, "%d√" % k)
    return Outcome(True, "%s%s %s %s" % (symbol, num(x), "=" if exact else "≈", result),
                   {"value": whole if exact else value, "kind": "math"})


# ================================================================ whole numbers, fractions
MAX_FACTOR = 10 ** 12                 # trial division up to 10^6: a few milliseconds


def _whole(token):
    """A whole number of a question, None when it is not one (or too big)."""
    value = _number(token)
    if value is None or value != int(value) or abs(value) > MAX_FACTOR:
        return None
    return int(value)


def _gcd_lcm(g, q, now, live, lcm=False):
    a, b = _whole(g.get("x")), _whole(g.get("y"))
    if not a or not b:
        return None
    if lcm:
        value = abs(a * b) // math.gcd(a, b)
        return Outcome(True, tr("The least common multiple of {a} and {b} is {value}.").format(
            a=num(a), b=num(b), value=num(value)), {"value": value, "kind": "math"})
    value = math.gcd(a, b)
    return Outcome(True, tr("The greatest common divisor of {a} and {b} is {value}.").format(
        a=num(a), b=num(b), value=num(value)), {"value": value, "kind": "math"})


def factors(n: int) -> list:
    """The prime factors of n (2 <= n <= MAX_FACTOR), smallest first."""
    out, d = [], 2
    while d * d <= n:
        while n % d == 0:
            out.append(d)
            n //= d
        d += 1 if d == 2 else 2
    return out + ([n] if n > 1 else [])


def _prime(g, q, now, live):
    n = _whole(g.get("x"))
    if n is None or n < 0:
        return None
    if n < 2:
        return Outcome(True, tr("No: {n} is not a prime number.").format(n=num(n)), {"value": False, "kind": "math"})
    found = factors(n)
    if len(found) == 1:
        return Outcome(True, tr("Yes: {n} is a prime number.").format(n=num(n)), {"value": True, "kind": "math"})
    return Outcome(True, tr("No: {n} is not a prime number, {n} = {factors}.").format(
        n=num(n), factors=" × ".join(num(f) for f in found)), {"value": False, "kind": "math"})


def _leap_year(g, q, now, live):
    year = _whole(g.get("x"))
    if year is None or not 1 <= year <= 9999:
        return None
    leap = year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)
    line = tr("Yes: {year} is a leap year (366 days).") if leap else tr("No: {year} is not a leap year (365 days).")
    return Outcome(True, line.format(year=year), {"value": leap, "kind": "math"})


def _fraction_of(g, q, now, live):
    top, bottom, amount = _whole(g.get("x")), _whole(g.get("y")), _number(g.get("a"))
    if top is None or not bottom or amount is None:
        return None
    value = Fraction(top, bottom) * Fraction(str(amount))
    shown = num(value.numerator) if value.denominator == 1 else "%s ≈ %s" % (value, num(float("%.12g" % float(value))))
    return Outcome(True, tr("{top}/{bottom} of {amount} = {value}").format(
        top=top, bottom=bottom, amount=num(amount), value=shown), {"value": float(value), "kind": "math"})


def exact_fraction(tree):
    """The exact value of an expression tree made of numbers and + - × ÷ and
    small whole powers, as a Fraction; None for anything else (a function,
    a constant, a variable, a division by zero)."""
    kind = tree[0] if isinstance(tree, list) and tree else None
    if kind == "num":
        try:
            return Fraction(str(tree[1]))
        except (ValueError, ZeroDivisionError):
            return None
    if kind == "neg":
        inner = exact_fraction(tree[1])
        return None if inner is None else -inner
    if kind not in ("add", "sub", "mul", "div", "pow") or len(tree) != 3:
        return None
    left, right = exact_fraction(tree[1]), exact_fraction(tree[2])
    if left is None or right is None:
        return None
    if kind == "add":
        return left + right
    if kind == "sub":
        return left - right
    if kind == "mul":
        return left * right
    if kind == "div":
        return left / right if right else None
    if right.denominator != 1 or abs(right) > 64 or (left == 0 and right < 0):
        return None
    return left ** int(right)


def _with_fraction(candidate: str, text: str) -> str:
    """«1/3 + 1/4 = 0.583333333333» -> «1/3 + 1/4 = 7/12 ≈ 0.583333333333»:
    a result whose decimals never end also gets its exact value («10/4 =
    2.5» stays as it is)."""
    if "/" not in candidate:
        return text
    value = exact_fraction(_tree(candidate))
    head, sep, shown = text.rpartition(" = ")
    if value is None or not sep or value.denominator > 10 ** 6:
        return text
    rest = value.denominator
    for p in (2, 5):
        while rest % p == 0:
            rest //= p
    if rest == 1:                         # 2.5, 0.125: the decimal is exact
        return text
    return "%s = %s ≈ %s" % (head, value, shown)


def _constant(key: str):
    return _MATH_CONSTANTS.get(_CONSTANT_WORDS.get(key.strip(), ""))


def _math_constant(g, q, now, live):
    found = _constant(g["c"])
    if found is None:
        return None
    symbol, value = found
    return Outcome(True, "%s ≈ %s" % (symbol, num(value, MAX_PLACES)), {"value": value, "kind": "math"})


def _rounded(g, q, now, live):
    """«the square root of 2 to four decimal places», «pi to 5 decimals»."""
    places = int(g["p"])
    expr = _strip_article(g["e"])
    said, value = _constant(expr) or (expr, A.calculate(_units_text(expr), decimal_mark()))
    if value is None:
        return None
    if places > MAX_PLACES:
        return Outcome(False, tr("I can give at most {n} decimal places.").format(n=MAX_PLACES))
    return Outcome(True, ntr("{expr} ≈ {value} (rounded to {n} decimal place).",
                             "{expr} ≈ {value} (rounded to {n} decimal places).", places).format(
        expr=said, value=num(value, places), n=places), {"value": round(value, places), "kind": "math"})


def _money_numbers(q: str):
    """(amount, yearly rate %, months) read anywhere in a question about a
    loan or savings; None when one of them is missing."""
    rate = re.search(r"(%s) ?%%" % _NUM, q)
    years, months = _FIN["years"].search(q), _FIN["months"].search(q)
    if not rate or not (years or months):
        return None
    used = [rate.span(), (years or months).span()]
    amount = None
    for m in re.finditer(_NUM, q):
        if any(a <= m.start() < b for a, b in used):
            continue
        value = _number(m.group())
        if value is not None and _FIN["thousand"].match(q[m.end():].lstrip()):
            value *= 1000
        if value is not None and (amount is None or value > amount):
            amount = value
    time = _number(years.group("t")) * 12 if years else int(months.group("t"))
    yearly = _number(rate.group(1))
    if not amount or yearly is None or not 0 <= yearly <= 100 or not time or not 1 <= time <= 1200:
        return None
    return amount, yearly, int(round(time))


def _loan(g, q, now, live):
    """The monthly payment of a loan or a mortgage (French amortization)."""
    found = _money_numbers(q)
    if found is None:
        return None
    amount, yearly, months = found
    i = yearly / 100 / 12
    payment = amount / months if i == 0 else amount * i / (1 - (1 + i) ** -months)
    total = payment * months
    text = tr("Monthly payment: {payment} for {n} months (a loan of {amount} at {rate}% a year). In total you "
              "repay {total}, of which {interest} is interest.").format(
        payment=money(payment), n=months, amount=money(amount), rate=num(yearly), total=money(total),
        interest=money(total - amount))
    text += "\n" + tr("Formula (French amortization, fixed rate): payment = P·i / (1 − (1 + i)^−n), with P the "
                      "amount, i the yearly rate / 12 and n the months.")
    return Outcome(True, text, {"value": round(payment, 2), "kind": "money"})


def _interest(g, q, now, live):
    """What a sum becomes at a yearly rate: compound (yearly, or monthly when
    said), simple, or both when the question does not say."""
    found = _money_numbers(q)
    if found is None:
        return None
    amount, yearly, months = found
    years, r = months / 12, yearly / 100
    simple, compound = bool(_FIN["simple"].search(q)), bool(_FIN["compound"].search(q))
    lines, values = [], []
    if compound or not simple:
        if _FIN["monthly"].search(q):
            final = amount * (1 + r / 12) ** months
            line = tr("Compound interest, added every month: {final} ({gain} of interest). Formula: "
                      "M = C·(1 + r/12)^(12·t).")
        else:
            final = amount * (1 + r) ** years
            line = tr("Compound interest, added every year: {final} ({gain} of interest). Formula: M = C·(1 + r)^t.")
        lines.append(line.format(final=money(final), gain=money(final - amount)))
        values.append(final)
    if simple or not compound:
        final = amount * (1 + r * years)
        lines.append(tr("Simple interest: {final} ({gain} of interest). Formula: M = C·(1 + r·t).").format(
            final=money(final), gain=money(final - amount)))
        values.append(final)
    head = tr("{amount} at {rate}% a year for {time}:").format(
        amount=money(amount), rate=num(yearly), time=_span(months // 12, "years") if months % 12 == 0
        else _span(months, "months"))
    return Outcome(True, "\n".join([head] + lines), {"value": round(values[0], 2), "kind": "money"})


# ================================================================ everything else
def _general(q: str, now: float):
    """search/answers.py: arithmetic, units, days until, weekday of."""
    text = _units_text(q)
    for candidate in (text, numwords.digits_in(text, _NUMBER_WORDS, loose=True)):
        found = A.answer(candidate, now=now, decimal=decimal_mark(), day_first=_day_first())
        if found is not None:
            return candidate, found
    return text, None


def _today_question(q: str, found) -> bool:
    """«what day is today?»: current_time says the time too."""
    if found.kind != "date":
        return False
    today = [w for w, n in _vocabulary()["days"].items() if n == 0]
    return any(A.fold(q).endswith(" " + w) for w in today)


def _general_outcome(q: str, now: float, live: bool):
    candidate, found = _general(q, now)
    if found is None or _today_question(q, found):
        return None
    if not live:
        return CLAIM
    text = found.text
    if found.kind == "math":
        text = _with_fraction(candidate, text)
    elif found.kind == "date":
        text = _date_sentence(candidate, now) or text
    elif found.kind == "unit" and any(" %s" % s in found.text for s in _US_KITCHEN):
        text += " (%s)" % _kitchen_convention()
    return Outcome(True, text, {"value": found.value, "kind": found.kind})


_AS_WRITTEN = frozenset(("to_digits",))      # read before number words become digits
_HANDLERS = {
    "password": _password, "coin": _coin, "dice": _dice, "random_number": _random_number,
    "currency": _currency, "to_roman": _to_roman, "from_roman": _from_roman, "to_words": _to_words,
    "to_digits": _to_digits, "time_convert": _time_convert, "time_difference": _time_difference,
    "age": _age, "between": _between, "offset_today": _offset_today, "offset_date": _offset_date,
    "vat_add": _vat, "vat_remove": lambda g, q, n, l: _vat(g, q, n, l, remove=True),
    "discount": _discount, "tip": _tip, "split": _split, "percent_of": _percent_of,
    "percent_change": _percent_change, "percent_up": _percent_move,
    "percent_down": lambda g, q, n, l: _percent_move(g, q, n, l, down=True),
    "data_size": _data_size, "cooking": _cooking, "units_question": _units_question,
    "feet_inches": _feet_inches, "to_feet_inches": _to_feet_inches, "factorial": _factorial, "root": _root,
    "rounded": _rounded, "constant": _math_constant, "loan": _loan, "interest": _interest,
    "gcd": _gcd_lcm, "lcm": lambda g, q, n, l: _gcd_lcm(g, q, n, l, lcm=True), "prime": _prime,
    "leap_year": _leap_year, "fraction_of": _fraction_of,
}


_SPOKEN = _W["spoken"]
_POWERS = re.compile(r"(?<=\S) (%s)\b" % _alternation(_SPOKEN["powers"]))
_FRACTION_WORDS = re.compile(r"\b(\d{1,4}|%s) (%s)\b" % (_SPOKEN["one"], _alternation(_SPOKEN["denominators"])))
_BOUNDS = re.compile(_SPOKEN["bounds"])
_TIME_PHRASE = re.compile(_SPOKEN["time_phrase"], re.IGNORECASE)
MAX_SECOND_TRY_WORDS = 14


@functools.lru_cache(maxsize=1)
def _words() -> frozenset:
    from ..sources.lookup import pattern_words
    rows = [p for rows in _W["patterns"].values() if isinstance(rows, list) for p in rows]
    return (pattern_words(rows + [_W["ask"]["lead"], _W["pre"]] + list(_W["symbolic_words"]) + _SPOKEN["words"])
            | frozenset(_SPOKEN["never_corrected"]))


def second_try(question: str) -> str:
    """The question as it may have been meant, when it was not computable as
    it came: without the fillers of speech, its misspelled words corrected
    (those of compute.json), powers and fractions said in words written in
    signs («x squared» -> «x^2», «three quarters» -> «3/4», in Italian too)."""
    from ..sources.lookup import correct, tidy
    t = clean(correct(_words(), _fold(tidy(question)).lower()))
    t = _POWERS.sub(lambda m: _SPOKEN["powers"][m.group(1)], t)
    t = _BOUNDS.sub(lambda m: "%s %s" % (m.group(1), _SPOKEN["bound_values"][m.group(2)]), t)
    return _FRACTION_WORDS.sub(lambda m: "%s/%d" % (m.group(1) if m.group(1).isdigit() else "1",
                                                    _SPOKEN["denominators"][m.group(2)]), t)


def solve(question: str, now: float | None = None, live: bool = True, again: bool = True) -> Outcome | None:
    """The answer to a computable question, None when it is not one.
    live=False: only decide (nothing random is drawn, nothing is fetched,
    SymPy is not started): CLAIM for those. again: read once more with
    second_try() when it is not computable as it came."""
    now = NOW() if now is None else now
    q = clean(question)
    if not q or _BARE_NUMBER.fullmatch(q):
        return None                           # «50%» alone is not a question
    as_written = clean(question, words=False)
    for kind, patterns in _patterns().items():
        handler = _HANDLERS.get(kind)
        symbolic_kind = kind.startswith("symbolic_")
        if handler is None and not symbolic_kind:
            continue
        for rx in patterns:
            m = rx.match(as_written if kind in _AS_WRITTEN else q)
            if not m:
                continue
            groups = _groups(m)
            got = _symbolic(kind, groups, q, now, live) if symbolic_kind else handler(groups, q, now, live)
            if got is not None:
                return got
    general = _general_outcome(q, now, live)
    if general is not None:
        return general
    found = _physics(q)
    if found is not None:
        return found
    for request in (_bare_symbolic(q), _evaluate_request(q)):
        if request is not None:
            if not live:
                return CLAIM if symbolic.available() else None
            return _run_request(request)
    # "the 15th at 10" answers "when?": a time, never maths read again
    if again and len(q.split()) <= MAX_SECOND_TRY_WORDS and not _TIME_PHRASE.search(question):
        meant = second_try(question)
        if meant != q:
            return solve(meant, now, live, again=False)
    return None


def _run_request(request: dict) -> Outcome:
    try:
        answer = symbolic.run(request)
    except symbolic.Failed as e:
        return Outcome(False, _symbolic_failure(e.kind))
    return Outcome(True, _symbolic_text(request, answer), {"kind": "algebra", "value": answer.get("result")})


def needs_network(question: str) -> bool:
    """The answer would be fetched online (a currency): the search panel,
    which never goes online, hands such a question to ZETA's window."""
    q = clean(question)
    return any(rx.match(q) for rx in _patterns()["currency"])


def understand(t: str):
    """("compute", {"question": ...}) when the sentence is clearly
    computable; None otherwise. `t` as understanding.py gives it
    (lowercase, no accents)."""
    try:
        found = solve(t, live=False)
    except Exception:  # noqa: BLE001 - an odd sentence must never stop the other rules
        return None
    if found is None:
        return None
    return ("compute", {"question": question_of(FACTORIAL_SIGN.sub(" factorial", t))})


def takes(args) -> bool:
    """The model chose «compute»: only for a question code can work out
    («how old is Elon Musk now?» is not one; the model answers it)."""
    return understand(str(args.get("question") or "")) is not None


@capabilities("compute", "The exact result worked out by code, never guessed: arithmetic (15 times 23, "
                         "square root of 144), percentages, VAT, discounts, tips and splitting a bill, unit "
                         "conversions (length, weight, volume, area, speed, temperature, data sizes, cups and "
                         "spoons in grams), dates (days until or between dates, a date plus N days, age, "
                         "weekday), the time in another city at a given hour, numbers in words or roman "
                         "numerals, a coin, dice, a random number, a new password, currencies (ECB daily "
                         "rates), school physics with units, equations, derivatives, integrals and limits.",
              {"question": "the calculation, conversion or date, as the user said it"}, ["question"],
              risk="read", takes=takes)
def compute(args):
    question = str(args.get("question") or "")
    try:
        found = solve(question) if question.strip() else None
    except Exception:  # noqa: BLE001 - a question must never become a traceback
        found = None
    if found is None:
        return Outcome(False, tr("I can't work that out exactly. Try writing it with numbers, "
                                 "for example “15 times 23”."))
    return found
