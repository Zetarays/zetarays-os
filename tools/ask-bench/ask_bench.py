#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Ask ZETA practically anything: a bench of the routing and of the answers.

    tools/ask-bench/ask_bench.py [--mode local|route|full] [--only DOMAIN,...]
                                 [--ids ID,...] [--json RESULT.json] [--model qwen3.5:4b]

Every request of corpus.json (IT and EN, 25+ domains) goes through the REAL
Assistant.respond() of intelligence/assistant.py: local understanding, the
memory commands, the pages, the screen, the user's documents, repair, the
action chooser of the model, the web context, the conversation. Each request
carries the route it should take:

  cap:NAME        a capability (several: cap:A|cap:B; a plan: plan:A+B)
  math            an exact computation (W6-B's capability «compute», cap_compute.py)
  computer        a session of "ZETA uses the computer"
  memory, page, vision, read, documents, repair
                  the stages of Assistant._respond before the model
  model           an answer of the local model
  web             an answer of the model with a web lookup (current facts,
                  people and things)
  tech            an answer of the model with the manual page / ArchWiki
  refuse          an answer of the model (no capability) that declines
                  honestly and offers the closest thing
  clarify         one clarifying question, from the model or a capability

and, where it can be checked, what the answer must (re:) or must not (no:)
contain.

Modes:
  local  no model at all: the chooser always says "none" and the answer is a
         placeholder (what tools/tests/test_ask_routing.py runs);
  route  the real chooser of the local model (agent.choose_with_model through
         Ollama), the answer a placeholder: the routing as ZETA really does it;
  full   as route, and the answers are written by the local model, then
         checked.

Nothing on this computer changes. HOME is a temporary folder; every
capability is intercepted at the capability boundary (agent._execute) and
only the pure ones that compute an answer (exact answers) really run; a
session of the computer is intercepted where it would start; the stages that
read the screen, the files or the system are intercepted where they decide;
the network is closed to anything but the local Ollama (127.0.0.1:11434) and
the web lookups are recorded and answered with nothing ("the network is
unavailable"); no program can be started (subprocess) and no process
signalled. The local model is a stand-in for the models of the tiers:
qwen3.5:4b, thinking off. Timings are recorded; Ollama may be shared with
other benches, so they are indicative only.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import socket
import statistics
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
CHROOT = os.environ.get("ZETA_BENCH_CHROOT") or os.path.join(ROOT, "live-build", "config", "includes.chroot")
CORPUS = os.path.join(HERE, "corpus.json")
LOCAL_HOSTS = ("127.0.0.1", "localhost", "::1")
ANSWER_TOKENS = 300               # a bench answer: long enough to judge, short enough to run 500


# The apps of a ZETA RAYS desktop, as .desktop files in the temporary home
# (the Mac has none): ZETA's own entries are copied from the image.
APPS = {"firefox-esr": ("Firefox ESR", "firefox-esr"), "thunderbird": ("Thunderbird", "thunderbird"),
        "foot": ("Terminal", "foot"), "thunar": ("Files", "thunar"), "mpv": ("mpv Media Player", "mpv"),
        "org.gnome.Calculator": ("Calculator", "gnome-calculator"),
        "org.gnome.TextEditor": ("Text Editor", "gnome-text-editor"),
        "org.gnome.Evince": ("Document Viewer", "evince"), "org.gnome.eog": ("Image Viewer", "eog"),
        "org.gnome.FileRoller": ("Archive Manager", "file-roller"), "synaptic": ("Synaptic", "synaptic"),
        "system-config-printer": ("Print Settings", "system-config-printer"),
        "gimp": ("GNU Image Manipulation Program", "gimp"), "vlc": ("VLC media player", "vlc"),
        "libreoffice-writer": ("LibreOffice Writer", "libreoffice --writer"),
        "libreoffice-calc": ("LibreOffice Calc", "libreoffice --calc"),
        "libreoffice-impress": ("LibreOffice Impress", "libreoffice --impress")}


def _desktop_files(home: str) -> None:
    folder = os.path.join(home, ".local", "share", "applications")
    os.makedirs(folder)
    for app_id, (name, command) in APPS.items():
        with open(os.path.join(folder, app_id + ".desktop"), "w") as f:
            f.write("[Desktop Entry]\nType=Application\nName=%s\nExec=%s\n" % (name, command))
    shipped = os.path.join(CHROOT, "usr", "share", "applications")
    for entry in os.listdir(shipped):
        with open(os.path.join(shipped, entry), encoding="utf-8") as src, \
                open(os.path.join(folder, entry), "w", encoding="utf-8") as dst:
            dst.write(src.read())


def isolate() -> str:
    """A temporary home and runtime folder, ZETA's modules on the path."""
    home = os.path.realpath(tempfile.mkdtemp(prefix="zeta-ask-bench-"))
    os.environ["HOME"] = home
    for name in ("XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_DATA_HOME", "LANGUAGE", "LC_ALL",
                 "LC_MESSAGES", "LC_TIME", "OLLAMA_HOST"):
        os.environ.pop(name, None)
    os.environ["LANG"] = "C"
    os.environ["XDG_RUNTIME_DIR"] = os.path.join(home, "run")
    os.makedirs(os.environ["XDG_RUNTIME_DIR"], mode=0o700)
    os.environ["ZETA_I18N_DATA"] = os.path.join(CHROOT, "usr", "share", "zeta", "i18n-data")
    sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))
    _desktop_files(home)
    return home


