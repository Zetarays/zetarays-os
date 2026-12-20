# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS Intelligence: today's facts (5.0).

What ZETA knows about today, each from a public source that is named with
the answer:

  weather.py   the forecast, told in sentences composed by code
  places.py    the town the weather is for (never located by network address)
  news.py      the headlines of the feeds the user chose (RSS, Atom)
  webpage.py   the text of one web page the user gave the address of
  net.py       the only door to addresses ZETA did not choose: checks, limits
  encyclopedia.py  the offline Wikipedia the user downloaded (6.0): no network
  lookup.py    which source answers a question (6.0): wikidata.py (facts),
               wiktionary.py (words), books.py (Open Library), holidays.py
               and sun.py (public holidays, sunrise and sunset, computed
               here), the Wikipedia article; keyless.py is their request

One switch rules them all: web_lookup, Settings › AI › "Search the web for
current information". Off: nothing here touches the network, and ZETA says
so and how to turn it on. What leaves the computer, and nothing else: the
name of a town and the language of the question (place names), coordinates
rounded to two decimals (forecast), the addresses of the chosen feeds and of
the page asked for, the search words and the article title (Wikipedia, in
websearch.py); since 6.0 the subject of a fact (Wikidata), a word
(Wiktionary), a title or an author (Open Library). Every request runs inside websearch.network(), so the screen
can show that ZETA is looking online, and where.

