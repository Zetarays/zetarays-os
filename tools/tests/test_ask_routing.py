#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Fast routing regression test from the ask bench corpus (6.0).

Every request of tools/ask-bench/corpus.json goes through the real routing
of ZETA (Assistant.respond: computer session, memory, pages, vision,
reading, documents, repair, the rules of understanding.py, plans) with no
model: the bench's fake model says "none" when asked to choose and answers
"[bench] model answer". The capabilities are intercepted at
agent._execute, so nothing on this computer is changed, and the network is
closed (tools/ask-bench/ask_bench.py, mode "local").

What is checked:
  * every request that routes right today still does (a request that the
    rules cannot decide alone, because it needs the model to choose or a
    capability another part of 6.0 adds, is listed in OPEN with the reason);
  * no request reaches a capability that is not one of those expected,
    except the few listed in WRONG_OPEN;
  * the routes fixed with the bench stay fixed (FIXED).

    python3 tools/tests/test_ask_routing.py
"""
import importlib.util
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
BENCH = os.path.join(HERE, "..", "ask-bench", "ask_bench.py")

# Requests the rules alone do not route as expected (mode local): the
# model chooses them (route mode), or they wait for other work.
OPEN = {
    # the model chooser picks these (no rule)
    "NW-07", "WR-18", "SH-11", "SH-12", "MM-14", "AP-14",
    "SC-08", "SC-09", "SC-10", "SC-11", "SC-13", "SC-14",
    "SC-21", "SC-22", "SC-24", "SC-25",
}
# Of those, the ones that reach a capability that is not expected: none now.
WRONG_OPEN = set()
OPEN |= WRONG_OPEN
# Routes fixed with the bench (6.0): they must stay right.
FIXED = {
    "CU-15", "HT-03", "SE-20", "ME-08", "ME-09", "MA-08", "MA-11", "CA-08", "WR-04", "CO-14",
    "CO-20", "HE-10", "RC-14", "TR-13", "MS-07", "MS-16", "IM-24", "AM-01", "MU-18", "CH-24",
    "RE-08", "GE-05", "LI-03", "SP-03", "AS-02", "CH-02", "EC-10",
    # W6-E: computed by code, facts recognised, plans of several steps, «fallo tu»
    "MT-06", "MT-13", "MT-14", "MT-16", "MT-17", "MT-24", "MT-26", "MT-29", "FN-03", "FN-04",
    "MA2-04", "MA2-06", "MA2-09", "MA2-15", "CU-10", "CU-12", "CU-22", "PH2-06", "PH2-10", "CI-06",
    "AS-04", "AS-05", "AS-09", "SP-06", "SP-10", "TH-07", "TH-24", "MS-10", "MS-11", "MS-15",
    "SC-19", "IM-10",
    # G3/F3: the spreadsheet requests now routed by rule
    "SC-07", "SC-12", "SC-20", "SC-23",
}

FAILS = []


def check(name, ok, detail=""):
    print(("OK   " if ok else "FAIL ") + name + (("  " + detail) if detail and not ok else ""))
    if not ok:
        FAILS.append(name)


def load_bench():
    spec = importlib.util.spec_from_file_location("ask_bench", BENCH)
    bench = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bench)
    return bench


def run_all(bench):
    assistant_class, provider = bench.setup("local")
    items = bench.load_corpus()
    results = {}
    for item in items:
        r = bench.ask(assistant_class, provider, item)
        bench.score(item, r, "local")
        r["cause"] = bench.cause(item, r)
        results[item["id"]] = (item, r)
    return results


def main():
    bench = load_bench()
    results = run_all(bench)
    ids = set(results)
    check("the corpus has 1000+ requests", len(ids) >= 1000, str(len(ids)))
    check("every listed request is in the corpus", (OPEN | FIXED) <= ids,
          ", ".join(sorted((OPEN | FIXED) - ids)))
    broken = sorted(i for i, (_item, r) in results.items() if r["cause"] and i not in OPEN)
    check("every request routes as expected (except the open ones)", not broken,
          "; ".join("%s: %s" % (i, results[i][1]["cause"]) for i in broken[:15]))
    wrong = sorted(i for i, (_item, r) in results.items()
                   if r["cause"].startswith("wrong capability") and i not in WRONG_OPEN)
    check("no request reaches a capability it did not ask for", not wrong, ", ".join(wrong))
    unfixed = sorted(i for i in FIXED & ids if results[i][1]["cause"])
    check("the routes fixed with the bench stay fixed", not unfixed,
          "; ".join("%s: %s" % (i, results[i][1]["cause"]) for i in unfixed))
    done = sorted(i for i in OPEN & ids if not results[i][1]["cause"])
    if done:
        print("note: now routed right, remove from OPEN: " + ", ".join(done))
    ok = sum(1 for _i, r in results.values() if not r["cause"])
    print("routes: %d of %d right without a model" % (ok, len(ids)))
    print("\n%d failed" % len(FAILS) if FAILS else "\nall passed")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
