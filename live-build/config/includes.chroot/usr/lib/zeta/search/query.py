# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS search: the query language and the result filters (pure logic,
no GTK, no database: tested in tools/tests/test_search_query.py).

A query is free text plus optional filter tokens:

  type:pdf  type:docx          one extension (also kind:pdf)
  kind:image                   a family: document, image, video, audio,
                               archive, folder (plural and short forms too)
  after:2026-01  after:2026-01-15  after:2026  after:7d  after:today
                               modified on or after the start of that day,
                               month or year (Nd / Nw = N days / weeks ago)
  before:2026-03               modified before the start of that period
  size:>10M  size:<1G  size:>=500K  size:2M
                               size in bytes, K/M/G/T are powers of 1024;
                               without an operator: at least that size

The prefix and family words in other languages come from language data
(/usr/share/zeta/i18n-data/search-filters.json). A token that is not a valid
filter stays in the text, so a search for "http:" or "after:soon" still
looks for those words.

Highlighting: the content index marks matches with \\x02 ... \\x03
(MARK_OPEN, MARK_CLOSE); highlight_markup() turns them into Pango bold
AFTER escaping the text, so a "<" in a document never becomes markup.
"""
from __future__ import annotations

import datetime as _dt
import re
import time
from dataclasses import dataclass, field, replace

MARK_OPEN = "\x02"
MARK_CLOSE = "\x03"

KIND_EXTS = {
    "document": frozenset({
        "pdf", "doc", "docx", "odt", "ott", "rtf", "txt", "md", "markdown", "rst", "tex",
        "epub", "xls", "xlsx", "ods", "csv", "tsv", "ppt", "pptx", "odp", "odg", "djvu",
        "xps", "pages", "numbers", "key"}),
    "image": frozenset({
        "png", "jpg", "jpeg", "gif", "webp", "bmp", "tif", "tiff", "svg", "heic", "heif",
        "avif", "jxl", "ico", "psd", "xcf", "raw", "dng", "cr2", "cr3", "nef", "arw", "orf"}),
    "video": frozenset({
        "mp4", "mkv", "webm", "avi", "mov", "m4v", "mpg", "mpeg", "wmv", "flv", "ogv", "3gp",
        "mts", "m2ts", "vob"}),
    "audio": frozenset({
        "mp3", "flac", "ogg", "oga", "opus", "wav", "m4a", "aac", "wma", "aiff", "aif",
        "mid", "midi", "ape", "alac"}),
    "archive": frozenset({
        "zip", "tar", "gz", "tgz", "bz2", "tbz", "tbz2", "xz", "txz", "zst", "7z", "rar",
        "iso", "deb", "rpm", "cab", "lz", "lzma", "lz4", "cpio", "img"}),
}
KINDS = ("document", "image", "video", "audio", "archive", "folder")

# English words for the filter prefixes and the families; other languages
# are added from the language data
_PREFIXES = {
    "kind": ("kind", "type", "ext"),
    "after": ("after", "since", "from"),
    "before": ("before", "until"),
    "size": ("size",),
}
_KIND_WORDS = {
    "document": ("document", "documents", "doc", "docs", "text"),
    "image": ("image", "images", "img", "picture", "pictures", "photo", "photos"),
    "video": ("video", "videos", "movie", "movies"),
    "audio": ("audio", "music", "sound", "sounds", "song", "songs"),
    "archive": ("archive", "archives", "compressed"),
    "folder": ("folder", "folders", "dir", "dirs", "directory", "directories"),
}
_DATE_WORDS = {"today": ("today",), "yesterday": ("yesterday",)}

_UNITS = {"": 1, "k": 1024, "m": 1024 ** 2, "g": 1024 ** 3, "t": 1024 ** 4}
_SIZE_RX = re.compile(r"^(>=|<=|=>|=<|>|<|=)?(\d+(?:[.,]\d+)?)\s*([kmgt]?)(?:i?b)?$", re.I)
_DATE_RX = re.compile(r"^(\d{4})(?:[-/.](\d{1,2}))?(?:[-/.](\d{1,2}))?$")
_REL_RX = re.compile(r"^(\d{1,4})([dw])$", re.I)
_EXT_RX = re.compile(r"^\.?([a-z0-9][a-z0-9+_-]{0,9})$", re.I)


@dataclass(frozen=True)
class Query:
    text: str = ""
    kinds: frozenset = field(default_factory=frozenset)    # family names (KINDS)
    exts: frozenset = field(default_factory=frozenset)     # lowercase, no dot
    after: float | None = None                              # mtime >= after
    before: float | None = None                             # mtime < before
    min_size: int | None = None                             # size >= min_size
    max_size: int | None = None                             # size <= max_size

    def has_filters(self) -> bool:
        return bool(self.kinds or self.exts or self.after is not None or self.before is not None
                    or self.min_size is not None or self.max_size is not None)

    def words(self) -> list:
        return [w for w in self.text.split() if w]

    def all_exts(self) -> frozenset:
        """The extensions the type filters allow (empty: any). Folders are
        not extensions: see wants_folders()."""
        out = set(self.exts)
        for k in self.kinds:
            out |= KIND_EXTS.get(k, frozenset())
        return frozenset(out)

    def wants_folders(self) -> bool:
        return "folder" in self.kinds

    def merged(self, other: "Query") -> "Query":
        """This query (typed) with the choices of `other` (the filter chips)
        added: types are joined, the narrower date and size win."""
        def tighter(a, b, pick):
            if a is None:
                return b
            if b is None:
                return a
            return pick(a, b)
        return replace(self,
                       kinds=self.kinds | other.kinds,
                       exts=self.exts | other.exts,
                       after=tighter(self.after, other.after, max),
                       before=tighter(self.before, other.before, min),
                       min_size=tighter(self.min_size, other.min_size, max),
                       max_size=tighter(self.max_size, other.max_size, min))


def _vocabulary(extra):
    """{word: (filter, value)} from the English words plus the language
    data ({"prefixes": {...}, "kinds": {...}, "dates": {...}})."""
    extra = extra or {}
    prefixes, kinds, dates = {}, {}, {}
    for key, words in _PREFIXES.items():
        for w in tuple(words) + tuple((extra.get("prefixes") or {}).get(key, ())):
            prefixes[w.casefold()] = key
    for key, words in _KIND_WORDS.items():
        for w in tuple(words) + tuple((extra.get("kinds") or {}).get(key, ())):
            kinds[w.casefold()] = key
    for key, words in _DATE_WORDS.items():
        for w in tuple(words) + tuple((extra.get("dates") or {}).get(key, ())):
            dates[w.casefold()] = key
    return prefixes, kinds, dates


def _language_data():
    try:
        from i18n_data import load
        return load("search-filters")
    except (ImportError, OSError, ValueError):
        return {}


def day_start(year, month=1, day=1) -> float:
    """Local midnight of that day, as a timestamp."""
    return time.mktime((year, month, day, 0, 0, 0, 0, 0, -1))


def parse_date(value: str, now: float | None = None, dates=None) -> float | None:
    """Start of the period named by value, or None if it is not a date."""
    v = value.strip().casefold()
    dates = dates if dates is not None else _vocabulary(None)[2]
    now = time.time() if now is None else now
    today = _dt.date.fromtimestamp(now)
    word = dates.get(v)
    if word == "today":
        return day_start(today.year, today.month, today.day)
    if word == "yesterday":
        d = today - _dt.timedelta(days=1)
        return day_start(d.year, d.month, d.day)
    m = _REL_RX.match(v)
    if m:
        n = int(m.group(1)) * (7 if m.group(2).lower() == "w" else 1)
        d = today - _dt.timedelta(days=n)
        return day_start(d.year, d.month, d.day)
    m = _DATE_RX.match(v)
    if not m:
        return None
    year = int(m.group(1))
    month = int(m.group(2) or 1)
    day = int(m.group(3) or 1)
    try:
        _dt.date(year, month, day)
    except ValueError:
        return None
    if year < 1970:
        return None
    return day_start(year, month, day)


def parse_size(value: str):
    """(min_size, max_size) for one size filter, or None if it is not one."""
    m = _SIZE_RX.match(value.strip())
    if not m:
        return None
    op = (m.group(1) or ">=").replace("=>", ">=").replace("=<", "<=")
    n = int(float(m.group(2).replace(",", ".")) * _UNITS[m.group(3).lower()])
    if op == ">":
        return n + 1, None
    if op in (">=", "="):
        return (n, None) if op == ">=" else (n, n)
    if op == "<":
        return None, max(0, n - 1)
    return None, n                                    # "<="


def parse_query(text: str, now: float | None = None, language=None) -> Query:
    """The Query for what the user typed. `language`: the language data
    (default: search-filters.json); pass {} for English only."""
    prefixes, kinds, dates = _vocabulary(_language_data() if language is None else language)
    words, q = [], {"kinds": set(), "exts": set(), "after": None, "before": None,
                    "min_size": None, "max_size": None}
    for token in (text or "").split():
        key, sep, value = token.partition(":")
        name = prefixes.get(key.casefold()) if sep and value else None
        if name == "kind":
            fam = kinds.get(value.casefold())
            if fam:
                q["kinds"].add(fam)
                continue
            m = _EXT_RX.match(value)
            if m:
                q["exts"].add(m.group(1).lower())
                continue
        elif name in ("after", "before"):
            ts = parse_date(value, now, dates)
            if ts is not None:
                old = q[name]
                q[name] = ts if old is None else (max(old, ts) if name == "after" else min(old, ts))
                continue
        elif name == "size":
            rng = parse_size(value)
            if rng is not None:
                lo, hi = rng
                if lo is not None:
                    q["min_size"] = lo if q["min_size"] is None else max(q["min_size"], lo)
                if hi is not None:
                    q["max_size"] = hi if q["max_size"] is None else min(q["max_size"], hi)
                continue
        words.append(token)
    return Query(text=" ".join(words), kinds=frozenset(q["kinds"]), exts=frozenset(q["exts"]),
                 after=q["after"], before=q["before"],
                 min_size=q["min_size"], max_size=q["max_size"])


def _size_token(n: int) -> str:
    for unit in ("T", "G", "M", "K"):
        step = _UNITS[unit.lower()]
        if n >= step and n % step == 0:
            return "%d%s" % (n // step, unit)
    return str(n)


def filter_tokens(q: Query) -> str:
    """The filters of q written as the tokens parse_query() reads
    ("type:pdf after:2026-12-06 size:>=10M"), "" when it has none. Dates
    are days: a filter set by this module's own date parsing comes back
    the same."""
    out = ["kind:" + k for k in sorted(q.kinds)] + ["type:" + e for e in sorted(q.exts)]
    for name, stamp in (("after", q.after), ("before", q.before)):
        if stamp is not None:
            out.append("%s:%s" % (name, _dt.date.fromtimestamp(stamp).isoformat()))
    if q.min_size is not None and q.min_size == q.max_size:
        out.append("size:=" + _size_token(q.min_size))
    else:
        if q.min_size is not None:
            out.append("size:>=" + _size_token(q.min_size))
        if q.max_size is not None:
            out.append("size:<=" + _size_token(q.max_size))
    return " ".join(out)


def extension(path: str) -> str:
    """Lowercase extension without the dot ("" for none, ".bashrc" too)."""
    name = path.rstrip("/").rsplit("/", 1)[-1]
    dot = name.rfind(".")
    return name[dot + 1:].lower() if dot > 0 else ""


def kind_of(path: str, is_dir: bool = False) -> str:
    """The family of a file from its name ("" when none fits)."""
    if is_dir:
        return "folder"
    ext = extension(path)
    for k, exts in KIND_EXTS.items():
        if ext in exts:
            return k
    return ""


def type_matches(q: Query, path: str, is_dir: bool) -> bool:
    if not q.kinds and not q.exts:
        return True
    if is_dir:
        return q.wants_folders()
    return extension(path) in q.all_exts()


def matches(q: Query, path: str, is_dir: bool, mtime: float | None, size: int | None) -> bool:
    """True when a found item passes every filter of q (the text is checked
    by whoever found it)."""
    if not type_matches(q, path, is_dir):
        return False
    if q.after is not None and (mtime is None or mtime < q.after):
        return False
    if q.before is not None and (mtime is None or mtime >= q.before):
        return False
    if q.min_size is not None or q.max_size is not None:
        if is_dir or size is None:
            return False
        if q.min_size is not None and size < q.min_size:
            return False
        if q.max_size is not None and size > q.max_size:
            return False
    return True


def find_filters(q: Query) -> list:
    """find(1) predicates for the filters of q (GNU find), to put after the
    name test: the scan returns only what can pass."""
    args = []
    exts = sorted(q.all_exts())
    type_terms = []
    if q.wants_folders():
        type_terms.append(["-type", "d"])
    if exts:
        names = []
        for i, e in enumerate(exts):
            names += (["-o"] if i else []) + ["-iname", "*." + e]
        type_terms.append(["-type", "f", "("] + names + [")"])
    if type_terms:
        args.append("(")
        for i, t in enumerate(type_terms):
            args += (["-o"] if i else []) + t
        args.append(")")
    if q.after is not None:
        args += ["-newermt", "@%d" % int(q.after)]
    if q.before is not None:
        args += ["!", "-newermt", "@%d" % int(q.before)]
    if q.min_size is not None:
        args += ["-size", "+%dc" % max(0, q.min_size - 1)]
    if q.max_size is not None:
        args += ["-size", "-%dc" % (q.max_size + 1)]
    return args


_ERE_SPECIAL = set(".[]{}()\\*+?^$|")


def ere_escape(text: str) -> str:
    """text as a literal inside a POSIX extended regular expression."""
    return "".join("\\" + c if c in _ERE_SPECIAL else c for c in text)


def plocate_regex(q: Query, base: str) -> str | None:
    """A plocate --regex for files under base whose NAME contains the text
    and has one of the wanted extensions; None when there are no
    extensions to ask for (then the plain name pattern is used)."""
    exts = sorted(q.all_exts())
    if not exts:
        return None
    text = ere_escape(q.text) if q.text else ""
    return "^%s/(.*/)?[^/]*%s[^/]*\\.(%s)$" % (ere_escape(base.rstrip("/")), text,
                                              "|".join(ere_escape(e) for e in exts))


# ---------------------------------------------------------------- markup
def _escape(text: str) -> str:
    return (text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;").replace("'", "&#39;"))


def strip_marks(snippet: str) -> str:
    return (snippet or "").replace(MARK_OPEN, "").replace(MARK_CLOSE, "")


def highlight_markup(snippet: str) -> str:
    """Pango markup for an index snippet: the text escaped, the marked
    matches in bold, line breaks as spaces."""
    out, bold = [], False
    for piece in re.split("([%s%s])" % (MARK_OPEN, MARK_CLOSE), (snippet or "").replace("\n", " ")):
        if piece == MARK_OPEN:
            if not bold:
                out.append("<b>")
                bold = True
        elif piece == MARK_CLOSE:
            if bold:
                out.append("</b>")
                bold = False
        elif piece:
            out.append(_escape(piece))
    if bold:
        out.append("</b>")
    return "".join(out).strip()


def name_markup(name: str, words) -> str:
    """Pango markup for a file name with every occurrence of the typed
    words in bold (case-insensitive). Escaped first, always valid."""
    low = name.lower()
    spans = []
    if len(low) == len(name):            # same length: offsets are valid
        for w in words:
            w = w.lower()
            if not w:
                continue
            start = low.find(w)
            while start >= 0:
                spans.append((start, start + len(w)))
                start = low.find(w, start + len(w))
    spans.sort()
    merged = []
    for a, b in spans:
        if merged and a <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(b, merged[-1][1]))
        else:
            merged.append((a, b))
    out, pos = [], 0
    for a, b in merged:
        out.append(_escape(name[pos:a]))
        out.append("<b>%s</b>" % _escape(name[a:b]))
        pos = b
    out.append(_escape(name[pos:]))
    return "".join(out)
