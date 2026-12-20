# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA Core capabilities: today's facts (5.0).

  weather(place?, when?)   the forecast, in sentences composed from its numbers
  news(topic?)             the newest headlines of the user's feeds, sources named
  read_page(url)           the title and the beginning of a web page
  set_place(place)         the town the weather is told for

The first three only read (risk "read"); set_place writes one small file
(risk "normal"). All of them obey the web_lookup switch: when it is off they
touch nothing and say how to turn it on. The engines are in
intelligence/sources/; understand() below is the local rule that recognizes
the common Italian and English phrasings, so these answers never wait for
the model (the phrasings themselves are language data: weather.json,
news.json, websearch.json).
"""
from __future__ import annotations

from i18n import tr

from ..sources import news, off_text, online, places, reply_language, sun, weather, webpage
from .capabilities import Outcome, capabilities
from .state import norm_request

_WHENS = ("now", "today", "tomorrow", "day_after", "week", "weekend", "0", "1", "2", "3", "4", "5", "6")
_ASPECTS = ("rain", "wind", "sun", "temperature")


def _find_place(name: str) -> places.Place:
    return places.geocode(name, reply_language())[0]


@capabilities("weather", "Tells the weather: now, today, tomorrow, a day of the week, the weekend or the "
                         "next days, for a town or for the user's own town.",
              {"place": "name of the town (optional: the user's own town)",
               "when": "now, today, tomorrow, a weekday, weekend or week (optional)"}, risk="read")
def weather_report(args):
    if str(args.get("aspect") or "").lower() == "sun":
        # 6.0 sunrise and sunset are worked out on this computer (sources/sun.py)
        return Outcome(*sun.answer(args, online(), reply_language()))
    if not online():
        return Outcome(False, off_text())
    when = str(args.get("when") or "").lower()
    if when not in _WHENS:
        when = weather.when_of(norm_request(when))            # the model's own words («tomorrow»), in any language
    aspect = str(args.get("aspect") or "").lower()
    aspect = aspect if aspect in _ASPECTS else ""
    asked, keep = str(args.get("place") or "").strip(), bool(args.get("save"))
    notes = []
    place = None
    if asked:
        try:
            place = _find_place(asked)
        except places.PlaceError as e:
            saved = places.load()
            if keep or e.kind != "unknown" or saved is None:
                if keep and e.kind in ("unknown", "name"):
                    places.ask_city(when, aspect)      # the question stays open: another try
                return Outcome(False, str(e))
            # a word of the sentence taken for a town: say so, tell the usual place
            notes.append(tr("(I can't find a place called “{name}”: this is for {place}.)").format(
                name=asked, place=saved.name))
            place = saved
        if keep and place is not None:
            try:
                places.save(place)
            except OSError as e:
                notes.append(tr("(I couldn't save the place: {error})").format(error=e))
            else:
                notes.append(tr("I'll use {place} for the weather from now on. You can change it in "
                                "Settings › AI › Today's Facts.").format(place=place.label()))
    else:
        place = places.load()
        if place is None:
            places.ask_city(when, aspect)
            return Outcome(True, tr("For which city? Tell me the town once and I'll remember it."))
    try:
        forecast, stale = weather.get(place)
    except weather.WeatherError as e:
        return Outcome(False, str(e))
    weather.remember(forecast)
    lines = [weather.compose(forecast, when, aspect)]
    if stale:
        lines.append(weather.stale_note(forecast))
    return Outcome(True, "\n".join(lines + notes), {"place": place.name})


@capabilities("set_place", "Saves the town the weather is told for.",
              {"place": "name of the town"}, ["place"])
def set_place(args):
    if not online():
        return Outcome(False, off_text())
    try:
        place = _find_place(str(args.get("place") or ""))
    except places.PlaceError as e:
        return Outcome(False, str(e))
    try:
        places.save(place)
    except OSError as e:
        return Outcome(False, tr("I couldn't save the place: {error}").format(error=e))
    saved = places.load()
    if saved is None or saved.name != place.name:
        return Outcome(False, tr("I couldn't save the place: {error}").format(error=places.PLACE_FILE))
    places.answered()
    return Outcome(True, tr("Done: I'll use {place} for the weather.").format(place=saved.label()))


@capabilities("news", "Tells the newest headlines of the user's news feeds, each with its source; "
                      "optionally only those about a topic.",
              {"topic": "what the headlines must be about (optional)"}, risk="read")
def news_headlines(args):
    if not online():
        return Outcome(False, off_text())
    from ..registry import load_settings
    feeds = news.chosen(load_settings(), reply_language())
    if not feeds:
        return Outcome(False, tr("No news feed is turned on. Choose your feeds in Settings › AI › "
                                 "Today's Facts."))
    reading = news.read_feeds(feeds)
    if not reading.items:
        if reading.offline:
            return Outcome(False, tr("I can't reach the news feeds: there seems to be no internet "
                                     "connection right now."))
        return Outcome(False, tr("I couldn't read your news feeds right now ({names}).").format(
            names=", ".join(reading.failed)))
    topic = str(args.get("topic") or "").strip()
    items = reading.items
    if topic:
        items = news.about(items, topic)
        if not items:
            return Outcome(True, tr("I found no headline about “{topic}” in your feeds right now "
                                    "({names}).").format(topic=topic, names=", ".join(f.name for f in feeds)))
    top = news.newest(items)
    news.remember_listed(top)
    lines = [tr("The latest headlines about “{topic}”:").format(topic=topic) if topic
             else tr("The latest headlines:"), news.format_list(top)]
    if reading.stale:
        lines.append(news.stale_note(reading.stale))
    elif reading.failed:
        lines.append(tr("(I couldn't read: {names}.)").format(names=", ".join(reading.failed)))
    lines.append(tr("To know more, ask for example “tell me more about the second one”."))
    return Outcome(True, "\n".join(lines), {"count": len(top)})


@capabilities("read_page", "Reads a web page the user gave the address of: its title and the beginning "
                           "of its text.",
              {"url": "the address of the page, as the user wrote it"}, ["url"], risk="read")
def read_page(args):
    if not online():
        return Outcome(False, off_text())
    url = str(args.get("url") or "").strip()
    if "://" not in url:
        url = "https://" + url
    # `typed` comes only from the local rule, which took the address from the
    # user's own words: the model cannot set it (it is not a parameter). An
    # address chosen by the model is read only when the user wrote it in this
    # sentence, or when it is the link of a headline just listed.
    typed = args.get("typed") is True
    if not typed and not webpage.user_gave(url) and url not in {i.link for i in news.listed()}:
        return Outcome(False, tr("I only read a page when you give me its address yourself."))
    try:
        page = webpage.read(url, typed=typed)
    except webpage.PageError as e:
        return Outcome(False, str(e))
    return Outcome(True, webpage.quote(page), {"url": page.url})


# --------------------------------------------------------------- local rule
_checking = False
def understand(t: str):
    """(capability, arguments) for a sentence about the weather, the news, a
    page to read or the user's town; None for anything else. `t` is the
    sentence as understanding.py prepares it (lowercase, no accents, polite
    words removed)."""
    t = t.replace("’", "'").strip(" .,:;!?")
    if not t or _checking:
        return None
    open_question = places.pending()
    if open_question is not None:
        town = weather.city_answer(t)
        if town == "":
            places.answered()                          # «never mind»
        elif town and not weather.is_weather(t) and news.request(t) is None and not _a_command(t):
            places.answered()
            return "weather", {"place": town, "when": open_question["when"],
                               "aspect": open_question["aspect"], "save": True}
    town = weather.set_place_request(t)
    if town:
        return "set_place", {"place": town}
    asked = sun.request(t) or weather.request(t)          # 6.0 a day named for the sun («June 21»)
    if asked is not None:
        return "weather", asked
    asked = news.request(t)
    if asked is not None:
        return "news", asked
    page = webpage.request(t, lambda x: x)
    if page is not None and page[0] == "read":
        return "read_page", {"url": page[1], "typed": True}
    return None


def _a_command(t: str) -> bool:
    """True when another local rule understands the sentence («open
    firefox» after «For which city?» is a command, not a town)."""
    global _checking
    if webpage.address_in(t):
        return True
    from . import understanding as U
    _checking = True              # the rule of this file is one of them: it must not ask itself
    try:
        for rule in U._RULES:
            try:
                if rule(t):
                    return True
            except Exception:  # noqa: BLE001 - a rule that fails understands nothing
                continue
    finally:
        _checking = False
    return False
