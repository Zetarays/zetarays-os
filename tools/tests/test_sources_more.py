#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for the 6.0 web_lookup sources (W6-C): which source answers a
question (sources/lookup.py), Wikidata facts, Wiktionary words, Open Library
books, public holidays and sunrise and sunset worked out here, the
shared request rules (keyless.py), the hooks in sources.context(),
agent/cap_knowledge.py and websearch._wiki_json, and the rows of Settings ›
Privacy.

Nothing here touches the internet: every request function is replaced, and
the replies are the ones recorded from the real services on 18 December
2026 (tools/tests/data/sources/more/: Wikidata, Wiktionary, Open Library,
Wikipedia, and sunrise and sunset times from a weather service
to check the local computation). The Italian questions are in
data/sources/more/cases.json.

    python3 tools/tests/test_sources_more.py
"""
import json
import os
import shutil
import sys
import tempfile
import time
import types
import urllib.error
import urllib.parse
from datetime import date, datetime
from email.message import Message
from zoneinfo import ZoneInfo

ROOT = os.path.realpath(tempfile.mkdtemp(prefix="zeta-sources-more-"))
HOME = os.path.join(ROOT, "home")
os.makedirs(HOME)
os.environ["HOME"] = HOME
os.environ["XDG_CONFIG_HOME"] = os.path.join(HOME, ".config")
os.environ["XDG_CACHE_HOME"] = os.path.join(HOME, ".cache")
for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LC_MEASUREMENT", "LC_TIME"):
    os.environ.pop(name, None)
os.environ["LANG"] = "C"

HERE = os.path.dirname(os.path.abspath(__file__))
CHROOT = os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot")
sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))
os.environ.setdefault("ZETA_I18N_DATA", os.path.join(CHROOT, "usr", "share", "zeta", "i18n-data"))

from intelligence import websearch as WS  # noqa: E402
from intelligence import sources as SRC  # noqa: E402
from intelligence.sources import (books as B, holidays as H, keyless as K, lookup as L,  # noqa: E402
                                  places as P, sun as S, wikidata as WD, wiktionary as WT)
from intelligence.agent import cap_knowledge as CK  # noqa: E402
from intelligence.agent.state import norm_request  # noqa: E402

DATA = os.path.join(HERE, "data", "sources", "more")
with open(os.path.join(DATA, "cases.json"), encoding="utf-8") as f:
    CASES = json.load(f)
W = CASES["words"]
passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
    else:
        failed += 1
        print("FAIL", name, detail)


def fixture(name):
    with open(os.path.join(DATA, name), encoding="utf-8") as f:
        return json.load(f)


def forbidden(*_a, **_k):
    raise AssertionError("no request may leave the computer here")


# Every door to the network is closed; each part opens its own fake.
real_wiki_json, real_keyless_get_json = WS.get_json, K.get_json
WS.get_json = K.get_json = P.get_json = forbidden
sent = []                    # (site, url) of every fake request


def query(url):
    return dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))


# ============================================================== the routes
ROUTES = CASES["routes"]
for question, name, kind, subject in ROUTES:
    r = L.route(question)
    check("route: " + question, r is not None and (r.name, r.kind, r.subject) == (name, kind, subject), r)

NO_ROUTE = CASES["no_route"]
for question in NO_ROUTE:
    check("no route (about the user, this computer, a sum): " + question, L.route(question) is None,
          L.route(question))

# ================================================================== the sun
for name, lat, lon in (("rome", 41.89, 12.48), ("sydney", -33.87, 151.21), ("reykjavik", 64.15, -21.94)):
    ref = fixture("om_sun_%s.json" % name)
    zone = ZoneInfo(ref["timezone"])
    for i, day in enumerate(ref["daily"]["time"]):
        sd = S.times(date.fromisoformat(day), lat, lon, zone)
        for got, want in ((sd.sunrise, ref["daily"]["sunrise"][i]), (sd.sunset, ref["daily"]["sunset"][i])):
            want = datetime.fromisoformat(want).replace(tzinfo=zone)
            # the service gives whole minutes (cut, not rounded): within two minutes
            check("sun: %s %s %s" % (name, day, want.strftime("%H:%M")),
                  abs((got - want).total_seconds()) <= 120, (got, want))
tromso = fixture("om_sun_tromso.json")
sd = S.times(date(2026, 12, 18), 69.65, 18.96, ZoneInfo("Europe/Oslo"))
check("sun: polar night in Tromsø (the service: no daylight)", sd.polar == "night" and
      sd.daylight.total_seconds() == 0 == tromso["daily"]["daylight_duration"][0])
sd = S.times(date(2027, 6, 21), 69.65, 18.96, ZoneInfo("Europe/Oslo"))
check("sun: midnight sun in Tromsø in June", sd.polar == "day" and sd.daylight.total_seconds() == 86400)

NOW = datetime(2026, 12, 18, 11, 0)
for sentence, want in CASES["sun_requests"]:
    check("sun request: " + sentence, S.request(norm_request(sentence), NOW) == want,
          S.request(norm_request(sentence), NOW))
for sentence in CASES["sun_not"]:
    check("sun request: not about the sun times: " + sentence, S.request(norm_request(sentence), NOW) is None)
today = date(2026, 12, 18)          # a Friday
check("sun days: a date, the week, the weekend, a weekday",
      S.days_for("2027-06-21", today) == [date(2027, 6, 21)] and len(S.days_for("week", today)) == 7
      and S.days_for("weekend", today) == [date(2026, 12, 19), date(2026, 12, 20)]
      and S.days_for("0", today) == [date(2026, 12, 21)] and S.days_for("", today) == [today])

rome = P.Place(W["rome"], 41.89, 12.48, "Europe/Rome", W["lazio"], W["italy"])
text = S.compose(rome, "", today, S.weather.Units())
check("sun compose: today, both times, daylight, said to be computed here",
      text.startswith("Today in %s: sunrise at 07:3" % W["rome"]) and "sunset at 16:4" in text
      and "of daylight" in text and "Worked out on this computer" in text, text)
text = S.compose(rome, "", today, S.weather.Units(twelve_hours=True))
check("sun compose: 12-hour clock where the locale uses it", "AM" in text and "PM" in text, text)
text = S.compose(P.Place("Tromsø", 69.65, 18.96, "Europe/Oslo"), "", today, S.weather.Units())
check("sun compose: polar night said as such", "does not rise" in text, text)

P.save(rome)
ok, text = S.answer({"when": "2027-06-21"}, online=False)
check("sun answer: saved town, offline, a date named: no request", ok and W["rome"] in text and "June 21" in text,
      text)
ok, text = S.answer({"place": "Oslo"}, online=False)
check("sun answer: another town with looking online off: says why", not ok and "Oslo" in text
      and "Settings › AI" in text, text)
found_names = []


def fake_geocode(name, lang="en", token=None, count=5):
    found_names.append((name, lang))
    return [P.Place("Oslo", 59.91, 10.75, "Europe/Oslo", "Oslo", "Norway")]


real_geocode, P.geocode = P.geocode, fake_geocode
ok, text = S.answer({"place": "Oslo", "when": "2027-06-21"}, online=True, lang="en")
check("sun answer: a town named is found by name only", ok and found_names == [("Oslo", "en")]
      and "Oslo" in text, (found_names, text))
P.geocode = real_geocode
P.forget()
ok, text = S.answer({}, online=True)
pending = P.pending() or {}
check("sun answer: no town known: «For which city?», asked once", ok and "For which city" in text
      and (pending.get("when"), pending.get("aspect")) == ("", "sun"), (text, pending))
P.answered()

# the weather capability hands the sun over, offline
P.save(rome)
check("cap_knowledge: a sunrise question with a date is the weather capability, about the sun",
      CK.understand(norm_request(W["sunrise_june_21"])) == ("weather", S.request(norm_request(W["sunrise_june_21"]))))
real_online, CK.online = CK.online, lambda settings=None: False
out = CK.weather_report({"aspect": "sun", "when": "2027-06-21"})
check("cap_knowledge: sunrise told with looking online off", out.ok and "sunrise at" in out.message, out.message)
out = CK.weather_report({"when": "today"})
check("cap_knowledge: the rest of the weather still needs looking online", not out.ok)
CK.online = real_online
P.forget()

# ============================================================== Wikidata
WD_SEARCH = {(W["france"], "it"): "wd_search_france_it.json", ("Apple", "en"): "wd_search_apple_en.json",
             ("Albert Einstein", "en"): "wd_search_einstein_en.json",
             (W["eiffel_tower"], "it"): "wd_search_eiffel_tower_it.json", (W["italy"], "it"): "wd_search_italy_it.json",
             (W["godfather"], "it"): "wd_search_godfather_it.json", (W["the_mona_lisa"], "it"): None,
             (W["mona_lisa"], "it"): "wd_search_mona_lisa_it.json", (W["penicillin"], "it"): "wd_search_penicillin_it.json",
             (W["french_revolution"], "it"): "wd_search_french_revolution_it.json",
             (W["colosseum"], "it"): "wd_search_colosseum_it.json", ("Inception", "en"): "wd_search_inception_en.json"}


def fake_wiki(url, headers, **limits):
    """Wikimedia APIs answered from the recordings (websearch._wiki_json
    calls this, so its rules run for real)."""
    host = urllib.parse.urlsplit(url).hostname
    sent.append((host, url))
    q = query(url)
    if host == "www.wikidata.org":
        if q["action"] == "wbsearchentities":
            name = WD_SEARCH.get((q["search"], q["language"]))
            return fixture(name) if name else {"search": []}
        if q["action"] == "wbgetclaims":
            path = os.path.join(DATA, "wd_claims_%s_%s.json" % (q["entity"], q["property"]))
            return fixture(os.path.basename(path)) if os.path.exists(path) else {"claims": {}}
        if q["action"] == "wbgetentities":
            labels = fixture("wd_labels_%s.json" % q["languages"])["entities"]
            return {"entities": {k: v for k, v in labels.items() if k in q["ids"].split("|")}}
    if host.endswith("wiktionary.org"):
        name = {("it", W["happy"]): "wkt_it_happy.json", ("en", "happy"): "wkt_en_happy.json",
                ("it", W["serendipity"]): "wkt_it_serendipity.json",
                ("en", "ephemeral"): "wkt_en_ephemeral.json"}.get((host[:2], q["titles"]), "wkt_it_missing.json")
        return fixture(name)
    if host == "it.wikipedia.org":
        return fixture("wp_it_entropy.json")
    raise AssertionError("unexpected request " + url)


WS.get_json = fake_wiki
shown = []
WS.set_network_listener(lambda site: shown.append(site))


def wd(kind, subject, lang):
    del sent[:]
    return WD.lookup(kind, subject, lang, None, L.ARTICLES)


src = wd("capital", W["france"], "it")
check("wikidata: the capital, by its label in the question's language, with its date",
      src is not None and W["paris"] in src.snippet and "October 5, 1789" in src.snippet
      and src.url == "https://www.wikidata.org/wiki/Q142" and src.site == "wikidata.org", src)
check("wikidata: what is sent: the name, the language, the item and property ids, the value ids",
      [query(u).get("search") for _h, u in sent if "search" in query(u)] == [W["france"]]
      and all(set(query(u)) <= {"action", "search", "language", "uselang", "type", "limit", "format", "entity",
                                "property", "ids", "props", "languages", "languagefallback"} for _h, u in sent),
      sent)
check("wikidata: the network light shows the site", "wikidata.org" in shown and shown[-1] is None, shown)
src = wd("population", W["france"], "it")
check("wikidata: the newest count, with the date it refers to (preferred rank)",
      "68,605,616" in src.snippet and "as of January 1, 2025" in src.snippet, src.snippet)
src = wd("ceo", "Apple", "en")
check("wikidata: the CEO now (no end date), since when", "John Ternus" in src.snippet and
      "since September 1, 2026" in src.snippet and "Tim Cook" not in src.snippet, src.snippet)
src = wd("founder", "Apple", "en")
check("wikidata: all the founders", all(n in src.snippet for n in ("Steve Jobs", "Steve Wozniak", "Ronald Wayne")),
      src.snippet)
src = wd("website", "Apple", "en")
check("wikidata: the web site in the question's language, the shortest address",
      "https://apple.com/." in src.snippet and "mac.com" not in src.snippet, src.snippet)
check("wikidata: the Italian site for an Italian question",
      WD.choose("P856", fixture("wd_claims_Q312_P856.json")["claims"]["P856"], "it")[0].raw
      == "https://apple.com/it/")
src = wd("born", "Albert Einstein", "en")
check("wikidata: a date of birth", "March 14, 1879" in src.snippet, src.snippet)
src = wd("height", W["eiffel_tower"], "it")
check("wikidata: a height with its unit (preferred statement)", "330 m" in src.snippet and "324" not in src.snippet,
      src.snippet)
src = wd("area", W["italy"], "it")
check("wikidata: an area", "302,068 km²" in src.snippet, src.snippet)
src = wd("film", W["godfather"], "it")
check("wikidata: a film: director, first release, three actors, duration",
      all(x in src.snippet for x in ("Francis Ford Coppola", "March 15, 1972", "Marlon Brando, Al Pacino, James Caan",
                                    "175 min")) and src.snippet.count(",") < 12, src.snippet)
src = wd("artwork", W["the_mona_lisa"], "it")
check("wikidata: an artwork: found without the article, author, date, museum",
      src is not None and "Leonardo da Vinci" in src.snippet and "around 1503" in src.snippet
      and "Louvre" in src.snippet, src and src.snippet)
src = wd("discoverer", W["penicillin"], "it")
check("wikidata: who discovered", "Alexander Fleming" in src.snippet, src.snippet)
src = wd("event", W["french_revolution"], "it")
check("wikidata: when an event started (no single date)", "July 14, 1789" in src.snippet, src.snippet)
src = wd("where", W["colosseum"], "it")
check("wikidata: where (the place it is in, the current one)", W["rome_capital"] in src.snippet, src.snippet)
check("wikidata: nothing found: None", wd("capital", "Nowhere", "en") is None)
# the first candidate has no such statement: the next one is tried
WD_SEARCH[("Apple fruit", "en")] = None


def search_fruit_first(url, headers, **limits):
    q = query(url)
    if q.get("action") == "wbsearchentities" and q["search"] == "Apple fruit":
        hits = fixture("wd_search_apple_en.json")
        hits["search"] = [h for h in hits["search"] if h["id"] == "Q89"] + \
                         [h for h in hits["search"] if h["id"] == "Q312"]
        return hits
    return fake_wiki(url, headers, **limits)


WS.get_json = search_fruit_first
src = wd("ceo", "Apple fruit", "en")
check("wikidata: the fruit has no CEO, the company has", src is not None and "Q312" in src.url, src)
check("wikidata: at most MAX_REQUESTS for one question", len(sent) <= WD.MAX_REQUESTS, len(sent))
WS.get_json = fake_wiki

check("wikidata dates: day, month, year, decade, BC",
      WD.format_time({"time": "+1879-03-14T00:00:00Z", "precision": 11}) == "March 14, 1879"
      and WD.format_time({"time": "+1976-04-00T00:00:00Z", "precision": 10}) == "April 1976"
      and WD.format_time({"time": "+1503-00-00T00:00:00Z", "precision": 8}) == "around 1503"
      and WD.format_time({"time": "-0044-03-15T00:00:00Z", "precision": 9}) == "44 BC"
      and WD.format_time({"time": "garbage"}) == "")
check("wikidata numbers", WD.format_number("+68605616") == "68,605,616" and WD.format_number("+8848.86") == "8848.86")
claims = [{"rank": "deprecated", "mainsnak": {"snaktype": "value", "datavalue": {"value": {"id": "Q1"}}}},
          {"rank": "normal", "mainsnak": {"snaktype": "value", "datavalue": {"value": {"id": "Q2"}}},
           "qualifiers": {"P582": [{"snaktype": "value", "datavalue": {"value": {"time": "+2000-01-01T00:00:00Z",
                                                                                 "precision": 11}}}]}},
          {"rank": "normal", "mainsnak": {"snaktype": "value", "datavalue": {"value": {"id": "Q3"}}}}]
check("wikidata choose: never deprecated, never an ended statement when a current one exists",
      [v.raw for v in WD.choose("P36", claims)] == ["Q3"])

# ============================================================ Wiktionary
del sent[:]
src = WT.lookup("define", W["happy"], "it")
check("wiktionary: Italian meanings and synonyms, from it.wiktionary",
      src is not None and W["satisfied"] in src.snippet and W["glad"] in src.snippet
      and src.site == "it.wiktionary.org" and query(sent[0][1])["titles"] == W["happy"], src)
check("wiktionary: templates become plain words", "{{" not in src.snippet and "[[" not in src.snippet
      and W["label_philosophy"] in src.snippet, src.snippet)
src = WT.lookup("synonyms", "happy", "en")
check("wiktionary: English synonyms first when they are asked",
      src.snippet.startswith("Synonyms: cheerful, content") and "Thesaurus" not in src.snippet, src.snippet)
src = WT.lookup("define", W["serendipity"].capitalize(), "it")
check("wiktionary: the word as written is missing: its lowercase form",
      src is not None and W["chance_discovery"] in src.snippet and W["label_by_extension"] in src.snippet, src)
src = WT.lookup("define", "ephemeral", "en")
check("wiktionary: labels kept, examples and quotes left out",
      "(biology)" in src.snippet and "Frankenstein" not in src.snippet, src.snippet)
check("wiktionary: no such word: None", WT.lookup("define", "zzqqxx", "it") is None)

# ========================================================= Open Library
OL = {"title=" + urllib.parse.quote_plus(W["name_of_the_rose"].lower()): "ol_title_name_of_the_rose_it.json", "title=the+hobbit": "ol_title_hobbit.json",
      "author=umberto+eco": "ol_author_eco.json"}


def fake_get_json(url, headers, **limits):
    host = urllib.parse.urlsplit(url).hostname
    sent.append((host, url))
    check("keyless: the project's User-Agent, 5 s, a size limit",
          headers.get("User-Agent") == WS.USER_AGENT and limits.get("timeout") == 5.0
          and 0 < limits.get("max_bytes", 0) <= 1024 * 1024 and limits.get("retries") == 0)
    if host == "openlibrary.org":
        key = urllib.parse.urlsplit(url).query.lower()
        name = next((v for k, v in OL.items() if k in key), None)
        return fixture(name) if name else {"docs": []}
    raise AssertionError("unexpected request " + url)


K.get_json = fake_get_json
del sent[:]
src = B.lookup("title", W["name_of_the_rose"], "it")
check("books: a title: author, year, editions, an ISBN-13, the work's page",
      src is not None and "Umberto Eco" in src.snippet and "1980" in src.snippet and "151 editions" in src.snippet
      and "ISBN of one edition: 978" in src.snippet and src.url.startswith("https://openlibrary.org/works/OL"),
      src)
check("books: only the title and the language are sent",
      {k for k in query(sent[0][1])} == {"title", "fields", "limit", "lang"} and
      query(sent[0][1])["title"] == W["name_of_the_rose"], sent)
src = B.lookup("title", "The Hobbit", "en")
check("books: the edition with most editions of exactly that title", "J.R.R. Tolkien" in src.snippet and
      "1937" in src.snippet and "Charles Dixon" not in src.snippet, src.snippet)
check("books: no book with that title: None", B.lookup("title", "Bohemian Rhapsody", "en") is None)
src = B.lookup("author", "Umberto Eco", "it")
check("books: an author's books, not those that only mention him",
      W["foucaults_pendulum"] in src.snippet and "The meaning of meaning" not in src.snippet, src.snippet)
check("books: ISBN-13 preferred", B.isbn13(["0261102214", "9780261102217"]) == "9780261102217"
      and B.isbn13(["0261102214"]) == "0261102214" and B.isbn13([]) == "")

# ============================================================== holidays
PKG = CASES["holidays_package"]
package_calls = []


def country_holidays(code, years=None, language=None, **_k):
    package_calls.append((code, years, language))
    if code not in PKG["countries"]:
        raise NotImplementedError("Country %s not available" % code)
    names = PKG["countries"][code].get(language or "") or next(iter(PKG["countries"][code].values()))
    return {date(years, int(md[:2]), int(md[3:])): name for md, name in names.items()}


sys.modules["holidays"] = types.SimpleNamespace(country_holidays=country_holidays,
                                                list_localized_countries=lambda: PKG["localized"])
iso = os.path.join(ROOT, "iso_3166-1.json")
with open(iso, "w", encoding="utf-8") as f:
    json.dump({"3166-1": [{"alpha_2": "IT", "name": "Italy"}, {"alpha_2": "DE", "name": "Germany"},
                          {"alpha_2": "US", "name": "United States"}, {"alpha_2": "FR", "name": "France"}]}, f)
H.ISO_CODES = iso
H._tables.cache_clear()
check("holidays: a country by its English name, its Italian short form, none",
      H.country_in("public holidays in Germany", "en") == "DE" and H.country_in(W["holidays_us"], "it")
      == "US" and H.country_in(W["holidays_italy"], "it") == "IT" and H.country_in("tell us the holidays", "en") == "")
os.environ["LANG"] = "it_IT.UTF-8"
check("holidays: no country named: the one of the locale; a year; «next»",
      H.parse(W["next_holiday"], "it", today) == ("IT", 2026, True)
      and H.parse(W["holidays_germany_2027"], "it", today) == ("DE", 2027, False))
os.environ["LANG"] = "C"
K.get_json = WS.get_json = forbidden
del sent[:]
src = H.lookup("IT", 2027, False, "it", today=today)
check("holidays: the year's list, worked out here: nothing sent, the country's own names",
      W["liberation_day"] in src.snippet and "2027-04-25" in src.snippet and not sent
      and package_calls[-1] == ("IT", 2027, None) and src.site == "python3-holidays", (src, package_calls))
src = H.lookup("DE", 2027, False, "it", today=today)
check("holidays: no Italian names for Germany: English ones", package_calls[-1] == ("DE", 2027, "en_US")
      and "German Unity Day" in src.snippet, src.snippet)
H.lookup("DE", 2027, False, "de", today=today)
check("holidays: the question's language when the package has it", package_calls[-1] == ("DE", 2027, "de"))
src = H.lookup("IT", 2027, True, "it", today=date(2027, 12, 27))
check("holidays: none left this year: the first one of the next year",
      src is not None and "2028-01-01" in src.snippet and W["new_year"] in src.snippet, src)
src = H.lookup("DE", 2027, True, "en", today=date(2027, 10, 1))
check("holidays: the next one", "2027-10-03: German Unity Day" in src.snippet and "Germany" in src.snippet,
      src.snippet)
check("holidays: a country the package does not know: None", H.lookup("FR", 2027, False, "en", today=today) is None)
got = L.local(W["holidays_germany_2027"])
# the country's name follows the question's language where iso-codes has its
# translations (Germania on the GitHub runner, Germany without them): the
# dates are what must be there
check("holidays: answered with looking online off, before any lookup", got and got[0] == "sources"
      and "2027-10-03" in got[1][0].snippet and not sent, got)
zeta_off = types.SimpleNamespace(_given_sources=None, _token=None, provider=None)
got = SRC.context(zeta_off, W["holidays_germany_2027"], {"web_lookup": False})
check("holidays: sources.context gives them offline", got and got[0] == "sources", got)
check("holidays: not a lookup online either (context leaves them to local)",
      L.context(W["holidays_germany_2027"], {"web_lookup": True}) is None and not sent)
sys.modules["holidays"] = None              # the package is missing: the model answers
check("holidays: without the package: no source, no error", L.local(W["holidays_germany_2027"]) is None)
del sys.modules["holidays"]
K.get_json, WS.get_json = fake_get_json, fake_wiki

# ================================================ keyless: "later" is respected
calls = []


def later(url, headers, **limits):
    calls.append(url)
    msg = Message()
    msg["Retry-After"] = "120"
    raise urllib.error.HTTPError(url, 429, "Too Many Requests", msg, None)


K.get_json = later
try:
    B.lookup("title", "The Hobbit", "en")
except urllib.error.HTTPError:
    pass
check("keyless: Retry-After: the service is left alone that long", 110 < K.paused("openlibrary.org") <= 120)
try:
    B.lookup("title", "The Hobbit", "en")
    check("keyless: nothing is sent while paused", False)
except OSError:
    check("keyless: nothing is sent while paused", len(calls) == 1, calls)
check("keyless: another service is not paused", K.paused("www.example.org") == 0)
WS.PAUSES.clear()
K.get_json = fake_get_json

# ================================================== lookup.context and the hooks
settings = {"web_lookup": True}
wiki_calls = []
real_lookup = WS.lookup


def fake_wikipedia(text, settings, lang="en", token=None, compact=False):
    wiki_calls.append((text, lang))
    return [WS.Source(W["entropy_title"], "https://it.wikipedia.org/wiki/" + W["entropy_title"], W["entropy_title"] + "...",
                      "2026-12-18",
                      "it.wikipedia.org")], True


WS.lookup = fake_wikipedia
got = L.context(W["capital_of_france"], settings)
check("context: a fact: the Wikidata source", got and got[0] == "sources" and W["paris"] in got[1][0].snippet, got)
check("context: the encyclopedia route waits for its turn", L.context(W["what_is_cubism"], settings) is None)
del wiki_calls[:]
got = L.context(W["what_is_entropy_physics"], settings, topics=True)
check("context: «what is …» in Italian: the Italian Wikipedia, only the subject sent",
      got and wiki_calls == [(W["entropy_physics"], "it")], wiki_calls)
del wiki_calls[:]
got = L.context(W["born_nobody"], settings)
check("context: Wikidata knows nothing: the Wikipedia excerpt of the question's key words",
      got and wiki_calls and W["nobody"] in wiki_calls[0][0], wiki_calls)
check("context: the sun is not a lookup", L.context(W["sunrise_june_21"], settings) is None)
def offline(*_a, **_k):
    raise urllib.error.URLError(OSError("no network"))


WS.get_json = offline
check("context: a failure gives no source (the usual flow goes on)",
      L.context(W["capital_of_france"], settings) is None)
WS.get_json = fake_wiki
WS.lookup = real_lookup
# the real Wikipedia lookup, with the recorded reply
WS._CACHE.clear()
found, reachable = WS.lookup(W["entropy_physics"], settings, lang="it", compact=True)
check("encyclopedia: the recorded Wikipedia reply gives the article", reachable and found
      and found[0].title == W["entropy_title"] and found[0].site == "it.wikipedia.org", found)

zeta = types.SimpleNamespace(_given_sources=None, _token=None, provider=None)
SRC.encyclopedia.lookup = lambda text: []
got = SRC.context(zeta, "who is the CEO of Apple", settings)
check("sources.context: a time-sensitive fact still goes to Wikidata first",
      got and "John Ternus" in got[1][0].snippet, got)
check("sources.context: looking online off: no request", SRC.context(zeta, "who is the CEO of Apple",
                                                                    {"web_lookup": False}) is None)
del sent[:]
WS.lookup = fake_wikipedia
WS.forget_topic()                   # no article to go on about
got = SRC.context(zeta, "what is 2+2", settings)
check("sources.context: a sum is not looked up", got is None and not sent and not wiki_calls[1:], got)
WS.lookup = real_lookup

# ============================== a follow-up names no subject: the last topic
for question in CASES["followups"]:
    check("follow-up: no route, its pronoun or verb is never a subject: " + question, L.route(question) is None,
          L.route(question))
for question in CASES["elided_followups"]:
    check("follow-up: websearch.is_followup knows the elided form (' and ’): " + question,
          WS.is_followup(question, "Albert Einstein"))
check("follow-up: the film «Her» is still a title", L.route("who directed Her") == L.Route("wikidata", "film", "Her"))
read_titles = []


def fake_page(title, lang, token=None):
    read_titles.append((title, lang))
    return ("Albert Einstein was a theoretical physicist.\n"
            "Einstein was born in Ulm, in the Kingdom of Württemberg, on 14 March 1879.\n"
            "He died in Princeton, New Jersey, on 18 April 1955.")


real_page, WS.page_text = WS.page_text, fake_page
WS._topic.update(title="Albert Einstein", lang="en", url="https://en.wikipedia.org/wiki/Albert_Einstein",
                 time=time.monotonic())
del sent[:]
got = SRC.context(zeta, "where was he born?", settings)
check("follow-up: answered from the last topic's article, only its title is read, nothing sent to Wikidata",
      got and got[0] == "sources" and got[1][0].title == "Albert Einstein" and "Ulm" in got[1][0].snippet
      and read_titles == [("Albert Einstein", "en")] and not sent, (got, read_titles, sent))
del sent[:]
check("follow-up in Italian: no lookup of «nato»", L.context(W["where_born"], settings) is None and not sent, sent)
WS.forget_topic()
del read_titles[:]
check("follow-up with no topic: nothing is sent", SRC.context(zeta, "where was he born?", settings) is None
      and not sent and not read_titles, (sent, read_titles))
WS.page_text = real_page

# ================================================ _wiki_json: the site shown
del shown[:]
WS._wiki_json("https://www.wikidata.org/w/api.php?action=wbsearchentities&search=%s&language=it&format=json"
              % urllib.parse.quote(W["italy"]),
              None, site="wikidata.org")
check("websearch._wiki_json: the screen shows the Wikimedia site asked", shown == ["wikidata.org", None], shown)

# ============================================================ Settings › Privacy
from ui import privacy_page as PP  # noqa: E402

facts = {"web": True, "ddg": False, "weather": ("Forecasts", "forecasts.example"), "feeds": [], "feeds_added": 0}
items = {i.key: i for s in PP.model(facts) for i in s.items}
check("privacy: a row for each new source, only when asked",
      all(items[k].state == PP.ASKED for k in ("facts", "dictionary", "books")))
check("privacy: where each goes; no row for the holidays, worked out here",
      items["facts"].where == "www.wikidata.org" and "wiktionary" in items["dictionary"].where
      and items["books"].where == "openlibrary.org" and "holidays" not in items)
facts["web"] = False
items = {i.key: i for s in PP.model(facts) for i in s.items}
check("privacy: off with looking online off", all(items[k].state == PP.OFF
                                                  for k in ("facts", "dictionary", "books")))

WS.set_network_listener(None)
WS.get_json, K.get_json = real_wiki_json, real_keyless_get_json
shutil.rmtree(ROOT, ignore_errors=True)
print("test_sources_more: %d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
