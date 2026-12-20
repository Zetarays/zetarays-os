# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS Intelligence: the offline encyclopedia (6.0).

When the user downloaded a copy of Wikipedia (Settings › AI › Offline
Encyclopedia, intelligence/encyclopedia_download.py), a question about a
person, a place, a work or an idea («who was Hypatia?», «tell me about the
Bauhaus») is answered from the article itself, read on this computer: the
introduction, the key facts of the box beside it and the passages that
match the question, at most EXCERPT_CHARS characters, cited as «<article>,
Wikipedia (offline, <edition>)». The next questions on the same topic
(«and when did she die?») read the same article again (follow-ups, like the
online article in websearch.py).

Which questions: those sources/lookup.route() sends to an article (the one
recognizer, shared with the online sources: the encyclopedia route, and the
subject of a fact or a book: «the capital of Australia» reads the article
about Australia, whose key facts name it), never time-sensitive or
technical ones: an edition that is months old must not answer who holds an
office today. With looking online on it comes after the structured online
sources (Wikidata, books) and before the online article; with it off it is
the only source.

Nothing stays in memory between questions: the file is opened for each
lookup (python3-libzim, imported only then) and released after it; a
lookup has LOOKUP_SECONDS, and one runs at a time. LibzimReader is the only
code that touches libzim (entry, suggest, search, html, date); the tests
run everything else against a fake libzim with the same API
(tools/tests/test_encyclopedia.py).
"""
from __future__ import annotations

import os
import re
import threading
import time
import urllib.parse
from html.parser import HTMLParser

from i18n import language, tr
from i18n_data import load

from .. import encyclopedia_download as D
from .. import websearch
from . import lookup as routes

LOOKUP_SECONDS = 4.0
EXCERPT_CHARS = 1200              # about 330 tokens for the local model
FOLLOW_CHARS = websearch.PAGE_CHARS
HTML_BYTES = 768 * 1024           # of an article's HTML, at most
FACTS_CHARS = 600                 # of the key facts line
CANDIDATES = 5
SITE = "encyclopedia"             # Source.site of every offline source
# the routes of sources/lookup.py whose subject has an article: «who was X»,
# «the capital of X», «who directed X», «who wrote X»
ROUTES = ("encyclopedia", "wikidata", "books")

_DATA = load("encyclopedia")


# --- reading a ZIM file -----------------------------------------------------------------

class LibzimReader:
    """A ZIM file read with python3-libzim. entry, suggest and search give
    (title, path) of articles, redirects followed."""

    def __init__(self, path: str):
        from libzim.reader import Archive
        self.archive = Archive(path)

    def date(self) -> str:
        try:
            return bytes(self.archive.get_metadata("Date")).decode("utf-8", "replace")[:10]
        except (KeyError, RuntimeError):
            return ""

    def _resolve(self, entry):
        for _ in range(5):
            if not entry.is_redirect:
                return entry.title, entry.path
            entry = entry.get_redirect_entry()
        return None

    def entry(self, title: str):
        """The article with exactly this title (or path), or None."""
        a = self.archive
        path = title.replace(" ", "_")
        if a.has_entry_by_path(path):
            return self._resolve(a.get_entry_by_path(path))
        if a.has_entry_by_title(title):
            return self._resolve(a.get_entry_by_title(title))
        return None

    def _entries(self, results, n: int) -> list:
        # python3-libzim 3.6 (Debian 13) names it getResults and yields
        # paths; later versions get_results, yielding objects with a path
        get = getattr(results, "getResults", None) or results.get_results
        out = []
        for r in get(0, n):
            try:
                hit = self._resolve(self.archive.get_entry_by_path(getattr(r, "path", r)))
            except KeyError:
                continue
            if hit:
                out.append(hit)
        return out

    def suggest(self, text: str, n: int) -> list:
        """Articles whose title matches (the title index)."""
        from libzim.suggestion import SuggestionSearcher
        return self._entries(SuggestionSearcher(self.archive).suggest(text), n)

    def search(self, text: str, n: int) -> list:
        """Articles whose text matches (the full-text index, when the file has one)."""
        if not self.archive.has_fulltext_index:
            return []
        from libzim.search import Query, Searcher
        return self._entries(Searcher(self.archive).search(Query().set_query(text)), n)

    def html(self, path: str) -> str:
        item = self.archive.get_entry_by_path(path).get_item()
        if not item.mimetype.startswith("text/html"):
            return ""
        return bytes(item.content[:HTML_BYTES]).decode("utf-8", "replace")


# --- finding the article ----------------------------------------------------------------

def _stems(text: str) -> set:
    return websearch.word_stems(websearch.make_query(text, 12))


def _share(text: str, stems: set) -> float:
    if not stems:
        return 0.0
    low = text.lower()
    return sum(1 for s in stems if s in low) / len(stems)


def find_article(reader, subject: str):
    """(title, path) of the article about `subject`, or None: the exact
    title first, then a title that contains every key word of the subject,
    then the full-text search, where an article counts only when its title
    shares most key words, or (a subject of two key words or more) its
    opening does."""
    bare = routes.ARTICLES.sub("", subject).strip() or subject     # «the Bauhaus», «l'entropia»
    names = [n for s in (subject, bare) for n in (s, s[:1].upper() + s[1:], s.title())]
    for title in dict.fromkeys(names):
        hit = reader.entry(title)
        if hit:
            return hit
    stems = _stems(subject)
    for title, path in reader.suggest(bare, CANDIDATES):
        if _share(title, stems) == 1.0:
            return title, path
    found = reader.search(subject, CANDIDATES)
    for title, path in found:
        if _share(title, stems) >= 0.6:
            return title, path
    if found and len(stems) > 1 and _share(article(reader.html(found[0][1]))[0][:3000], stems) >= 0.6:
        return found[0]
    return None


# --- the text of an article -----------------------------------------------------------------

_VOID = frozenset(("area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta",
                   "param", "source", "track", "wbr"))
_HEADINGS = frozenset(("h1", "h2", "h3", "h4", "h5", "h6"))
_BLOCKS = frozenset(("p", "div", "section", "li", "dd", "dt", "blockquote", "caption", "summary",
                     "details", "figcaption", "pre", "body", "main", "article")) | _HEADINGS
_LISTS = frozenset(("ul", "ol", "dl"))
_SKIP_TAGS = frozenset(("script", "style", "figure", "noscript", "audio", "video", "svg", "nav",
                        "head", "button", "math", "map", "object", "iframe"))
_SKIP = re.compile(r"(?:^|\s)(?:%s)(?:\s|$)" % "|".join(re.escape(c) for c in _DATA["skip_classes"]))
_INFOBOX = re.compile(r"(?:^|\s)(?:%s)\b" % "|".join(re.escape(c) for c in _DATA["infobox_classes"]))
_TEX = re.compile(r"^\{\\displaystyle\s*(.*)\}$", re.S)


def _tex(alt: str) -> str:
    """«{\\displaystyle E=mc^{2}}» -> «E=mc^{2}»."""
    m = _TEX.match((alt or "").strip())
    return (m.group(1) if m else (alt or "")).strip()


class _Article(HTMLParser):
    """Paragraphs (headings on their own short line, a list as one line
    «a; b; c») and the key facts of the infobox («label: value»)."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.paragraphs, self.facts = [], []
        self._buf, self._items = [], []
        self._stack = []              # (tag, what it opened)
        self._skip = self._lists = self._infobox = 0
        self._row, self._cell = None, None
        self._last_tex = ""

    # text
    def _flush(self):
        text = " ".join("".join(self._buf).split())
        self._buf = []
        if text:
            (self._items if self._lists else self.paragraphs).append(text)

    def _text(self, data: str):
        if self._skip:
            return
        if self._cell is not None:
            self._cell.append(data)
        elif not self._infobox:
            self._buf.append(data)

    def handle_data(self, data):
        self._text(data)

    def _formula(self, alt: str):
        tex = _tex(alt)
        if tex and tex != self._last_tex:
            self._last_tex = tex
            self._text(" %s " % tex)

    # tags
    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in _VOID:
            self.handle_endtag(tag)

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "img" and "\\displaystyle" in (a.get("alt") or ""):
            self._formula(a["alt"])
        if tag == "math" and a.get("alttext") and not self._skip:
            self._formula(a["alttext"])
        if tag in _VOID:
            return
        what = self._open(tag, a.get("class") or "", (a.get("style") or "").replace(" ", ""))
        self._stack.append((tag, what))

    def _open(self, tag, classes, style) -> str:
        if self._skip or tag in _SKIP_TAGS or _SKIP.search(classes) or "display:none" in style:
            self._skip += 1
            return "skip"
        if tag == "table":
            if self._infobox or not _INFOBOX.search(classes):
                self._skip += 1
                return "skip"
            self._flush()
            self._infobox += 1
            return "infobox"
        if self._infobox:
            if tag == "tr":
                self._row = []
            elif tag in ("th", "td") and self._row is not None:
                self._cell = []
                return "cell"
            return ""
        if tag in _LISTS:
            if not self._lists:
                self._flush()
            self._lists += 1
            return "list"
        if tag == "sup":
            self._text("^")
        if tag in _BLOCKS or tag == "br":
            self._flush()
        return ""

    def handle_endtag(self, tag):
        if not any(t == tag for t, _w in self._stack):
            return
        while self._stack:
            t, what = self._stack.pop()
            self._close(t, what)
            if t == tag:
                return

    def _close(self, tag, what):
        if what == "skip":
            self._skip -= 1
        elif what == "infobox":
            self._infobox -= 1
            self._row = self._cell = None
        elif what == "cell":
            if self._row is not None:
                self._row.append((tag, " ".join("".join(self._cell or []).split())))
            self._cell = None
        elif what == "list":
            self._flush()
            self._lists -= 1
            if not self._lists and self._items:
                self.paragraphs.append("; ".join(self._items))
                self._items = []
        elif self._infobox and tag == "tr":
            self._fact(self._row or [])
            self._row = None
        elif tag in _BLOCKS:
            self._flush()

    def _fact(self, row):
        labels = [text for kind, text in row if kind == "th" and text]
        values = [text for kind, text in row if kind == "td" and text]
        if len(labels) == 1 and values:
            self.facts.append("%s: %s" % (labels[0], " ".join(values)))

    def close(self):
        super().close()
        while self._stack:
            self._close(*self._stack.pop())
        self._flush()


