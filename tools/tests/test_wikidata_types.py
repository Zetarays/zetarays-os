#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for the choice of the Wikidata item by its class (6.0, bug B4).

«who directed The Godfather?» in English found the 2006 video game: the
search lists it first, and its release date (P577) is one of the film
properties. sources/wikidata.py now reads the class (P31) of the candidates
and tries an item of the class the question is about first, one of a class
it is clearly not about last.

Nothing here touches the internet: keyless.wikimedia is replaced, and the
replies are in tools/tests/data/sources/wikidata-types/ (see its _note)
and tools/tests/data/sources/more/ (the film's recorded statements).

    python3 tools/tests/test_wikidata_types.py
"""
import json
import os
import sys
import tempfile
import urllib.parse

ROOT = os.path.realpath(tempfile.mkdtemp(prefix="zeta-wikidata-types-"))
os.environ["HOME"] = os.path.join(ROOT, "home")
os.makedirs(os.environ["HOME"])
os.environ["XDG_CONFIG_HOME"] = os.path.join(ROOT, "home", ".config")
os.environ["XDG_CACHE_HOME"] = os.path.join(ROOT, "home", ".cache")
for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LC_MEASUREMENT", "LC_TIME"):
    os.environ.pop(name, None)
os.environ["LANG"] = "C"

HERE = os.path.dirname(os.path.abspath(__file__))
CHROOT = os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot")
sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))
os.environ.setdefault("ZETA_I18N_DATA", os.path.join(CHROOT, "usr", "share", "zeta", "i18n-data"))

from intelligence import websearch as WS  # noqa: E402
from intelligence.sources import keyless as K, lookup as L, wikidata as WD  # noqa: E402

DATA = os.path.join(HERE, "data", "sources")
with open(os.path.join(DATA, "wikidata-types", "godfather_en.json"), encoding="utf-8") as f:
    REC = json.load(f)
passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
    else:
        failed += 1
        print("FAIL", name, detail)


def forbidden(*_a, **_k):
    raise AssertionError("no request may leave the computer here")


WS.get_json = K.get_json = forbidden
sent = []


def query(url):
    return dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))


def recorded_claims(entity, prop):
    own = REC["claims"].get(entity, {}).get(prop)
    if own is not None:
        return {"claims": {prop: own}}
    path = os.path.join(DATA, "more", "wd_claims_%s_%s.json" % (entity, prop))
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    return {"claims": {}}


def make_fake(hits=None, claims=None, labels=None):
    """A keyless.wikimedia answering from the recordings; `hits` (a list
    of Q-ids) keeps only those search results, in that order; `claims` and
    `labels` replace the recordings (synthetic candidates)."""
    def fake(site, url, token=None, max_bytes=0):
        assert site == "wikidata.org", site
        q = query(url)
        sent.append(q)
        if q["action"] == "wbsearchentities":
            found = REC["search"].get("%s|%s" % (q["search"], q["language"]))
            if found is None:
                return {"search": [{"id": h, "label": h} for h in hits or []]} if claims is not None \
                    else {"search": []}
            found = json.loads(json.dumps(found))
            if hits is not None:
                by_id = {h["id"]: h for h in found["search"]}
                found["search"] = [by_id[h] for h in hits]
            return found
        if q["action"] == "wbgetclaims":
            if claims is not None:
                return {"claims": {q["property"]: claims.get(q["entity"], {}).get(q["property"], [])}}
            return recorded_claims(q["entity"], q["property"])
        if q["action"] == "wbgetentities":
            pool = labels if labels is not None else REC["labels"][q["languages"]]["entities"]
            return {"entities": {k: v for k, v in pool.items() if k in q["ids"].split("|")}}
        raise AssertionError("unexpected request " + url)
    return fake


def lookup(kind, subject, lang="en", **fake):
    del sent[:]
    real = K.wikimedia
    K.wikimedia = make_fake(**fake)
    try:
        return WD.lookup(kind, subject, lang, None, L.ARTICLES)
    finally:
        K.wikimedia = real


def classes_asked():
    return [q["entity"] for q in sent if q.get("action") == "wbgetclaims" and q.get("property") == "P31"]


# ------------------------------------------------- the bug: the film, not the game
route = L.route("who directed The Godfather?")
src = lookup(route.kind, route.subject)
check("B4: «who directed The Godfather» finds the 1972 film, not the 2006 video game listed first",
      route == L.Route("wikidata", "film", "The Godfather") and src is not None and src.url.endswith("/Q47703") and src.title == "Wikidata: The Godfather (Q47703)"
      and "Francis Ford Coppola" in src.snippet and "2006" not in src.snippet, src)
check("B4: the classes are read only until the film is found, within MAX_REQUESTS",
      classes_asked() == ["Q1139696", "Q47703"] and len(sent) <= WD.MAX_REQUESTS, (classes_asked(), len(sent)))

# ------------------------------------------------- a book: the novel, not the film's music
src = lookup("creator", "The Godfather")
check("«who wrote The Godfather» (books fallback): the novel's author, not the composer of the film",
      src is not None and src.url.endswith("/Q243556") and "Mario Puzo" in src.snippet
      and "Nino Rota" not in src.snippet, src)

# ------------------------------------------------- a class not asked for: last, but still tried
claims_series = {"Q1139696": {"P31": REC["claims"]["Q1139696"]["P31"], "P577": REC["claims"]["Q1139696"]["P577"]},
                 "Q3225260": {"P31": REC["claims"]["Q3225260"]["P31"],
                              "P57": recorded_claims("Q47703", "P57")["claims"]["P57"]}}
names = REC["labels"]["en"]["entities"]
src = lookup("film", "Godfather saga", hits=["Q1139696", "Q3225260"], claims=claims_series, labels=names)
game_only = lookup("film", "Godfather game", hits=["Q1139696"], claims=claims_series, labels=names)
check("a video game is tried after an item of an unknown class, and still told when it is the only one",
      src is not None and src.url.endswith("/Q3225260") and "Francis Ford Coppola" in src.snippet
      and game_only is not None and game_only.url.endswith("/Q1139696"), (src, game_only))

# ------------------------------------------------- people and places (synthetic candidates)


def statement(prop, value):
    if value.startswith("Q"):
        data = {"value": {"entity-type": "item", "id": value}, "type": "wikibase-entityid"}
    elif value.lstrip("+").isdigit():
        data = {"value": {"amount": value, "unit": "1"}, "type": "quantity"}
    else:
        data = {"value": {"time": value, "precision": 11}, "type": "time"}
    return {"rank": "normal", "mainsnak": {"snaktype": "value", "property": prop, "datavalue": data}}


synthetic = {
    "Q91": {"P31": [statement("P31", "Q7889")], "P569": [statement("P569", "+2001-01-01T00:00:00Z")],
            "P1082": [statement("P1082", "+5")]},
    "Q92": {"P31": [statement("P31", "Q5")], "P569": [statement("P569", "+1950-06-01T00:00:00Z")]},
    "Q93": {"P31": [statement("P31", "Q515")], "P1082": [statement("P1082", "+250000")]},
}
person = lookup("born", "Somebody", hits=["Q91", "Q92"], claims=synthetic, labels={})
place = lookup("population", "Somewhere", hits=["Q91", "Q93"], claims=synthetic, labels={})
check("a person for «when was X born», a place for «population of X»: the class asked first",
      person is not None and person.url.endswith("/Q92") and "1950" in person.snippet
      and place is not None and place.url.endswith("/Q93") and "250,000" in place.snippet, (person, place))

print("test_wikidata_types: %d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
