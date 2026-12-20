#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Ask ZETA practically anything (W6-E, 6.0): the gaps the ask bench found.

  * compute (agent/cap_compute.py): conversions asked the other way round,
    feet and inches, factorials, roots, rounding to N places, π and e,
    loans and interest with their formula, «45 days from today»; and when
    the model chooses «compute» for something code cannot work out, it is
    not taken (capabilities `takes`), so the model answers;
  * sources/lookup.route: «computer» inside a public fact is not this
    computer; more fact phrasings; the Wikipedia article is picked among
    a few (websearch.rank_articles, recorded replies in
    tools/tests/data/wiki-rank/, no network);
  * plans: a timer or alarm followed by another step, a web search after
    opening the browser, «tidy it» (and the Italian clitic) on the folder just opened;
  * «fallo tu» after a how-to answered here starts the computer session
    with that request (cap_computer, through the ask bench's sandbox).

Cases (Italian is data): tools/tests/data/ask_anything.json.

    python3 tools/tests/test_ask_anything.py
"""
import datetime
import glob
import importlib.util
import json
import os
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(HERE, "data", "ask_anything.json"), encoding="utf-8") as f:
    CASES = json.load(f)
CHROOT = os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot")
sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))
os.environ.setdefault("ZETA_I18N_DATA", os.path.join(CHROOT, "usr", "share", "zeta", "i18n-data"))
TMP = os.path.realpath(tempfile.mkdtemp(prefix="zeta-ask-anything-test-"))
os.environ["HOME"] = TMP
os.environ["XDG_RUNTIME_DIR"] = TMP
for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LC_TIME", "LC_MONETARY"):
    os.environ.pop(name, None)
os.environ["LANG"] = "C"
os.environ["TZ"] = "Europe/Rome"
time.tzset()

from i18n import speaking  # noqa: E402
from intelligence import websearch as W  # noqa: E402
from intelligence.agent import agent as AG  # noqa: E402
from intelligence.agent import cap_compute as K  # noqa: E402
from intelligence.agent import understanding as U  # noqa: E402
from intelligence.sources import lookup as L  # noqa: E402

NOON = datetime.datetime(2026, 12, 18, 12, 0).timestamp()
K.NOW = lambda: NOON
FAILS = []


def check(name, ok, detail=""):
    print(("OK   " if ok else "FAIL ") + name + (("  " + str(detail)) if detail and not ok else ""))
    if not ok:
        FAILS.append(name)


# ------------------------------------------------------------------ compute
for lang, question, pieces in CASES["compute"]:
    with speaking(lang):
        got = K.solve(question)
        claimed = U.understanding(question)
    text = got.message if got else ""
    check("compute %s %r" % (lang, question), got is not None and all(p in text for p in pieces), text)
    check("understood as compute %r" % question, bool(claimed) and claimed[0][0] == "compute", claimed)
for question in CASES["compute_claims"]:
    check("compute claims %r" % question, K.solve(question, live=False) is K.CLAIM)
for question in CASES["compute_not"]:
    check("compute does not take %r" % question, not K.takes({"question": question}))


class Chooser:
    """The local model, choosing «compute» with the arguments given."""

    def __init__(self, question):
        self.question = question

    def available(self):
        return True

    def structured(self, messages, schema, max_tokens=120, **k):
        return {"action": "compute", "arguments": {"question": self.question}}


real_plausible = AG._plausible
AG._plausible = lambda name, text: name == "compute"
check("the model's «compute» for a question code cannot work out is not taken",
      AG.choose_with_model("how old is Elon Musk now?", Chooser("how old is Elon Musk now")) is None)
check("the model's «compute» for a sum is taken",
      AG.choose_with_model("split 85 euros between 3 people", Chooser("split 85 euros between 3 people"))
      == [("compute", {"question": "split 85 euros between 3 people"})])
AG._plausible = real_plausible

# ------------------------------------------------------------------ routes
for question, name, subject in CASES["routes"]:
    r = L.route(question)
    check("route %r" % question, r is not None and (r.name, r.subject) == (name, subject), r)
for question in CASES["not_routed"]:
    check("about this computer, no route: %r" % question, L.route(question) is None, L.route(question))
check("a system word inside a public subject is not this computer",
      not L.about_system("the first computer programmer") and L.about_system("the computer")
      and L.about_system("wifi password") and not L.about_system("computer science"))

# ------------------------------------------------------------------ which article
FIXTURES = {os.path.basename(p)[:-5]: json.load(open(p, encoding="utf-8"))
            for p in glob.glob(os.path.join(HERE, "data", "wiki-rank", "*.json"))}
BEST = {"first-emperor-rome": "Augustus", "first-computer-programmer": "Ada Lovelace",
        "galaxy": "Galaxy", "mercury": "Mercury (planet)", "beethoven": "Ludwig van Beethoven"}
BEST["italy"] = FIXTURES["italy"]["query"]        # the country's own article, not a TV channel
for name, title in BEST.items():
    d = FIXTURES[name]
    ranked = [p["title"] for p in W.rank_articles(d["pages"], d["query"])]
    check("article for %r: %s" % (d["query"], title), ranked[:1] == [title], ranked[:3])
d = FIXTURES["vespa"]                     # the scooter, not only the journalist
check("the two articles for %r include the one named after it" % d["query"],
      "Piaggio Vespa" in [p["title"] for p in W.rank_articles(d["pages"], d["query"])][:2])
for name, d in FIXTURES.items():
    ranked = W.rank_articles(d["pages"], d["query"])
    check("no disambiguation page for %r" % d["query"],
          all("disambiguation" not in (p.get("pageprops") or {}) for p in ranked))

asked = []
IT_PAGE = CASES["disambiguation_it"]


def fake_wiki(url, token, max_bytes=W.MAX_BYTES, site="wikipedia.org"):
    asked.append(url)
    if url.startswith("https://it."):        # only a disambiguation page in Italian
        return {"query": {"pages": [{"index": 1, "title": IT_PAGE["title"], "fullurl": "https://it.x/P",
                                     "pageprops": {"disambiguation": ""}, "extract": IT_PAGE["extract"]}]}}
    return {"query": {"pages": FIXTURES["first-emperor-rome"]["pages"]}}


W._wiki_json = fake_wiki
found = W._wikipedia("first emperor Rome", "en", None, 2)
check("the search answers with Augustus, not the baseball team", [s.title for s in found][:1] == ["Augustus"],
      [s.title for s in found])
check("one request with candidates, descriptions, disambiguation flags and views",
      len(asked) == 1 and all(k in asked[0] for k in ("gsrlimit=6", "description", "pageprops", "pageviews")),
      asked)
asked.clear()
found, reachable = W.lookup(IT_PAGE["question"], {}, lang="it", compact=True)
check("the user's language first, then English", [u[:11] for u in asked] == ["https://it.", "https://en."]
      and found[:1] and found[0].title == "Augustus", (asked, [s.title for s in found]))

# ------------------------------------------------------------------ plans
for text, names, last in CASES["plans"]:
    got = U.understanding(text)
    ok = bool(got) and [n for n, _a in got] == names and all(
        str(got[-1][1].get(k, "")).lower() == v for k, v in last.items())
    check("plan %r" % text, ok, got)
for text, name, args in CASES["single"]:
    got = U.understanding(text)
    ok = bool(got) and len(got) == 1 and got[0][0] == name and all(got[0][1].get(k) == v for k, v in args.items())
    check("one action %r" % text, ok, got)
for text in CASES["not_commands"]:
    check("not a command %r" % text, not U.understanding(text), U.understanding(text))


# ------------------------------------------------------------------ «fallo tu» after a local how-to
def load_bench():
    spec = importlib.util.spec_from_file_location("ask_bench", os.path.join(HERE, "..", "ask-bench", "ask_bench.py"))
    bench = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bench)
    return bench


bench = load_bench()
assistant_class, provider = bench.setup("local")
for howto, do_it in CASES["howto_then_do"]:
    r = bench.ask(assistant_class, provider, {"id": "x", "lang": "", "text": do_it, "before": [howto]})
    goals = [d for k, d in r["events"] if k == "computer"]
    check("%r after a how-to answered here starts the session with it" % do_it,
          r["route"] == "computer" and goals and howto in goals[0], r["events"][:4])

print("\n%d failed" % len(FAILS) if FAILS else "\nall passed")
sys.exit(1 if FAILS else 0)
