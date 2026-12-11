#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for usr/lib/zeta/search/answers.py: the answers the search panel
gives at a glance (arithmetic, unit conversions, dates) and, as important,
everything it must not answer: a division by zero, huge exponents, text
that only looks like arithmetic, code. The cases, English and another
language, are data (tools/tests/data/search-answers.json); the other
language's words come from the shipped language data. Pure logic, no GTK.

    python3 tools/tests/test_search_answers.py
"""
import datetime
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
CHROOT = os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot")
sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))
from search import answers as A  # noqa: E402

passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
    else:
        failed += 1
        print("FAIL", name, detail)


with open(os.path.join(HERE, "data", "search-answers.json"), encoding="utf-8") as f:
    DATA = json.load(f)
with open(os.path.join(CHROOT, "usr", "share", "zeta", "i18n-data", "search-answers.json"),
          encoding="utf-8") as f:
    SHIPPED = json.load(f)
EN = {}
y, mo, d, h, mi = DATA["now"]
NOW = time.mktime((y, mo, d, h, mi, 0, 0, 0, -1))
TODAY = datetime.date(y, mo, d)

# ---- every case of the data file
answered = refused = 0
for text, decimal, want in DATA["cases"]:
    got = A.answer(text, now=NOW, language=SHIPPED, decimal=decimal)
    label = "%r (decimal %r)" % (text if len(text) < 50 else text[:47] + "...", decimal)
    if want is None:
        refused += 1
        check("no answer: " + label, got is None, got)
        continue
    answered += 1
    if got is None:
        check("answer: " + label, False, "no answer")
    elif "value" in want:
        check("answer: " + label, got.value == want["value"]
              and got.text == want.get("text", got.text) and got.text.endswith(got.value), got)
    elif "days" in want:
        check("days: " + label, got.kind == "date" and got.value == str(want["days"])
              and got.text.startswith(got.value) or (want["days"] == 0 and got.value == "0"), got)
    else:
        day = datetime.date.fromisoformat(want["date"])
        check("day: " + label, got.kind == "date" and got.value == A.date_text(day) == got.text, got)
check("at least 60 answers and 40 refusals", answered >= 60 and refused >= 40, (answered, refused))

# ---- never eval(): the module has no eval, exec, compile or getattr call
with open(os.path.join(CHROOT, "usr", "lib", "zeta", "search", "answers.py"), encoding="utf-8") as f:
    import ast
    tree = ast.parse(f.read())
called = {n.func.id for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
check("no eval/exec/compile/getattr/__import__", not called & {"eval", "exec", "compile", "getattr", "__import__"},
      called)

# ---- numbers
P = A.parse_number
check("integers", P("42") == 42 and isinstance(P("42"), int) and P("0") == 0)
check("leading zeros are codes", P("007") is None and P("0039") is None)
check("decimal point and comma", P("3.5") == 3.5 and P("3,5") == 3.5 and P("3,5", ",") == 3.5 and P("3.5", ",") == 3.5)
check("thousands by language", P("1,000") == 1000 and P("1.000") == 1.0 and P("1.000", ",") == 1000
      and P("1,000", ",") == 1.0)
check("both marks", P("1.234,56") == 1234.56 and P("1,234.56") == 1234.56 and P("1.234,56", ",") == 1234.56)
check("several groups", P("1,000,000") == 1000000 and P("1.000.000") == 1000000 and P("1.000.000", ",") == 1000000)
check("bad grouping", P("1,00,000") is None and P("1.2.3") is None and P("1,2.3,4") is None and P("12,34.5") is None)
check("leading mark", P(".5") == 0.5 and P(",5", ",") == 0.5)
check("not numbers", P("") is None and P("abc") is None and P("5.") is None and P("1e5") is None)
F = A.format_number
check("format integers", F(540) == "540" and F(12.0) == "12" and F(-3) == "-3")
check("format float noise", F(0.1 + 0.2) == "0.3" and F(2.5, ",") == "2,5" and F(1 / 3) == "0.333333333333")
check("format small and large", F(0.00001234) == "0.00001234" and F(1.5e20) == "1.5e+20" and F(10 ** 40) == "1e+40")
check("format exact big integer", F(2 ** 100) == str(2 ** 100))

# ---- arithmetic pieces
C = A.calculate
check("precedence", C("2+3*4") == 14 and C("2*3+4") == 10 and C("2^3^2") == 512 and C("-2^2") == -4)
check("integers stay exact", C("7*6") == 42 and isinstance(C("7*6"), int) and isinstance(C("6/3"), int)
      and isinstance(C("7/2"), float))
check("nested parentheses", C("((1+2)*(3+4))") == 21)
check("too many parentheses", C("(" * 25 + "1" + ")" * 25 + "+1") is None)
check("percent of", C("15% of 80") == 12 and C("80 + 15%") == 92 and C("80 - 15%") == 68 and C("200 * 15%") == 30)
check("division by zero", C("1/0") is None and C("1/(1-1)") is None and C("5 % of 0") == 0)
check("huge exponents refused", C("9^9^9") is None and C("2^5000") is None and C("10^-400") is None
      and C("1.0001^10000000") is None and C("99999^99999") is None)
check("large but fine", C("2^64") == 2 ** 64 and C("10^300") == 10 ** 300)
check("overflow in a product", A.answer("10^300 * 10^300", now=NOW, language=EN) is None)
check("date-like text", C("2026-12-07") is None and C("7/12/2026") is None and C("1.2.2026") is None
      and C("2026-12") == 2014)
check("too long", C("1+" * 70 + "1") is None and C("1" * 200) is None)
check("empty", C("") is None and C(None) is None and A.answer("", now=NOW) is None and A.answer(None) is None)
t0 = time.perf_counter()
for text in ("9^9^9^9^9", "2^2^2^2^2^2", "(" * 60, "9" * 100 + "^" + "9" * 100, "sqrt " * 30 + "2"):
    A.answer(text, now=NOW, language=EN)
check("hostile input is refused quickly", time.perf_counter() - t0 < 0.5, time.perf_counter() - t0)

# ---- conversions
check("convert length", abs(A.convert(1, "mi", "km") - 1.609344) < 1e-9 and A.convert(1, "km", "m") == 1000)
check("convert temperature", abs(A.convert(100, "°C", "°F") - 212) < 1e-9 and abs(A.convert(32, "°F", "K") - 273.15) < 1e-9)
check("convert data in powers of 1024", A.convert(1, "GB", "KB") == 1024 * 1024)
check("convert across families", A.convert(1, "km", "kg") is None and A.convert(1, "km", "km") is None
      and A.convert(1, "furlong", "km") is None)
check("no currency", A.answer("5 eur in usd", now=NOW, language=SHIPPED) is None)
symbols = [s for _f, s, _x in A._UNITS]
check("every unit can be typed by its symbol", all(
    A.answer("1 %s in %s" % (s, o), now=NOW, language=EN) is not None
    for f, s, _x in A._UNITS for f2, o, _y in A._UNITS if f == f2 and s != o))
check("unit names of the language data are known units", set(SHIPPED["units"]) <= set(symbols),
      set(SHIPPED["units"]) - set(symbols))

# ---- dates
check("easter", [A.easter(yy).isoformat() for yy in (2024, 2025, 2026, 2027, 2038)]
      == ["2024-03-31", "2025-04-20", "2026-04-05", "2027-03-28", "2038-04-25"])
voc = A._vocabulary(EN)
check("parse day: next occurrence", A.parse_day("3 march", TODAY, voc) == datetime.date(2027, 3, 3)
      and A.parse_day("25 december", TODAY, voc) == datetime.date(2026, 12, 25)
      and A.parse_day("9 december", TODAY, voc) == TODAY)
check("parse day: last occurrence", A.parse_day("3 march", TODAY, voc, past=True) == datetime.date(2026, 3, 3)
      and A.parse_day("25 december", TODAY, voc, past=True) == datetime.date(2025, 12, 25))
check("parse day: forms", A.parse_day("March 3rd, 2027", TODAY, voc) == datetime.date(2027, 3, 3)
      and A.parse_day("the 3rd march 2027", TODAY, voc) == datetime.date(2027, 3, 3)
      and A.parse_day("3/3/2027", TODAY, voc) == datetime.date(2027, 3, 3)
      and A.parse_day("2027-03-03", TODAY, voc) == datetime.date(2027, 3, 3))
check("parse day: nonsense", A.parse_day("31 april", TODAY, voc) is None and A.parse_day("13/13", TODAY, voc) is None
      and A.parse_day("soon", TODAY, voc) is None and A.parse_day("", TODAY, voc) is None)
check("numeric dates: day first or month first, as the language writes them",
      A.parse_day("3/4", TODAY, voc) == datetime.date(2027, 4, 3)
      and A.parse_day("3/4", TODAY, voc, day_first=False) == datetime.date(2027, 3, 4)
      and A.parse_day("25/12", TODAY, voc, day_first=False) == datetime.date(2026, 12, 25)
      and A.parse_day("12/25", TODAY, voc) == datetime.date(2026, 12, 25)
      and A.parse_day("12/25/2027", TODAY, voc, day_first=False) == datetime.date(2027, 12, 25)
      and A.parse_day("31/2", TODAY, voc) is None)
check("month first reaches the answer", A.answer("days until 12/25", now=NOW, language=EN,
                                                 day_first=False).value == "16")
check("date text", A.date_text(datetime.date(2026, 12, 25)) == "Friday 25 December 2026")
one = A.answer("days until tomorrow", now=NOW, language=EN)
check("singular", one is not None and one.text.startswith("1 day to "), one)

# ---- language data
check("English needs no data", A.answer("15% of 80", now=NOW, language=EN).value == "12"
      and A.answer("5 miles in km", now=NOW, language=EN).value == "8.04672 km"
      and A.answer("days until christmas", now=NOW, language=EN).value == "16")
other = [c for c in DATA["cases"] if c[2] and A.answer(c[0], now=NOW, language=EN) is None]
check("the other language comes from the data", len(other) >= 25, len(other))
check("a broken pattern in the data is skipped", A.answer(
    "days until christmas", now=NOW, language={"days_until": ["^(unclosed"], "days": {"x": ["soon"]}}).value == "16")
check("default language data", A.answer(DATA["cases"][1][0], now=NOW).value == DATA["cases"][1][2]["value"])
A.warm()

print("%d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
