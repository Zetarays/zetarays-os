# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS Intelligence: the news.

RSS and Atom feeds, read the way a feed reader reads them, on the user's
computer and for the user alone: the titles, who published them, when, the
link and the one-line summary when the feed gives one. The feeds are the
ones the user chose in Settings › AI › Today's Facts (the defaults are in
i18n-data/news-feeds.json, per language). Every headline is told with the
name of its source, and nothing is republished. What is sent: one request
to each feed address, nothing about the user.

A feed is text from the network, so it is parsed carefully: at most 1 MB and
5 seconds per feed, at most 6 feeds at a time, the XML parser of the
standard library with every entity declaration refused (no entity expansion,
no external entity, no external DTD), and titles and summaries reduced to
plain text. Feeds are kept for 15 minutes, in memory and in
~/.cache/zeta/news.json.
"""
from __future__ import annotations

import html
import html.entities
import json
import os
import re
import threading
import time
import unicodedata
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from datetime import date, datetime, timezone
from xml.parsers import expat

from i18n import ntr, tr
from i18n_data import load

from .. import websearch
from ..providers.base import CancelToken, Canceled
from . import net
from .webpage import as_data, plain

_W = load("news")

MAX_BYTES = 1024 * 1024
TIMEOUT = 5.0
PARALLEL = 6
MAX_FEEDS = 12                    # feeds read for one request
ITEMS_PER_FEED = 40
HEADLINES = 5
TTL = 15 * 60
STALE_OK = 6 * 3600               # offline: older headlines are told, with their time
PER_SOURCE = 3                    # of the same source among the headlines, with several feeds
CACHE_FILE = os.path.expanduser("~/.cache/zeta/news.json")
SETTING_FEEDS = "news_feeds"              # addresses of the feeds turned on (absent: the defaults)
SETTING_ADDED = "news_feeds_added"        # feeds the user added: [{"name", "url"}]
ACCEPT = "application/rss+xml, application/atom+xml, application/xml;q=0.9, text/xml;q=0.8"
TYPES = ("application/rss+xml", "application/atom+xml", "application/rdf+xml", "application/xml",
         "text/xml", "text/plain", "+xml")


class FeedError(Exception):
    """Why a feed could not be read. kind: broken (not well-formed XML),
    refused (entity declarations, an encoding that hides the text),
    too_large, empty (no headline), or a net.FetchError kind."""

    def __init__(self, kind: str, message: str = ""):
        super().__init__(message or kind)
        self.kind = kind


@dataclass
class Feed:
    name: str
    url: str
    language: str = ""
    default: bool = False
    added: bool = False           # written by the user in Settings


@dataclass
class Item:
    title: str
    link: str
    source: str                   # the name of the feed
    published: float | None = None        # seconds since the epoch
    summary: str = ""


# ------------------------------------------------------------------ the feeds
def catalog() -> list[Feed]:
    """The feeds offered by default (news-feeds.json)."""
    out = []
    for f in load("news-feeds").get("feeds", []):
        if isinstance(f, dict) and f.get("name") and str(f.get("url", "")).startswith("https://"):
            out.append(Feed(str(f["name"]), str(f["url"]), str(f.get("language", "")),
                            bool(f.get("default"))))
    return out


def clean_feed(name, url) -> Feed | None:
    """A feed written by the user: a name and an http(s) address, or None."""
    if not isinstance(name, str) or not isinstance(url, str):
        return None
    url = url.strip()
    try:
        net.split_address(url)
    except net.FetchError:
        return None
    name = " ".join(plain(name).split())[:60]
    if not name:
        host = net.split_address(url)[1]
        name = host[4:] if host.startswith("www.") else host
    return Feed(name, url, added=True)


def added(settings: dict) -> list[Feed]:
    out, seen = [], set()
    for f in settings.get(SETTING_ADDED) or []:
        feed = clean_feed(f.get("name"), f.get("url")) if isinstance(f, dict) else None
        if feed and feed.url not in seen:
            seen.add(feed.url)
            out.append(feed)
    return out[:30]


def all_feeds(settings: dict) -> list[Feed]:
    """Every feed the user can turn on: the defaults, then their own."""
    known = catalog()
    urls = {f.url for f in known}
    return known + [f for f in added(settings) if f.url not in urls]


def chosen(settings: dict, lang: str = "en") -> list[Feed]:
    """The feeds that are on: the user's choice, else the defaults of the
    language (Italian, or English for every other language)."""
    feeds = all_feeds(settings)
    on = settings.get(SETTING_FEEDS)
    if isinstance(on, list):
        wanted = {u for u in on if isinstance(u, str)}
        return [f for f in feeds if f.url in wanted][:MAX_FEEDS]
    want = "it" if lang == "it" else "en"
    return [f for f in feeds if (f.default and f.language == want) or f.added][:MAX_FEEDS]


def set_feed(settings: dict, url: str, on: bool, lang: str = "en") -> dict:
    """Turn a feed on or off (Settings): the list of the feeds that are on is
    written out the first time the user changes it."""
    now = [f.url for f in chosen(settings, lang)]
    if on and url not in now and any(f.url == url for f in all_feeds(settings)):
        now.append(url)
    elif not on:
        now = [u for u in now if u != url]
    settings[SETTING_FEEDS] = now
    return settings


def add_feed(settings: dict, name: str, url: str, lang: str = "en") -> Feed | None:
    """Add a feed of the user's own and turn it on; None when the address
    is not an http(s) address or the feed is already there."""
    feed = clean_feed(name, url)
    if feed is None or any(f.url == feed.url for f in all_feeds(settings)):
        return None
    now = [f.url for f in chosen(settings, lang)]
    settings[SETTING_ADDED] = [{"name": f.name, "url": f.url} for f in added(settings)] + [
        {"name": feed.name, "url": feed.url}]
    settings[SETTING_FEEDS] = now + [feed.url]
    return feed


def remove_feed(settings: dict, url: str, lang: str = "en") -> dict:
    """Remove a feed the user added."""
    now = [f.url for f in chosen(settings, lang) if f.url != url]
    settings[SETTING_ADDED] = [{"name": f.name, "url": f.url} for f in added(settings) if f.url != url]
    settings[SETTING_FEEDS] = now
    return settings


# ---------------------------------------------------------------- the parsing
_NAMED = re.compile(rb"&([A-Za-z][A-Za-z0-9]{1,31});")
_XML_OWN = {b"amp", b"lt", b"gt", b"quot", b"apos"}


class _Forbidden(Exception):
    pass


def _forbid(*_args):
    raise _Forbidden()


def _named_to_numbers(data: bytes) -> bytes:
    """&egrave; and the other HTML names, which XML does not know, as
    character numbers: a single character each, nothing to expand."""
    def swap(m):
        name = m.group(1)
        if name in _XML_OWN:
            return m.group(0)
        point = html.entities.name2codepoint.get(name.decode("ascii"))
        return b"&#%d;" % point if point else m.group(0)
    return _NAMED.sub(swap, data)


def safe_tree(data: bytes) -> ET.Element:
    """Parse XML from the network into an element tree, refusing what a
    feed never needs and an attack does: entity declarations (the "billion
    laughs" expansion, external entities), and encodings that would hide
    them from the check. Nothing outside the document is ever loaded."""
    if len(data) > MAX_BYTES:
        raise FeedError("too_large")
    if b"\x00" in data[:512]:
        raise FeedError("refused", "UTF-16 or UTF-32 feed")
    if b"<!ENTITY" in data:
        raise FeedError("refused", "entity declaration")
    builder = ET.TreeBuilder()
    parser = expat.ParserCreate()
    parser.buffer_text = True
    parser.StartElementHandler = builder.start
    parser.EndElementHandler = builder.end
    parser.CharacterDataHandler = builder.data
    parser.EntityDeclHandler = _forbid
    parser.UnparsedEntityDeclHandler = _forbid
    parser.ExternalEntityRefHandler = _forbid
    parser.NotationDeclHandler = _forbid
    try:
        parser.Parse(_named_to_numbers(data), True)
        root = builder.close()
    except _Forbidden:
        raise FeedError("refused", "entity declaration") from None
    except (expat.ExpatError, ET.ParseError, ValueError, LookupError, AssertionError) as e:
        raise FeedError("broken", str(e)) from None
    if root is None:
        raise FeedError("broken", "empty document")
    return root


def _local(tag) -> str:
    return tag.rsplit(":", 1)[-1].lower() if isinstance(tag, str) else ""


_TAG = re.compile(r"<[^<>]{0,2000}>")


def text_of(value: str, limit: int) -> str:
    """Feed text (it may hold HTML, once or twice escaped) as one plain line."""
    t = value or ""
    for _ in range(2):
        t = html.unescape(_TAG.sub(" ", t))
    t = " ".join(plain(_TAG.sub(" ", t)).split())
    if len(t) > limit:
        t = t[:limit].rsplit(" ", 1)[0].rstrip(" ,;:") + "…"
    return t


def when_of(value: str) -> float | None:
    """The date of an item (RFC 822 as in RSS, ISO 8601 as in Atom) in
    seconds since the epoch; None when it can't be read."""
    value = (value or "").strip()
    if not value or len(value) > 64:
        return None
    try:
        if re.match(r"\d{4}-\d\d-\d\d", value):
            when = datetime.fromisoformat(value.replace("Z", "+00:00").replace("z", "+00:00"))
        else:
            from email.utils import parsedate_to_datetime
            when = parsedate_to_datetime(value)
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        return when.timestamp()
    except (TypeError, ValueError, OverflowError, IndexError):
        return None


def _web_link(value) -> str:
    value = (value or "").strip() if isinstance(value, str) else ""
    if not re.match(r"(?i)https?://", value):
        return ""
    try:
        net.split_address(value)
    except net.FetchError:
        return ""
    return value


def parse_feed(data: bytes, source: str, limit: int = ITEMS_PER_FEED) -> list[Item]:
    """The items of an RSS 2.0, RSS 1.0 or Atom document. FeedError when it
    is not a feed that can be read safely."""
    root = safe_tree(data)
    if _local(root.tag) not in ("rss", "feed", "rdf"):
        raise FeedError("broken", "not a feed")
    items = []
    for node in root.iter():
        if _local(node.tag) not in ("item", "entry"):
            continue
        fields: dict = {}
        link = ""
        for child in node:
            name = _local(child.tag)
            if name == "link":
                href = child.attrib.get("href")
                if href is not None:                       # Atom
                    if child.attrib.get("rel", "alternate") == "alternate" and not link:
                        link = _web_link(href)
                elif not link:                             # RSS
                    link = _web_link(child.text)
            elif name == "guid" and child.attrib.get("isPermaLink", "true").lower() != "false":
                fields.setdefault("guid", child.text or "")
            elif name in ("title", "description", "summary", "pubdate", "published", "updated", "date"):
                fields.setdefault(name, "".join(child.itertext()) if name == "title" else (child.text or ""))
        title = text_of(fields.get("title", ""), 300)
        link = link or _web_link(fields.get("guid", ""))
        if not title or not link:
            continue
        stamp = next((fields[k] for k in ("pubdate", "published", "date", "updated") if fields.get(k)), "")
        summary = text_of(fields.get("description") or fields.get("summary") or "", 300)
        items.append(Item(title, link, source, when_of(stamp), "" if summary == title else summary))
        if len(items) >= limit:
            break
    if not items:
        raise FeedError("empty", "no headline")
    return items


# --------------------------------------------------------------- the reading
_memory: dict = {}                # feed address -> (time read, [Item])
_cache_lock = threading.Lock()


def _disk(path: str | None = None) -> dict:
    try:
        with open(path or CACHE_FILE, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    feeds = data.get("feeds") if isinstance(data, dict) else None
    return feeds if isinstance(feeds, dict) else {}


def _items_from(entry) -> list[Item]:
    out = []
    for i in entry if isinstance(entry, list) else []:
        if isinstance(i, dict) and isinstance(i.get("title"), str) and _web_link(i.get("link")):
            when = i.get("published")
            out.append(Item(text_of(i["title"], 300), i["link"], text_of(str(i.get("source", "")), 60),
                            float(when) if isinstance(when, (int, float)) and not isinstance(when, bool)
                            else None, text_of(str(i.get("summary", "")), 300)))
    return out


def _cached(url: str, max_age: float, path: str | None = None):
    """(time read, items) of a reading at most max_age seconds old, or None."""
    with _cache_lock:
        hit = _memory.get(url)
    if hit is None:
        entry = _disk(path).get(url)
        if isinstance(entry, dict) and isinstance(entry.get("read"), (int, float)):
            items = _items_from(entry.get("items"))
            if items:
                hit = (float(entry["read"]), items)
    if hit is not None and 0 <= time.time() - hit[0] <= max_age:
        return hit
    return None


def _store(fresh: dict, path: str | None = None) -> None:
    path = path or CACHE_FILE
    feeds = {u: e for u, e in _disk(path).items()
             if isinstance(e, dict) and time.time() - float(e.get("read", 0) or 0) <= STALE_OK}
    for url, (read, items) in fresh.items():
        feeds[url] = {"read": read, "items": [asdict(i) for i in items]}
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"version": 1, "feeds": feeds}, f, ensure_ascii=False)
        os.replace(tmp, path)
    except (OSError, ValueError):
        pass                                   # the cache is a convenience