def article(html: str) -> tuple[str, str]:
    """(text, facts) of an article: its plain text, one paragraph per line
    (the shape websearch.page_excerpt reads), and the key facts of its
    infobox on one line («Born: …; Died: …»), "" when it has none."""
    parser = _Article()
    parser.feed(html or "")
    parser.close()
    return "\n".join(parser.paragraphs), "; ".join(parser.facts)[:FACTS_CHARS]


def excerpt(html: str, question: str, limit: int) -> tuple[str, str]:
    """(excerpt, text): the opening paragraph, the key facts, then the
    passages that match the question, within `limit` characters."""
    text, facts = article(html)
    part = websearch.page_excerpt(text, question, limit - len(facts) - 1)
    if not part or not facts:
        return part, text
    first, _sep, rest = part.partition("\n")
    return "\n".join(p for p in (first, facts, rest) if p), text + "\n" + facts


# --- the lookup ---------------------------------------------------------------------------

_topic: dict = {}                 # the article of the last offline answer, and its book
_busy = threading.Lock()


def _followup(text: str) -> dict:
    """The last offline article when `text` goes on about it ({} if not).
    An online article read after it (websearch.topic) is the topic instead."""
    if not _topic or websearch.topic() is not None:
        return {}
    if time.monotonic() - _topic["time"] > websearch.TOPIC_SECONDS:
        return {}
    return dict(_topic) if websearch.is_followup(text, _topic["title"]) else {}


