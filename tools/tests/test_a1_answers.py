#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for exact answers (agent/cap_answers.py, 5.1): the question
words are stripped, search/answers.py computes the result, a date is said
in words, and a sentence with no exact answer is not taken.

The clock is fixed (Monday 14 December 2026, noon). What the person says
in Italian is data (tools/tests/data/a1_answers.json).

    python3 tools/tests/test_a1_answers.py
"""
import datetime
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
CHROOT = os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot")
sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))
os.environ.setdefault("ZETA_I18N_DATA", os.path.join(CHROOT, "usr", "share", "zeta", "i18n-data"))
TMP = os.path.realpath(tempfile.mkdtemp(prefix="zeta-a1-answers-test-"))
os.environ["HOME"] = TMP
for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LC_TIME"):
    os.environ.pop(name, None)
os.environ["LANG"] = "C"

from i18n import speaking  # noqa: E402
from intelligence.agent import capabilities as C  # noqa: E402,F401
from intelligence.agent import cap_answers as A  # noqa: E402

with open(os.path.join(HERE, "data", "a1_answers.json"), encoding="utf-8") as f:
    DATA = json.load(f)
NOON = datetime.datetime(2026, 12, 14, 12, 0).timestamp()
A.NOW = lambda: NOON
passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
    else:
        failed += 1
        print("FAIL", name, detail)


# question words stripped
for said, question in DATA["question_of"]:
    check("question of %r" % said, A.question_of(said) == question, A.question_of(said))

# the answers, in English (the system language of the test)
for question, text in DATA["answers_en"]:
    es = A.exact_answer({"question": question})
    check("answer %r" % question, es.ok and es.message == text, es.message)

# in Italian the decimal mark is a comma: «3,5 per 2» is 7
with speaking("it"):
    for question, value in DATA["answers_it"]:
        es = A.exact_answer({"question": question})
        check("answer (it) %r" % question, es.ok and es.data.get("value") == value, str(es))

# no exact answer: not ours, and the capability says so
for said in DATA["none"]:
    check("not understood: %r" % said, A.understand(said) is None, str(A.understand(said)))
es = A.exact_answer({"question": "what is love"})
check("no answer: a failure, never a guess", not es.ok and "15 times 23" in es.message, es.message)

# dates in words
check("date words", A.date_words(datetime.date(2026, 12, 25)) == "Friday 25 December 2026",
      A.date_words(datetime.date(2026, 12, 25)))
es = A.exact_answer({"question": "how many days until christmas"})
check("days until Christmas", es.message == "11 days left until Friday 25 December 2026." and es.data["value"] == "11",
      es.message)
es = A.exact_answer({"question": "days until 14/12"})
check("that's today", es.message == "That's today: Monday 14 December 2026.", es.message)
es = A.exact_answer({"question": "what day is tomorrow"})
check("tomorrow", es.message == "Tuesday 15 December 2026.", es.message)

# day first or month first, from the region of an English system
os.environ["LANG"] = "en_US.UTF-8"
check("en_US: month first", A._settings() == (".", False), str(A._settings()))
os.environ["LANG"] = "en_GB.UTF-8"
check("en_GB: day first", A._settings() == (".", True), str(A._settings()))
os.environ["LANG"] = "C"

print("OK a1 answers: %d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
