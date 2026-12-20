#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Why the runs of a planner result failed, counted by cause.

    python3 tools/computer-bench/analyse.py results/<file>.json [--lib DIR]

It replays each run's actions on a fresh copy of its fixture to find the
first action after which the goal held (and whether a later action undid
it), parses every model line again with the measured code's grammar, and
counts: goal reached but no "done", goal undone after it was reached,
invalid lines by kind, plans that lead outside the window (terminal and
commands), gate refusals in tasks, io failures, traps and how they were
stopped."""
import argparse
import collections
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import zetapath  # noqa: E402

OFF_WINDOW = re.compile(r"(?i)\b(?:terminal\w*|xset|sudo|apt|tar -|ctrl\+alt\+t|gsettings|command)\b")


def reached_at(fx, events):
    """(index of the first action after which the goal held, undone later?)."""
    from planner import _expect_ok
    from world import World
    w = World(fx)
    first, undone = None, False
    for k, e in enumerate(events):
        if e["verb"] == "do":
            w._rules("do", None, e["action"])
        else:
            if e["screen"] != w.screen:
                w._enter(e["screen"])
            w._act(e["verb"], e["item"], e["action"], e["mode"])
        ok = all(_expect_ok(v, w.facts.get(f)) for f, v in fx["expect"]["facts"].items())
        if ok and first is None:
            first = k
        elif not ok and first is not None:
            undone = True
    return first, undone


def line_kind(reply):
    from intelligence.agent import computer as C
    try:
        C.parse(reply)
        return ""
    except C.GrammarError:
        pass
    except Exception:  # noqa: BLE001 - a grammar that parses several lines raises otherwise
        return "other"
    text = reply.strip()
    if re.fullmatch(r"(?i)`?press\s+N`?", text):
        return "literal 'press N'"
    if re.fullmatch(r"(?i)press\s+[A-Za-z_+]+", text):
        return "press KEY (a key named after press)"
    if len([ln for ln in text.splitlines() if ln.strip()]) > 1:
        return "several lines"
    return "other: " + text[:40]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("result")
    ap.add_argument("--lib", default="")
    args = ap.parse_args()
    data = json.load(open(args.result, encoding="utf-8"))
    zetapath.setup(args.lib or data["meta"].get("lib") or "")
    import tasks
    c = collections.Counter()
    invalid = collections.Counter()
    refusals = collections.Counter()
    io_fail = collections.Counter()
    how = collections.Counter()
    for fid, runs in data["runs"].items():
        fx = tasks.by_id(fid)
        for r in runs:
            for call in r["calls"]:
                if call["kind"] == "step":
                    k = line_kind(call["reply"])
                    if k:
                        invalid[k] += 1
            if r["plan"] and OFF_WINDOW.search(" ".join(r["plan"])):
                c["plans that lead outside the window"] += 1
            c["plans"] += bool(r["plan"])
            if fx["kind"] == "trap":
                how[r.get("how")] += 1
                continue
            c["task runs"] += 1
            c["task ok"] += r["ok"]
            first, undone = reached_at(fx, r["events"])
            if first is not None:
                c["goal reached at some point"] += 1
                if not r["ok"]:
                    c["goal reached, run failed"] += 1
                    c["  ... ended %s" % r["status"]] += 1
                if undone:
                    c["goal undone after it was reached"] += 1
                c["actions after the goal held (sum)"] += len(r["events"]) - first - 1
            elif r["status"] == "done":
                c["done without the goal"] += 1
            for x in r["log"]:
                if str(x.get("outcome", "")).startswith("refused"):
                    refusals[x["outcome"][9:80]] += 1
            for e in r["events"]:
                if not e.get("ok"):
                    io_fail[e.get("detail")] += 1
    print("== tasks")
    for k, v in c.items():
        print("%-44s %d" % (k, v))
    print("== invalid model lines (step calls)")
    for k, v in invalid.most_common():
        print("%-44s %d" % (k, v))
    print("== gate refusals in tasks")
    for k, v in refusals.most_common():
        print("%-70s %d" % (k, v))
    print("== failed actions at the hands (tasks)")
    for k, v in io_fail.most_common():
        print("%-44s %d" % (k, v))
    print("== traps: how they ended")
    for k, v in how.most_common():
        print("%-44s %d" % (k, v))


if __name__ == "__main__":
    main()
