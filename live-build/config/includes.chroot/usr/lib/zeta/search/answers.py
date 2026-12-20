# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS search: answers at a glance (pure logic, no GTK: tested in
tools/tests/test_search_answers.py).

The search panel shows an answer as its first row when the typed text is

  arithmetic     12*45   (3+4)^2   15% of 80   80 + 15%   square root of 144
  a conversion   5 miles in km   72 kg to lb   100 f in c   1 gb in mb
                 (length, weight, temperature, data sizes, speed, volume,
                 area; currency is not here: it would need the network)
  a date         days until christmas   what day is 3 march
                 what day is tomorrow   days until 25/12

answer() returns an Answer (the text of the row and the value Enter
copies) or None; None is the normal case, for everything that is not one
of the above.

Arithmetic is read by a small parser written here: numbers, + - * / ^,
parentheses, percent and the square root. Nothing is ever given to eval()
and no name is ever looked up. A division by zero, the root of a negative
number, an exponent that would give a number of more than 300 digits and
anything that is not a finite number give no answer. Text that looks like
a date (2026-12-07, 7/12/2026) is not arithmetic.

Numbers: a comma is a decimal comma ("3,5") unless it groups thousands in
a language that writes decimals with a point ("1,000"), and the other way
round for the point; `decimal` is the decimal mark of the user's language
and is also used to write the result. Data sizes are powers of 1024, like
the size filter of the search.