def _read_one(feed: Feed, token: CancelToken | None) -> list[Item]:
    got = net.fetch(feed.url, accept=ACCEPT, types=TYPES, max_bytes=MAX_BYTES, timeout=TIMEOUT,
                    token=token, typed=feed.added)
    return parse_feed(got.body, feed.name)


@dataclass
class Reading:
    items: list                   # every item of the feeds that could be read
    failed: list                  # names of the feeds that could not
    offline: bool = False         # none could be reached: no connection
    stale: float = 0.0            # > 0: these were read at that time, not now


def read_feeds(feeds: list, token: CancelToken | None = None, cache_file: str | None = None,
               reader=None) -> Reading:
    """The items of the feeds: from the cache when recent, else from the
    network, at most PARALLEL at a time. `reader`: for the tests."""
    reader = reader or _read_one
    items, failed, kinds, fresh, todo = [], [], [], {}, []
    for feed in feeds[:MAX_FEEDS]:
        hit = _cached(feed.url, TTL, cache_file)
        if hit is not None:
            items += hit[1]
        else:
            todo.append(feed)

    def job(feed):
        try:
            return feed, reader(feed, token), ""
        except Canceled:
            return feed, None, "canceled"
        except net.FetchError as e:
            return feed, None, e.kind
        except FeedError as e:
            return feed, None, e.kind
        except Exception:  # noqa: BLE001 - one bad feed must not hide the others
            return feed, None, "error"

    if todo:
        with ThreadPoolExecutor(max_workers=min(PARALLEL, len(todo))) as pool:
            results = list(pool.map(job, todo))
        if token is not None and token.canceled:
            raise Canceled()
        now = time.time()
        for feed, got, kind in results:
            if got:
                fresh[feed.url] = (now, got)
                items += got
            else:
                failed.append(feed.name)
                kinds.append(kind)
        if fresh:
            with _cache_lock:
                _memory.update(fresh)
            _store(fresh, cache_file)
    offline = bool(todo) and not fresh and all(k in ("offline", "network", "timeout") for k in kinds)
    stale = 0.0
    if not items and failed:
        # nothing could be read now: what was read earlier today, with its time
        for feed in feeds[:MAX_FEEDS]:
            old = _cached(feed.url, STALE_OK, cache_file)
            if old is not None:
                items += old[1]
                stale = max(stale, old[0]) if stale else old[0]
    return Reading(items, failed, offline, stale)


