# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS Intelligence: looking up facts and documentation.

A model cannot know who holds an office today, a price or a result: what it
learned stops at its training date. Benchmarks on 3B-class local models
showed that with a short excerpt and its source in the prompt they answer
correctly; without it they state stale facts as current.

Privacy rules (also in PRIVACY.md):
  • On by default since 2.1, turned off in Settings › AI (web_lookup).
  • Only for questions recognized below: time-sensitive ones (office
    holders, news, prices, versions, weather, results) and, since 3.5,
    technical questions about Linux and this system.
  • Only the question is sent, shortened to its key words: never the chat
    history, never files, never anything else.
  • Only public APIs without a key: Wikipedia (search + page extract), the
    ArchWiki (title search + page introduction) and, if the user also turns
    it on, DuckDuckGo Instant Answer. No scraping of search result pages.
    The manual pages come from this computer and need no network. Since
    6.0 also Wikidata, Wiktionary and Open Library for the questions
    sources/lookup.py recognizes (facts, words, books).
  • The answer shows its sources; with none found, the model is told so and
    says that it could not check.
  • 5-second limit, size limit, no cookies, a clear User-Agent.

Since 5.0 the same switch (web_lookup) also rules "today's facts", in the
package sources/: the weather (a free forecast service), the news (the feeds the user
chose, read like a feed reader), a web page the user gave the address of.
This module adds what they share: network() tells the screen that a request
is leaving the computer, Wikipedia gets at most three requests at a time and
is left alone for as long as it asks (Retry-After), and after an answer from
a Wikipedia article the whole article can be read for the next questions on
the same topic (followup).
"""
from __future__ import annotations

import contextlib
import math
import re
import threading
import time
import urllib.error
import urllib.parse
from collections import OrderedDict
from dataclasses import dataclass
from datetime import date, datetime, timezone

from i18n import tr
from i18n_data import load

from .agent.state import fold
from .providers.base import CancelToken, Canceled, get_json

# The Italian and English words and patterns below are language data:
# websearch.json (see i18n_data.py)
_DATA = load("websearch")

SETTING_ENABLED = "web_lookup"            # bool, default True (since 2.1)
SETTING_DECLINED = "web_lookup_declined"  # «No» to the one-time question: don't ask again
SETTING_DDG = "web_lookup_ddg"            # also DuckDuckGo Instant Answer, default False

TIMEOUT = 5.0                 # seconds per service
MAX_BYTES = 512 * 1024        # a reply larger than this is discarded
MAX_SOURCES = 3
SNIPPET_CHARS = 700
# local model (Ollama): 2 excerpts of 400 characters, about 250 tokens to read
LOCAL_SOURCES = 2
LOCAL_SNIPPET_CHARS = 400
def _user_agent() -> str:
    """The web User-Agent, "ZETA-RAYS/<version> (…)": the version comes from
    /etc/os-release."""
    try:
        from system.release import product_token
        token = product_token()
    except Exception:  # noqa: BLE001 - the lookup works without it
        token = "ZETA-RAYS"
    return "%s (https://zetarays.org; ZETA assistant web lookup)" % token


USER_AGENT = _user_agent()
# every request for JSON to a public source (here and in sources/)
JSON_HEADERS = {"User-Agent": USER_AGENT, "Accept": "application/json"}


@dataclass
class Source:
    title: str
    url: str
    snippet: str
    retrieved: str            # ISO date of the lookup
    site: str = ""
    # False: used for this answer only, never saved for later (a forecast is
    # stale tomorrow; the text of a page the user asked to read is theirs)
    keep: bool = True


def worth_keeping(sources) -> list:
    """The sources the store may keep for a later, offline answer."""
    return [s for s in sources or [] if getattr(s, "keep", True)]


# ------------------------------------------------------ the network indicator
# Every request that leaves the computer (here and in sources/) runs inside
# network(site): the listener, set by the screen through Assistant.on_network,
# is called with the site name when the request starts and with None when the
# last request in flight has ended, so a small light can show that ZETA is
# looking online, and where.
_listener = None
_in_flight = 0
_flight_lock = threading.Lock()


def set_network_listener(fn) -> None:
    global _listener
    _listener = fn


def network_listener():
    return _listener


def _tell(site) -> None:
    fn = _listener
    if fn is None:
        return
    try:
        fn(site)
    except Exception:  # noqa: BLE001 - an indicator must never break a lookup
        pass


@contextlib.contextmanager
def network(site: str):
    """Mark a request to `site` (a host name, without the address)."""
    global _in_flight
    with _flight_lock:
        _in_flight += 1
    _tell(site)
    try:
        yield
    finally:
        with _flight_lock:
            _in_flight -= 1
            last = _in_flight == 0
        if last:
            _tell(None)


# --------------------------------------------------------------- settings
def enabled(settings: dict) -> bool:
    """On unless the user turned it off (Settings › AI) or once answered
    "No" to the question that earlier versions asked."""
    if settings.get(SETTING_DECLINED):
        return False
    return bool(settings.get(SETTING_ENABLED, True))


def mode(settings: dict) -> str:
    """"on" or "off". ("ask", the one-time question of the first 2.1
    builds, is kept by the assistant for a setting written by hand.)"""
    if settings.get(SETTING_ENABLED) == "ask" and not settings.get(SETTING_DECLINED):
        return "ask"
    return "on" if enabled(settings) else "off"


def services(settings: dict) -> list[str]:
    """The services the question would be sent to."""
    return ["Wikipedia"] + (["DuckDuckGo"] if settings.get(SETTING_DDG) else [])


def save_choice(choice: str) -> None:
    """The answer to «Search the web?»: "always" turns the lookup on, "no"
    stops the question from coming back, "yes" is for this question only."""
    if choice not in ("always", "no"):
        return
    from .registry import update_settings

    def change(s):
        if choice == "always":
            s[SETTING_ENABLED] = True
            s.pop(SETTING_DECLINED, None)
        else:
            s[SETTING_DECLINED] = True
    update_settings(change)


# ------------------------------------------------- time-sensitive questions
# The patterns name the offices ({offices}), news, prices, software versions
# and releases, weather, sports results and elections.
_OFFICES = _DATA["offices"]
_PATTERNS = [p.replace("{offices}", _OFFICES) for p in _DATA["patterns"]]
# questions answered by the clock in the prompt, not by the web
_CLOCK = _DATA["clock"]
# words meaning "now" that keep a question current even when it names a year
_NOW_WORDS = _DATA["now_words"]
_RX = [re.compile(p, re.IGNORECASE) for p in _PATTERNS]
_RX_CLOCK = re.compile(_CLOCK, re.IGNORECASE)
_RX_NOW = re.compile(_NOW_WORDS, re.IGNORECASE)
_RX_YEAR = re.compile(r"\b(1[5-9]\d\d|20\d\d)\b")


def is_time_sensitive(text: str, today: date | None = None) -> bool:
    """True for questions whose answer can change over time."""
    t = (text or "").strip()
    if len(t) < 6 or _RX_CLOCK.search(t):
        return False
    if not any(rx.search(t) for rx in _RX):
        return False
    # «who won the 1998 World Cup»: about the past, the model may know it
    year = (today or date.today()).year
    years = [int(y) for y in _RX_YEAR.findall(t)]
    if years and max(years) < year - 1 and not _RX_NOW.search(t):
        return False
    return True


# Italian and English words dropped from a search query
_STOP = set(_DATA["stop_words"])


# 6.0 a sentence about the user's own life is never looked up online, not
# even reduced to its key words (lookup.json: personal, personal_event)
_LOOKUP = load("lookup")
_POSSESSIVE = re.compile(_LOOKUP["personal"], re.IGNORECASE)


def _personal_event(data: dict):
    """One pattern of all lookup.json personal_event patterns, {part}
    names filled in."""
    parts = data["parts"]
    patterns = []
    for p in data["patterns"]:
        for name, value in parts.items():
            p = p.replace("{%s}" % name, value)
        patterns.append("(?:%s)" % p)
    return re.compile("|".join(patterns), re.IGNORECASE)


_PERSONAL_EVENT = _personal_event(_LOOKUP["personal_event"])


def _plain(text: str) -> str:
    """One kind of apostrophe and no accents, capitals kept (fold() letter
    by letter): the markers ignore capitals except where they tell a name
    from a pronoun («Elizabeth I was born» against «bank I owe»)."""
    letters = []
    for c in str(text or "").replace("’", "'"):
        plain = fold(c)
        letters.append(plain.upper() if c.isupper() else plain)
    return "".join(letters)


def about_the_user(text: str) -> bool:
    """The words speak of the user: a possessive («my doctor», «my son») or
    a personal event, relation or place («where I had chemotherapy», «the
    bank I owe», «the hospital that treated me»), in every language of
    lookup.json. A first-person pronoun alone is not one: «where can I go
    skiing?» and the title «let me be» are public."""
    text = _plain(text)
    return bool(_POSSESSIVE.search(text) or _PERSONAL_EVENT.search(text))


def make_query(text: str, max_words: int = 8) -> str:
    """The question reduced to its key words: shorter, and nothing personal
    beyond what the user asked."""
    t = re.sub(r"[\"“”«»?!.,;:()\[\]{}]", " ", text or "")
    t = re.sub(r"\b([A-Za-z]{1,3})['’]", r"\1 ", t)          # elided article: split it off
    words = [w for w in t.split() if w.lower() not in _STOP]
    return " ".join(words[:max_words])[:100]


# Italian words that reveal an Italian question
_IT_HINT = re.compile(_DATA["it_hint"])
# "I" only as a capital: a lowercase "i" is also an Italian article
_EN_HINT = re.compile(r"(?i)\b(?:who|what|which|how|when|where|why|is|are|the|of|today|current|"
                      r"a|an|my|your|you|me|write|please|this|that|with|and|for|tell|can|do|"
                      r"show|open|much|many|am|using|have|use)\b|\b(?-i:I)\b")


def clear_language(text: str) -> str:
    """"it" or "en" when the question clearly is in that language, else ""."""
    it, en = len(_IT_HINT.findall(text or "")), len(_EN_HINT.findall(text or ""))
    if it >= 1 and it > en:
        return "it"
    if en >= 1 and en > it:
        return "en"
    return ""


def question_language(text: str, default: str = "en") -> str:
    """"it" or "en" (the two Wikipedias used); other languages: the default
    if it is one of them, else English. With no hint word either way, the
    shape of the words decides when it is clear (word_shape_language)."""
    it, en = len(_IT_HINT.findall(text or "")), len(_EN_HINT.findall(text or ""))
    if it > en:
        return "it"
    if en > it:
        return "en"
    return word_shape_language(text) or (default if default in ("it", "en") else "en")


# ANS 20 Dec: «holidays in Germany in 2027» has no hint word of either
# language, so no reply language was set and the model followed the Italian
# exchange before it (VM-F). Italian words end in a vowel almost always;
# English words often end in a consonant or "y" and use w, k, "th".
_SHAPE_WORD = re.compile(r"[^\W\d_]{4,}")
_IT_END = re.compile(r"[aiouàèéìíòóù]$")
_EN_MARK = re.compile(r"(?:[bcdfghjklmnpqrstvwxyz]$|[wk]|th|sh|ck|ee|oo)")


def word_shape_language(text: str) -> str:
    """"it" or "en" from the shape of the words, when they agree clearly;
    "" for a word or two, numbers, names alone («John Smith», «ok»): at
    least one lowercase word must speak."""
    words = _SHAPE_WORD.findall(text or "")
    it = en = 0
    lowercase = False
    for w in words:
        low = w.lower()
        vote = "it" if _IT_END.search(low) else "en" if _EN_MARK.search(low) else ""
        if not vote:
            continue
        lowercase = lowercase or w == low
        if vote == "it":
            it += 1
        else:
            en += 1
    if not lowercase:
        return ""
    if en >= 2 and it == 0 or en >= 3 and en >= 3 * it:
        return "en"
    if it >= 2 and en == 0 or it >= 3 and it >= 3 * en:
        return "it"
    return ""


def reply_language(text: str) -> str:
    """The language the answer to `text` must be in: clear_language, else
    the shape of the words; "" when the question does not show it (then
    the conversation's language goes on)."""
    lang = clear_language(text)
    if lang:
        return lang
    it, en = len(_IT_HINT.findall(text or "")), len(_EN_HINT.findall(text or ""))
    return word_shape_language(text) if it == en else ""


# ANS 20 Dec: explanations and the encyclopedia. «Explain in two sentences
# why the sky is blue» searched Wikipedia for the whole phrase and got
# "Copula (linguistics)" (its lead quotes "The sky is blue") and "Nebra sky
# disc"; the model then said "the sources found do not say". An article is
# kept for an explanation only when its title shares a key word of the
# question and its title and excerpt hold all of them.
_EXPLAIN = re.compile(_DATA["explain_ask"])
_REQUEST_WORDS = set(_DATA["request_words"])
ENCYCLOPEDIA_SITES = ("wikipedia.org", "encyclopedia")      # the offline one: encyclopedia.SITE


def is_explanation(text: str) -> bool:
    """«why …», «how does …», «explain …» (websearch.json explain_ask)."""
    return bool(_EXPLAIN.search(text or ""))


def key_stems(text: str) -> set:
    """The words that say what the question is about, as stems: no
    question words, no words of the request's form («in two sentences»)."""
    t = re.sub(r"\b([A-Za-z]{1,3})['’]", r"\1 ", text or "")
    words = [w.lower() for w in _WORD.findall(t)]
    return {w[:5] for w in words
            if len(w) > 2 and not w.isdigit() and w not in _STOP and w not in _REQUEST_WORDS}


def encyclopedia_sources(sources, sites=ENCYCLOPEDIA_SITES) -> list:
    """The sources that are encyclopedia articles (Wikipedia, the offline one)."""
    return [s for s in sources or []
            if any((getattr(s, "site", "") or "").lower().endswith(x) for x in sites)]


def related_sources(text: str, sources, sites=ENCYCLOPEDIA_SITES) -> list:
    """The sources that are about the question: those of other sites stay
    as they are; an encyclopedia article stays when its title shares a key
    word and title and excerpt hold all of them."""
    stems = key_stems(text)
    if not stems:
        return list(sources or [])
    kept = []
    for s in sources or []:
        site = (getattr(s, "site", "") or "").lower()
        if not any(site.endswith(x) for x in sites):
            kept.append(s)
            continue
        title = (getattr(s, "title", "") or "").lower()
        body = title + " " + (getattr(s, "snippet", "") or "").lower()
        if any(st in title for st in stems) and all(st in body for st in stems):
            kept.append(s)
    return kept


# ------------------------------------------------------------- the lookup
# A few recent answers, so that asking the same thing twice does not query
# the services again. Bounded in size and in time.
_CACHE: "OrderedDict[tuple, tuple[float, list[Source]]]" = OrderedDict()
_CACHE_SIZE = 32
_CACHE_TTL = 600.0
_cache_lock = threading.Lock()

# words that mark a sentence about the present
_CURRENT = re.compile(_DATA["current"])


def _sentences(text: str) -> list[str]:
    text = re.sub(r"\s+", " ", text or "").strip()
    return [s for s in re.split(r"(?<=[.!?])\s+(?=[A-ZÀ-Ý0-9«“\"(])", text) if s]


def best_excerpt(extract: str, query: str, limit: int = SNIPPET_CHARS) -> str:
    """The definition (first sentence) plus the sentences that best match the
    question, preferring those about the present («the current president
    is …», usually far from the start of the article)."""
    sents = _sentences(extract)
    if not sents:
        return ""
    stems = word_stems(query)
    scored = []
    for i, s in enumerate(sents[1:], 1):
        low = s.lower()
        score = sum(1 for st in stems if st in low)
        if score and _CURRENT.search(s):
            score += 2
        if score:
            scored.append((score, i))
    # best sentences first, as long as they fit; then back in article order
    room = limit - len(sents[0])
    chosen = []
    for _score, i in sorted(scored, key=lambda x: (-x[0], x[1])):
        if len(chosen) == 2:
            break
        if len(sents[i]) + 3 <= room:
            chosen.append(i)
            room -= len(sents[i]) + 3
    chosen.sort()
    out, last = sents[0], 0
    for i in chosen:
        sep = " " if i == last + 1 else " … "
        if len(out) + len(sep) + len(sents[i]) > limit:
            break
        out += sep + sents[i]
        last = i
    return out[:limit]


_LANG_OK = re.compile(r"^[a-z]{2,3}$")


def language_code(lang) -> str:
    """`lang` when it is a plain language code ("it", "en", "fur"), else "":
    the one check before a language goes into an address."""
    return lang if isinstance(lang, str) and _LANG_OK.match(lang) else ""

# Wikipedia's rules for API clients: a descriptive User-Agent (above), few
# requests at a time, and when the servers answer "later" (429 or 503 with
# Retry-After) no new request before that time.
WIKI_PARALLEL = 3
RETRY_AFTER_DEFAULT = 60.0        # "later" without saying when
RETRY_AFTER_MAX = 86400.0
_wiki_slots = threading.BoundedSemaphore(WIKI_PARALLEL)


def retry_after_seconds(value, now: datetime | None = None) -> float:
    """The wait asked by a Retry-After header: a number of seconds or an HTTP
    date. Unreadable or missing: RETRY_AFTER_DEFAULT."""
    value = str(value or "").strip()
    if not value:
        return RETRY_AFTER_DEFAULT
    if re.fullmatch(r"\d{1,9}", value):
        return min(float(value), RETRY_AFTER_MAX)
    try:
        from email.utils import parsedate_to_datetime
        when = parsedate_to_datetime(value)
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        wait = (when - (now or datetime.now(timezone.utc))).total_seconds()
    except (TypeError, ValueError, OverflowError):
        return RETRY_AFTER_DEFAULT
    return max(0.0, min(wait, RETRY_AFTER_MAX))


class Pauses:
    """How long each service asked to be left alone: a 429 or 503 with
    Retry-After (a missing or unreadable value: RETRY_AFTER_DEFAULT). The one
    record for Wikipedia and the keyless sources (sources/keyless.py)."""

    def __init__(self):
        self._until: dict = {}             # site -> time.monotonic() before which nothing is sent
        self._lock = threading.Lock()

    def left(self, site: str) -> float:
        """Seconds `site` still asked to be left alone (0: it can be asked)."""
        with self._lock:
            return max(0.0, self._until.get(site, 0.0) - time.monotonic())

    def note(self, site: str, error: Exception) -> None:
        """Remember the wait an error asked for, when it asked one."""
        if isinstance(error, urllib.error.HTTPError) and error.code in (429, 503):
            wait = retry_after_seconds(error.headers.get("Retry-After") if error.headers else "")
            with self._lock:
                self._until[site] = max(self._until.get(site, 0.0), time.monotonic() + wait)

    def clear(self) -> None:
        with self._lock:
            self._until.clear()


PAUSES = Pauses()
WIKIMEDIA = "wikipedia.org"       # one pause for every Wikimedia site (one budget)


def wiki_paused() -> float:
    """Seconds Wikipedia still asked to be left alone (0 = it can be asked)."""
    return PAUSES.left(WIKIMEDIA)


def _wiki_json(url: str, token: CancelToken | None, max_bytes: int = MAX_BYTES, site: str = "wikipedia.org"):
    """One request to a Wikipedia API, inside its rules. One retry for a
    broken connection or a gateway error, none after "later". Since 6.0 the
    other Wikimedia sites (Wikidata, Wiktionary: sources/) share the same
    budget and the same pause; `site` is the name the screen shows."""
    if wiki_paused() > 0:
        raise OSError("Wikipedia asked to wait")
    if not _wiki_slots.acquire(timeout=TIMEOUT):
        raise OSError("too many Wikipedia requests at once")
    try:
        for attempt in (0, 1):
            try:
                with network(site):
                    return get_json(url, JSON_HEADERS, timeout=TIMEOUT, max_bytes=max_bytes, token=token,
                                    retries=0)
            except urllib.error.HTTPError as e:
                if e.code in (429, 503):
                    PAUSES.note(WIKIMEDIA, e)
                    raise
                if e.code in (502, 504) and attempt == 0:
                    continue
                raise
            except OSError as e:
                reason = getattr(e, "reason", e)
                if isinstance(reason, (ConnectionResetError, ConnectionAbortedError)) and attempt == 0:
                    continue
                raise
        raise OSError("unreachable")
    finally:
        _wiki_slots.release()


# Which article answers: the search's first hit is often weak («first emperor
# of Rome» gave a baseball team called Rome Emperors). Among a few candidates
# (one request) the one with most of the words wins, then the one titled
# exactly so, an article about a person when the subject is a role, the one
# with the words nearest each other, and last the most read.
WIKI_CANDIDATES = 6
_RANK = _DATA["article_rank"]
_RX_PERSON = re.compile(_RANK["person"], re.IGNORECASE)
_RX_PERSON_INTRO = re.compile(_RANK["person_intro"])
_WORD = re.compile(r"\w+")


def _rank_key(page: dict, stems: set, words_asked: set, person: bool):
    """Sort key of a candidate article (smaller is better)."""
    extract = str(page.get("extract") or "")
    text = " ".join((str(page.get("title", "")), str(page.get("description") or ""), extract[:3000])).lower()
    words = _WORD.findall(text)
    found = sum(1 for st in stems if st in text)
    near = max((len({st for st in stems for w in words[i:i + 6] if w.startswith(st)})
                for i in range(max(1, len(words) - 5))), default=0)
    full_title = str(page.get("title", ""))
    title = re.sub(r"\s*\(.*\)$", "", full_title)                      # «Mercury (planet)»
    # the article named just like the question: not «Mercury 7», nor a
    # qualified one («Beethoven (film)»), which only the views order
    exact = title == full_title and set(_WORD.findall(title.lower())) == words_asked
    in_title = sum(1 for w in _WORD.findall(title.lower()) if any(w.startswith(st) for st in stems))
    is_person = bool(_RX_PERSON_INTRO.search(extract))
    views = sum(v or 0 for v in (page.get("pageviews") or {}).values())
    return (-found, -exact, -(person and is_person), -near, -in_title, -int(math.log10(views + 1)),
            page.get("index", 99))


def word_stems(query: str) -> set:
    """The first five letters of each word of more than two: a word also
    finds its other endings (also for the offline encyclopedia)."""
    return {w.lower()[:5] for w in query.split() if len(w) > 2}


def _words(text: str) -> set:
    return {w for w in _WORD.findall(text.lower()) if len(w) > 2}


def rank_articles(pages: list, query: str) -> list:
    """The search's pages, best first, without disambiguation pages. Short
    stems: a word also finds its other endings («Rome», «Roman»), in Italian
    too (singular and plural)."""
    stems = {w[:max(3, min(4, len(w) - 1))] for w in _words(query)}
    person = bool(_RX_PERSON.search(query))
    pages = [p for p in pages if "disambiguation" not in (p.get("pageprops") or {})]
    asked = set(_WORD.findall(query.lower()))
    return sorted(pages, key=lambda p: _rank_key(p, stems, asked, person))


def _wikipedia(query: str, lang: str, token: CancelToken | None, limit: int,
               snippet: int = SNIPPET_CHARS) -> list[Source]:
    lang = language_code(lang) or "en"
    params = {"action": "query", "format": "json", "formatversion": "2", "generator": "search",
              "gsrsearch": query, "gsrlimit": str(WIKI_CANDIDATES),
              "prop": "extracts|info|description|pageprops|pageviews", "ppprop": "disambiguation",
              "pvipdays": "7", "exintro": "1", "explaintext": "1", "exlimit": str(WIKI_CANDIDATES),
              "inprop": "url", "redirects": "1"}
    url = "https://%s.wikipedia.org/w/api.php?%s" % (lang, urllib.parse.urlencode(params))
    data = _wiki_json(url, token)
    pages = (data.get("query") or {}).get("pages") or [] if isinstance(data, dict) else []
    today = date.today().isoformat()
    stems_asked = word_stems(query)
    out = []
    for p in rank_articles(pages, query):
        if len(out) >= limit:
            break
        title, link = str(p.get("title", ""))[:200], str(p.get("fullurl", ""))
        if not title or not link.startswith("https://"):
            continue
        # after the top result, only pages that share most of the key words
        # (a search for the president also returns unrelated US articles)
        text = (title + " " + p.get("extract", "")[:3000]).lower()
        if out and stems_asked and sum(1 for st in stems_asked if st in text) < 0.6 * len(stems_asked):
            continue
        out.append(Source(title=title, url=link, snippet=best_excerpt(p.get("extract", ""), query, snippet),
                          retrieved=today, site="%s.wikipedia.org" % lang))
    return out


def _duckduckgo(query: str, token: CancelToken | None) -> list[Source]:
    params = {"q": query, "format": "json", "no_html": "1", "skip_disambig": "1",
              "no_redirect": "1", "t": "zetarays"}
    url = "https://api.duckduckgo.com/?" + urllib.parse.urlencode(params)
    with network("duckduckgo.com"):
        data = get_json(url, JSON_HEADERS, timeout=TIMEOUT, max_bytes=MAX_BYTES, token=token)
    if not isinstance(data, dict):
        return []
    text = str(data.get("AbstractText") or data.get("Answer") or "").strip()
    link = str(data.get("AbstractURL") or "")
    if not text or not link.startswith("https://"):
        return []
    title = str(data.get("Heading") or data.get("AbstractSource") or "DuckDuckGo")[:200]
    return [Source(title=title, url=link, snippet=text[:SNIPPET_CHARS],
                   retrieved=date.today().isoformat(), site="duckduckgo.com")]


# --------------------------------------------------------------- technical
# Questions about Linux and this system ("what does systemctl mask do", "apt
# says permission denied"): first the manual page of the command named in the
# question, which is on this computer (offline, the exact documentation of
# the installed version), then the ArchWiki, the most complete Linux
# documentation with a search API. Sources are shown with the answer, like
# the Wikipedia ones; nothing else of the conversation is sent.
_RX_TECH = re.compile(_DATA["technical"])
_RX_TECH_ASK = re.compile(_DATA["technical_ask"])
_RX_COMMAND = re.compile(r"\b([a-z][a-z0-9_.+-]{1,30})\b")


def is_technical(text: str) -> bool:
    t = (text or "").strip()
    return len(t) >= 8 and bool(_RX_TECH.search(t)) and bool(_RX_TECH_ASK.search(t))


def _man_page(text: str) -> list[Source]:
    """NAME and the start of DESCRIPTION of the first command of the question
    that has a manual page here."""
    import shutil
    import subprocess
    if not shutil.which("man"):
        return []
    for word in _RX_COMMAND.findall(text.lower()):
        if len(word) < 2 or word in _STOP or not shutil.which(word):
            continue
        try:
            out = subprocess.run(["man", "-P", "cat", word], capture_output=True, text=True, timeout=4,
                                 env={"MANWIDTH": "100", "LC_ALL": "C.UTF-8", "PATH": "/usr/bin:/bin"}).stdout
        except (OSError, subprocess.SubprocessError):
            continue
        if not out:
            continue
        lines = [l.strip() for l in out.splitlines()]
        try:
            name = " ".join(lines[lines.index("NAME") + 1:lines.index("NAME") + 3]).strip()
        except ValueError:
            name = ""
        desc = ""
        if "DESCRIPTION" in lines:
            i = lines.index("DESCRIPTION") + 1
            desc = " ".join(l for l in lines[i:i + 12] if l and l.isupper() is False)
        snippet = (name + ". " + desc).strip()[:LOCAL_SNIPPET_CHARS]
        if snippet:
            return [Source(title="man %s" % word, url="man:%s" % word, snippet=snippet,
                           retrieved=date.today().isoformat(), site=tr("manual page (this computer)"))]
    return []


# the ArchWiki page of the topics people ask about most (its full-text search
# ranks hardware pages and translations first); other topics: title search
ARCHWIKI_TOPICS = {
    "systemctl": "Systemd", "journalctl": "Systemd/Journal", "systemd": "Systemd",
    "wifi": "Network configuration/Wireless", "wi-fi": "Network configuration/Wireless",
    "networkmanager": "NetworkManager", "nmcli": "NetworkManager", "grub": "GRUB",
    "ssh": "OpenSSH", "sshd": "OpenSSH", "nftables": "Nftables", "iptables": "Iptables",
    "ufw": "Uncomplicated Firewall", "pipewire": "PipeWire", "pulseaudio": "PulseAudio",
    "hyprland": "Hyprland", "wayland": "Wayland", "fstab": "Fstab", "cron": "Cron",
    "crontab": "Cron", "flatpak": "Flatpak", "nvidia": "NVIDIA", "bash": "Bash", "zsh": "Zsh",
    "swap": "Swap", "sudo": "Sudo", "kernel": "Kernel", "mount": "Fstab", "chmod": "File permissions and attributes",
    "chown": "File permissions and attributes", "dpkg": "Pacman/Rosetta", "apt": "Pacman/Rosetta",
}
_WIKI_TEMPLATE = re.compile(r"\{\{[^{}]*\}\}")
_WIKI_LINK = re.compile(r"\[\[(?:[^|\]]*\|)?([^\]]*)\]\]")


def _wikitext_intro(text: str) -> str:
    for _ in range(3):                       # nested templates
        text = _WIKI_TEMPLATE.sub("", text)
    # categories and the links to the same page in other languages
    text = re.sub(r"\[\[(?:Category|[a-z]{2}(?:-[a-z]+)?):[^\]]*\]\]", "", text)
    text = _WIKI_LINK.sub(r"\1", text)
    text = re.sub(r"\[https?://\S+ ([^\]]*)\]", r"\1", text)   # external links: their text
    text = re.sub(r"^:+", "", text, flags=re.M)                      # indented quotes
    text = re.sub(r"'{2,}", "", text)
    text = re.sub(r"<[^>]+>", "", text)
    lines = [l.strip() for l in text.splitlines() if l.strip() and not l.startswith(("[[", "{{", "|", "#", "__"))]
    return " ".join(lines)


def _archwiki(text: str, token: CancelToken | None) -> list[Source]:
    words = [w.lower() for w in _RX_TECH.findall(text)]
    title = next((ARCHWIKI_TOPICS[w] for w in words if w in ARCHWIKI_TOPICS), "")
    if not title and words:
        params = {"action": "opensearch", "format": "json", "search": words[0], "limit": "5", "namespace": "0"}
        with network("wiki.archlinux.org"):
            data = get_json("https://wiki.archlinux.org/api.php?" + urllib.parse.urlencode(params), JSON_HEADERS,
                            timeout=TIMEOUT, max_bytes=MAX_BYTES, token=token)
        titles = data[1] if isinstance(data, list) and len(data) > 1 else []
        title = next((t for t in titles if "(" not in t), "")
    if not title:
        return []
    params = {"action": "parse", "format": "json", "page": title, "prop": "wikitext", "section": "0",
              "redirects": "1"}
    with network("wiki.archlinux.org"):
        data = get_json("https://wiki.archlinux.org/api.php?" + urllib.parse.urlencode(params), JSON_HEADERS,
                        timeout=TIMEOUT, max_bytes=MAX_BYTES, token=token)
    parse = data.get("parse", {}) if isinstance(data, dict) else {}
    intro = _wikitext_intro(str((parse.get("wikitext") or {}).get("*", "")))
    if not intro:
        return []
    page = str(parse.get("title") or title)
    return [Source(title="ArchWiki: " + page, url="https://wiki.archlinux.org/title/" +
                   urllib.parse.quote(page.replace(" ", "_")), snippet=best_excerpt(intro, text, LOCAL_SNIPPET_CHARS),
                   retrieved=date.today().isoformat(), site="wiki.archlinux.org")]


def technical_lookup(text: str, settings: dict, token: CancelToken | None = None,
                     online: bool = True) -> list[Source]:
    """The manual page (always, offline) and, when online lookups are on,
    the ArchWiki. Network errors just leave the manual page."""
    sources = _man_page(text)
    if online:
        try:
            sources += _archwiki(text, token)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            pass
    return sources[:LOCAL_SOURCES + 1]


def lookup(text: str, settings: dict, lang: str = "en",
           token: CancelToken | None = None, compact: bool = False) -> tuple[list[Source], bool]:
    """(sources, reachable). reachable False = every service failed (offline,
    timeout): the caller says that current facts can't be verified. A
    sentence about the user (about_the_user) is not sent: ([], True).

    compact: for a model running on this computer, fewer and shorter
    excerpts (LOCAL_SOURCES of LOCAL_SNIPPET_CHARS): every character is
    text the processor must read before the first word of the answer."""
    max_sources, snippet = (LOCAL_SOURCES, LOCAL_SNIPPET_CHARS) if compact else (MAX_SOURCES, SNIPPET_CHARS)
    query = make_query(text)
    if not query or about_the_user(text):
        return [], True
    lang = question_language(text, lang)
    use_ddg = bool(settings.get(SETTING_DDG))
    key = (query.lower(), lang, use_ddg, compact)
    now = time.monotonic()
    with _cache_lock:
        hit = _CACHE.get(key)
        if hit and now - hit[0] < _CACHE_TTL:
            _CACHE.move_to_end(key)
            _remember_topic(hit[1])
            return list(hit[1]), True

    results: dict = {}
    failures: list = []

    def run(name, fn, *args):
        try:
            results[name] = fn(*args)
        except Canceled:
            failures.append(name)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            failures.append(name)

    jobs = [threading.Thread(target=run, args=("wiki", _wikipedia, query, lang, token, 2, snippet), daemon=True)]
    if use_ddg:
        jobs.append(threading.Thread(target=run, args=("ddg", _duckduckgo, query, token), daemon=True))
    for j in jobs:
        j.start()
    for j in jobs:
        j.join(TIMEOUT * 2 + 1)
    if token is not None and token.canceled:
        raise Canceled()
    sources = list(results.get("wiki", []))
    # nothing in the question's language: the English Wikipedia
    if not sources and lang != "en" and "wiki" in results:
        run("wiki_en", _wikipedia, query, "en", token, 2, snippet)
        sources = list(results.get("wiki_en", []))
    sources += results.get("ddg", [])
    # same page from two services: keep one
    seen, unique = set(), []
    for s in sources:
        if s.url not in seen:
            seen.add(s.url)
            unique.append(s)
    unique = unique[:max_sources]
    _remember_topic(unique)
    reachable = bool(results) or not failures
    if reachable:
        with _cache_lock:
            _CACHE[key] = (now, unique)
            _CACHE.move_to_end(key)
            while len(_CACHE) > _CACHE_SIZE:
                _CACHE.popitem(last=False)
    return unique, reachable


# ------------------------------------------------------- people and things
# «who was Rita Levi-Montalcini?», «tell me about the Colosseum»: not a fact
# that changes, but a small local model asked from memory mixes up dates and
# invents details. With the lookup on, the start of the Wikipedia article goes
# with the question; with it off the model answers as before.
_RX_ABOUT = [re.compile(p, re.IGNORECASE) for p in _DATA["encyclopedic"]]
_RX_NOT_ABOUT = re.compile(_DATA["encyclopedic_not"], re.IGNORECASE)


def encyclopedic_subject(text: str) -> str:
    """The person or thing a «who is / who was / tell me about» question
    names, "" when the sentence is not one of them (or is about the user,
    about ZETA or about «this»)."""
    t = " ".join((text or "").split()).rstrip(" ?!.")
    for rx in _RX_ABOUT:
        m = rx.match(t)
        if m:
            subject = m.group("subject").strip(" \"“”«»'")
            words = subject.split()
            if not (1 <= len(words) <= 7) or len(subject) < 3 or _RX_NOT_ABOUT.search(subject):
                return ""
            return subject
    return ""


# ------------------------------------------- the whole article, for follow-ups
# After an answer taken from a Wikipedia article, the next questions on the
# same topic («where was she born?», «and when did she win the Nobel?») read
# the article itself: its plain text, cut to the passages that match the
# question. Only the title of the article, which Wikipedia gave, is sent.
TOPIC_SECONDS = 900.0             # how long an article stays "the topic"
PAGE_MAX_BYTES = 2 * 1024 * 1024
PAGE_CHARS = 1600                 # of the article, for the local model (about 450 tokens)
_topic: dict = {}
_page_cache: dict = {}            # (lang, title) -> (time, text)
_RX_FOLLOW_ASK = re.compile(_DATA["followup_ask"], re.IGNORECASE)
_RX_FOLLOW_NOT = re.compile(_DATA["followup_not"], re.IGNORECASE)
_END_SECTIONS = {s.lower() for s in _DATA["wiki_end_sections"]}


def _remember_topic(sources) -> None:
    for s in sources or []:
        m = re.match(r"^([a-z]{2,3})\.wikipedia\.org$", getattr(s, "site", "") or "")
        if m:
            _topic.clear()
            _topic.update(title=s.title, lang=m.group(1), url=s.url, time=time.monotonic())
            return


def topic(now: float | None = None) -> dict | None:
    """The Wikipedia article of the last answer ({title, lang, url}), while
    it is recent."""
    if not _topic:
        return None
    if (time.monotonic() if now is None else now) - _topic["time"] > TOPIC_SECONDS:
        return None
    return dict(_topic)


def forget_topic() -> None:
    _topic.clear()


def is_followup(text: str, title: str) -> bool:
    """True when the question goes on about the article `title`: it names it
    (a word of the title), or it is a short question with no subject of its
    own («where was she born?»). Questions to ZETA or about the user («how
    are you?», «what's my name?») are not."""
    t = " ".join((text or "").split())
    if len(t) < 4 or len(t.split()) > 14:
        return False
    low = t.lower()
    words = [w for w in re.findall(r"[^\W\d_]{4,}", title.lower()) if w not in _STOP]
    if any(w in low for w in words):
        return True
    return bool(_RX_FOLLOW_ASK.search(t)) and not _RX_FOLLOW_NOT.search(t)


def names_another_subject(text: str, article: str) -> bool:
    """True when the question names someone or something (a capitalized
    word after the first) that the article never mentions: «where was Enrico
    Fermi born?» after an article about someone else is a new question."""
    names = re.findall(r"(?<=\s)[A-ZÀ-Ý][\w'’-]{2,}", " ".join((text or "").split()))
    low = (article or "").lower()
    return bool(names) and not any(n.lower() in low for n in names)


def page_excerpt(text: str, question: str, limit: int = PAGE_CHARS) -> str:
    """The passages of an article that answer the question: the opening
    paragraph, then the paragraphs that share most words with the question,
    in the order of the article. With none, the beginning of the article."""
    paragraphs = []
    for line in (text or "").replace("\r", "").split("\n"):
        line = " ".join(line.split())
        if not line:
            continue
        if line.lower() in _END_SECTIONS:      # notes, bibliography, links: nothing to read
            break
        if len(line) >= 60:                    # shorter lines are section titles
            paragraphs.append(line)
    if not paragraphs:
        return ""
    stems = {w.lower()[:5] for w in make_query(question, 12).split() if len(w) > 2}
    first = paragraphs[0][:max(200, limit // 3)]
    room = limit - len(first)
    scored = []
    for i, par in enumerate(paragraphs[1:], 1):
        low = par.lower()
        score = sum(1 for st in stems if st in low)
        if score:
            scored.append((score, i))
    chosen = []
    for _score, i in sorted(scored, key=lambda x: (-x[0], x[1])):
        piece = paragraphs[i][:max(200, limit // 2)]
        if len(piece) + 1 > room:
            continue
        chosen.append((i, piece))
        room -= len(piece) + 1
    if not chosen:                             # nothing matches: the article from its start
        for i, par in enumerate(paragraphs[1:], 1):
            if len(par) + 1 > room:
                break
            chosen.append((i, par))
            room -= len(par) + 1
    return "\n".join([first] + [piece for _i, piece in sorted(chosen)])


def page_text(title: str, lang: str, token: CancelToken | None = None) -> str:
    """The plain text of a Wikipedia article (cached for TOPIC_SECONDS)."""
    lang = language_code(lang) or "en"
    key = (lang, title)
    hit = _page_cache.get(key)
    if hit and time.monotonic() - hit[0] < TOPIC_SECONDS:
        return hit[1]
    params = {"action": "query", "format": "json", "formatversion": "2", "utf8": "1", "prop": "extracts",
              "explaintext": "1", "exsectionformat": "plain", "exlimit": "1", "redirects": "1",
              "titles": title[:200]}
    url = "https://%s.wikipedia.org/w/api.php?%s" % (lang, urllib.parse.urlencode(params))
    data = _wiki_json(url, token, PAGE_MAX_BYTES)
    pages = (data.get("query") or {}).get("pages") or [] if isinstance(data, dict) else []
    text = str(pages[0].get("extract") or "") if pages and isinstance(pages[0], dict) else ""
    _page_cache.clear()                        # one article at a time is enough
    _page_cache[key] = (time.monotonic(), text)
    return text


def followup(text: str, token: CancelToken | None = None) -> list[Source]:
    """For a question that goes on about the last Wikipedia article: that
    article as a Source, cut to what matters for the question. [] when the
    question is not a follow-up, or the article can't be read now."""
    current = topic()
    if not current or not is_followup(text, current["title"]):
        return []
    try:
        body = page_text(current["title"], current["lang"], token)
    except Canceled:
        raise
    except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError):
        return []
    excerpt = "" if names_another_subject(text, body) else page_excerpt(body, text)
    if not excerpt:
        return []
    _topic["time"] = time.monotonic()          # still the topic
    return [Source(title=current["title"], url=current["url"], snippet=excerpt,
                   retrieved=date.today().isoformat(), site="%s.wikipedia.org" % current["lang"])]