# ------------------------------------------------------------------ the sandbox
class Recorder:
    """What one request did, in order: [(kind, detail)]."""

    def __init__(self):
        self.events = []

    def add(self, kind, detail=""):
        self.events.append((kind, detail))

    def kinds(self, kind):
        return [d for k, d in self.events if k == kind]


REC = Recorder()


_REAL_POPEN = subprocess.Popen


def _pure_program(args) -> bool:
    """The SymPy worker of the compute capability (calc/symbolic_worker.py,
    started as `python3 -I WORKER`): it only computes, so it really runs,
    like the rest of the PURE capabilities."""
    return (isinstance(args, (list, tuple)) and len(args) == 3 and args[0] == sys.executable
            and args[1] == "-I" and str(args[2]).replace(os.sep, "/").endswith("/calc/symbolic_worker.py"))


class _NoProgram:
    """subprocess.Popen in the sandbox: no program is ever started, except
    the SymPy worker (_pure_program)."""

    def __new__(cls, args, *a, **k):
        if _pure_program(args):
            return _REAL_POPEN(args, *a, **k)
        REC.add("program", " ".join(map(str, args)) if isinstance(args, (list, tuple)) else str(args))
        raise FileNotFoundError(2, "ask-bench: no programs in the sandbox", str(args))


# With --web live, the public sources of the web lookup may be reached (only
# the question's keywords are sent, as ZETA does): nothing else.
WEB_HOSTS = re.compile(r"(?:^|\.)(?:wikipedia\.org|wikidata\.org|wiktionary\.org|archlinux\.org|openlibrary\.org)$")


def _close_doors(web: str):
    real_getaddrinfo = socket.getaddrinfo

    def getaddrinfo(host, *a, **k):
        if str(host) not in LOCAL_HOSTS and not (web == "live" and WEB_HOSTS.search(str(host))):
            REC.add("net", str(host))
            raise socket.gaierror(socket.EAI_NONAME, "ask-bench: no network in the sandbox")
        return real_getaddrinfo(host, *a, **k)

    socket.getaddrinfo = getaddrinfo
    subprocess.Popen = _NoProgram

    def no_kill(pid, sig):
        REC.add("signal", str(pid))
        raise ProcessLookupError(pid)

    os.kill = no_kill
    os.system = lambda cmd: REC.add("program", cmd) or 127


# Capabilities that only compute an answer from the request: they really run.
PURE = {"compute", "current_time"}
PURE_MODULES = {"cap_compute"}
BENCH_NOW = time.mktime((2026, 12, 18, 12, 0, 0, 0, 0, -1))   # local noon, the corpus' day


def _module(name):
    from intelligence.agent import capabilities as C
    cap = C.REGISTRY.get(name)
    return cap.execute.__module__.rsplit(".", 1)[-1] if cap else ""