# ------------------------------------------------------------- the headlines
def _fold(text: str) -> str:
    t = unicodedata.normalize("NFD", (text or "").lower())
    return "".join(c for c in t if unicodedata.category(c) != "Mn")


def newest(items: list, limit: int = HEADLINES, now: float | None = None) -> list:
    """The newest headlines across the feeds: no title twice, at most
    PER_SOURCE of one source when there are several, undated ones last."""
    now = time.time() if now is None else now
    sources = {i.source for i in items}
    seen, unique = set(), []
    for i in items:
        key = re.sub(r"\W+", " ", _fold(i.title)).strip()
        if key in seen or i.link in seen:
            continue
        seen.update((key, i.link))
        unique.append(i)

    def age(pair):
        k, i = pair
        dated = i.published is not None and i.published <= now + 3600
        return (0, -i.published, k) if dated else (1, 0.0, k)

    ordered = [i for _k, i in sorted(enumerate(unique), key=age)]
    out, count = [], {}
    for i in ordered:
        if len(sources) > 1 and count.get(i.source, 0) >= PER_SOURCE:
            continue
        count[i.source] = count.get(i.source, 0) + 1
        out.append(i)
        if len(out) >= limit:
            break
    return out


def about(items: list, topic: str) -> list:
    """The items whose title or summary names every word of the topic."""
    words = [w[:5] for w in re.findall(r"[^\W\d_]{3,}|\d+", _fold(topic))]
    if not words:
        return []
    return [i for i in items if all(w in _fold(i.title + " " + i.summary) for w in words)]