Weather, headlines and «read me this page» are answered without the model
(agent/cap_knowledge.py). This module is the bridge to the model for the
rest: answer() takes «summarize <address>» and «tell me more about the
second one» before anything else looks at the sentence; context() gives the
model, as Sources, the page just read, the forecast just told, the headlines
or the Wikipedia article a question goes on about.
"""
from __future__ import annotations

from i18n import language, speaking_language, tr

from .. import websearch
from ..agent.state import norm_request
from ..lazy import lazy_module
from ..providers.base import Canceled

# loaded at the first use: «from intelligence.sources import weather» (the
# greeting, the Today page) does not pull in the others
encyclopedia, lookup, news, places, weather, webpage = (
    lazy_module("." + name, __name__) for name in ("encyclopedia", "lookup", "news", "places", "weather", "webpage"))


def online(settings: dict | None = None) -> bool:
    """True when the user lets ZETA look online (the web_lookup switch)."""
    if settings is None:
        from ..registry import load_settings
        settings = load_settings()
    return websearch.mode(settings) == "on"


def off_text() -> str:
    return tr("Looking online is turned off, so I can't check the weather, the news or a web page. "
              "To turn it on: Settings › AI › “Search the web for current information”.")


def reply_language() -> str:
    """The language of this answer ("it", "en"…)."""
    return speaking_language() or language()


def _page_chars(provider) -> int:
    """How much page text the local model is given: what it reads in
    reasonable time on this computer (the same budget as a file)."""
    from .. import reading
    config = provider.config
    return reading.budget(config.context, config.max_tokens) * reading.CHARS_PER_TOKEN


def answer(assistant, text: str, on_text=None, confirm=None, consent=None, allow_ai: bool = True):
    """«read me this page: <address>», «summarize <address>», «tell me more
    about the second one» (after the headlines). None = none of them.

    Reading is done without the model (the capability read_page: title and
    beginning of the text). For a summary or a question the page is fetched
    here and handed to the model as a Source, for this question only."""
    from ..agent import agent as _agent
    from ..agent import state as S
    webpage.heard(text)
    request = webpage.request(text, S.norm)
    headline = None
    if request is None:
        listed = news.listed()
        pick = news.which(norm_request(text), len(listed)) if listed else None
        if pick is None:
            return None
        headline = listed[pick[1]]
        mode, url, typed = ("read" if pick[0] == "read" else "ask"), headline.link, False
    else:
        mode, url, typed = request[0], request[1], True
    if not online():
        return off_text()
    if mode == "read" or not allow_ai:
        out = _agent.run_all([("read_page", {"url": url, "typed": typed})], confirm, origin="local")
        assistant.memory.save_turn(text, out, operation=True)
        return out
    try:
        page = webpage.read(url, typed=typed, token=assistant._token)
    except webpage.PageError as e:
        return str(e)
    except Canceled:
        assistant.last_turn["canceled"] = True
        return tr("Request canceled.")
    config = assistant.provider.config
    usual = config.max_tokens
    from .. import reading
    config.max_tokens = max(usual or 0, reading.ANSWER_TOKENS)     # a summary needs room
    assistant._given_sources = [webpage.as_source(page, _page_chars(assistant.provider))]
    question = text if headline is None else "%s %s" % (text.rstrip(), tr("(the article in source 1)"))
    try:
        return assistant.ask(question, on_text=on_text, confirm=confirm, consent=consent)
    finally:
        config.max_tokens = usual
        assistant._given_sources = None


def context(assistant, text: str, settings: dict):
    """What the model is given to answer `text`, when it is about one of
    today's facts: ("sources" | "failed", sources, []) like
    Assistant._web_context, or None to leave the question to the usual flow.

    In order: the page fetched by answer(); the page just read («summarize
    it»); the forecast (a question about the weather that was not answered
    by code, or one that goes on from the forecast just told); the
    headlines (a question about the news); a fact, a word or a book
    (lookup.py); the holidays, worked out here also offline; the offline encyclopedia; the Wikipedia article
    about a person, a thing or an idea; the whole article for a question
    that goes on about it."""
    given = getattr(assistant, "_given_sources", None)
    if given:
        assistant._given_sources = None
        return "sources", given, []
    try:
        found = lookup.local(text)                 # 6.0 public holidays, computed here
    except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError):
        found = None                               # a broken package: the model answers
    if found is not None:
        return found
    if not online(settings):
        found = encyclopedia.lookup(text)          # 6.0 the offline encyclopedia needs no network
        return ("sources", found, []) if found else None
    token = getattr(assistant, "_token", None)
    t = norm_request(text)
    from ..agent import state as S
    try:
        page = webpage.last()
        if page is not None and webpage.is_followup(text, S.norm):
            return "sources", [webpage.as_source(page, _page_chars(assistant.provider))], []
        told = weather.last()
        from ..agent.followup import weather_when
        if weather.is_weather(t) or (told is not None and (weather.is_followup(t) or weather_when(t))):
            if told is None:
                place = places.load()
                if place is None:
                    return None
                try:
                    told, _stale = weather.get(place, token=token)
                except weather.WeatherError:
                    return "failed", [], []
            return "sources", [weather.as_source(told)], []
        sensitive = websearch.is_time_sensitive(text)
        if sensitive and news.mentions_news(t):
            found = _headlines_about(text, settings, token)
            return ("sources", found, []) if found else None
        # 6.0 facts, words, books (lookup.py): also for a question
        # about something that changes («who is the CEO of …»)
        found = lookup.context(text, settings, token)
        if found is not None:
            return found
        if sensitive or websearch.is_technical(text):
            return None
        found = encyclopedia.lookup(text)          # 6.0 when downloaded, before the network
        if found:
            return "sources", found, []
        # a person, a thing, an idea: the Wikipedia article (lookup.py, the
        # encyclopedia route: «who was …», «what is …», «explain …»)
        found = lookup.context(text, settings, token, topics=True)
        if found is not None:
            return found
        found = websearch.followup(text, token)
        return ("sources", found, []) if found else None
    except Canceled:
        return None                # ask() sees the canceled turn right after


def _headlines_about(text: str, settings: dict, token) -> list:
    """Up to three headlines for a question about the news: the ones that
    share a word with it, else the newest."""
    feeds = news.chosen(settings, reply_language())
    if not feeds:
        return []
    reading = news.read_feeds(feeds, token=token)
    if not reading.items or reading.stale:
        return []
    words = [w for w in websearch.make_query(text, 12).split() if not news.mentions_news(norm_request(w))]
    pool = reading.items
    if words:
        pool = [i for i in reading.items if any(news.about([i], w) for w in words)]
    return news.as_sources(news.newest(pool, 3)) if pool else []
