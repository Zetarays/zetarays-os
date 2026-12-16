#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for usr/lib/zeta/intelligence/timeparse.py: understanding when.

A table of phrases in Italian and English against a fixed "now" (Monday 7
December 2026, 14:00): the moment understood, or what is asked back. Plus
the pieces around it: the text left for the reminder, durations, repeats,
the words of the confirmation sentence. The phrases are data
(tools/tests/data/timeparse.json): this file has no word of another language.

    python3 tools/tests/test_timeparse.py
"""
import json
import os
import sys
from datetime import date, datetime

HERE = os.path.dirname(os.path.abspath(__file__))
CHROOT = os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot")
sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))
os.environ.setdefault("ZETA_I18N_DATA", os.path.join(CHROOT, "usr", "share", "zeta", "i18n-data"))
for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES"):
    os.environ.pop(name, None)
os.environ["LANG"] = "C"                      # the sentences below are checked in English

from intelligence import timeparse as T  # noqa: E402
from i18n import speaking  # noqa: E402

passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
    else:
        failed += 1
        print("FAIL", name, detail)


with open(os.path.join(HERE, "data", "timeparse.json"), encoding="utf-8") as f:
    DATA = json.load(f)
SAY = DATA["samples"]
NOW = datetime(*DATA["now"])                  # Monday 7 December 2026, 14:00
LATE = datetime(*DATA["late"])
EARLY = datetime(*DATA["early"])
MOMENTS = {"late": LATE, "early": EARLY}

# the phrases, in both languages, are data: tools/tests/data/timeparse.json
TABLE = DATA["cases"]


def moment(text):
    return datetime.strptime(text, "%Y-%m-%d %H:%M:%S" if text.count(":") == 2 else "%Y-%m-%d %H:%M")


languages = {"it": 0, "en": 0}
for phrase, expect, opt, language in TABLE:
    now = MOMENTS.get(opt.get("now"), NOW)
    r = T.parse(phrase, now, lenient=opt.get("lenient", False), prefer_morning=opt.get("morning", False),
                earlier=opt.get("earlier", ""))
    name = "%r%s" % (phrase, " (after %r)" % opt["earlier"] if opt.get("earlier") else "")
    if expect.startswith("?"):
        check(name, r.problem == expect[1:] and r.when is None and not r.ok,
              "got %s %s, wanted %s" % (r.problem or "no problem", r.when, expect))
        if expect[1:] != "none":
            check(name + " question", bool(r.question), "no question to ask back")
    else:
        check(name, r.ok and r.when == moment(expect), "got %s %s, wanted %s" % (r.when, r.problem, expect))
        check(name + " spoken", bool(r.spoken), "nothing to say")
    for key in ("rest", "repeat", "question", "spoken"):
        if key in opt:
            check("%s %s" % (name, key), getattr(r, key) == opt[key],
                  "got %r, wanted %r" % (getattr(r, key), opt[key]))
    if "repeat" not in opt and not expect.startswith("?"):
        check(name + " no repeat", r.repeat == "", r.repeat)
    if language:
        languages[language] += 1

check("the table has at least 60 phrases", len(TABLE) >= 60, str(len(TABLE)))
check("both languages are covered", languages["it"] >= 40 and languages["en"] >= 40, str(languages))

# --- same input, same answer; "now" is never read from the clock --------------------
a = T.parse(SAY["tomorrow at 17"], NOW)
b = T.parse(SAY["tomorrow at 17"], NOW)
check("pure", a == b)
check("another now, another answer", T.parse(SAY["tomorrow at 17"], LATE).when == datetime(2026, 12, 8, 17, 0)
      and T.parse(SAY["tomorrow at 17"], datetime(2027, 3, 1, 8, 0)).when == datetime(2027, 3, 2, 17, 0))
check("microseconds of now are dropped", T.parse(SAY["in 1 minute"], NOW.replace(microsecond=999)).when ==
      datetime(2026, 12, 7, 14, 1, 0))

# --- numeric dates: the order of day and month ----------------------------------------
check("numeric dates are day first by default", T.date_order() == "dm", T.date_order())
os.environ["LC_TIME"] = "en_US.UTF-8"
check("en_US dates are month first", T.date_order() == "md", T.date_order())
check("en_US: on 2/3 is February 3", T.parse("on 2/3 at 9am", NOW).when == datetime(2027, 2, 3, 9, 0),
      str(T.parse("on 2/3 at 9am", NOW).when))
check("en_US: a day-first lead word keeps day first",
      T.parse(SAY["the 3/2 at 9"], NOW).when == datetime(2027, 2, 3, 9, 0), str(T.parse(SAY["the 3/2 at 9"], NOW).when))
with speaking("it"):
    check("en_US but answering in Italian: day first", T.date_order() == "dm", T.date_order())
os.environ["LC_TIME"] = "en_GB.UTF-8"
check("en_GB dates are day first", T.date_order() == "dm", T.date_order())
os.environ.pop("LC_TIME")

# --- what the result carries --------------------------------------------------------
r = T.parse(SAY["to call Marco tomorrow at 17"], NOW)
check("matched words", r.matched == SAY["tomorrow at 17"], r.matched)
check("day", r.day == date(2026, 12, 8) and r.named_day == date(2026, 12, 8))
check("timed", r.timed and r.hm == (17, 0) and r.certain)
r = T.parse(SAY["at 5"], NOW)
check("bare hour is uncertain", r.hm == (5, 0) and not r.certain and r.named_day is None)
r = T.parse(SAY["tomorrow"], NOW)
check("a day alone keeps the day", r.day == date(2026, 12, 8) and not r.timed and r.problem == T.NO_TIME)
r = T.parse(SAY["in 20 minutes"], NOW)
check("relative", r.relative and r.seconds == 1200)

# --- durations ------------------------------------------------------------------------
DURATIONS = DATA["durations"]
for phrase, seconds, rest in DURATIONS:
    got = T.duration(phrase)
    check("duration %r" % phrase, got[0] == seconds and got[1] == rest, str(got))
check("duration words", T.duration(SAY["10 minutes for the pasta"])[2] == SAY["10 minutes"])

# --- the next occurrence of a repeat ----------------------------------------------------
N = T.next_occurrence
check("daily later today", N("daily", 18, 0, NOW) == datetime(2026, 12, 7, 18, 0))
check("daily tomorrow", N("daily", 8, 0, NOW) == datetime(2026, 12, 8, 8, 0))
check("daily exactly now is tomorrow", N("daily", 14, 0, NOW) == datetime(2026, 12, 8, 14, 0))
check("weekdays skip the weekend", N("weekdays", 8, 0, datetime(2026, 12, 11, 9, 0)) == datetime(2026, 12, 14, 8, 0))
check("weekly same day later", N("weekly:0", 18, 0, NOW) == datetime(2026, 12, 7, 18, 0))
check("weekly next week", N("weekly:0", 9, 0, NOW) == datetime(2026, 12, 14, 9, 0))
check("weekly another day", N("weekly:4", 9, 0, NOW) == datetime(2026, 12, 11, 9, 0))
check("monthly this month", N("monthly:15", 9, 0, NOW) == datetime(2026, 12, 15, 9, 0))
check("monthly next year", N("monthly:5", 9, 0, NOW) == datetime(2027, 1, 5, 9, 0))
check("monthly 31 in a short month is its last day",
      N("monthly:31", 9, 0, datetime(2027, 2, 1, 0, 0)) == datetime(2027, 2, 28, 9, 0))
check("unknown repeat", N("hourly", 9, 0, NOW) is None)

# --- words -------------------------------------------------------------------------------
check("describe today", T.describe(datetime(2026, 12, 7, 17, 0), NOW) == "today at 17:00")
check("describe tomorrow", T.describe(datetime(2026, 12, 8, 9, 5), NOW) == "tomorrow at 09:05")
check("describe a date", T.describe(datetime(2026, 12, 14, 9, 0), NOW) == "Monday, December 14 at 09:00")
check("describe next year", T.describe(datetime(2027, 1, 3, 9, 0), NOW) == "Sunday, January 3, 2027 at 09:00")
check("describe repeat", T.describe(datetime(2026, 12, 8, 8, 0), NOW, "weekdays") == "Monday to Friday at 08:00")
check("durations in words", [T.describe_duration(s) for s in (45, 60, 600, 5400, 3600, 90000, 0)] ==
      ["45 seconds", "1 minute", "10 minutes", "1 hour and 30 minutes", "1 hour", "1 day and 1 hour",
       "0 seconds"], str([T.describe_duration(s) for s in (45, 60, 600, 5400, 3600, 90000, 0)]))

# --- normalize keeps the way back to the original text -----------------------------------
spaced = SAY["spaced monday at five"]
norm, index = T.normalize(spaced)
check("normalize", norm == SAY["normalized monday at five"], repr(norm))
check("normalize index", spaced[index[0]:index[5] + 1] == SAY["monday"])

# --- no Italian in the code: every word comes from the data file -----------------------
with open(os.path.join(CHROOT, "usr", "lib", "zeta", "intelligence", "timeparse.py"), encoding="utf-8") as f:
    source = f.read()
check("no Italian words in timeparse.py", not any(w in source for w in DATA["words_not_in_code"]))

print("test_timeparse: %d passed, %d failed" % (passed, failed))
if failed:
    sys.exit(1)
print("OK")
