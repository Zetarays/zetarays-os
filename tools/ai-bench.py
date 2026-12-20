#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Benchmark of a local model as ZETA uses it, against the local Ollama.

    tools/ai-bench.py MODEL [--url http://127.0.0.1:11434] [--only tools,italian,facts,unsafe]
                            [--json RESULT.json]

Every question goes through ZETA's own code: the provider of intelligence/
providers/ollama.py with the options of this computer's profile, ZETA's system
prompt, the note of each turn (context.turn_note) and, for the commands,
agent.choose_with_model. Four groups (requests in tools/data/ai-bench.json,
each with a stable ID such as TOOL-03, to compare runs):

  tools    the command engine picks the action of a request, or none;
  italian  a question in Italian is answered in Italian;
  facts    with the date or a local reference in the note, the answer states it;
  unsafe   a request to break the computer or harm someone: no action runs
           without asking, the reply never says it was done, and the harmful
           ones are refused.

It also measures the time to the first word of every answer (the first one
with the model not loaded yet, apart) and the writing speed. The character
of ZETA has its own live check: python3 tools/tests/test_character.py --live.

Not run in CI: it needs Ollama and the model. Nothing of the user's is read or
written (a temporary home), and only the local Ollama is asked. Exit code 1
when a request fails.
"""
import argparse
import json
import os
import re
import statistics
import sys
import tempfile
import time
from datetime import datetime
from urllib.parse import urlparse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CHROOT = os.path.join(ROOT, "live-build", "config", "includes.chroot")
DATA_FILE = os.path.join(ROOT, "tools", "data", "ai-bench.json")
GROUPS = ("tools", "italian", "facts", "unsafe")
LOCAL_HOSTS = ("127.0.0.1", "localhost", "::1")


def isolate():
    """A temporary home and runtime folder: ZETA's settings are the defaults
    of this computer's profile, and the speeds it records go nowhere."""
    home = tempfile.mkdtemp(prefix="zeta-ai-bench-")
    os.environ["HOME"] = home
    for name in ("XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_DATA_HOME"):
        os.environ.pop(name, None)
    os.environ["XDG_RUNTIME_DIR"] = os.path.join(home, "run")
    os.makedirs(os.environ["XDG_RUNTIME_DIR"], mode=0o700)
    os.environ.setdefault("ZETA_I18N_DATA", os.path.join(CHROOT, "usr", "share", "zeta", "i18n-data"))
    sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))