def ago(published: float | None, now: float | None = None) -> str:
    """«12 minutes ago», «3 hours ago», «2 days ago»; "" when unknown."""
    if published is None:
        return ""
    seconds = max(0.0, (time.time() if now is None else now) - published)
    if seconds < 3600:
        n = max(1, int(seconds // 60))
        return ntr("{n} minute ago", "{n} minutes ago", n).format(n=n)
    if seconds < 86400:
        n = int(seconds // 3600)
        return ntr("{n} hour ago", "{n} hours ago", n).format(n=n)
    n = int(seconds // 86400)
    return ntr("{n} day ago", "{n} days ago", n).format(n=n)


def format_list(items: list, now: float | None = None, links: bool = True) -> str:
    """The numbered headlines: title, source and time, summary, link."""
    lines = []
    for n, i in enumerate(items, 1):
        when = ago(i.published, now)
        lines.append("%d. %s (%s)" % (n, i.title, ", ".join(x for x in (i.source, when) if x)))
        if i.summary:
            lines.append("   " + i.summary)
        if links:
            lines.append("   " + i.link)
    return "\n".join(lines)


def stale_note(read: float) -> str:
    day = "" if date.fromtimestamp(read) == date.today() else time.strftime("%d/%m ", time.localtime(read))
    return tr("(I couldn't reach the news feeds: these are the headlines read at {time}.)").format(
        time=day + time.strftime("%H:%M", time.localtime(read)))


def as_sources(items: list) -> list:
    """Headlines as Sources for the model: the title with its source, the
    link, the summary (feed text is data: see webpage.as_data)."""
    today = date.today().isoformat()
    return [websearch.Source(title="%s (%s)" % (as_data(i.title), as_data(i.source)), url=i.link,
                             snippet=as_data(i.summary), retrieved=today, site=i.source, keep=False)
            for i in items]


# ------------------------------------------------- the headlines just listed
LISTED_SECONDS = 900.0
_listed: dict = {}


def remember_listed(items: list) -> None:
    _listed.clear()
    _listed.update(items=list(items), time=time.monotonic())


def listed(now: float | None = None) -> list:
    """The headlines ZETA listed a little while ago ([] when none)."""
    if not _listed or (time.monotonic() if now is None else now) - _listed["time"] > LISTED_SECONDS:
        return []
    return list(_listed["items"])


# --------------------------------------------------- what the user asked for
_ASK = [re.compile(p) for p in _W["ask"]]
_TOPIC = [re.compile(p) for p in _W["topic"]]
_NOT_TOPIC = set(_W["not_topic"])
_MORE = re.compile(_W["more"])
_READ = re.compile(_W["read"])
_FILLER = re.compile(_W["filler"])
_ORDINALS = [re.compile(r"(?:%s)" % p) for p in _W["ordinals"]]
_LAST = re.compile(r"(?:%s)" % _W["last"])
_CONTEXT = re.compile(_W["context"])


def request(t: str) -> dict | None:
    """{} for «what happened today?», {"topic": …} for «news about …»; None
    for anything else. `t`: the normalized sentence."""
    t = t.strip(" .,:;!?")
    if any(rx.match(t) for rx in _ASK):
        return {}
    for rx in _TOPIC:
        m = rx.match(t)
        if m:
            topic = m.group("topic").strip(" .,:;!?\"'")
            if topic and topic not in _NOT_TOPIC and len(topic) <= 60:
                return {"topic": topic}
            return {}
    return None


def mentions_news(t: str) -> bool:
    return bool(_CONTEXT.search(t))


def which(t: str, count: int) -> tuple[str, int] | None:
    """A request about one of the `count` headlines just listed: ("more",
    index) for «tell me more about the second one», ("read", index) for
    «read me the first one»; None for anything else."""
    t = t.strip(" .,:;!?")
    mode = "read" if _READ.match(t + " ") else "more" if _MORE.match(t + " ") else ""
    rest = t
    if mode:
        m = (_READ if mode == "read" else _MORE).match(t + " ")
        rest = (t + " ")[m.end():]
    words = _FILLER.sub(" ", rest).split()
    if len(words) != 1 or (not mode and words[0] == t):
        return None                             # «two» alone is not a request
    index = next((n for n, rx in enumerate(_ORDINALS) if rx.fullmatch(words[0])), None)
    if index is None and _LAST.fullmatch(words[0]):
        index = count - 1
    if index is None or not 0 <= index < count:
        return None
    return mode or "more", index
