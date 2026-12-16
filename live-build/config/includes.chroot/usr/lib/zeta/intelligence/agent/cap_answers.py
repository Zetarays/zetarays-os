# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA capability: exact answers for numbers and dates, without the model.

  exact_answer(question)   «how much is 15 times 23?», «convert 10 miles to
                           km», «how many days until Christmas?», «what day
                           is 3 March?»: search/answers.py computes it (the
                           same answers as the search panel), so a small
                           model never gets a sum wrong

understand() strips the question words in front («how much is», «what's»,
«convert» and their Italian twins: i18n-data/answers-ask.json) and asks
search/answers.py; when it has no answer, the sentence is not ours and goes
on to the other rules. Nothing is evaluated: answers.py has its own small
parser and never calls eval().
"""
from __future__ import annotations

import datetime as _dt
import os
import re
import time

from i18n import language, ntr, speaking_language, tr
from i18n_data import load

from search import answers as A
from .capabilities import Outcome, capabilities

_W = load("answers-ask")
_LEAD = re.compile(_W["lead"])
_TAIL = re.compile(_W["tail"])
_ARTICLE = re.compile(_W["article"])
_BARE_NUMBER = re.compile(r"[\d.,\s]*%?")
NOW = time.time                  # the tests put a fixed clock here


def _settings():
    """(decimal mark, day first) of the language ZETA is answering in."""
    lang = speaking_language() or language()
    decimal = "," if lang in _W["decimal_comma"] else "."
    day_first = True
    if lang == "en":
        for var in ("LC_ALL", "LC_TIME", "LANG"):
            value = os.environ.get(var, "")
            if value:
                day_first = not value.split(".")[0] in _W["month_first"]
                break
    return decimal, day_first


def question_of(t: str) -> str:
    """The sum, conversion or date of a request, without the question
    words around it («how much is 2 plus 2» -> «2 plus 2»)."""
    t = " ".join((t or "").replace("’", "'").split()).strip(" .,:;!?=")
    m = _LEAD.match(t)
    if m:
        t = t[m.end():]
    t = _TAIL.sub("", t).strip(" .,:;!?=")
    return _ARTICLE.sub("", t, count=1)


def _answer(question: str, now: float | None = None):
    decimal, day_first = _settings()
    return A.answer(question, now=NOW() if now is None else now, decimal=decimal, day_first=day_first)


def understand(t: str):
    """("exact_answer", {"question": ...}) when search/answers.py can answer
    the sentence exactly; None otherwise. `t` as understanding.py gives it
    (lowercase, no accents)."""
    q = question_of(t)
    if not q or _BARE_NUMBER.fullmatch(q):
        return None                      # «50%» alone is not a question
    try:
        found = _answer(q)
        if found is not None and found.kind == "date":
            # «what day is today?»: current_time says the time too
            today = [w for w, n in A._vocabulary(None)["days"].items() if n == 0]
            if any(A.fold(q).endswith(" " + w) for w in today):
                return None
    except Exception:  # noqa: BLE001 - an odd sentence must never stop the other rules
        return None
    return ("exact_answer", {"question": q}) if found is not None else None


# ================================================================ dates in words
def _weekday(d: _dt.date) -> str:
    return (tr("Monday"), tr("Tuesday"), tr("Wednesday"), tr("Thursday"), tr("Friday"), tr("Saturday"),
            tr("Sunday"))[d.weekday()]


def _month(d: _dt.date) -> str:
    return (tr("January"), tr("February"), tr("March"), tr("April"), tr("May"), tr("June"), tr("July"),
            tr("August"), tr("September"), tr("October"), tr("November"), tr("December"))[d.month - 1]


def date_words(d: _dt.date) -> str:
    """«Friday 25 December 2026», in the language ZETA is answering in (the
    search panel uses the C library's names; ZETA may answer in another
    language than the system's)."""
    return tr("{weekday} {day} {month} {year}").format(weekday=_weekday(d), day=d.day, month=_month(d),
                                                      year=d.year)


def _date_sentence(question: str, now: float) -> str | None:
    """The answer to a question about a day, said in words: the same rules
    as search/answers.py (its patterns and its parse_day)."""
    voc = A._vocabulary(None)
    _decimal, day_first = _settings()
    today = _dt.date.fromtimestamp(now)
    plain = A.fold(question).strip(" ?!.")
    for rx in voc["days_until"]:
        m = rx.match(plain)
        day = A.parse_day(m.group(1), today, voc, day_first=day_first) if m else None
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
            day = A.parse_day(m.group(1), today, voc, past, day_first) if m else None
            if day is not None:
                text = date_words(day)
                return text[:1].upper() + text[1:] + "."
    return None


@capabilities("exact_answer", "The exact result of a calculation (15 times 23, 15% of 80, the square "
                              "root of 144), a unit conversion (miles to km, °F to °C, GB to MB) or a date "
                              "question (days until Christmas, what day is 3 March).",
              {"question": "the calculation, conversion or date, as the user said it"}, ["question"],
              risk="read")
def exact_answer(args):
    question = question_of(str(args.get("question") or ""))
    now = NOW()
    try:
        found = _answer(question, now) if question else None
    except Exception:  # noqa: BLE001
        found = None
    if found is None:
        return Outcome(False, tr("I can't work that out exactly. Try writing it with numbers, "
                                 "for example “15 times 23”."))
    text = found.text
    if found.kind == "date":
        text = _date_sentence(question, now) or text
    return Outcome(True, text, {"value": found.value, "kind": found.kind})