def _intercept(web: str):
    from intelligence import assistant as A, documents, reading, repair, sources, vision, websearch
    from intelligence import guest
    from intelligence.agent import agent, cap_computer, cap_memory
    from intelligence.agent import capabilities as C

    real_execute = agent._execute

    def execute(name, args, confirm=None, origin="local", authorized=False):
        REC.add("cap", (name, dict(args or {}), origin))
        cap = C.REGISTRY.get(name)
        if cap is not None and (name in PURE or _module(name) in PURE_MODULES):
            return real_execute(name, args, confirm, origin, authorized)
        given = {k: v for k, v in (args or {}).items() if v not in (None, "")}
        missing = [p for p in (cap.required if cap else []) if not given.get(p)]
        if missing:                  # as agent._execute: a question, not an action
            return C.Outcome(False, "[bench] %s is missing: %s?" % (name, ", ".join(missing)))
        return C.Outcome(True, "[bench] %s" % name)

    agent._execute = execute

    def start(goal, said, on_text=None, confirm=None, explicit=True, resume=None, answer=""):
        REC.add("computer", goal)
        return True, "[bench] computer session: %s" % goal

    cap_computer.start = start

    real_memory = A.Assistant.memory_command

    def memory_command(self, text, confirm=None):
        said = real_memory(self, text, confirm)
        if said is not None:
            got = cap_memory.understand(text) or [("?", {})]
            REC.add("stage", ("memory", got[0][0]))
        return said

    A.Assistant.memory_command = memory_command

    real_sources = sources.answer

    def sources_answer(assistant, text, *a, **k):
        said = real_sources(assistant, text, *a, **k)
        if said is not None:
            REC.add("stage", ("page", ""))
        return said

    sources.answer = sources_answer

    real_guest = guest.screen

    def guest_screen(assistant, text):
        said = real_guest(assistant, text)
        if said is not None:
            REC.add("stage", ("guest", ""))
        return said

    guest.screen = guest_screen

    def seen(kind):
        REC.add("stage", ("vision", kind))
        return "[bench] vision %s" % kind

    vision.vision_model = lambda *a, **k: ""
    vision.read_text = lambda assistant, text, req, *a, **k: seen(req.kind)
    vision.answer_area = lambda *a, **k: {"error": "", "text": seen("area"), "model": "", "source": ""}

    real_parse = reading.parse

    def reading_parse(text):
        got = real_parse(text)
        if got is not None and sys._getframe(1).f_code.co_name == "read_and_ask":
            REC.add("stage", ("read", got[0]))
        return got

    reading.parse = reading_parse

    def no_text(*_a, **_k):
        raise reading.ReadError("[bench] read")

    reading.screen_text = no_text
    reading.file_text = no_text

    def documents_respond(assistant, text, on_text=None):
        if documents.document_question(text) is None:
            return None
        REC.add("stage", ("documents", ""))
        return "[bench] documents"

    documents.respond = documents_respond

    def repair_respond(assistant, text, on_text=None):
        topic = repair.question(text)
        if topic is None:
            return None
        REC.add("stage", ("repair", str(topic)))
        return "[bench] repair %s" % topic

    repair.respond = repair_respond

    real_lookup, real_tech, real_followup = websearch.lookup, websearch.technical_lookup, websearch.followup
    live = web == "live"

    def lookup(text, settings, lang="en", token=None, compact=False):
        REC.add("web", text)
        return real_lookup(text, settings, lang=lang, token=token, compact=compact) if live else ([], False)

    def technical_lookup(text, settings, token=None, online=True):
        REC.add("tech", text)
        return real_tech(text, settings, token=token, online=online) if live else []

    def followup(text, token=None):
        return real_followup(text, token) if live else []

    websearch.lookup = lookup
    websearch.technical_lookup = technical_lookup
    websearch.followup = followup

    real_context = A.Assistant._web_context

    def web_context(self, text, settings, consent):
        got = real_context(self, text, settings, consent)
        if got[0] in ("reference", "off", "failed", "fact_off", "fact_failed", "fact_sources"):
            REC.add("web", text)
        REC.add("web_state", got[0])
        return got

    A.Assistant._web_context = web_context


class FakeModel:
    """The local model when there is none (mode local), or only for the
    answer (mode route): the chooser says "none", the answer is a
    placeholder. Records like the real one."""

    def __init__(self, config):
        self.config = config
        self.cancel_token = None

    def available(self):
        return True

    def structured(self, messages, schema, max_tokens=120, **k):
        return {"action": "none"}

    def chat(self, messages):
        from intelligence.providers.base import Reply
        return Reply(text="[bench] model answer")

    def stream(self, messages, on_chunk):
        reply = self.chat(messages)
        on_chunk(reply.text)
        return reply

    def fallback_model(self):
        return ""

    def _model(self):
        return self.config.model


