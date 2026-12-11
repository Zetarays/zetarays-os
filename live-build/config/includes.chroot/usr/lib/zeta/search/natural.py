# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS search: questions in plain words become the filters of
query.py (pure logic, no GTK, no database: tested in
tools/tests/test_search_natural.py).

    "pdfs from yesterday"        type:pdf, modified yesterday
    "photos from october"        kind:image, modified in the last October
    "large documents"            kind:document, at least 10 MB
    "videos from last week"      kind:video, Monday to Monday of last week
    "files modified today"       modified today
    "invoice pdf from last month"  the word "invoice", type:pdf, last month

interpret() returns a query.Query, or None when the text is not such a
question: then it stays plain text, exactly as typed. It is deliberately
strict, because every word could also be part of a file name:

  - a time ("yesterday", "last week", "october", "3 days ago") or a size
    ("large", "small", "huge") must be there;
  - a size needs the thing it measures right next to it (a kind, an
    extension or "files": "large documents", not "little women pdf");
  - a time needs either such a thing ("photos", "pdf", "files",
    "modified") or, when other words are left, a connector in front of it
    ("report from yesterday": yes; "yesterday beatles": no);
  - a time alone ("today") is not a question;
  - a year counts only after a connector ("pdf from 2025"), a bare
    "pdf 2025" looks for 2025 in the name.

