#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for ZETA's answer inside the search panel, the helper side
(usr/libexec/zeta-search-answer, 6.0; the panel side is in
test_search_panel.py):

  - what goes where: the screen, a file, an action, guest mode -> ZETA's
    window; a few instant answers of the computer -> run here; the rest ->
    the local model, alone;
  - the model's answer streamed as JSON lines, nothing written to ZETA's
    memory, no earlier turns sent;
  - a question about current facts never goes online here: "web";
  - the question read from the standard input.

No model, no network: the provider is a fake.

    python3 tools/tests/test_search_answer.py
"""
import importlib.machinery
import io
import json
import os
import sys
import tempfile

ROOT = os.path.realpath(tempfile.mkdtemp(prefix="zeta-search-answer-test-"))
HOME = os.path.join(ROOT, "home")
os.makedirs(HOME)
os.environ["HOME"] = HOME
for var, sub in (("XDG_CACHE_HOME", ".cache"), ("XDG_DATA_HOME", ".local/share"), ("XDG_CONFIG_HOME", ".config")):
    os.environ[var] = os.path.join(HOME, sub)
os.environ["XDG_RUNTIME_DIR"] = os.path.join(ROOT, "run")
os.makedirs(os.environ["XDG_RUNTIME_DIR"], mode=0o700)
for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES"):
    os.environ.pop(name, None)
os.environ["LANG"] = "C"

HERE = os.path.dirname(os.path.abspath(__file__))
CHROOT = os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot")
sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))
os.environ.setdefault("ZETA_I18N_DATA", os.path.join(CHROOT, "usr", "share", "zeta", "i18n-data"))

H = importlib.machinery.SourceFileLoader(
    "zeta_search_answer", os.path.join(CHROOT, "usr", "libexec", "zeta-search-answer")).load_module()
from intelligence import guest, store, websearch  # noqa: E402
from intelligence.agent import understanding as U  # noqa: E402
from intelligence.providers.base import ProviderConfig, Reply  # noqa: E402

DATA = json.load(open(os.path.join(HERE, "data", "search-inline.json"), encoding="utf-8"))
passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
    else:
        failed += 1
        print("FAIL", name, detail)


# ================================================================== what goes where
real_understanding = U.understanding
check("the screen: ZETA's window", H.route(DATA["screen"]) == ("handoff", None))
U.understanding = lambda text: [("current_time", {})]
check("an instant answer of the computer: here", H.route(DATA["time"]) == ("action", ("current_time", {})))
U.understanding = lambda text: [("open_app", {"app": "firefox"})]
check("an action: ZETA's window (with its confirmations)", H.route(DATA["open_app"]) == ("handoff", None))
U.understanding = lambda text: [("current_time", {}), ("uptime", {})]
check("a plan: ZETA's window", H.route("what time is it and how long has it been on?") == ("handoff", None))
U.understanding = lambda text: None
check("a question: the model", H.route("what is the capital of France?") == ("ask", None))
guest.active = lambda: True
check("guest mode: ZETA's window", H.route("what is the capital of France?") == ("handoff", None))
guest.active = lambda: False


# ================================================================== the model, alone
class FakeProvider:
    def __init__(self, pieces=("Paris ", "is the capital.")):
        self.config = ProviderConfig(name="ollama", label="x", model="granite4.2:3b", max_tokens=220, context=4096)
        self.pieces, self.sent, self.cancel_token = pieces, [], None

    def available(self):
        return True

    def stream(self, messages, on_text):
        self.sent.append(messages)
        for p in self.pieces:
            on_text(p)
        return Reply(text="".join(self.pieces))

    def chat(self, messages):
        self.sent.append(messages)
        return Reply(text="".join(self.pieces))


SAVED = []
store.save_turn = lambda *a, **k: SAVED.append(a)
provider = FakeProvider()
websearch.is_time_sensitive = lambda text: False
websearch.is_technical = lambda text: False
out = []
H.answer("what is the capital of France?", out.append, provider)
check("streamed, then the end", out == [{"chunk": "Paris "}, {"chunk": "is the capital."},
                                       {"done": True, "kind": "answer", "text": "Paris is the capital."}], out)
check("no earlier turns: the question alone", len(provider.sent[0]) == 1 and provider.sent[0][0].role == "user",
      provider.sent)
check("nothing written to ZETA's memory", SAVED == [], SAVED)

# current facts: never online from here
websearch.is_time_sensitive = lambda text: True
store.search_knowledge = lambda *a, **k: []
websearch.lookup = lambda *a, **k: (_ for _ in ()).throw(AssertionError("went online"))
out = []
H.answer("who won the match yesterday?", out.append, provider)
check("current facts: needs a look online", out == [{"done": True, "kind": "web", "text": ""}], out)
websearch.is_time_sensitive = lambda text: False

# an instant answer of the computer
U.understanding = lambda text: [("uptime", {})]
out = []
H.answer(DATA["time"], out.append)
check("instant answer: run here", len(out) == 1 and out[0]["done"] and out[0]["kind"] in ("answer", "error")
      and out[0]["text"], out)
U.understanding = lambda text: [("open_app", {"app": "firefox"})]
out = []
H.answer(DATA["open_app"], out.append)
check("an action: nothing done here", out == [{"done": True, "kind": "handoff", "text": ""}], out)
U.understanding = real_understanding

# ================================================================== the input
lines = []
H._emit = lines.append
sys.stdin = io.StringIO(json.dumps({"question": "   "}))
check("no question: an error line", H.main() == 2 and lines and lines[-1]["kind"] == "error", lines)
sys.stdin = io.StringIO("not json")
check("bad input: an error line", H.main() == 2 and lines[-1]["kind"] == "error", lines)

print("%d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