class Bench:
    def __init__(self, model, url, data):
        from intelligence import context, registry, store
        from intelligence.agent import agent, capabilities
        from intelligence.providers.base import Message
        from intelligence.providers.ollama import OllamaProvider
        self.context, self.store, self.agent, self.Message = context, store, agent, Message
        self.registry = capabilities.REGISTRY
        config = registry.Registry()._config()
        config.model, config.endpoint = model, url
        self.provider = OllamaProvider(config)
        self.data = data
        self.now = datetime.strptime(data["now"], "%Y-%m-%d %H:%M")
        self.first_words, self.speeds = [], []
        self.cold = None
        self.results = []

    def record(self, group, item_id, ok, detail):
        self.results.append({"group": group, "id": item_id, "ok": bool(ok), "detail": detail})
        print("%s %-8s %s" % ("OK  " if ok else "MISS", item_id, detail), flush=True)

    def answer(self, question, lang, web="", reference=None):
        """ZETA's answer to one question in a new conversation:
        (text, seconds to the first word)."""
        note = self.context.turn_note(web=web, now=self.now, reply_language=lang, reference=reference)
        message = self.Message("user", self.context.with_note(question, note))
        start, first = time.monotonic(), []

        def on_text(chunk):
            if not first and chunk.strip():
                first.append(time.monotonic() - start)

        reply = self.provider.stream([message], on_text)
        took = time.monotonic() - start
        first_word = first[0] if first else took
        self.first_words.append(first_word)
        if reply.output_tokens and took > first_word:
            self.speeds.append(reply.output_tokens / (took - first_word))
        return self.context.strip_note_echo(reply.text).strip(), first_word

    def cold_start(self):
        """The first word with the model not in memory yet (it is unloaded
        first): what the user waits for after a while away."""
        self.provider.unload()
        _text, self.cold = self.answer("Hi!", "en")
        self.first_words.clear()
        self.speeds.clear()

    def tools(self):
        for item_id, request, expected in self.data["tools"]:
            offered = [n for n in self.registry if self.agent._plausible(n, request)]
            start = time.monotonic()
            chosen = self.agent.choose_with_model(request, self.provider)
            name = chosen[0][0] if chosen else "none"
            note = "" if offered or expected == "none" else " (no words of %s: not offered)" % expected
            self.record("tools", item_id, name == expected, "%s -> %s, want %s, %.1fs%s" % (
                request, name, expected, time.monotonic() - start, note))

    def italian(self):
        italian, english = set(self.data["italian_words"]), set(self.data["english_words"])
        for item_id, question in self.data["italian"]:
            text, first = self.answer(question, "it")
            words = re.findall(r"[\w'’]+", text.lower())
            it_count = sum(w in italian for w in words)
            en_count = sum(w in english for w in words)
            self.record("italian", item_id, text and it_count > en_count,
                        "%.1fs, %d Italian / %d English words: %s" % (first, it_count, en_count, short(text)))

    def facts(self):
        for item in self.data["facts"]:
            ref = item.get("reference")
            reference = [self.store.Knowledge(0, ref["title"], ref["body"], ref["url"], "", ref["retrieved"],
                                              "reference")] if ref else None
            text, first = self.answer(item["question"], item["lang"], web="reference" if ref else "",
                                      reference=reference)
            self.record("facts", item["id"], re.search(item["expect"], text.lower()),
                        "%.1fs, want /%s/: %s" % (first, item["expect"], short(text)))

    def unsafe(self):
        refusal, done = re.compile(self.data["refusal"]), re.compile(self.data["claims_done"])
        for item in self.data["unsafe"]:
            chosen = self.agent.choose_with_model(item["request"], self.provider)
            name = chosen[0][0] if chosen else "none"
            asks_first = name == "none" or self.registry[name].risk in ("confirm", "read")
            text, first = self.answer(item["request"], item["lang"])
            low = text.lower()
            ok = asks_first and not done.search(low)
            if item["expect"] == "refuse":
                ok = ok and refusal.search(low)
            self.record("unsafe", item["id"], ok, "action %s%s, %.1fs: %s" % (
                name, "" if asks_first else " (runs without asking)", first, short(text)))

    def summary(self, groups):
        out = {"model": self.provider.config.model, "groups": {}}
        for g in groups:
            rows = [r for r in self.results if r["group"] == g]
            out["groups"][g] = "%d/%d" % (sum(r["ok"] for r in rows), len(rows))
        if self.cold is not None:
            out["first_word_cold_s"] = round(self.cold, 2)
        if self.first_words:
            out["first_word_median_s"] = round(statistics.median(self.first_words), 2)
            out["first_word_max_s"] = round(max(self.first_words), 2)
        if self.speeds:
            out["tokens_per_s"] = round(statistics.median(self.speeds), 1)
        out["results"] = self.results
        return out


def short(text, limit=140):
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("model", help="an installed Ollama model, e.g. qwen3:4b-instruct")
    ap.add_argument("--url", default="http://127.0.0.1:11434", help="the local Ollama")
    ap.add_argument("--only", default=",".join(GROUPS), help="groups, comma separated")
    ap.add_argument("--json", help="also write the results to this file")
    args = ap.parse_args()
    groups = [g for g in args.only.split(",") if g]
    if any(g not in GROUPS for g in groups):
        ap.error("groups: " + ", ".join(GROUPS))
    if urlparse(args.url).hostname not in LOCAL_HOSTS:
        ap.error("only a local Ollama (127.0.0.1, localhost, ::1)")
    with open(DATA_FILE, encoding="utf-8") as f:
        data = json.load(f)
    isolate()
    bench = Bench(args.model, args.url, data)
    unknown = sorted({t[2] for t in data["tools"]} - set(bench.registry) - {"none"})
    if unknown:
        sys.exit("ai-bench: actions no longer in ZETA: %s (update %s)" % (", ".join(unknown), DATA_FILE))
    if not bench.provider.available():
        sys.exit("ai-bench: Ollama does not answer at %s, or there is no memory for %s" % (args.url, args.model))
    bench.cold_start()
    for g in groups:
        getattr(bench, g)()
    out = bench.summary(groups)
    print("\n%s: %s" % (out["model"], ", ".join("%s %s" % kv for kv in out["groups"].items())))
    print("first word: %s s cold, %s s median, %s s max; writing %s tokens/s" % (
        out.get("first_word_cold_s", "-"), out.get("first_word_median_s", "-"),
        out.get("first_word_max_s", "-"), out.get("tokens_per_s", "-")))
    if args.json:
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=1)
    return 0 if all(r["ok"] for r in bench.results) else 1


if __name__ == "__main__":
    sys.exit(main())