def _read(books: list, text: str, subject: str, follow: dict):
    """(Source, (title, path), book) of the article that answers, or None:
    the article about the subject, else the one the question goes on about."""
    for book in books:
        reader = LibzimReader(book["path"])
        hit = find_article(reader, subject)
        if hit:
            return _source(reader, book, hit, text, {})
    if follow:
        return _source(LibzimReader(follow["book"]["path"]), follow["book"],
                       (follow["title"], follow["path"]), text, follow)
    return None


def _source(reader, book: dict, hit: tuple, text: str, follow: dict):
    part, body = excerpt(reader.html(hit[1]), text, FOLLOW_CHARS if follow else EXCERPT_CHARS)
    if not part or (follow and websearch.names_another_subject(text, body)):
        return None
    edition = reader.date() or book["date"]
    page = hit[1][2:] if hit[1].startswith("A/") else hit[1]
    return websearch.Source(
        title=tr("{title}, Wikipedia (offline, {date})").format(title=hit[0], date=edition[:7]),
        url="https://%s.wikipedia.org/wiki/%s" % (book["lang"], urllib.parse.quote(page)),
        snippet=part, retrieved=edition, site=SITE, keep=False), hit, book


def _timed(job):
    """job() within LOOKUP_SECONDS, one at a time; None when it takes
    longer (it ends on its own, its result unused), fails or another one
    runs."""
    if not _busy.acquire(blocking=False):
        return None
    result, finished = [], threading.Event()

    def work():
        try:
            result.append(job())
        except Exception:  # noqa: BLE001 - a damaged file or a libzim error: no source
            pass
        finally:
            finished.set()
            _busy.release()
    threading.Thread(target=work, daemon=True).start()
    return result[0] if finished.wait(LOOKUP_SECONDS) and result else None


def lookup(text: str) -> list:
    """Sources from the offline encyclopedia for `text`: a question about a
    person or a thing, or one that goes on about the last article read here.
    [] when no encyclopedia is installed, for any other question, and when
    nothing fits."""
    if websearch.is_time_sensitive(text) or websearch.is_technical(text):
        return []
    route = routes.route(text)
    subject = route.subject if route is not None and route.name in ROUTES else ""
    # «who was X» names a new subject. A fact to look up may instead go on
    # about the last article («where was he born?»): then a subject that
    # names nobody (no capital letter) gives way, and one that does is read
    # first (_read).
    follow = {} if route is not None and route.name == "encyclopedia" else _followup(text)
    if follow and not os.path.isfile(follow["book"]["path"]):
        follow = {}
    if follow and subject == subject.lower():
        subject = ""
    books = D.for_language(websearch.question_language(text, language())) if subject else []
    if not books and not follow:
        return []
    found = _timed(lambda: _read(books, text, subject, follow))
    if not found:
        return []
    source, (title, path), book = found
    _topic.clear()
    _topic.update(title=title, path=path, book=book, time=time.monotonic())
    websearch.forget_topic()
    return [source]