English words are here; the words of other languages are language data
(/usr/share/zeta/i18n-data/search-answers.json).
"""
from __future__ import annotations

import datetime as _dt
import math
import re
import time
from dataclasses import dataclass

from i18n import ntr, tr
from text import fold as _fold

MAX_CHARS = 120
MAX_TOKENS = 60
MAX_DIGITS = 300                 # of a power; beyond this it is refused
EXACT_DIGITS = 36                # integers longer than this are shown rounded


@dataclass(frozen=True)
class Answer:
    kind: str                    # "math", "unit" or "date"
    text: str                    # the row: "12*45 = 540"
    value: str                   # what Enter copies: "540"


_ENGLISH = {
    "operators": {
        "+": ["plus"],
        "-": ["minus"],
        "*": ["times", "multiplied by"],
        "/": ["divided by"],
        "^": ["to the power of", "raised to"],
        "^2": ["squared"],
        "^3": ["cubed"],
        "%": ["percent", "per cent"],
        "of": ["of"],
        "sqrt": ["square root of", "square root", "sqrt of", "sqrt", "root of"],
    },
    "connectors": ["in", "to", "into", "as", "="],
    "units": {
        "mm": ["millimeter", "millimeters", "millimetre", "millimetres"],
        "cm": ["centimeter", "centimeters", "centimetre", "centimetres"],
        "m": ["meter", "meters", "metre", "metres"],
        "km": ["kilometer", "kilometers", "kilometre", "kilometres"],
        "in": ["inch", "inches"],
        "ft": ["foot", "feet"],
        "yd": ["yard", "yards"],
        "mi": ["mile", "miles"],
        "nmi": ["nautical mile", "nautical miles"],
        "mg": ["milligram", "milligrams"],
        "g": ["gram", "grams"],
        "kg": ["kilogram", "kilograms", "kilo", "kilos"],
        "t": ["tonne", "tonnes", "ton", "tons"],
        "oz": ["ounce", "ounces"],
        "lb": ["lbs", "pound", "pounds"],
        "st": ["stone", "stones"],
        "B": ["byte", "bytes"],
        "KB": ["kilobyte", "kilobytes", "kib"],
        "MB": ["megabyte", "megabytes", "mib"],
        "GB": ["gigabyte", "gigabytes", "gib"],
        "TB": ["terabyte", "terabytes", "tib"],
        "m/s": ["meters per second", "metres per second", "meter per second", "metre per second"],
        "km/h": ["kmh", "kph", "kilometers per hour", "kilometres per hour"],
        "mph": ["miles per hour"],
        "kn": ["kt", "knot", "knots"],
        "°C": ["c", "celsius", "centigrade", "degrees celsius", "degrees centigrade"],
        "°F": ["f", "fahrenheit", "degrees fahrenheit"],
        "K": ["kelvin"],
        "s": ["sec", "secs", "second", "seconds"],
        "min": ["mins", "minute", "minutes"],
        "h": ["hr", "hrs", "hour", "hours"],
        "d": ["day", "days"],
        "wk": ["week", "weeks"],
        "ml": ["milliliter", "milliliters", "millilitre", "millilitres"],
        "cl": ["centiliter", "centiliters", "centilitre", "centilitres"],
        "dl": ["deciliter", "deciliters", "decilitre", "decilitres"],
        "l": ["liter", "liters", "litre", "litres", "lt"],
        "cm³": ["cc", "cubic centimeter", "cubic centimeters", "cubic centimetre", "cubic centimetres"],
        "m³": ["cubic meter", "cubic meters", "cubic metre", "cubic metres"],
        "tsp": ["teaspoon", "teaspoons"],
        "tbsp": ["tbs", "tablespoon", "tablespoons"],
        "cup": ["cups"],
        "fl oz": ["fluid ounce", "fluid ounces"],
        "pt": ["pint", "pints"],
        "qt": ["quart", "quarts"],
        "gal": ["gallon", "gallons", "us gallon", "us gallons"],
        "imp gal": ["imperial gallon", "imperial gallons", "uk gallon", "uk gallons"],
        "mm²": ["sq mm", "square millimeter", "square millimeters", "square millimetre", "square millimetres"],
        "cm²": ["sq cm", "square centimeter", "square centimeters", "square centimetre", "square centimetres"],
        "m²": ["sq m", "square meter", "square meters", "square metre", "square metres"],
        "km²": ["sq km", "square kilometer", "square kilometers", "square kilometre", "square kilometres"],
        "ha": ["hectare", "hectares"],
        "in²": ["sq in", "square inch", "square inches"],
        "ft²": ["sq ft", "square foot", "square feet"],
        "yd²": ["sq yd", "square yard", "square yards"],
        "ac": ["acre", "acres"],
        "mi²": ["sq mi", "square mile", "square miles"],
    },
    "days_until": [
        r"^(?:how many )?days (?:are )?(?:left )?(?:until|till|til|to|before) (.+)$",
        r"^how long (?:until|till|to) (.+)$",
    ],
    "weekday_of": [r"^what day (?:of the week )?(?:is|will be) (?:it )?(?:on )?(.+)$"],
    "weekday_was": [r"^what day (?:of the week )?was (?:it )?(?:on )?(.+)$"],
    "days": {"0": ["today"], "1": ["tomorrow"], "-1": ["yesterday"], "2": ["the day after tomorrow"]},
    "months": [["january"], ["february"], ["march"], ["april"], ["may"], ["june"], ["july"],
               ["august"], ["september"], ["october"], ["november"], ["december"]],
    "events": {
        "12-25": ["christmas", "christmas day", "xmas"],
        "12-24": ["christmas eve"],
        "1-1": ["new year", "new year's day", "new years day", "new year's", "new years"],
        "12-31": ["new year's eve", "new years eve"],
        "2-14": ["valentine's day", "valentines day"],
        "10-31": ["halloween"],
        "easter": ["easter", "easter sunday"],
        "easter+1": ["easter monday"],
    },
}

# (family, symbol, how many of the family's base unit)
_UNITS = (
    ("length", "mm", 0.001), ("length", "cm", 0.01), ("length", "m", 1), ("length", "km", 1000),
    ("length", "in", 0.0254), ("length", "ft", 0.3048), ("length", "yd", 0.9144),
    ("length", "mi", 1609.344), ("length", "nmi", 1852),
    ("weight", "mg", 0.000001), ("weight", "g", 0.001), ("weight", "kg", 1), ("weight", "t", 1000),
    ("weight", "oz", 0.028349523125), ("weight", "lb", 0.45359237), ("weight", "st", 6.35029318),
    ("data", "B", 1), ("data", "KB", 1024), ("data", "MB", 1024 ** 2), ("data", "GB", 1024 ** 3),
    ("data", "TB", 1024 ** 4),
    ("speed", "m/s", 1), ("speed", "km/h", 1 / 3.6), ("speed", "mph", 0.44704),
    ("speed", "kn", 1852 / 3600),
    ("temperature", "°C", None), ("temperature", "°F", None), ("temperature", "K", None),
    ("time", "s", 1), ("time", "min", 60), ("time", "h", 3600), ("time", "d", 86400), ("time", "wk", 604800),
    # volume in cubic meters; cup, spoons, pints, quarts and gallons are the US
    # customary ones, «imp gal» the imperial gallon
    ("volume", "ml", 1e-6), ("volume", "cl", 1e-5), ("volume", "dl", 1e-4), ("volume", "l", 1e-3),
    ("volume", "cm³", 1e-6), ("volume", "m³", 1), ("volume", "tsp", 4.92892159375e-6),
    ("volume", "tbsp", 1.478676478125e-5), ("volume", "cup", 2.365882365e-4),
    ("volume", "fl oz", 2.95735295625e-5), ("volume", "pt", 4.73176473e-4),
    ("volume", "qt", 9.46352946e-4), ("volume", "gal", 3.785411784e-3), ("volume", "imp gal", 4.54609e-3),
    ("area", "mm²", 1e-6), ("area", "cm²", 1e-4), ("area", "m²", 1), ("area", "ha", 1e4),
    ("area", "km²", 1e6), ("area", "in²", 0.00064516), ("area", "ft²", 0.09290304),
    ("area", "yd²", 0.83612736), ("area", "ac", 4046.8564224), ("area", "mi²", 2589988.110336),
)

_NUMBER = r"(?:\d[\d.,]*\d|\d|[.,]\d+)"
_TOKEN = re.compile(r"\s*(%s|sqrt|of|[-+*/^()%%])" % _NUMBER)
_DATE_LIKE = re.compile(r"^\s*\d{1,4}([-/.])\d{1,2}\1\d{1,4}\s*$")
_GROUPED = r"^\d{1,3}(?:%s\d{3})+$"
_cache = {}


class _Bad(Exception):
    """Not something to answer."""


def fold(text: str) -> str:
    """Lower case, no accents, one kind of apostrophe, single spaces."""
    return " ".join(_fold(text).split())


def _language_data():
    try:
        from i18n_data import load
        return load("search-answers")
    except (ImportError, OSError, ValueError):
        return {}


def _vocabulary(language):
    cache_key = id(language) if language is not None else None
    if cache_key in _cache:
        return _cache[cache_key]
    if language is None:
        language = _language_data()
    language = language or {}

    def merged(name):
        out = {}
        for source in (_ENGLISH, language):
            for key, words in (source.get(name) or {}).items():
                out.setdefault(key, [])
                out[key] += [fold(w) for w in words]
        return out

    def patterns(name):
        out = []
        for source in (_ENGLISH, language):
            for p in source.get(name) or ():
                try:
                    out.append(re.compile(p))
                except re.error:
                    pass                          # a bad pattern in the data: skipped
        return out

    # operator words, longest first, as one expression
    words = {}
    for symbol, names in merged("operators").items():
        for n in names:
            words.setdefault(n, symbol)
    operator_rx = None
    if words:
        operator_rx = re.compile(r"(?<![\w'])(%s)(?![\w])" % "|".join(
            re.escape(w) for w in sorted(words, key=len, reverse=True)))

    units = {}                                    # name -> (family, symbol, factor)
    names = merged("units")
    for family, symbol, factor in _UNITS:
        for n in [fold(symbol)] + names.get(symbol, []):
            units.setdefault(n, (family, symbol, factor))
    months = {}
    for source in (_ENGLISH, language):
        for i, group in enumerate((source.get("months") or [])[:12]):
            for w in group:
                months.setdefault(fold(w), i + 1)
    events, days = {}, {}
    for key, group in merged("events").items():
        for w in group:
            events.setdefault(w, key)
    for key, group in merged("days").items():
        try:
            for w in group:
                days.setdefault(w, int(key))
        except ValueError:
            pass
    vocabulary = {
        "operator_words": words, "operator_rx": operator_rx, "units": units,
        "connectors": {fold(w) for s in (_ENGLISH, language) for w in s.get("connectors") or ()},
        "months": months, "events": events, "days": days,
        "days_until": patterns("days_until"), "weekday_of": patterns("weekday_of"),
        "weekday_was": patterns("weekday_was"),
    }
    _cache[cache_key] = vocabulary
    return vocabulary


def warm():
    """Loads the language data and compiles the patterns now (the search
    panel calls this once when it starts, not at the first keystroke)."""
    _vocabulary(None)


# ------------------------------------------------------------------ numbers
def parse_number(token: str, decimal: str = "."):
    """The int or float written as token, or None. A single comma or point
    is the decimal mark unless it groups thousands for this language."""
    if not token or not re.fullmatch(_NUMBER, token):
        return None
    other = "," if decimal == "." else "."
    points, commas = token.count("."), token.count(",")
    if points and commas:
        last = max(token.rfind("."), token.rfind(","))
        mark = token[last]
        group = "," if mark == "." else "."
        whole, _sep, fraction = token.rpartition(mark)
        if mark in fraction or group in fraction or not re.match(_GROUPED % re.escape(group), whole):
            return None
        return float(whole.replace(group, "") + "." + fraction)
    if points + commas == 0:
        if len(token) > 1 and token.startswith("0"):
            return None                           # 007, 0039: a code, not a number
        return int(token)
    mark = "." if points else ","
    if points + commas > 1 or mark == other:
        if re.match(_GROUPED % re.escape(mark), token):
            return int(token.replace(mark, ""))   # 1,000,000 or (decimal comma) 1.000
        if points + commas > 1:
            return None
    whole, _sep, fraction = token.partition(mark)
    if not fraction:
        return None
    return float((whole or "0") + "." + fraction)


def format_number(x, decimal: str = ".") -> str:
    """A result as people write it: no float noise, no trailing zeros, the
    decimal mark of the language."""
    if isinstance(x, float) and x == int(x) and abs(x) < 1e15:
        x = int(x)
    if isinstance(x, int):
        s = str(x)
        if len(s.lstrip("-")) > EXACT_DIGITS:
            s = "%.6g" % float(x)
    else:
        s = "%.12g" % x
        if "e" in s:
            s = ("%.12f" % x).rstrip("0") if 1e-9 <= abs(x) < 1 else "%.6g" % x
    return s.replace(".", decimal) if decimal != "." else s


# ------------------------------------------------------------------ arithmetic
def _finite(x):
    if isinstance(x, complex) or (isinstance(x, float) and (math.isnan(x) or math.isinf(x))):
        raise _Bad()
    return x


def _divide(a, b):
    if b == 0:
        raise _Bad()
    if isinstance(a, int) and isinstance(b, int) and a % b == 0:
        return a // b
    return a / b


def _power(a, b):
    try:
        if isinstance(a, int) and isinstance(b, int) and b >= 0:
            if abs(a) > 1 and b * math.log10(abs(a)) > MAX_DIGITS:
                raise _Bad()
            return a ** b
        if a not in (0, 1, -1) and abs(b) * abs(math.log10(abs(a))) > MAX_DIGITS:
            raise _Bad()
        return _finite(float(a) ** float(b))
    except (OverflowError, ZeroDivisionError, ValueError):
        raise _Bad() from None


def _root(a):
    if a < 0:
        raise _Bad()
    if isinstance(a, int):
        r = math.isqrt(a)
        if r * r == a:
            return r
    return math.sqrt(a)


class _Parser:
    """expression := term (('+' | '-') term)*
    term       := factor (('*' | '/') factor)*
    factor     := ('-' | '+') factor | power
    power      := postfix ('^' factor)?
    postfix    := atom ('%' ('of' factor)?)?
    atom       := number | '(' expression ')' | 'sqrt' power
    A value is (number, percent): "15%" stays a percentage until it is
    used, so "80 + 15%" is 92 and "200 * 15%" is 30."""

    def __init__(self, tokens, decimal):
        self.tokens = tokens
        self.at = 0
        self.decimal = decimal
        self.operations = 0
        self.depth = 0

    def peek(self):
        return self.tokens[self.at] if self.at < len(self.tokens) else None

    def take(self, token=None):
        t = self.peek()
        if t is None or (token is not None and t != token):
            raise _Bad()
        self.at += 1
        return t

    @staticmethod
    def plain(value):
        number, percent = value
        return _divide(number, 100) if percent else number

    def expression(self):
        number = self.plain(self.term())
        while self.peek() in ("+", "-"):
            op = self.take()
            right, percent = self.term()
            if percent:
                right = _divide(number * right, 100)      # 80 + 15%: 15% of the 80
            number = number + right if op == "+" else number - right
            self.operations += 1
        return _finite(number)

    def term(self):
        value = self.factor()
        while self.peek() in ("*", "/"):
            op = self.take()
            left, right = self.plain(value), self.plain(self.factor())
            value = (left * right if op == "*" else _divide(left, right), False)
            self.operations += 1
        return value

    def factor(self):
        if self.peek() in ("-", "+"):
            op = self.take()
            number, percent = self.factor()
            return (-number if op == "-" else number, percent)
        return self.power()

    def power(self):
        value = self.postfix()
        if self.peek() == "^":
            self.take()
            value = (_power(self.plain(value), self.plain(self.factor())), False)
            self.operations += 1
        return value

    def postfix(self):
        number = self.atom()
        if self.peek() != "%":
            return (number, False)
        self.take()
        if self.peek() == "of":
            self.take()
            self.operations += 1
            return (_divide(number * self.plain(self.factor()), 100), False)
        return (number, True)

    def atom(self):
        t = self.take()
        if t == "(":
            self.depth += 1
            if self.depth > 20:
                raise _Bad()
            number = self.expression()
            self.take(")")
            self.depth -= 1
            return number
        if t == "sqrt":
            self.operations += 1
            return _root(self.plain(self.power()))
        number = parse_number(t, self.decimal)
        if number is None:
            raise _Bad()
        return number


def _math_text(text: str, voc) -> str:
    """The typed text with the operator words and signs as + - * / ^ %."""
    for sign, plain in (("²", "^2"), ("³", "^3"), ("√", " sqrt "), ("×", "*"), ("·", "*"),
                        ("÷", "/"), ("−", "-"), ("–", "-"), ("**", "^"), ("⁄", "/")):
        text = text.replace(sign, plain)
    text = fold(text)
    if voc["operator_rx"] is not None:
        text = voc["operator_rx"].sub(lambda m: " %s " % voc["operator_words"][m.group(1)], text)
    # 3x4, 3 x 4: a multiplication only between numbers or parentheses
    return re.sub(r"(?<=[\d)])\s*x\s*(?=[\d(.,])", "*", text)


def calculate(text: str, decimal: str = ".", language=None):
    """The number an arithmetic text gives, or None when it is not
    arithmetic or has no finite result."""
    if not text or len(text) > MAX_CHARS or _DATE_LIKE.match(text):
        return None
    text = _math_text(text, _vocabulary(language)).strip().rstrip("=").strip()
    if not text or not text[0] in "0123456789.,(-+s":
        return None
    tokens, at = [], 0
    while at < len(text):
        m = _TOKEN.match(text, at)
        if not m:
            return None
        tokens.append(m.group(1))
        at = m.end()
        if len(tokens) > MAX_TOKENS:
            return None
    parser = _Parser(tokens, decimal)
    try:
        number = parser.expression()
        if parser.peek() is not None or not parser.operations:
            return None
    except (_Bad, RecursionError, OverflowError):
        return None
    return number


def _math(text, voc, decimal, language):
    number = calculate(text, decimal, language)
    if number is None:
        return None
    result = format_number(number, decimal)
    return Answer("math", "%s = %s" % (text.strip().rstrip("=").strip(), result), result)


# ------------------------------------------------------------------ conversions
def _to_kelvin(value, symbol):
    return {"°C": value + 273.15, "°F": (value - 32) * 5 / 9 + 273.15, "K": value}[symbol]


def _from_kelvin(value, symbol):
    return {"°C": value - 273.15, "°F": (value - 273.15) * 9 / 5 + 32, "K": value}[symbol]


def convert(value, source: str, target: str):
    """value in the unit `source` as the unit `target` (symbols of _UNITS),
    None when they do not measure the same thing."""
    by_symbol = {symbol: (family, factor) for family, symbol, factor in _UNITS}
    if source not in by_symbol or target not in by_symbol or source == target:
        return None
    (family, factor), (family2, factor2) = by_symbol[source], by_symbol[target]
    if family != family2:
        return None
    if family == "temperature":
        return _from_kelvin(_to_kelvin(value, source), target)
    return value * factor / factor2


def _units(text, voc, decimal):
    m = re.match(r"^([-+]?%s)\s*(.+)$" % _NUMBER, fold(text))
    if not m:
        return None
    sign = -1 if m.group(1).startswith("-") else 1
    value = parse_number(m.group(1).lstrip("+-"), decimal)
    words = m.group(2).split()
    if value is None or len(words) < 3 or len(words) > 12:
        return None
    for i in range(1, len(words) - 1):
        if words[i] not in voc["connectors"]:
            continue
        source = voc["units"].get(" ".join(words[:i]))
        target = voc["units"].get(" ".join(words[i + 1:]))
        if not source or not target:
            continue
        result = convert(sign * value, source[1], target[1])
        if result is None:
            continue
        result = float("%.6g" % result) + 0.0             # six digits; no "-0"
        shown = "%s %s" % (format_number(result, decimal), target[1])
        return Answer("unit", "%s %s = %s" % (format_number(sign * value, decimal), source[1], shown),
                      shown)
    return None


# ------------------------------------------------------------------ dates
def easter(year: int) -> _dt.date:
    """Easter Sunday of the Gregorian calendar."""
    a, b, c = year % 19, year // 100, year % 100
    d, e = b // 4, b % 4
    g = (8 * b + 13) // 25
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    m = (32 + 2 * e + 2 * i - h - k) % 7
    n = (a + 11 * h + 22 * m) // 451
    month, day = divmod(h + m - 7 * n + 114, 31)
    return _dt.date(year, month, day + 1)


def _safe_date(year, month, day):
    try:
        return _dt.date(year, month, day)
    except (ValueError, OverflowError):
        return None


def _occurrence(make, today, past):
    """The date make(year) gives, for the year that puts it closest to
    today on the wanted side: today or later, or (past) today or earlier."""
    order = (0, -1, -2, -3, -4, -8) if past else (0, 1, 2, 3, 4, 8)
    for delta in order:
        day = make(today.year + delta)
        if day is not None and (day <= today if past else day >= today):
            return day
    return None


def parse_day(expr: str, today: _dt.date, voc, past: bool = False, day_first: bool = True):
    """The day a few words name ("3 march", "march 3 2027", "25/12",
    "christmas", "tomorrow"), or None. Without a year it is the next such
    day (the last one when past is true). A numeric date is read day first
    or month first as the user's language writes it (day_first), and the
    other way round when that gives no date ("25/12" is never a month 25)."""
    expr = fold(expr).strip(" ?!.,")
    for article in ("the ", "on "):
        if expr.startswith(article):
            expr = expr[len(article):]
    if not expr:
        return None
    if expr in voc["days"]:
        return today + _dt.timedelta(days=voc["days"][expr])
    year = None
    m = re.match(r"^(.+?),?\s+((?:19|20)\d\d)$", expr)
    name = m.group(1).strip() if m else expr
    if m:
        year = int(m.group(2))
    key = voc["events"].get(name)
    if key:
        def make(y, key=key):
            if key.startswith("easter"):
                return easter(y) + _dt.timedelta(days=int(key[6:] or 0))
            mm, dd = (int(x) for x in key.split("-"))
            return _safe_date(y, mm, dd)
        return make(year) if year else _occurrence(make, today, past)
    m = re.match(r"^(\d{4})-(\d{1,2})-(\d{1,2})$", expr)
    if m:
        return _safe_date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    day = month = None
    m = re.match(r"^(\d{1,2})\s*/\s*(\d{1,2})(?:\s*/\s*(\d{4}))?$", expr)
    if m:
        a, b = int(m.group(1)), int(m.group(2))
        year = int(m.group(3)) if m.group(3) else None
        for day, month in ((a, b), (b, a)) if day_first else ((b, a), (a, b)):
            if 1 <= month <= 12 and _safe_date(year or 2028, month, day):
                break
        else:
            return None
    else:
        words = name.replace(",", " ").split()
        if len(words) != 2:
            return None
        for a, b in (words, words[::-1]):
            number = re.match(r"^(\d{1,2})(?:st|nd|rd|th|°)?$", a)
            if number and b in voc["months"]:
                day, month = int(number.group(1)), voc["months"][b]
                break
    if day is None or not 1 <= month <= 12:
        return None
    if year:
        return _safe_date(year, month, day)
    return _occurrence(lambda y: _safe_date(y, month, day), today, past)


def date_text(day: _dt.date) -> str:
    """"Friday 25 December 2026", with the names of the user's language
    (the C library's: the search panel runs in the user's locale)."""
    return "%s %d %s %d" % (day.strftime("%A"), day.day, day.strftime("%B"), day.year)


def _dates(text, voc, today, day_first=True):
    plain = fold(text).strip(" ?!.")
    for rx in voc["days_until"]:
        m = rx.match(plain)
        day = parse_day(m.group(1), today, voc, day_first=day_first) if m else None
        if day is None:
            continue
        n = (day - today).days
        if n > 0:
            line = ntr("{n} day to {date}", "{n} days to {date}", n)
        elif n == 0:
            line = tr("That is today: {date}")
        else:
            line = ntr("{n} day since {date}", "{n} days since {date}", -n)
        return Answer("date", line.format(n=abs(n), date=date_text(day)), str(abs(n)))
    for name, past in (("weekday_was", True), ("weekday_of", False)):
        for rx in voc[name]:
            m = rx.match(plain)
            day = parse_day(m.group(1), today, voc, past, day_first) if m else None
            if day is not None:
                line = date_text(day)
                line = line[:1].upper() + line[1:]
                return Answer("date", line, line)
    return None


# ------------------------------------------------------------------ entry
def answer(text: str, now: float | None = None, language=None, decimal: str = ".",
           day_first: bool = True):
    """The Answer for the typed text, or None. `language`: the language
    data (default: search-answers.json); pass {} for English only.
    `decimal`: "." or ",", the decimal mark of the user's language.
    `day_first`: whether that language writes 25/12 (true) or 12/25."""
    text = (text or "").strip()
    if len(text) < 2 or len(text) > MAX_CHARS:
        return None
    decimal = "," if decimal == "," else "."
    voc = _vocabulary(language)
    try:
        found = _math(text, voc, decimal, language) or _units(text, voc, decimal)
        if found is None and not text[0].isdigit():
            today = _dt.date.fromtimestamp(time.time() if now is None else now)
            found = _dates(text, voc, today, day_first)
    except (_Bad, ArithmeticError, ValueError, RecursionError):
        return None
    return found
