# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS Intelligence: books, from Open Library (6.0).

«Who wrote The Name of the Rose?», «when was The Hobbit published?», «books
by Umberto Eco», «ISBN of The Hobbit»: the search API of Open
Library (openlibrary.org, run by the Internet Archive; no key). A title is
answered only when Open Library has a book with exactly that title (the
one with most editions), so a song or a film with a common name is not
taken for a book.

What is sent: the title or the author's name as the user said it, and the
two-letter language of the question (it only orders the results). One
request (sources/keyless.py: User-Agent, 5 seconds, 256 KB, Retry-After).
Open Library asks API clients to identify themselves and not to download in
bulk: one request per question, only when asked.
"""
from __future__ import annotations

import re
import urllib.parse
from datetime import date

from i18n import fmt_number, ntr, tr

from .. import websearch
from ..agent.state import words_only as _norm
from ..websearch import Source
from . import keyless

SEARCH = "https://openlibrary.org/search.json"
SITE = "openlibrary.org"
HOME = "https://openlibrary.org"
TITLES = 5                     # books listed for an author


def isbn13(isbns) -> str:
    """An ISBN-13 of the list (978 or 979), else the first ISBN."""
    good = [str(i) for i in isbns or [] if re.fullmatch(r"97[89]\d{10}", str(i))]
    return good[0] if good else next((str(i) for i in isbns or [] if re.fullmatch(r"\d{9}[\dX]", str(i))), "")


def best_title(docs, title: str) -> dict | None:
    """The book whose title is the one asked, with the most editions."""
    wanted = _norm(title)
    same = [d for d in docs or [] if isinstance(d, dict) and _norm(d.get("title")) == wanted]
    return max(same, key=lambda d: d.get("edition_count") or 0) if same else None


def by_author(docs, author: str) -> list:
    """The books of the author asked (Open Library also finds books that
    only mention the name, or have many authors): most editions first."""
    wanted = set(_norm(author).split())
    mine = [d for d in docs or [] if isinstance(d, dict) and d.get("title")
            and any(wanted <= set(_norm(a).split()) for a in (d.get("author_name") or [])[:2])]
    return sorted(mine, key=lambda d: -(d.get("edition_count") or 0))[:TITLES]


def _get(params: dict, token):
    return keyless.get(SITE, SEARCH + "?" + urllib.parse.urlencode(params), token)


def _book_line(doc: dict, with_isbn: bool) -> str:
    title, authors = str(doc.get("title"))[:160], ", ".join(str(a) for a in (doc.get("author_name") or [])[:3])
    year, editions = doc.get("first_publish_year"), doc.get("edition_count")
    parts = [tr("“{title}” by {authors}").format(title=title, authors=authors) if authors else "“%s”" % title]
    if isinstance(year, int):
        parts.append(tr("first published in {year}").format(year=year))
    if isinstance(editions, int) and editions > 1:
        parts.append(ntr("{n} edition", "{n} editions", editions).format(n=fmt_number(editions, 0)))
    code = isbn13(doc.get("isbn")) if with_isbn else ""
    if code:
        parts.append(tr("ISBN of one edition: {isbn}").format(isbn=code))
    return ", ".join(parts)


def lookup(kind: str, subject: str, lang: str, token=None, today: date | None = None) -> Source | None:
    """kind "title", "isbn" (a book by its title) or "author" (the books of
    an author): a Source, or None when Open Library has no such book."""
    subject = subject.strip()[:100]
    if not subject:
        return None
    fields = "key,title,author_name,first_publish_year,edition_count"
    if kind == "author":
        data = _get({"author": subject, "fields": fields, "sort": "editions", "limit": "12"}, token)
        books = by_author((data or {}).get("docs") if isinstance(data, dict) else None, subject)
        if not books:
            return None
        snippet = tr("Books by {author} in Open Library: {books}.").format(
            author=subject, books="; ".join(_book_line(d, False) for d in books))
        url = "%s/search?%s" % (HOME, urllib.parse.urlencode({"author": subject}))
        title = "Open Library: %s" % subject
    else:
        params = {"title": subject, "fields": fields + ",isbn", "limit": "5"}
        if websearch.language_code(lang):
            params["lang"] = lang
        data = _get(params, token)
        doc = best_title((data or {}).get("docs") if isinstance(data, dict) else None, subject)
        if doc is None:
            return None
        key = str(doc.get("key") or "")
        snippet = tr("In Open Library: {book}.").format(book=_book_line(doc, True))
        url = HOME + key if re.fullmatch(r"/works/OL\d+W", key) else HOME
        title = "Open Library: %s" % str(doc.get("title"))[:160]
    return Source(title=title, url=url, snippet=snippet[:700],
                  retrieved=(today or date.today()).isoformat(), site=SITE)