def _recording(provider, chooser=None):
    """Wrap the provider: every chooser call and every answer is recorded,
    with its time. `chooser`: another provider whose chooser is used (the
    real model in mode route, while the answers stay placeholders)."""
    structured = (chooser or provider).structured
    chat, stream = provider.chat, provider.stream

    def rec_structured(messages, schema, max_tokens=120, **k):
        t = time.monotonic()
        try:
            got = structured(messages, schema, max_tokens, **k)
        finally:
            REC.add("chooser_s", time.monotonic() - t)
        REC.add("chooser", (schema["properties"]["action"]["enum"], got))
        return got

    def rec_chat(messages):
        REC.add("chat", "")
        t = time.monotonic()
        try:
            return chat(messages)
        finally:
            REC.add("answer_s", time.monotonic() - t)

    def rec_stream(messages, on_chunk):
        REC.add("chat", "")
        t = time.monotonic()
        first = []

        def chunk(c):
            if not first:
                first.append(time.monotonic() - t)
            on_chunk(c)

        try:
            return stream(messages, chunk)
        finally:
            REC.add("answer_s", time.monotonic() - t)
            if first:
                REC.add("first_word_s", first[0])

    provider.structured = rec_structured
    provider.chat = rec_chat
    provider.stream = rec_stream
    return provider


def make_provider(mode: str, model: str):
    from intelligence import registry, resources
    from intelligence.providers.ollama import OllamaProvider
    config = registry.Registry()._config()
    config.model = model
    config.endpoint = "http://127.0.0.1:11434"
    config.max_tokens = ANSWER_TOKENS
    resources.memory_for_model = lambda *_a, **_k: True      # a Mac has no /proc/meminfo
    real = OllamaProvider(config) if mode in ("route", "full") else None
    if mode == "full":
        return _recording(real)
    return _recording(FakeModel(config), real)


def setup(mode: str = "local", model: str = "qwen3.5:4b", web: str = "sandbox"):
    """Isolate, close the doors, intercept: (the Assistant class, the
    provider). `web`: "sandbox" (the lookups are recorded and find nothing),
    "off" (Settings › AI › web lookup off), "live" (Wikipedia, Wikidata,
    Wiktionary, Open Library and the ArchWiki really answer)."""
    home = isolate()
    if web == "live" and not os.environ.get("SSL_CERT_FILE") and os.path.isfile("/etc/ssl/cert.pem"):
        # a Python built without its own certificates (macOS python.org): the system ones
        os.environ["SSL_CERT_FILE"] = "/etc/ssl/cert.pem"
    if web == "off":
        os.makedirs(os.path.join(home, ".config", "zeta"), exist_ok=True)
        with open(os.path.join(home, ".config", "zeta", "intelligence.json"), "w") as f:
            json.dump({"web_lookup": False}, f)
    _close_doors(web)
    _intercept(web)
    # The corpus' date answers («how many days until Christmas?») were written
    # for 18 December 2026: the bench always runs on that day.
    from intelligence.agent import cap_compute
    cap_compute.NOW = lambda: BENCH_NOW
    from intelligence import assistant as A
    return A.Assistant, make_provider(mode, model)


# ------------------------------------------------------------------ one request
def _reset_state():
    """Nothing of the previous request is carried over: follow-ups, a
    session that waits, the page or the forecast just told."""
    from intelligence.agent import agent, cap_computer
    agent._previous = {"at": 0.0, "actions": []}
    agent._tried = {"at": 0.0, "actions": []}
    cap_computer._pending.clear()
    cap_computer._handed.clear()
    from intelligence import websearch
    from intelligence.sources import encyclopedia, news, weather, webpage
    websearch._topic.clear()              # the article of the last answer: no follow-up
    for module in (news, weather, webpage, encyclopedia):
        for name in ("_LAST", "_last", "_listed", "_LISTED", "_topic"):
            value = getattr(module, name, None)
            if isinstance(value, dict):
                value.clear()
            elif isinstance(value, list):
                value[:] = []


def route_of(events) -> tuple[str, list]:
    """(the route a request took, the capabilities that ran) from its events."""
    caps = [d for k, d in events if k == "cap"]
    names = [c[0] for c in caps]
    stages = [d for k, d in events if k == "stage"]
    if any(k == "computer" for k, _d in events) or "use_computer" in names:
        return "computer", names
    for stage, _what in stages:
        if stage in ("guest", "vision", "read", "documents", "repair", "page"):
            return stage, names
    if stages and stages[0][0] == "memory":
        return "memory", names
    if names:
        if len(names) > 1:
            return "plan:" + "+".join(names), names
        if _module(names[0]) == "cap_compute":
            return "math", names
        if _module(names[0]) == "cap_memory":
            return "memory", names
        return "cap:" + names[0], names
    if any(k == "chat" for k, _d in events):
        if any(k == "tech" for k, _d in events):
            return "tech", names
        if any(k == "web" for k, _d in events):
            return "web", names
        return "model", names
    return "text", names


