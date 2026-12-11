#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for usr/lib/zeta/search/natural.py: questions in plain words
("pdfs from yesterday", "large documents") become the filters of query.py,
and everything that is not such a question stays plain text. The phrases,
English and another language, are data (tools/tests/data/search-natural.json)
and the other language's words come from the shipped language data. Pure
logic, no GTK.

    python3 tools/tests/test_search_natural.py
"""
import datetime
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
CHROOT = os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot")
sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))
from search import natural as N  # noqa: E402
from search import query as Q  # noqa: E402

passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
    else:
        failed += 1
        print("FAIL", name, detail)


with open(os.path.join(HERE, "data", "search-natural.json"), encoding="utf-8") as f:
    DATA = json.load(f)
with open(os.path.join(CHROOT, "usr", "share", "zeta", "i18n-data", "search-filters.json"),
          encoding="utf-8") as f:
    SHIPPED = json.load(f)
EN = {}                                   # English words only
y, mo, d, h, mi = DATA["now"]
NOW = time.mktime((y, mo, d, h, mi, 0, 0, 0, -1))


def day(text):
    if text is None:
        return None
    yy, mm, dd = (int(x) for x in text.split("-"))
    return Q.day_start(yy, mm, dd)


def expected(e):
    return Q.Query(text=e["text"], kinds=frozenset(e["kinds"]), exts=frozenset(e["exts"]),
                   after=day(e["after"]), before=day(e["before"]),
                   min_size=e["min_size"], max_size=e["max_size"])


def show(q):
    if q is None:
        return None
    stamp = lambda t: None if t is None else datetime.date.fromtimestamp(t).isoformat()  # noqa: E731
    return (q.text, sorted(q.kinds), sorted(q.exts), stamp(q.after), stamp(q.before), q.min_size, q.max_size)


# ---- every phrase of the data file, with the shipped language data
understood = plain = 0
for phrase, want, lang in DATA["cases"]:
    got = N.interpret(phrase, now=NOW, language=SHIPPED)
    if want is None:
        plain += 1
        check("stays plain text: %r" % phrase, got is None, show(got))
    else:
        understood += 1
        check("understood: %r" % phrase, got == expected(want), (show(got), show(expected(want))))
check("at least 40 phrases", understood >= 40 and plain >= 15, (understood, plain))

# ---- English needs no language data; the other language does
for phrase, want, lang in DATA["cases"]:
    if lang == "en":
        got = N.interpret(phrase, now=NOW, language=EN)
        check("English only: %r" % phrase, got == (expected(want) if want else None), show(got))
    elif want is not None:
        check("no language data, not understood: %r" % phrase,
              N.interpret(phrase, now=NOW, language=EN) is None)

# ---- the default language data is the shipped file
first = DATA["cases"][0]
check("default language data", N.interpret(first[0], now=NOW) == expected(first[1]))
N.warm()

# ---- the user's words are never dropped
for phrase, want, lang in DATA["cases"]:
    got = N.interpret(phrase, now=NOW, language=SHIPPED)
    if got is not None and got.text:
        check("kept words are the typed ones: %r" % phrase,
              all(w.lower() in phrase.lower().split() for w in got.text.split()), got.text)
check("an understood query has filters", all(
    N.interpret(p, now=NOW, language=SHIPPED).has_filters() for p, want, _l in DATA["cases"] if want))

# ---- odd input
check("empty", N.interpret("", now=NOW, language=EN) is None and N.interpret(None, now=NOW, language=EN) is None)
check("only punctuation", N.interpret("?? !!", now=NOW, language=EN) is None)
check("very long text", N.interpret("pdf from yesterday " * 30, now=NOW, language=EN) is None)
check("filter tokens are left to query.py", N.interpret("kind:image from yesterday", now=NOW, language=EN) is None)
check("fold", N.fold("Café D’Été") == "cafe d'ete")

# ---- time arithmetic at the edges of the calendar
JAN = time.mktime((2027, 1, 1, 9, 0, 0, 0, 0, -1))          # a Friday
q = N.interpret("pdf from last month", now=JAN, language=EN)
check("last month across the year", show(q)[3:5] == ("2026-12-01", "2027-01-01"), show(q))
q = N.interpret("pdf from last week", now=JAN, language=EN)
check("last week across the year", show(q)[3:5] == ("2026-12-21", "2026-12-28"), show(q))
q = N.interpret("photos from december", now=JAN, language=EN)
check("a month not begun yet this year is last year's", show(q)[3:5] == ("2026-12-01", "2027-01-01"), show(q))
q = N.interpret("pdf from 14 months ago", now=JAN, language=EN)
check("months ago", show(q)[3:5] == ("2025-11-01", "2025-12-01"), show(q))
q = N.interpret("pdf from last year", now=JAN, language=EN)
check("last year", show(q)[3:5] == ("2026-01-01", "2027-01-01"), show(q))
LEAP = time.mktime((2028, 3, 1, 9, 0, 0, 0, 0, -1))
q = N.interpret("pdf from february 29", now=LEAP, language=EN)
check("29 February of a leap year", show(q)[3:5] == ("2028-02-29", "2028-03-01"), show(q))
check("29 February of a normal year", N.interpret("pdf from february 29", now=NOW, language=EN) is None)

# ---- the result works with the rest of the search
q = N.interpret("pdfs from yesterday", now=NOW, language=EN)
check("usable by find", "*.pdf" in Q.find_filters(q) and "-newermt" in Q.find_filters(q))
check("merges with the chips", q.merged(Q.Query(kinds=frozenset({"image"}))).kinds == {"image"})

# ---- the filters as tokens (shown under the search field)
tokens = Q.filter_tokens(q)
check("filter tokens", tokens == "type:pdf after:2026-12-08 before:2026-12-09", tokens)
check("tokens parse back", Q.parse_query(tokens, now=NOW, language=EN) == q)
big = N.interpret("large documents", now=NOW, language=EN)
check("size tokens", Q.filter_tokens(big) == "kind:document size:>=10M", Q.filter_tokens(big))
check("size tokens parse back", Q.parse_query(Q.filter_tokens(big), now=NOW, language=EN) == big)
small = Q.Query(max_size=1536, min_size=3 * 1024 ** 3, kinds=frozenset({"video", "audio"}))
check("several kinds, odd sizes", Q.filter_tokens(small) == "kind:audio kind:video size:>=3G size:<=1536",
      Q.filter_tokens(small))
check("no filters, no tokens", Q.filter_tokens(Q.Query(text="abc")) == "")
for phrase, want, _lang in DATA["cases"]:
    if want:
        e = expected(want)
        back = Q.parse_query((e.text + " " + Q.filter_tokens(e)).strip(), now=NOW, language=EN)
        check("tokens round trip: %r" % phrase, back == e, (Q.filter_tokens(e), show(back)))

# digits that are not decimal (Ethiopic, superscript) never crash the reading (review minor 4)
for phrase in ("last \u1369 days", "\u1369 days ago", "last \u00b2 weeks", "\u00b2 weeks ago",
               "last \u0663 days"):
    try:
        N.interpret(phrase, now=NOW, language=EN)
        fine = True
    except Exception as e:  # noqa: BLE001
        fine = e
    check("odd digits: %r" % phrase, fine is True, fine)

print("%d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