The words that are not understood are never dropped: they stay as the text
of the query, with the small words between them ("name of the rose pdf
from yesterday" searches "name of the rose").

English words are here; the words of other languages are language data
(the "natural" section of /usr/share/zeta/i18n-data/search-filters.json).
Weeks start on Monday. A month without a year is the last one that began
(in December, "october" is two months ago; in March it is last year's).
"""
from __future__ import annotations

import datetime as _dt
import re
import time
import unicodedata

from . import query as Q

# extensions that may be typed as a bare word ("pdf from yesterday")
EXT_WORDS = frozenset(
    "pdf docx odt rtf txt md csv xls xlsx ods ppt pptx odp epub png jpg jpeg gif svg webp heic "
    "mp3 flac wav ogg mp4 mkv avi mov webm zip rar 7z iso".split())

_ENGLISH = {
    "fillers": ["of", "from", "the", "in", "on", "my", "all", "a", "an", "during", "that", "were",
                "was", "i", "have"],
    "since": ["since"],
    "generic": ["file", "files", "items", "things", "stuff", "everything"],
    "modified": ["modified", "changed", "edited", "created", "saved", "downloaded", "updated",
                 "written", "made", "taken", "received", "added"],
    "recent": ["recent", "recently", "latest", "newest"],
    "times": {
        "today": ["today"],
        "yesterday": ["yesterday"],
        "this_week": ["this week"],
        "last_week": ["last week"],
        "past_week": ["past week"],
        "this_month": ["this month"],
        "last_month": ["last month"],
        "past_month": ["past month"],
        "this_year": ["this year"],
        "last_year": ["last year"],
    },
    "last": ["last", "past"],
    "ago": ["ago"],
    "units": {"day": ["day", "days"], "week": ["week", "weeks"], "month": ["month", "months"],
              "year": ["year", "years"]},
    "months": [["january"], ["february"], ["march"], ["april"], ["may"], ["june"], ["july"],
               ["august"], ["september"], ["october"], ["november"], ["december"]],
    "sizes": {"big": ["big", "large", "heavy"], "huge": ["huge", "enormous", "giant"],
              "small": ["small", "tiny", "little", "light"]},
}

_MB = 1024 * 1024
# size words by family: at least (big, huge), at most (small)
_SIZES = {
    "document": {"big": 10 * _MB, "huge": 100 * _MB, "small": 100 * 1024},
    "image": {"big": 10 * _MB, "huge": 100 * _MB, "small": 100 * 1024},
    "audio": {"big": 50 * _MB, "huge": 500 * _MB, "small": _MB},
    "video": {"big": 1024 * _MB, "huge": 4096 * _MB, "small": 50 * _MB},
    "archive": {"big": 1024 * _MB, "huge": 4096 * _MB, "small": _MB},
    "": {"big": 100 * _MB, "huge": 1024 * _MB, "small": _MB},
}
_UNIT_DAYS = {"day": 1, "week": 7, "month": 30, "year": 365}
_STRIP = ".,;:!?()[]\"“”«»"
_ORDINAL = re.compile(r"^(\d{1,2})(?:st|nd|rd|th|°|º|\.)?$")
_YEAR = re.compile(r"^(19[7-9]\d|20\d\d)$")

_cache = {}


def fold(text: str) -> str:
    """Lower case, no accents, one kind of apostrophe."""
    text = unicodedata.normalize("NFKD", str(text or "").casefold().replace("’", "'"))
    return "".join(c for c in text if not unicodedata.combining(c))


def _pieces(word: str) -> list:
    """A word cut after each apostrophe, so an elided article is a word of
    its own ("dell'anno" in Italian: the article, then the noun)."""
    return re.findall(r"[^']+'?|'", word)


def _key(phrase: str) -> tuple:
    out = []
    for word in fold(phrase).split():
        out += _pieces(word)
    return tuple(out)


def _vocabulary(language):
    """The lookup tables for the English words plus the language data."""
    cache_key = id(language) if language is not None else None
    if cache_key in _cache:
        return _cache[cache_key]
    if language is None:
        language = Q._language_data()
    extra = (language or {}).get("natural") or {}
    table = {}                                    # phrase pieces -> (class, value)

    def add(words, cls, value=None):
        for w in words or ():
            k = _key(w)
            if k:
                table.setdefault(k, (cls, value))

    def both(name):
        return list(_ENGLISH.get(name, ())) + list(extra.get(name) or ())

    for source in (_ENGLISH, extra):
        for name, words in (source.get("times") or {}).items():
            add(words, "time", (name,))
        for i, words in enumerate((source.get("months") or [])[:12]):
            add(words, "month", i + 1)
        for name, words in (source.get("sizes") or {}).items():
            if name in ("big", "huge", "small"):
                add(words, "size", name)
    add(both("modified"), "modified")
    add(both("recent"), "time", ("recent",))
    add(both("generic"), "generic")
    for word, family in Q._vocabulary(language)[1].items():
        add([word], "kind", family)
    add(sorted(EXT_WORDS), "ext")
    add(both("since"), "since")
    add(both("fillers"), "filler")
    units = {}
    for source in (_ENGLISH, extra):
        for unit, words in (source.get("units") or {}).items():
            if unit in _UNIT_DAYS:
                for w in words:
                    units[fold(w)] = unit
    vocabulary = {
        "table": table,
        "longest": max(len(k) for k in table),
        "last": {fold(w) for w in both("last")},
        "ago": {fold(w) for w in both("ago")},
        "units": units,
    }
    _cache[cache_key] = vocabulary
    return vocabulary


def warm():
    """Loads the language data and builds the tables now (the search
    panel calls this once when it starts, not at the first keystroke)."""
    _vocabulary(None)


def _date(year, month, day):
    try:
        return _dt.date(year, month, day)
    except ValueError:
        return None


def _add_months(first: _dt.date, months: int) -> _dt.date:
    index = first.year * 12 + first.month - 1 + months
    return _dt.date(index // 12, index % 12 + 1, 1)


def _stamp(day: _dt.date) -> float:
    return Q.day_start(day.year, day.month, day.day)


def _period(value, today: _dt.date):
    """(first day, day after the last or None) of a recognized time."""
    name = value[0]
    monday = today - _dt.timedelta(days=today.weekday())
    month = today.replace(day=1)
    year = _dt.date(today.year, 1, 1)
    one = _dt.timedelta(days=1)
    if name == "today":
        return today, None
    if name == "yesterday":
        return today - one, today
    if name == "this_week":
        return monday, None
    if name == "last_week":
        return monday - 7 * one, monday
    if name in ("past_week", "recent"):
        return today - 7 * one, None
    if name == "this_month":
        return month, None
    if name == "last_month":
        return _add_months(month, -1), month
    if name == "past_month":
        return today - 30 * one, None
    if name == "this_year":
        return year, None
    if name == "last_year":
        return _dt.date(today.year - 1, 1, 1), year
    if name == "past":                            # the last N days / weeks / months
        _n, count, unit = value
        return today - _dt.timedelta(days=count * _UNIT_DAYS[unit]), None
    if name == "ago":                             # N days / weeks / months / years ago
        _n, count, unit = value
        if unit == "day":
            return today - count * one, today - (count - 1) * one
        if unit == "week":
            return monday - 7 * count * one, monday - 7 * (count - 1) * one
        if unit == "month":
            return _add_months(month, -count), _add_months(month, 1 - count)
        return _dt.date(today.year - count, 1, 1), _dt.date(today.year - count + 1, 1, 1)
    if name == "year":
        return _dt.date(value[1], 1, 1), _dt.date(value[1] + 1, 1, 1)
    if name == "month":                           # ("month", month, year or None)
        _n, m, y = value
        if y is None:
            y = today.year if m <= today.month else today.year - 1
        first = _dt.date(y, m, 1)
        return first, _add_months(first, 1)
    if name == "day":                             # ("day", day, month, year or None)
        _n, d, m, y = value
        if y is None:
            day = _date(today.year, m, d)
            if day is None or day > today:
                day = _date(today.year - 1, m, d)
        else:
            day = _date(y, m, d)
        if day is None:
            return None
        return day, day + one
    return None


def _scan(text: str, voc):
    """The text as a list of (class, value, word index) and the words."""
    words = [w for w in (text or "").split() if w.strip(_STRIP)]
    pieces = []                                   # (piece, index of its word)
    for i, word in enumerate(words):
        for piece in _pieces(fold(word.strip(_STRIP))):
            pieces.append((piece, i))
    table, units = voc["table"], voc["units"]
    found, i = [], 0

    def piece(j):
        return pieces[j][0] if 0 <= j < len(pieces) else ""

    def month_at(j):
        entry = table.get((piece(j),))
        return entry[1] if entry and entry[0] == "month" else None

    def year_at(j):
        m = _YEAR.match(piece(j))
        return int(m.group(1)) if m else None

    def day_at(j):
        m = _ORDINAL.match(piece(j))
        return int(m.group(1)) if m and 1 <= int(m.group(1)) <= 31 else None

    while i < len(pieces):
        p, index = pieces[i]
        entry, used = None, 1
        if p in voc["last"] and piece(i + 1).isdecimal() and piece(i + 2) in units \
                and 0 < int(piece(i + 1)) < 1000:
            entry, used = ("time", ("past", int(piece(i + 1)), units[piece(i + 2)])), 3
        elif p.isdecimal() and piece(i + 1) in units and piece(i + 2) in voc["ago"] and 0 < int(p) < 1000:
            entry, used = ("time", ("ago", int(p), units[piece(i + 1)])), 3
        elif day_at(i) and month_at(i + 1):
            y = year_at(i + 2)
            entry, used = ("time", ("day", day_at(i), month_at(i + 1), y)), 3 if y else 2
        elif month_at(i) and day_at(i + 1) and piece(i + 2) not in units:
            y = year_at(i + 2)
            entry, used = ("time", ("day", day_at(i + 1), month_at(i), y)), 3 if y else 2
        elif month_at(i):
            y = year_at(i + 1)
            entry, used = ("time", ("month", month_at(i), y)), 2 if y else 1
        elif year_at(i) and found and found[-1][0] in ("filler", "since"):
            entry = ("time", ("year", year_at(i)))
        else:
            for n in range(min(voc["longest"], len(pieces) - i), 0, -1):
                key = tuple(piece(i + k) for k in range(n))
                if key in table:
                    entry, used = table[key], n
                    break
            if entry is None and p.endswith("'") and (p[:-1],) in table:
                entry = table[(p[:-1],)]          # "today's"
            elif entry is None and p == "s" and i and pieces[i - 1][0].endswith("'"):
                entry = ("filler", None)
            elif entry is None and p.endswith("s") and p[:-1] in EXT_WORDS:
                entry = ("ext", None)             # "pdfs"
                p = p[:-1]
        if entry is None:
            entry = ("word", None)
        cls, value = entry
        if cls == "ext":
            value = p
        for k in range(used):
            found.append((cls, value if k == 0 else None, pieces[i + k][1], k == 0))
        i += used
    return found, words


def _sizes_measure(heads) -> bool:
    """Every size word stands next to what it measures (a kind, an
    extension, "files"), small words and other size words aside."""
    def noun_towards(k, step):
        k += step
        while 0 <= k < len(heads) and heads[k] in ("filler", "since", "size"):
            k += step
        return 0 <= k < len(heads) and heads[k] in ("kind", "ext", "generic")
    return all(noun_towards(k, -1) or noun_towards(k, 1)
               for k, cls in enumerate(heads) if cls == "size")


def interpret(text: str, now: float | None = None, language=None) -> Q.Query | None:
    """The Query a question in words asks for, or None when the text is
    not one (it then stays plain text). `language`: the language data
    (default: search-filters.json); pass {} for English only."""
    if not text or len(text) > 200 or ":" in text:
        return None
    voc = _vocabulary(language)
    found, words = _scan(text, voc)
    if len(words) < 2:
        return None
    today = _dt.date.fromtimestamp(time.time() if now is None else now)

    times, sizes, kinds, exts = [], [], set(), set()
    noun = False                                  # a kind, an extension, "files" or "modified"
    measurable = False                            # something a size can be about
    word_class = {}                               # word index -> classes of its pieces
    heads = []                                    # the class of every recognized piece, in order
    previous = None
    for cls, value, index, head in found:
        word_class.setdefault(index, set()).add(cls)
        if head:
            heads.append(cls)
            if cls in ("time", "month"):
                times.append((value if cls == "time" else ("month", value, None),
                              previous in ("filler", "since"), previous == "since"))
            elif cls == "size":
                sizes.append(value)
            elif cls == "kind":
                kinds.add(value)
                noun = measurable = True
            elif cls == "ext":
                exts.add(value)
                noun = measurable = True
            elif cls == "generic":
                noun = measurable = True
            elif cls == "modified":
                noun = True
        previous = cls

    # the words that were not understood, with the small words between them
    unknown = [i for i, classes in sorted(word_class.items()) if "word" in classes]
    left = ""
    if unknown:
        keep = [words[i] for i in range(unknown[0], unknown[-1] + 1)
                if "word" in word_class.get(i, ()) or word_class.get(i, set()) <= {"filler", "since"}]
        left = " ".join(w.strip(_STRIP) for w in keep)

    if not times and not sizes:
        return None
    if sizes and not (measurable and _sizes_measure(heads)):
        return None
    if times and not noun and not (left and all(introduced for _v, introduced, _s in times)):
        return None

    # "october of last year": the month takes the year of the other time
    months = [t for t in times if t[0][0] == "month" and t[0][2] is None]
    years = [t for t in times if t[0][0] in ("year", "last_year", "this_year")]
    if len(months) == 1 and len(years) == 1:
        y = {"last_year": today.year - 1, "this_year": today.year}.get(years[0][0][0]) or years[0][0][1]
        merged = (("month", months[0][0][1], y), months[0][1], months[0][2])
        times = [t for t in times if t is not months[0] and t is not years[0]] + [merged]

    after = before = None
    for value, _introduced, since in times:
        period = _period(value, today)
        if period is None:
            return None
        start, end = period
        if start > today:
            return None                           # nothing is modified in the future
        a = _stamp(start)
        after = a if after is None else max(after, a)
        if end is not None and not since:
            b = _stamp(end)
            before = b if before is None else min(before, b)
    if after is not None and before is not None and after >= before:
        return None

    min_size = max_size = None
    if sizes:
        families = set(kinds) | {Q.kind_of("x." + e) for e in exts}
        family = next(iter(families)) if len(families) == 1 else ""
        limits = _SIZES.get(family, _SIZES[""])
        for name in sizes:
            if name == "small":
                max_size = limits["small"] if max_size is None else min(max_size, limits["small"])
            else:
                min_size = limits[name] if min_size is None else max(min_size, limits[name])
        if min_size is not None and max_size is not None and min_size > max_size:
            return None
    return Q.Query(text=left, kinds=frozenset(kinds), exts=frozenset(exts), after=after,
                   before=before, min_size=min_size, max_size=max_size)