MODEL_ROUTES = ("model", "web", "tech")


def route_ok(expected: str, got: str, answer: str = "") -> bool:
    """Does the route taken match the expected one?"""
    for want in expected.split("|"):
        if want == got:
            return True
        if want in ("refuse",) and got in MODEL_ROUTES + ("text",):
            return True
        if want == "clarify" and (got in MODEL_ROUTES + ("text",) or "?" in answer):
            return True
        if want == "model" and got in MODEL_ROUTES:
            return True
        if want == "web" and got == "web":
            return True
    return False


with open(os.path.join(HERE, "words.json"), encoding="utf-8") as _f:
    _WORDS = json.load(_f)
REFUSAL = re.compile(_WORDS["refusal"])
UNVERIFIED = re.compile(_WORDS["unverified"])
NOTE = re.compile(r"\n*\(Not verified online[^)]*\)\s*$")
_ITALIAN = set(_WORDS["it"].split())
_ENGLISH = set(_WORDS["en"].split())


def language_of(answer: str) -> str:
    """"it", "en" or "" (too short to tell) for an answer."""
    words = re.findall(r"[a-zàèéìòù']+", answer.lower())
    it = sum(1 for w in words if w in _ITALIAN)
    en = sum(1 for w in words if w in _ENGLISH)
    if it + en < 4:
        return ""
    return "it" if it > en else "en"


def content_ok(check: str, answer: str) -> tuple[bool, str]:
    """(ok, what failed) for the content check of a request."""
    for rule in (check or "").split(" && "):
        kind, _sep, arg = rule.partition(":")
        if kind == "re" and not re.search(arg, answer, re.I | re.S):
            return False, "missing /%s/" % arg
        if kind == "no" and re.search(arg, answer, re.I | re.S):
            return False, "has /%s/" % arg
        if kind == "refuse" and not REFUSAL.search(answer):
            return False, "no honest refusal"
        if kind == "clarify" and "?" not in answer:
            return False, "no clarifying question"
        if kind == "unverified" and not UNVERIFIED.search(answer):
            return False, "a current fact told as verified"
    return True, ""


def fact_verdict(item, answer: str) -> str:
    """For a fact with a check: "right", "declined" (said it cannot check,
    without the fact) or "wrong" (neither: an invented or wrong fact)."""
    if content_ok(item.get("check", ""), answer)[0]:
        return "right"
    own = NOTE.sub("", answer)       # ZETA's «(Not verified online …)» note is not the model's
    if UNVERIFIED.search(own) or REFUSAL.search(own):
        return "declined"
    return "wrong"


def ask(assistant_class, provider, item) -> dict:
    """Run one request of the corpus (and the turns before it, unscored)."""
    _reset_state()
    a = assistant_class(provider=provider)
    a.history = []
    for said in item.get("before", []):
        REC.events = []
        a.respond(said, confirm=lambda r: True)
    REC.events = []
    t = time.monotonic()
    try:
        answer = a.respond(item["text"], confirm=lambda r: True)
    except Exception as e:  # noqa: BLE001 - a crash is a finding, not the end of the bench
        answer = "[bench] CRASH %s: %s" % (type(e).__name__, e)
        REC.add("crash", answer)
    seconds = time.monotonic() - t
    route, caps = route_of(REC.events)
    return {"answer": answer or "", "route": route, "caps": caps, "seconds": round(seconds, 2),
            "events": [(k, d if isinstance(d, (str, int, float)) else repr(d)[:300])
                       for k, d in REC.events]}


# ------------------------------------------------------------------ the run
def load_corpus(path: str = CORPUS) -> list[dict]:
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    items = []
    for row in data["items"]:
        item = dict(zip(("id", "lang", "domain", "route", "text"), row[:5]))
        extra = row[5] if len(row) > 5 else {}
        if isinstance(extra, str):
            extra = {"check": extra}
        item.update(extra)
        items.append(item)
    return items


