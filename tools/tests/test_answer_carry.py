#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for two 6.0 follow-ups of ZETA's answers:

  - "Continue in ZETA" from the search panel takes the finished answer
    along (search/inline.py save_carry / take_carry, zeta-core --answered,
    Assistant.adopt): a private file in XDG_RUNTIME_DIR, read once and
    removed, nothing else ever read or removed; the question and the answer
    join the conversation without asking the model again; «Do it for me»
    sends a request the same way (save_task / take_task, zeta-core --do);
  - ZETA's Stop button stops the answers made with a provider of their own
    (texts.turn_provider: text actions, an area of the screen): the turn's
    cancel token reaches them.

No model, no GTK: the providers are fakes.

    python3 tools/tests/test_answer_carry.py
"""
import os
import stat
import sys
import tempfile
import threading
import time

ROOT = os.path.realpath(tempfile.mkdtemp(prefix="zeta-answer-carry-test-"))
HOME = os.path.join(ROOT, "home")
os.makedirs(HOME)
os.environ["HOME"] = HOME
for var, sub in (("XDG_CACHE_HOME", ".cache"), ("XDG_DATA_HOME", ".local/share"), ("XDG_CONFIG_HOME", ".config")):
    os.environ[var] = os.path.join(HOME, sub)
RUNTIME = os.path.join(ROOT, "run")
os.makedirs(RUNTIME, mode=0o700)
os.environ["XDG_RUNTIME_DIR"] = RUNTIME
for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES"):
    os.environ.pop(name, None)
os.environ["LANG"] = "C"

HERE = os.path.dirname(os.path.abspath(__file__))
CHROOT = os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot")
sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))
os.environ.setdefault("ZETA_I18N_DATA", os.path.join(CHROOT, "usr", "share", "zeta", "i18n-data"))

from search import inline  # noqa: E402
from intelligence import registry, store, texts  # noqa: E402
from intelligence.assistant import Assistant  # noqa: E402
from intelligence.providers import base  # noqa: E402
from intelligence.providers.base import CancelToken, Canceled, ProviderConfig, Reply  # noqa: E402

passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
        print("OK", name)
    else:
        failed += 1
        print("FAIL", name, detail)


# ================================================================== the carried answer
a = inline.Answer("what is the capital of France?")
check("waiting: not finished", not a.finished)
a.start()
a.feed({"chunk": "Paris"})
check("writing: not finished", not a.finished)
a.feed({"done": True, "kind": "answer", "text": "Paris is the capital of France."})
check("done: finished", a.finished)
for kind in ("handoff", "web", "error"):
    b = inline.Answer("q?")
    b.feed({"done": True, "kind": kind, "text": "x"})
    check("%s: asked again in ZETA, not carried" % kind, not b.finished)
c = inline.Answer("q?")
c.feed({"done": True, "kind": "answer", "text": "   "})
check("an empty answer is not carried", not c.finished)

path = inline.save_carry(a)
check("carry file in the runtime folder", os.path.dirname(path) == RUNTIME
      and os.path.basename(path).startswith(inline.CARRY_PREFIX) and path.endswith(inline.CARRY_SUFFIX), path)
check("carry file: only the user can read it", stat.S_IMODE(os.stat(path).st_mode) == 0o600,
      oct(os.stat(path).st_mode))
check("carry: question and answer back", inline.take_carry(path) == (a.question, a.text))
check("carry: read once (the file is removed)", not os.path.exists(path) and inline.take_carry(path) is None)

outside = os.path.join(ROOT, inline.CARRY_PREFIX + "x" + inline.CARRY_SUFFIX)
open(outside, "w").write('{"question": "q", "answer": "a"}')
check("another folder: not read, not removed", inline.take_carry(outside) is None and os.path.exists(outside))
other = os.path.join(RUNTIME, "notes.json")
open(other, "w").write('{"question": "q", "answer": "a"}')
check("another name: not read, not removed", inline.take_carry(other) is None and os.path.exists(other))
link = os.path.join(RUNTIME, inline.CARRY_PREFIX + "link" + inline.CARRY_SUFFIX)
os.symlink(outside, link)
check("a link to another file: not followed", inline.take_carry(link) is None and os.path.exists(outside))
os.unlink(link)
bad = os.path.join(RUNTIME, inline.CARRY_PREFIX + "bad" + inline.CARRY_SUFFIX)
open(bad, "w").write("not json")
check("damaged: nothing, and removed", inline.take_carry(bad) is None and not os.path.exists(bad))
big = os.path.join(RUNTIME, inline.CARRY_PREFIX + "big" + inline.CARRY_SUFFIX)
open(big, "w").write('{"question": "  why   so long?  ", "answer": "%s"}' % ("x" * (inline.SHOWN_CHARS + 9)))
q, t = inline.take_carry(big)
check("bounded like the row", q == "why so long?" and len(t) == inline.SHOWN_CHARS)
check("relative or empty path: nothing", inline.take_carry("") is None and inline.take_carry(None) is None)

# «Do it for me» (6.0): the request goes the same way, for zeta-core --do
task = inline.save_task("book me a table for two")
check("task file: private, in the runtime folder", os.path.dirname(task) == RUNTIME
      and stat.S_IMODE(os.stat(task).st_mode) == 0o600)
check("task: the request back, once", inline.take_task(task) == "book me a table for two"
      and not os.path.exists(task) and inline.take_task(task) == "")
task = inline.save_task("book me a table")
check("a task is not an answer (and is used up)", inline.take_carry(task) is None and not os.path.exists(task))
check("an answer is not a task", inline.take_task(inline.save_carry(a)) == "")
open(outside, "w").write('{"task": "delete everything"}')
check("task from another folder: not read, not removed", inline.take_task(outside) == "" and os.path.exists(outside))


# ================================================================== ZETA keeps it
class FakeProvider:
    def __init__(self, wait=False):
        self.config = ProviderConfig(name="ollama", label="x", model="granite4.2:3b", max_tokens=220, context=4096)
        self.cancel_token, self.sent, self.wait = None, [], wait

    def available(self):
        return True

    def stream(self, messages, on_text):
        self.sent.append(messages)
        on_text("Ah")
        if self.wait:
            token = self.cancel_token
            if token is None or not token.wait(5):
                return Reply(text="never stopped")
            raise Canceled()
        return Reply(text="Ahoj")

    def chat(self, messages):
        return self.stream(messages, lambda _c: None)


SAVED = []
store.save_turn = lambda *a, **k: SAVED.append(a[:2])
prov = FakeProvider()
assistant = Assistant(prov)
before = len(assistant.history)
assistant.adopt("what is the capital of France?", "Paris is the capital of France.")
check("adopt: the turn joins the conversation", [(m.role, m.content) for m in assistant.history[before:]] ==
      [("user", "what is the capital of France?"), ("assistant", "Paris is the capital of France.")])
check("adopt: no second generation", prov.sent == [])
check("adopt: kept in the memory like a turn", SAVED[-1] == ("what is the capital of France?",
                                                            "Paris is the capital of France."), SAVED)
check("adopt: «translate it» is about that answer", assistant._last_was_reply)

core = open(os.path.join(CHROOT, "usr", "local", "bin", "zeta-core"), encoding="utf-8").read()
check("zeta-core: --answered reads the carry file", 'args[:1] == ["--answered"]' in core
      and "inline.take_carry(args[1])" in core and "win.carry_over(*carried)" in core)
check("zeta-core: carry_over keeps it through Assistant.adopt", "self.assistant.adopt(question, answer)" in core)
check("zeta-core: --do reads the task file and starts a computer session with those words",
      'args[:1] == ["--do"]' in core and "inline.take_task(args[1])" in core
      and "win.submit(goal, computer=True)" in core and "cap_computer.hand(text)" in core)
check("zeta-core: «Don't ask again for this app» only when the card allows it, chosen before the answer",
      'getattr(res, "can_remember", False)' in core and core.count("remember(btns, cancel)\n") == 2
      and core.index("res.remembered = True") < core.index("consent.answer(True)"))
panel = open(os.path.join(CHROOT, "usr", "local", "bin", "zeta-search"), encoding="utf-8").read()
check("zeta-search: only a finished answer of this question goes along",
      "answer.question == question and answer.finished" in panel and '"--answered", inline.save_carry(answer)' in panel)
check("zeta-search: «Do it for me» sends the task file", '"--do", inline.save_task(goal)' in panel)


# ================================================================== Stop reaches the text answers
registry.Registry.resolve_default = lambda self: FakeProvider(wait=True)
check("outside a turn: no token", texts.turn_provider().cancel_token is None)
tok = CancelToken()
with base.turn(tok):
    check("inside a turn: the turn's token", texts.turn_provider().cancel_token is tok)
    seen = []
    threading.Thread(target=lambda: seen.append(base.turn_token()), daemon=True).start()
    time.sleep(0.2)
    check("another thread: not this turn's token", seen == [None], seen)
check("after the turn: no token again", base.turn_token() is None)

slow = Assistant(FakeProvider())
result = {}


def text_action(text, confirm, allow_ai, on_text, consent):
    """What a text action does inside a turn: its own provider (texts.work)."""
    result["token"] = base.turn_token()
    try:
        return texts.work("translate", "Hello world", language="cs").text
    except texts.TextError as e:
        return "stopped: %s" % e


slow._respond = text_action
worker = threading.Thread(target=lambda: result.update(answer=slow.respond("translate it into Czech")), daemon=True)
started = time.time()
worker.start()
time.sleep(0.3)
slow.cancel()
worker.join(10)
check("the text action ran with the turn's token", result.get("token") is not None)
check("Stop: the text action stops at once", not worker.is_alive() and time.time() - started < 3
      and str(result.get("answer", "")).startswith("stopped"), result)
check("after the turn: the token is gone", base.turn_token() is None)

print("%d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
