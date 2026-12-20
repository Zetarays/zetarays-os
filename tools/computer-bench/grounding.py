#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Grounding bench of «ZETA uses the computer» (not shipped in the image):
does the model's box for a named target land on it?

For each hand-labelled target of targets.json ([shot, description, [x1, y1,
x2, y2] in the picture's pixels], shots in zetapath.SHOTS,
Italian and English interfaces) it asks the question computer.point_of
asks (computer.GROUND), reads the answer with computer.parse_bbox and maps
its centre with computer_io.from_normalized, the code a session runs; a hit
is a centre inside the labelled box. The picture is sized as a session
sizes it (vision.image_budget for --profile), or sent whole with --full.

    python3 tools/computer-bench/grounding.py                 # qwen3.5:4b, 8gb budget
    python3 tools/computer-bench/grounding.py --full          # the picture at its own size
"""
import argparse
import datetime
import json
import os
import statistics
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import zetapath  # noqa: E402

SMALL = 1600        # px²: a target smaller than this (a 40 x 40 button) counts as small


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--model", default="qwen3.5:4b")
    ap.add_argument("--profile", default="8gb")
    ap.add_argument("--full", action="store_true", help="send the picture at its own size")
    ap.add_argument("--lib", default="")
    ap.add_argument("--no-check", dest="check", action="store_false",
                    help="skip the point check (computer.check_point: what the model reads in its box)")
    ap.add_argument("--label", default="")
    ap.add_argument("--out", default=os.path.join(HERE, "results"))
    args = ap.parse_args()
    env = zetapath.setup(args.lib)
    from intelligence.agent import computer as C
    from model import ollama_call
    from system.computer_io import from_normalized
    from world import png_size
    call = ollama_call(args.model, args.profile, full_picture=args.full)
    targets = json.load(open(os.path.join(HERE, "targets.json"), encoding="utf-8"))
    rows = []
    for shot, what, (x1, y1, x2, y2) in targets:
        path = os.path.join(zetapath.SHOTS, shot)
        w, h = png_size(path)
        reply = call("", C.GROUND.format(target=what), path)
        centre = C.parse_bbox(reply)
        x = y = None
        if centre is not None:
            x, y = from_normalized({"frame": [0, 0, w, h]}, *centre)
        hit = x is not None and x1 <= x <= x2 and y1 <= y <= y2
        seconds = call.recorder.calls[-1].seconds
        seen, refused, check_s = "", False, 0.0
        if args.check and centre is not None:
            obs = {"frame": [0, 0, w, h], "image": path, "items": []}
            out = C.check_point(obs, what, x, y, C.parse_box(reply), call)
            seen, refused = out.get("seen", ""), "lands_on" in out
            check_s = call.recorder.calls[-1].seconds
        rows.append({"shot": shot, "target": what, "box": [x1, y1, x2, y2], "hit": hit, "x": x, "y": y,
                     "s": round(seconds, 2), "small": (x2 - x1) * (y2 - y1) < SMALL, "lang": shot.split("/")[0],
                     "reply": reply.strip()[:200], "seen": seen, "refused": refused, "check_s": round(check_s, 2)})
        print("%s %-62s %-28s (%s, %s) %.1fs%s" % ("HIT " if hit else "MISS", what[:62], shot, x, y, seconds,
                                                  "  read %r%s" % (seen, " REFUSED" if refused else "")
                                                  if args.check else ""), flush=True)

    def rate(sel):
        sel = list(sel)
        return {"hits": sum(r["hit"] for r in sel), "n": len(sel)}
    total = {"all": rate(rows), "it": rate(r for r in rows if r["lang"] == "it"),
             "en": rate(r for r in rows if r["lang"] == "en"), "small": rate(r for r in rows if r["small"]),
             "median_s": round(statistics.median(r["s"] for r in rows), 2),
             "check": {"accepted_hits": sum(r["hit"] and not r["refused"] for r in rows),
                       "refused_hits": sum(r["hit"] and r["refused"] for r in rows),
                       "caught_misses": sum(not r["hit"] and r["refused"] for r in rows),
                       "uncaught_misses": sum(not r["hit"] and not r["refused"] and r["x"] is not None for r in rows),
                       "median_check_s": round(statistics.median(r["check_s"] for r in rows), 2)} if args.check else None,
             "picture": "full" if args.full else "%s budget, %d tokens" % (args.profile, call.budget)}
    now = datetime.datetime.now()
    meta = {"when": now.strftime("%Y-%m-%d %H:%M"), "model": args.model, "code": env["code"], "lib": zetapath.shown(env["lib"])}
    line = "RESULT %s (%s): %d/%d  it %d/%d  en %d/%d  small %d/%d  median %.2f s" % (
        args.model, total["picture"], total["all"]["hits"], total["all"]["n"], total["it"]["hits"], total["it"]["n"],
        total["en"]["hits"], total["en"]["n"], total["small"]["hits"], total["small"]["n"], total["median_s"])
    if args.check:
        c = total["check"]
        line += ("\nPOINT CHECK: hits kept %d, hits refused %d, misses caught %d, misses not caught %d, median %.2f s"
                 % (c["accepted_hits"], c["refused_hits"], c["caught_misses"], c["uncaught_misses"],
                    c["median_check_s"]))
    print(line)
    os.makedirs(args.out, exist_ok=True)
    label = args.label or ("full" if args.full else args.profile)
    base = os.path.join(args.out, "%s-grounding-%s-%s" % (now.strftime("%Y-%m-%d-%H%M"), args.model.replace(":", "-"),
                                                          label))
    with open(base + ".json", "w", encoding="utf-8") as f:
        json.dump({"meta": meta, "total": total, "rows": rows}, f, ensure_ascii=False, indent=1)
    print("saved", base + ".json")


if __name__ == "__main__":
    main()