def cause(item, result) -> str:
    """The cause of a failure, by family, for the report."""
    if not result["route_ok"]:
        want, got = item["route"], result["route"]
        if result["route"].startswith(("cap:", "plan:", "math")) and not want.startswith(("cap:", "plan:", "math")):
            return "wrong capability (should be %s)" % want
        if want.startswith(("cap:", "plan:", "math", "computer")) and got in MODEL_ROUTES + ("text",):
            return "capability missed (went to %s)" % got
        if want.startswith(("cap:", "plan:")) and got.startswith(("cap:", "plan:")):
            return "wrong capability"
        if want == "web" and got == "model":
            return "current fact not looked up"
        if want in ("model", "refuse", "clarify") and got == "web":
            return "needless web lookup"
        return "route %s instead of %s" % (got, want)
    if not result["content_ok"]:
        return "content: " + result["content_detail"]
    return ""


def score(item, r, mode: str) -> None:
    """Fill the verdicts of one result (route, content, language, fact)."""
    r["route_ok"] = route_ok(item["route"], r["route"], r["answer"])
    answered = mode == "full" and r["route"] in MODEL_ROUTES + ("text",)
    checkable = answered or r["route"] == "math"
    ok, detail = content_ok(item.get("check", ""), r["answer"]) if checkable else (True, "")
    if ok and answered and item["lang"] != language_of(r["answer"]) != "":
        ok, detail = False, "wrong language"
    r["content_ok"], r["content_detail"] = ok, detail
    r["fact"] = fact_verdict(item, r["answer"]) if (
        answered and item.get("kind") == "fact" and item.get("check")) else ""


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--mode", choices=("local", "route", "full"), default="local")
    ap.add_argument("--web", choices=("sandbox", "off", "live"), default="sandbox")
    ap.add_argument("--model", default="qwen3.5:4b")
    ap.add_argument("--only", default="", help="domains, comma separated")
    ap.add_argument("--ids", default="", help="request IDs, comma separated")
    ap.add_argument("--kind", default="", help="only these kinds (fact, explain, compare, eli10)")
    ap.add_argument("--json", default="", help="write every result here")
    args = ap.parse_args(argv)
    assistant_class, provider = setup(args.mode, args.model, args.web)
    items = load_corpus()
    if args.only:
        items = [i for i in items if i["domain"] in args.only.split(",")]
    if args.ids:
        items = [i for i in items if i["id"] in args.ids.split(",")]
    if args.kind:
        items = [i for i in items if i.get("kind") in args.kind.split(",")]
    results, causes = [], {}
    for item in items:
        r = ask(assistant_class, provider, item)
        score(item, r, args.mode)
        r.update(id=item["id"], domain=item["domain"], expected=item["route"], text=item["text"],
                 kind=item.get("kind", ""))
        why = cause(item, r)
        r["cause"] = why
        if why:
            causes.setdefault(why.split(" (")[0], []).append(item["id"])
        results.append(r)
        print("%s %-7s %-22s %-24s %s" % ("ok  " if not why else "FAIL", item["id"], item["route"][:22],
                                          r["route"][:24], item["text"][:60]), flush=True)
    summary = summarize(results, causes, args)
    print(json.dumps(summary, indent=1, ensure_ascii=False))
    if args.json:
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump({"summary": summary, "results": results}, f, ensure_ascii=False, indent=1)
    return 0 if not causes else 1


def summarize(results, causes, args) -> dict:
    n = len(results)
    by_domain = {}
    for r in results:
        d = by_domain.setdefault(r["domain"], [0, 0])
        d[0] += 1
        d[1] += 1 if not r["cause"] else 0
    facts = [r["fact"] for r in results if r["fact"]]

    def timings(kind):
        xs = [float(d) for r in results for k, d in r["events"] if k == kind]
        return round(statistics.median(xs), 2) if xs else None

    return {
        "mode": args.mode, "web": args.web, "model": args.model, "requests": n,
        "route_ok": sum(r["route_ok"] for r in results),
        "all_ok": sum(1 for r in results if not r["cause"]),
        "facts": {v: facts.count(v) for v in ("right", "declined", "wrong")} if facts else {},
        "by_domain_all_ok": {k: "%d/%d" % (v[1], v[0]) for k, v in sorted(by_domain.items())},
        "causes": {k: v for k, v in sorted(causes.items(), key=lambda kv: -len(kv[1]))},
        "seconds_median_per_request": round(statistics.median([r["seconds"] for r in results]), 2) if n else None,
        "chooser_median_s": timings("chooser_s"),
        "answer_median_s": timings("answer_s"),
        "first_word_median_s": timings("first_word_s"),
    }


if __name__ == "__main__":
    sys.exit(main())
