#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Ask ZETA about any domain (6.0): which way each question goes, and the
exact answers where they can be checked.

About 15 questions per domain (geography, history, maths, physics,
chemistry, biology, philosophy, art, architecture and design, cinema,
music, literature, sport, language, time and date), Italian and English,
in tools/tests/data/ask_domains.json. For each one:

  * the whole routing of the Assistant (tools/ask-bench/ask_bench.py, mode
    "local": no model, capabilities intercepted, network closed) takes the
    expected way: an exact computation, a capability, a lookup, or the
    model alone;
  * the rules decide the same on their own: understanding.py claims the
    computations and capabilities and nothing else, sources/lookup.route
    gives the expected source, kind and subject (the words sent);
  * where the answer is deterministic, it is checked: the computation's
    text (cap_compute.solve; SymPy is replaced by the answers in the data
    file), and the Source built by sources/lookup.fetch from hand-made
    Wikidata replies and the recorded Wiktionary entries of
    data/sources/more/.

No network, no model.

    python3 tools/tests/test_ask_domains.py
"""
import collections
import importlib.util
import json
import os
import sys
import tempfile
import time
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(HERE, "data", "ask_domains.json"), encoding="utf-8") as f:
    DATA = json.load(f)
CHROOT = os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot")
sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))
os.environ.setdefault("ZETA_I18N_DATA", os.path.join(CHROOT, "usr", "share", "zeta", "i18n-data"))
TMP = os.path.realpath(tempfile.mkdtemp(prefix="zeta-ask-domains-test-"))
os.environ["HOME"] = TMP
os.environ["XDG_RUNTIME_DIR"] = TMP
for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LC_TIME", "LC_MONETARY"):
    os.environ.pop(name, None)
os.environ["LANG"] = "C"
os.environ["TZ"] = "Europe/Rome"
time.tzset()

spec = importlib.util.spec_from_file_location("ask_bench", os.path.join(HERE, "..", "ask-bench", "ask_bench.py"))
bench = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bench)
assistant_class, provider = bench.setup("local")       # fixes cap_compute.NOW to the bench's day

from i18n import speaking  # noqa: E402
from intelligence import websearch as WS  # noqa: E402
from intelligence.agent import cap_compute as K  # noqa: E402
from intelligence.agent import understanding as U  # noqa: E402
from intelligence.calc import symbolic  # noqa: E402
from intelligence.sources import keyless, lookup as L  # noqa: E402

MORE = os.path.join(HERE, "data", "sources", "more")
WIKTIONARY = {("en", "ephemeral"): "wkt_en_ephemeral.json", ("it", "felice"): "wkt_it_happy.json"}
FAILS = []
COUNT = collections.Counter()


WEAK = {row[0]: row[6] for row in DATA["questions"] if len(row) > 6}
KNOWN = []


def check(name, ok, detail=""):
    if not ok and name.split(" ")[0] in WEAK:
        KNOWN.append(name)
        return
    if not ok:
        print("FAIL " + name + (("  " + str(detail)) if detail else ""))
        FAILS.append(name)


# ------------------------------------------------------------------ fakes
asked_sympy = []


def fake_sympy(request, timeout=0):
    asked_sympy.append(request)
    answer = DATA["sympy"].get("%s|%s" % (request.get("said"), request.get("op")))
    if answer is None:
        raise symbolic.Failed("failed")
    return answer


symbolic.available = lambda: True          # python3-sympy is in the image
symbolic.run = fake_sympy


def forbidden(*_a, **_k):
    raise AssertionError("no request may leave the computer here")


WD = DATA["wikidata"]


SEARCH = {key.casefold(): found for key, found in WD["search"].items()}


def fake_wikimedia(site, url, token=None, max_bytes=0):
    q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))
    if site == "wikidata.org":
        if q["action"] == "wbsearchentities":
            # the search ignores capitals, as Wikidata's does
            return SEARCH.get("%s|%s" % (q["search"].casefold(), q["language"]), {"search": []})
        if q["action"] == "wbgetclaims":
            return {"claims": {q["property"]: WD["claims"].get(q["entity"], {}).get(q["property"], [])}}
        if q["action"] == "wbgetentities":
            lang = q["languages"]
            return {"entities": {i: {"labels": {lang: {"language": lang, "value": WD["labels"][i].get(lang)
                                                       or WD["labels"][i]["en"]}}}
                                 for i in q["ids"].split("|") if i in WD["labels"]}}
    if site.endswith("wiktionary.org"):
        name = WIKTIONARY.get((site[:2], q.get("titles")))
        if name:
            with open(os.path.join(MORE, name), encoding="utf-8") as f:
                return json.load(f)
        return {"query": {"pages": [{"missing": True}]}}
    raise AssertionError("unexpected request " + url)




# ------------------------------------------------------------------ the questions
def coarse(route: str) -> str:
    """The way the bench names: math, cap:NAME, web (a lookup), model."""
    if route in ("math", "model") or route.startswith("cap:"):
        return route
    return "web"


LOOSE = {"robustness", "voice"}       # typed or said carelessly: the subject without capitals and articles


def loose(subject: str) -> str:
    return L.ARTICLES.sub("", subject.casefold()).strip()


def claimed(lang, question):
    with speaking(lang):
        got = U.understanding(question)
    return got[0][0] if got else None


# 1. the whole routing of the Assistant, in the bench's sandbox
for row in DATA["questions"]:
    qid, lang, _domain, question, route = row[:5]
    r = bench.ask(assistant_class, provider, {"id": qid, "lang": lang, "text": question})
    check("%s %r: the Assistant goes to %s" % (qid, question, coarse(route)), r["route"] == coarse(route), r["route"])

# 2. the rules alone, and the answers from the hand-made replies
WS.get_json = forbidden
keyless.get_json = forbidden
keyless.wikimedia = fake_wikimedia
for row in DATA["questions"]:
    qid, lang, domain, question, route = row[:5]
    expected = row[5] if len(row) > 5 else None
    COUNT[domain] += 1
    tag = "%s %r" % (qid, question)
    name = claimed(lang, question)
    found = L.route(question)
    if route == "math":
        check(tag + ": computed by code", name == "compute", name)
        with speaking(lang):
            got = K.solve(question)
        text = got.message if got else ""
        check(tag + ": exact answer has %r" % expected, got is not None and expected in text, text)
    elif route.startswith("cap:"):
        check(tag + ": capability " + route[4:], name == route[4:], name)
    elif route == "model":
        check(tag + ": no capability, no source", name is None and found is None, (name, found))
    else:
        source, _sep, rest = route.partition(":")
        kind, subject = rest.split(":", 1) if source != "encyclopedia" else ("", rest)
        check(tag + ": not claimed by a capability", name is None, name)
        if domain in LOOSE:
            same = found is not None and (found.name, found.kind) == (source, kind) and loose(found.subject) == loose(subject)
        else:
            same = found == L.Route(source, kind, subject)
        check(tag + ": route " + route, same, found)
        if expected and found is not None:
            got = L.fetch(found, question, {}, lang)
            snippet = got[0].snippet if got else ""
            check(tag + ": the Source says %r" % expected,
                  expected in snippet and got[0].title.startswith(("Wikidata", "Wiktionary")),
                  [(s.title, s.snippet[:200]) for s in got])

for said in DATA["never_routed"]:
    check("about the user or this computer, typed carelessly: no route for %r" % said, L.route(said) is None,
          L.route(said))

integrals = [a for a in asked_sympy if a.get("op") == "integrate" and a.get("said") == "x^2"]
check("the definite integral is sent with its bounds 0 and 1",
      integrals and all(a.get("low") == ["num", "0"] and a.get("high") == ["num", "1"] for a in integrals),
      integrals)

for domain in sorted(LOOSE):
    ids = [row[0] for row in DATA["questions"] if row[2] == domain]
    bad = {f.split(" ")[0] for f in FAILS + KNOWN if f.split(" ")[0] in ids}
    print("%s: %d of %d questions right" % (domain, len(ids) - len(bad), len(ids)))
for qid, why in WEAK.items():
    if any(k.startswith(qid + " ") for k in KNOWN):
        print("KNOWN %s (%s)" % (qid, why))
total = sum(COUNT.values())
print("%d questions in %d domains: %s" % (total, len(COUNT), ", ".join("%s %d" % kv for kv in sorted(COUNT.items()))))
print("\n%d failed" % len(FAILS) if FAILS else "\nall passed")
sys.exit(1 if FAILS else 0)
