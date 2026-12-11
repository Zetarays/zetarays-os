#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for the live captions of 5.0 (usr/lib/zeta/intelligence/captions.py,
usr/libexec/zeta-captions, usr/lib/zeta/core/captions_ui.py).

No PipeWire, no Vosk, no display: pw-record, the recognizer and the model
are fakes written here; the watcher's events are a real pw-dump capture
(tools/tests/data/captions-monitor.json). The real recognizer, PipeWire and
Kokoro-made speech (accuracy, CPU, memory) are measured in a container:
.cache/v50/captions-bench, docs/AI.md "Live captions".

    python3 tools/tests/test_captions.py
"""
import ast
import json
import re
import os
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
CHROOT = os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot")
LIB = os.path.join(CHROOT, "usr", "lib", "zeta")
EXE = os.path.join(CHROOT, "usr", "libexec", "zeta-captions")
sys.path.insert(0, LIB)
os.environ.setdefault("ZETA_I18N_DATA", os.path.join(CHROOT, "usr", "share", "zeta", "i18n-data"))
TMP = os.path.realpath(tempfile.mkdtemp(prefix="zeta-captions-test-"))
os.environ["HOME"] = TMP                       # nothing of the user's is read or written
os.environ["XDG_RUNTIME_DIR"] = os.path.join(TMP, "run")
os.makedirs(os.environ["XDG_RUNTIME_DIR"], mode=0o700)
for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG"):
    os.environ.pop(name, None)

from intelligence import captions as C  # noqa: E402
from i18n_data import load  # noqa: E402

passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
    else:
        failed += 1
        print("FAIL", name, detail)


LOUD = (b"\x00\x10" * (C.CHUNK // 2))            # level 4096
SOFT = (b"\x0a\x00\xf6\xff" * (C.CHUNK // 4))    # +-10: under QUIET
ZERO = bytes(C.CHUNK)


# ------------------------------------------------------------------ language
models = {}
for lang in ("it", "en", "de"):
    d = os.path.join(TMP, "models", lang)
    models[lang] = [d]
    if lang != "de":                              # "de" has a folder but no model
        os.makedirs(os.path.join(d, "conf"))
        open(os.path.join(d, "conf", "model.conf"), "w").close()
    else:
        os.makedirs(d)
check("available languages", C.available_languages(models) == ["it", "en"], C.available_languages(models))
check("model path", C.model_path("it", models) == models["it"][0])
check("no model for de", C.model_path("de", models) is None)
check("no model for xx", C.model_path("xx", models) is None)
check("choice wins", C.choose_language("en", "it", ["it", "en"]) == "en")
check("auto: system language", C.choose_language("auto", "it", ["it", "en"]) == "it")
check("auto: system without model -> en", C.choose_language("auto", "fr", ["it", "en"]) == "en")
check("choice without model -> system", C.choose_language("de", "it", ["it", "en"]) == "it")
check("only it", C.choose_language("auto", "fr", ["it"]) == "it")
check("nothing", C.choose_language("auto", "it", []) is None)
check("next language", C.next_language("it", ["it", "en"]) == "en")
check("next language wraps", C.next_language("en", ["it", "en"]) == "it")
check("next language, one model", C.next_language("it", ["it"]) == "it")
check("next language, current gone", C.next_language("de", ["it", "en"]) == "it")
check("next language, none", C.next_language("it", []) == "it")
check("image models are voice.py's", C.MODELS == {"it": ["/usr/share/vosk/model-it"],
                                                  "en": ["/usr/share/vosk/model-en"]})

# ------------------------------------------------------------------ settings
cfg_path = os.path.join(TMP, "cfg", "captions.json")
check("defaults without file", C.load_config(cfg_path) == C.DEFAULTS)
os.makedirs(os.path.dirname(cfg_path))
for content, want in (("not json", C.DEFAULTS), ("[1, 2]", C.DEFAULTS),
                      ('{"language": "en"}', dict(C.DEFAULTS, language="en")),
                      ('{"language": "klingon", "x": 3, "bottom": -5}', dict(C.DEFAULTS, x=1.0, bottom=0)),
                      ('{"x": "left"}', C.DEFAULTS),
                      ('{"x": 0.25, "bottom": 300, "old_key": 1}', dict(C.DEFAULTS, x=0.25, bottom=300))):
    with open(cfg_path, "w") as f:
        f.write(content)
    got = C.load_config(cfg_path)
    check("config %s" % content, got == want, got)
C.save_config({"language": "it", "x": 0.3, "bottom": 120, "junk": 1}, cfg_path)
check("config round trip", C.load_config(cfg_path) == dict(C.DEFAULTS, language="it", x=0.3, bottom=120))
check("config saved without junk", "junk" not in open(cfg_path).read())
check("no temporary file left", os.listdir(os.path.dirname(cfg_path)) == ["captions.json"])

# ------------------------------------------------------------------ commands
fakebin = os.path.join(TMP, "bin")
os.makedirs(fakebin)
saved_path = os.environ["PATH"]
os.environ["PATH"] = fakebin
check("no pw-record: no recorder", C.recorder_command() is None)
check("no pw-dump: no watcher", C.watcher_command() is None)
for tool in ("pw-record", "pw-dump"):
    p = os.path.join(fakebin, tool)
    with open(p, "w") as f:
        f.write("#!/bin/sh\nexit 0\n")
    os.chmod(p, 0o755)
rec = C.recorder_command()
os.environ["PATH"] = saved_path
check("recorder: raw 16 kHz mono to stdout", rec[:5] == ["pw-record", "--raw", "--rate=16000", "--channels=1",
                                                          "--format=s16"] and rec[-1] == "-", rec)
props = rec[rec.index("-P") + 1]
check("recorder records the output, not the microphone", 'stream.capture.sink = "true"' in props, props)
check("recorder has no fixed target (follows the default output)", "--target" not in rec)
check("recorder is not a level-meter stream (peaks resampler: 47% words wrong)", "stream.monitor" not in props)
check("recorder named ZETA", 'application.name = "ZETA"' in props and 'node.name = "zeta-captions"' in props)
check("recorder writes no file", not any(a.endswith((".wav", ".raw")) for a in rec))
check("listener command", C.listener_command("it") == ["nice", "-n", "10", "/usr/libexec/zeta-captions",
                                                       "--listen", "--language", "it"])
check("listener command, other exe", C.listener_command("en", exe="/x")[3:] == ["/x", "--listen", "--language", "en"])
os.environ["PATH"] = fakebin
check("watcher command", C.watcher_command() == ["pw-dump", "--monitor", "--no-colors"])
os.environ["PATH"] = saved_path

# ---------------------------------------------------------------------- gate
check("level of silence", C.level(ZERO) == 0)
check("level of loud", C.level(LOUD) == 4096)
check("level of nothing", C.level(b"") == 0)
check("level of odd bytes", C.level(b"\x00\x10\x01") == 4096)
g = C.Gate()
out = [g.push(ZERO) for _ in range(10)]
check("silence passes nothing", all(o == ([], False) for o in out))
check("silence counted", abs(g.silent - 1.0) < 1e-6, g.silent)
pieces, ended = g.push(LOUD)
check("sound opens with the pre-roll", len(pieces) == C.PREROLL + 1 and pieces[-1] == LOUD and not ended, len(pieces))
check("sound resets the silence", g.silent == 0.0)
pieces, ended = g.push(SOFT)
check("a soft chunk inside the sound passes", pieces == [SOFT] and not ended)
g.push(LOUD)
res = [g.push(ZERO) for _ in range(C.HANG - 1)]
check("open during the hang", all(r[0] and not r[1] for r in res) and g.open)
pieces, ended = g.push(ZERO)
check("closed after the hang", ended and pieces == [ZERO] and not g.open)
pieces, ended = g.push(ZERO)
check("closed: nothing passes", pieces == [] and not ended)
g = C.Gate()
for _ in range(299):
    g.push(ZERO)
check("not idle at 29.9 s", not g.idle())
g.push(ZERO)
check("idle at 30 s", g.idle())
g.push(LOUD)
check("sound: not idle", not g.idle())
g = C.Gate()
for _ in range(400):
    g.push(SOFT)
check("dithering under the threshold is silence", g.idle() and not g.open)
g = C.Gate()
for i in range(400):
    g.push(LOUD if i % 50 == 0 else ZERO)
check("a sound every 5 s keeps it awake", not g.idle())

# ------------------------------------------------------------------ listener
noise = load("captions")["noise_words"]
check("noise words for it and en", set(noise) >= {"it", "en"} and all(isinstance(v, list) for v in noise.values()))
check("tidy capitalizes", C.tidy("hello there", "en") == "Hello there")
check("tidy keeps the rest", C.tidy("good morning Marco", "it") == "Good morning Marco")
check("tidy of nothing", C.tidy("", "en") == "" and C.tidy("   ", "it") == "" and C.tidy(None, "en") == "")
for lang, words in noise.items():
    if words:
        check("noise only is dropped (%s)" % lang, C.tidy(" ".join(words[:3]), lang) == "")
        check("noise inside a sentence stays (%s)" % lang,
              C.tidy("%s %s" % (words[0], "zzz"), lang) == ("%s %s" % (words[0], "zzz"))[:1].upper()
              + ("%s %s" % (words[0], "zzz"))[1:])


class FakeRecognizer:
    """Says a word for every loud chunk; a sentence ends every 5 loud chunks."""

    def __init__(self, words=("one", "two", "three", "four", "five")):
        self.words = words
        self.heard = []
        self.fed = 0

    def AcceptWaveform(self, chunk):
        self.fed += 1
        if C.level(chunk) > C.QUIET:
            self.heard.append(self.words[len(self.heard) % len(self.words)])
        return len(self.heard) >= 5

    def Result(self):
        text, self.heard = " ".join(self.heard), []
        return json.dumps({"text": text})

    def PartialResult(self):
        return json.dumps({"partial": " ".join(self.heard)})

    def FinalResult(self):
        return self.Result()


fr = FakeRecognizer()
li = C.Listener(fr, "en")
ev = []
for _ in range(20):
    ev += li.feed(ZERO)
check("silence: no events, nothing fed", ev == [] and fr.fed == 0)
ev = li.feed(LOUD)
check("first word as a partial", ev == [{"partial": "One"}], ev)
ev = li.feed(LOUD) + li.feed(LOUD) + li.feed(LOUD)
check("partials grow", [e.get("partial") for e in ev] == ["One two", "One two three", "One two three four"], ev)
ev = li.feed(LOUD)
check("final at the end of the sentence", ev == [{"final": "One two three four five", "id": 1}], ev)
ev = li.feed(ZERO)
check("unchanged partial not repeated... but emptied once", ev == [], ev)
ev = li.feed(LOUD) + li.feed(LOUD)
ev2 = []
for _ in range(C.HANG):
    ev2 += li.feed(ZERO)
check("gate closing gives the final", ev2 and ev2[-1] == {"final": "One two", "id": 2}, ev2)
fr2 = FakeRecognizer(words=tuple(noise["en"][:1] or ["uh"]))
li2 = C.Listener(fr2, "en")
for _ in range(3):
    li2.feed(LOUD)
ev = []
for _ in range(C.HANG):
    ev += li2.feed(ZERO)
if noise["en"]:
    check("a noise-only utterance shows nothing", ev == [], ev)


class Broken(FakeRecognizer):
    def Result(self):
        return "not json"

    def PartialResult(self):
        return "{"

    def FinalResult(self):
        return "{]"


li3 = C.Listener(Broken(), "it")
ev = []
for _ in range(5):
    ev += li3.feed(LOUD)
for _ in range(C.HANG):
    ev += li3.feed(ZERO)
check("broken results give no events", ev == [], ev)
li4 = C.Listener(FakeRecognizer(), "it")
for _ in range(300):
    li4.feed(ZERO)
check("listener idle after 30 s", li4.idle())

# events
for e in ({"partial": "Hello"}, {"final": "Naïve über"}, {"idle": True}, {"ready": "it", "load": 0.4}):
    line = C.event_line(e)
    check("event line %s" % e, line.endswith("\n") and line.count("\n") == 1 and C.parse_event(line) == e)
    check("event line as bytes %s" % e, C.parse_event(line.encode()) == e)
check("bad event line", C.parse_event("garbage") == {} and C.parse_event("[1]") == {} and C.parse_event(b"\xff") == {})

# ------------------------------------------------------------------- watcher
b = C.Batches()
check("batch arriving in pieces", b.feed('[ { "id": 1 }') == [] and b.feed(', { "id": 2 } ]\n[ ') == [[{"id": 1}, {"id": 2}]])
check("then the next one", b.feed('{ "id": 3 } ]\n') == [[{"id": 3}]])
check("two batches in one read", b.feed(b'[]\n[ {"id": 4} ]\n') == [[], [{"id": 4}]])
check("nothing left", b.text == "")
check("utf-8 split across reads", C.Batches().feed(b'[{"n": "na\xc3\xafve"}]') == [[{"n": "naïve"}]])


def node(i, cls=None, state=None, name="x"):
    info = {"state": state}
    if cls:
        info["props"] = {"media.class": cls, "node.name": name}
    return {"id": i, "type": "PipeWire:Interface:Node", "info": info}


pb = C.Playback()
check("first batch never starts (streams already running were silent)",
      pb.update([node(5, C.Playback.CLASS, "running")]) is False)
check("still running: nothing", pb.update([node(5, None, "running")]) is False)
check("paused then playing again starts", pb.update([node(5, None, "idle")]) is False
      and pb.update([node(5, None, "running")]) is True)
check("a new stream that plays starts", pb.update([node(7, C.Playback.CLASS, "suspended")]) is False
      and pb.update([node(7, C.Playback.CLASS, "running")]) is True)
check("a sink that runs does not", pb.update([node(9, "Audio/Sink", "running")]) is False
      and pb.update([node(9, None, "idle")]) is False and pb.update([node(9, None, "running")]) is False)
check("our own capture does not", pb.update([node(11, "Stream/Input/Audio", "running")]) is False)
check("removed stream forgotten", pb.update([{"id": 7, "info": None}]) is False and 7 not in pb.state)
check("other objects ignored", pb.update([{"id": 3, "type": "PipeWire:Interface:Link", "info": {"state": "active"}}]) is False)
check("junk ignored", pb.update([None, 3, "x", {"id": 12}]) is False)
check("a stream new in one batch, already running, starts",
      pb.update([node(13, C.Playback.CLASS, "running")]) is True)

with open(os.path.join(HERE, "data", "captions-monitor.json"), encoding="utf-8") as f:
    real = json.load(f)["batches"]
pb = C.Playback()
starts = [i for i, batch in enumerate(real) if pb.update(batch)]
check("real pw-dump capture: starts when pw-play begins playing", starts and starts[0] == 6, starts)
check("real capture: nothing after it ends", not starts or max(starts) <= 8, starts)
text = "\n".join(json.dumps(batch, indent=2) for batch in real)
bb, got = C.Batches(), []
for i in range(0, len(text), 777):
    got += bb.feed(text[i:i + 777].encode())
check("real capture split in 777-byte reads", got == real, len(got))

# ------------------------------------------------------------------ captions
check("wrap", C.wrap("one two three four".split(), 9) == ["one two", "three", "four"])
check("wrap exact width", C.wrap(["abc", "def"], 7) == ["abc def"])
check("wrap long word alone", C.wrap(["a", "abcdefghijkl", "b"], 5) == ["a", "abcdefghijkl", "b"])
check("wrap nothing", C.wrap([], 10) == [])
check("wrap with a measure", C.wrap(["aa", "bb", "cc"], 50, measure=lambda s: 10 * len(s)) == ["aa bb", "cc"])
cap = C.Captions(20)
check("empty", cap.lines() == [])
cap.partial_text("hello there", now=1.0)
check("partial shown", cap.lines() == ["hello there"])
cap.partial_text("hello there my friend", now=1.5)
check("partial replaced and wrapped", cap.lines() == ["hello there my", "friend"], cap.lines())
cap.final("Hello there my friend how are you", now=2.0)
check("final replaces the partial", cap.lines() == ["there my friend how", "are you"] or
      cap.lines()[-1].endswith("you"), cap.lines())
cap.partial_text("fine", now=3.0)
lines = cap.lines()
check("two rows at most, newest last", len(lines) == 2 and lines[-1].endswith("fine"), lines)
cap.final("Fine thanks and you", now=4.0)
cap.final("Very well", now=5.0)
check("rolls up", cap.lines()[-1].endswith("Very well") and len(cap.lines()) == 2, cap.lines())
check("old words trimmed", len(" ".join(w[0] for w in cap.done)) <= 2 * 20 + 2, cap.done)
check("not cleared before HOLD", cap.clear_after(5.0 + C.HOLD - 0.1) is False and cap.lines())
check("cleared after HOLD", cap.clear_after(5.0 + C.HOLD) is True and cap.lines() == [])
check("clear again: nothing", cap.clear_after(100.0) is False)
cap.partial_text("still talking", now=10.0)
check("never cleared while words are being said", cap.clear_after(10.0 + 3 * C.HOLD) is False and cap.lines())
cap.resize(6)
check("resize", cap.lines() == ["still", "talking"], cap.lines())
cap.clear()
check("clear", cap.lines() == [] and cap.changed_at is None)
cap = C.Captions(1000, measure=lambda s: 25 * len(s))
cap.final("a sentence of some fifty characters more or less ok")
check("pixel measure: 40 chars per row", all(25 * len(line) <= 1000 for line in cap.lines()), cap.lines())

# ------------------------------------------------------------- translation
check("target: off by default", C.load_config(os.path.join(TMP, "none.json"))["translate"] is False)
check("target: off", C.translation_target(dict(C.DEFAULTS), "en", "it") is None)
on = dict(C.DEFAULTS, translate=True)
check("target: the system language", C.translation_target(on, "en", "it") == "it")
check("target: same as the audio: none", C.translation_target(on, "it", "it") is None)
check("target: chosen", C.translation_target(dict(on, target="fr"), "en", "it") == "fr")
check("target: unknown system language: none", C.translation_target(on, "en", "xx") is None)
check("source: auto, translating into Italian: English",
      C.source_language(on, "it", ["it", "en"]) == "en")
check("source: auto, not translating: the system's", C.source_language(dict(C.DEFAULTS), "it", ["it", "en"]) == "it")
check("source: chosen stays", C.source_language(dict(on, language="it", target="en"), "it", ["it", "en"]) == "it")
check("source: one model only", C.source_language(on, "it", ["it"]) == "it")
check("listener command: translate", C.listener_command("en", exe="x", translate="it")[-2:] == ["--translate", "it"])
check("listener command: no translate", "--translate" not in C.listener_command("en", exe="x"))
sysp = C.translation_system("en", "it")
check("prompt: languages named, translation only", "English" in sysp and "Italian" in sysp and "only" in sysp, sysp)
check("answer tokens grow, capped", C.answer_tokens("a b") < C.answer_tokens("a " * 40) <= 256)

got = []
tl = C.Translator(lambda t: "<" + t + ">", got.append)
tl.put(1, "one")
tl.put(2, "two")
check("translator: waiting sentences merged into one request", tl.step() and got == [{"translation": "<one two>", "ids": [1, 2]}], got)
check("translator: nothing more", tl.step() is False)
got.clear()
tl = C.Translator(lambda t: "<" + t + ">", got.append, merge=2)
for i in range(3):
    tl.put(i, "s%d" % i)
tl.step()
tl.step()
check("translator: at most `merge` per request", [e["ids"] for e in got] == [[0, 1], [2]], got)
got.clear()


def broken(_t):
    raise RuntimeError("engine down")


tl = C.Translator(broken, got.append)
tl.put(1, "one")
tl.step()
check("translator: a failure gives the sentences back", got and got[0]["untranslated"] == [1] and "engine down" in got[0]["error"], got)
tl.put(2, "two")
check("translator: after a failure, at once and untranslated", got[-1] == {"untranslated": [2]}, got)
got.clear()
tl = C.Translator(lambda t: "  ", got.append)
tl.put(5, "x")
tl.step()
check("translator: empty answer: untranslated", got == [{"untranslated": [5]}], got)
got.clear()
tl = C.Translator(lambda t: (time.sleep(0.05), t.upper())[1], got.append).start()
tl.put(1, "a")
tl.put(2, "b")
tl.close(5)
check("translator thread: everything translated before it closes",
      sorted(i for e in got for i in e.get("ids", [])) == [1, 2] and not tl.thread.is_alive(), got)

cap = C.Captions(40)
cap.final("Good morning", now=1.0, seg=1, pending=True)
check("pending: shown dimmed", cap.runs() == [[("Good morning", True)]], cap.runs())
check("pending: waiting", cap.waiting())
cap.partial_text("how are", now=1.5, pending=True)
check("pending partial joins the dimmed run", cap.runs() == [[("Good morning how are", True)]], cap.runs())
cap.final("how are you", now=2.0, seg=2, pending=True)
check("translated: replaces its sentence", cap.translated([1], "Buongiorno", now=3.0)
      and cap.runs() == [[("Buongiorno", False), (" how are you", True)]], cap.runs())
check("translated: gone sentence: False", cap.translated([99], "x") is False)
cap.untranslated([2], now=4.0)
check("untranslated: shown normally", cap.runs() == [[("Buongiorno how are you", False)]] and not cap.waiting(),
      cap.runs())
cap = C.Captions(40)
cap.final("one", now=1.0, seg=1, pending=True)
cap.final("two", now=1.0, seg=2, pending=True)
cap.translated([1, 2], "un deux", now=2.0)
check("translated: merged sentences replaced together", cap.lines() == ["un deux"], cap.lines())
cap = C.Captions(40)
cap.final("waiting for it", now=1.0, seg=1, pending=True)
check("clear: a translation on its way is waited for", cap.clear_after(1.0 + C.HOLD + 0.1) is False)
check("clear: not forever", cap.clear_after(1.0 + 4 * C.HOLD + 0.1) is True)
cap = C.Captions(12)
for i in range(30):
    cap.final("word%d" % i, now=1.0, seg=i, pending=True)
check("pending words kept (to be replaced), capped", 12 < len(cap.done) <= C.KEEP_WORDS, len(cap.done))

# ------------------------------------------------------------------ the command
env = dict(os.environ, PYTHONPATH=LIB, PYTHONDONTWRITEBYTECODE="1")
r = subprocess.run([sys.executable, EXE, "--help"], capture_output=True, text=True, env=env, timeout=30)
check("--help", r.returncode == 0 and "--listen" in r.stdout and "Super + C" in r.stdout, r.stderr[-300:])
r = subprocess.run([sys.executable, EXE, "--bogus"], capture_output=True, text=True, env=env, timeout=30)
check("unknown option", r.returncode == 2)
r = subprocess.run([sys.executable, EXE, "--status"], capture_output=True, text=True, env=env, timeout=30)
check("--status off", r.returncode == 0 and json.loads(r.stdout)["on"] is False, r.stdout + r.stderr[-300:])
check("executable", os.stat(EXE).st_mode & stat.S_IXUSR)
with open(EXE, encoding="utf-8") as f:
    first = f.read().splitlines()[:2]
check("shebang and SPDX", first[0] == "#!/usr/bin/python3" and first[1].startswith("# SPDX-License-Identifier"))

# a running bar (a stand-in that holds the same lock): --status on, the key again ends it
holder = subprocess.Popen([sys.executable, "-c",
                           "import sys, time; sys.path.insert(0, %r)\n"
                           "from intelligence.texts import Single\n"
                           "s = Single('captions'); assert s.acquire(); print('held', flush=True); time.sleep(60)" % LIB],
                          stdout=subprocess.PIPE, text=True, env=env)
check("stand-in holds the lock", holder.stdout.readline().strip() == "held")
r = subprocess.run([sys.executable, EXE, "--status"], capture_output=True, text=True, env=env, timeout=30)
check("--status on", json.loads(r.stdout)["on"] is True, r.stdout)
r = subprocess.run([sys.executable, EXE, "--on"], capture_output=True, text=True, env=env, timeout=30)
check("--on when on: nothing", r.returncode == 0 and holder.poll() is None)
r = subprocess.run([sys.executable, EXE], capture_output=True, text=True, env=env, timeout=30)
try:
    holder.wait(timeout=5)
except subprocess.TimeoutExpired:
    holder.kill()
if sys.platform.startswith("linux"):           # texts.Single checks the owner in /proc
    check("the key again ends the running captions", r.returncode == 0 and holder.returncode == -signal.SIGTERM,
          holder.returncode)
else:
    print("SKIP the key again ends the running captions (needs /proc: run on Linux)")
r = subprocess.run([sys.executable, EXE, "--off"], capture_output=True, text=True, env=env, timeout=30)
check("--off when off: nothing", r.returncode == 0)

# the listener with a fake pw-record, a fake Vosk and a fake model
fake = os.path.join(TMP, "fake")
os.makedirs(os.path.join(fake, "vosk"))
os.makedirs(os.path.join(fake, "bin"))
with open(os.path.join(fake, "vosk", "__init__.py"), "w") as f:
    f.write('''import json
def SetLogLevel(n): pass
class Model:
    def __init__(self, path): self.path = path
class KaldiRecognizer:
    def __init__(self, model, rate):
        self.words = []
    def AcceptWaveform(self, c):
        if sum(c[1::2]) > 0:
            self.words.append("word")
        return len(self.words) >= 4
    def Result(self):
        t, self.words = " ".join(self.words), []
        return json.dumps({"text": t})
    def PartialResult(self):
        return json.dumps({"partial": " ".join(self.words)})
    def FinalResult(self):
        return self.Result()
''')
argv_log = os.path.join(TMP, "pw-record.argv")
with open(os.path.join(fake, "bin", "pw-record"), "w") as f:
    # one second of sound, then 31 s of digital silence, then it waits (killed at the end)
    f.write('#!/bin/sh\necho "$@" > %s\n' % argv_log
            + 'head -c 32000 /dev/zero | tr "\\000" "\\020"\nhead -c 992000 /dev/zero\nexec sleep 30\n')
os.chmod(os.path.join(fake, "bin", "pw-record"), 0o755)
model_dir = os.path.join(TMP, "models", "it")
code = ("import sys; sys.argv = ['zeta-captions']\n"
        "from importlib.machinery import SourceFileLoader\n"
        "m = SourceFileLoader('zc', %r).load_module()\n"
        "m.C.MODELS = {'it': [%r]}\n"
        "sys.exit(m.listen('it'))\n" % (EXE, model_dir))
lenv = dict(env, PATH=os.path.join(fake, "bin") + os.pathsep + os.environ["PATH"],
            PYTHONPATH=fake + os.pathsep + LIB)
t = time.monotonic()
r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=lenv, timeout=60)
events = [C.parse_event(line) for line in r.stdout.splitlines()]
check("listener: ready first", events and events[0].get("ready") == "it", r.stdout[:300] + r.stderr[-500:])
check("listener: partials and a final", {"partial": "Word"} in events and
      any(e.get("final", "").startswith("Word word") for e in events), events)
check("listener: ends by itself after 30 s of silence", events and events[-1] == {"idle": True} and r.returncode == 0,
      events[-2:])
check("listener: fast offline (no real-time wait)", time.monotonic() - t < 30)
check("listener: recorded the output's monitor", "stream.capture.sink" in open(argv_log).read())
time.sleep(0.3)
r2 = subprocess.run(["pgrep", "-f", os.path.join(fake, "bin", "pw-record")], capture_output=True, text=True)
check("listener: no recorder left", r2.stdout.strip() == "", r2.stdout)
check("listener: its priority is nice 10", "os.nice(C.NICE - current)" in open(EXE).read())

# the same, translated: each final pending, then its translation; a failing model
code_tr = code.replace("sys.exit(m.listen('it'))",
                       "sys.exit(m.listen('it', 'en', translate=lambda t: 'EN ' + t.upper()))")
r = subprocess.run([sys.executable, "-c", code_tr], capture_output=True, text=True, env=lenv, timeout=60)
events = [C.parse_event(line) for line in r.stdout.splitlines()]
finals = [e for e in events if "final" in e]
trans = [e for e in events if "translation" in e]
check("translated listener: ready says the target", events and events[0].get("translate") == "en", events[:1])
check("translated listener: finals pending", finals and all(e.get("pending") is True for e in finals), finals)
check("translated listener: the translation of each final",
      trans and sorted(i for e in trans for i in e["ids"]) == sorted(e["id"] for e in finals)
      and trans[0]["translation"].startswith("EN WORD"), trans)
check("translated listener: translations before idle", events[-1] == {"idle": True}, events[-2:])
code_bad = code.replace("sys.exit(m.listen('it'))",
                        "def bad(t):\n    raise RuntimeError('no engine')\n"
                        "sys.exit(m.listen('it', 'en', translate=bad))")
r = subprocess.run([sys.executable, "-c", code_bad], capture_output=True, text=True, env=lenv, timeout=60)
events = [C.parse_event(line) for line in r.stdout.splitlines()]
check("model down: captions go on untranslated", any("untranslated" in e and "error" in e for e in events)
      and not any("translation" in e for e in events) and events[-1] == {"idle": True} and r.returncode == 0,
      events)

# no tool, no model: one error event, exit 0 (the bar shows it and closes)
nenv = dict(env, PATH=os.path.join(TMP, "empty"))
os.makedirs(os.path.join(TMP, "empty"))
code_nomodel = code.replace(repr(model_dir), repr(os.path.join(TMP, "nothing")))
r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=nenv, timeout=30)
ev = [C.parse_event(x) for x in r.stdout.splitlines()]
check("listener without pw-record: one error", r.returncode == 0 and len(ev) == 1 and "error" in ev[0], r.stdout + r.stderr[-300:])
r = subprocess.run([sys.executable, "-c", code_nomodel], capture_output=True, text=True, env=lenv, timeout=30)
ev = [C.parse_event(x) for x in r.stdout.splitlines()]
check("listener without model: one error", r.returncode == 0 and len(ev) == 1 and "error" in ev[0], r.stdout + r.stderr[-300:])
novosk = os.path.join(TMP, "novosk")
os.makedirs(os.path.join(novosk, "vosk"))
with open(os.path.join(novosk, "vosk", "__init__.py"), "w") as f:
    f.write("raise ImportError('no vosk here')\n")
noenv = dict(lenv, PYTHONPATH=novosk + os.pathsep + LIB)
r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=noenv, timeout=30)
ev = [C.parse_event(x) for x in r.stdout.splitlines()]
check("listener without Vosk: one error", len(ev) == 1 and "error" in ev[0] and "Vosk" in ev[0]["error"], r.stdout + r.stderr[-300:])
broken = os.path.join(TMP, "brokenvosk")
os.makedirs(os.path.join(broken, "vosk"))
with open(os.path.join(fake, "vosk", "__init__.py")) as f:
    fake_src = f.read()
with open(os.path.join(broken, "vosk", "__init__.py"), "w") as f:
    f.write(fake_src.replace("self.path = path", "raise Exception('Failed to create a model')"))
benv = dict(lenv, PYTHONPATH=broken + os.pathsep + LIB)
r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=benv, timeout=30)
ev = [C.parse_event(x) for x in r.stdout.splitlines()]
check("listener with a damaged model: one error, exit 0", r.returncode == 0 and len(ev) == 1 and "error" in ev[0],
      r.stdout + r.stderr[-300:])

# ------------------------------------------------------------- the bar, hubs
ui_path = os.path.join(LIB, "core", "captions_ui.py")
src = open(ui_path, encoding="utf-8").read()
ast.parse(src)
check("bar: SPDX", src.startswith("# SPDX-License-Identifier"))
check("bar: overlay layer, never the keyboard", "LS.Layer.OVERLAY" in src and "KeyboardMode.NONE" in src)
check("bar: namespace", 'NAMESPACE = "zeta-captions"' in src)
check("bar: children die with it", "_die_with_parent" in src and "preexec_fn=_die_with_parent" in src)
check("bar: user strings translated", "tr(\"Live captions" in src)
lua = open(os.path.join(CHROOT, "etc", "skel", ".config", "hypr", "hyprland.lua"), encoding="utf-8").read()
check("hyprland.lua: Super + C", 'hl.bind(mod .. " + C",' in lua and '/usr/libexec/zeta-captions' in lua)
check("hyprland.lua: Super + C bound once", lua.count('" + C",') == 1)
check("hyprland.lua: layer rule for the bar", 'namespace = "^zeta-captions$"' in lua)
page = open(os.path.join(LIB, "ui", "accessibility_page.py"), encoding="utf-8").read()
check("accessibility page: the switch", 'tr("Live captions")' in page and '"--on" if r.get_active() else "--off"' in page)
lib_src = open(os.path.join(LIB, "intelligence", "captions.py"), encoding="utf-8").read()
check("captions.py: SPDX", lib_src.startswith("# SPDX-License-Identifier"))
check("captions.py: no network", "socket" not in lib_src and "urllib" not in lib_src and "http" not in lib_src)
exe_src = open(EXE, encoding="utf-8").read()
check("listener: no network, no file written",
      "socket" not in exe_src and "urllib" not in exe_src and not re.search(r"(?<![\w.])open\(", exe_src))


# ------------------------------------------------------------- by voice
from intelligence.agent import capabilities as CAPS, cap_captions as CC  # noqa: E402
from intelligence.agent.understanding import understanding  # noqa: E402
VOICE = json.load(open(os.path.join(HERE, "data", "captions-voice.json"), encoding="utf-8"))
for sentence, cap_name, args in VOICE["phrases"]:
    got = understanding(sentence)
    check("phrase: " + sentence, got == [(cap_name, args)], got)
for sentence in VOICE["none"]:
    got = understanding(sentence) or []
    check("not the captions: " + sentence, not any(n.startswith("captions_") for n, _a in got), got)
for name in ("captions_on", "captions_off"):
    check("registered: " + name, name in CAPS.REGISTRY)
words = load("agent")["words"]
check("model words", all(re.search(words[n], "turn on the captions") for n in ("captions_on", "captions_off")))
cfg, stop = CC.apply(dict(C.DEFAULTS), {"translate": "it"}, ["it", "en"], "it")
check("apply: translated into Italian, from English", stop is None and cfg["translate"] is True and cfg["target"] == "it"
      and C.source_language(cfg, "it", ["it", "en"]) == "en", cfg)
cfg, stop = CC.apply(dict(C.DEFAULTS, language="it"), {"translate": "auto"}, ["it", "en"], "it")
check("apply: Italian audio chosen, into Italian: the other model", stop is None and cfg["language"] == "auto", cfg)
cfg, stop = CC.apply(dict(C.DEFAULTS, translate=True), {"language": "en"}, ["it", "en"], "it")
check("apply: a language said: that model, no translation", stop is None and cfg["language"] == "en"
      and cfg["translate"] is False, cfg)
cfg, stop = CC.apply(dict(C.DEFAULTS, translate=True), {"translate": "off"}, ["it", "en"], "it")
check("apply: off", stop is None and cfg["translate"] is False)
cfg, stop = CC.apply(dict(C.DEFAULTS), {"language": "de"}, ["it", "en"], "it")
check("apply: no model for the language: refused", cfg is None and stop.ok is False and "Italian" in stop.message,
      stop)
cfg, stop = CC.apply(dict(C.DEFAULTS), {"translate": "it"}, ["it"], "it")
check("apply: nothing to translate: refused", cfg is None and stop.ok is False, stop)
cfg, stop = CC.apply(dict(C.DEFAULTS), {"translate": "xx"}, ["it", "en"], "it")
check("apply: unknown target: refused", cfg is None and stop.ok is False)
text = CC.on_text(dict(C.DEFAULTS, translate=True), ["it", "en"], "it")
check("reply: says the delay", "English" in text and "Italian" in text and "seconds" in text, text)
check("reply: plain", "Super + C" in CC.on_text(dict(C.DEFAULTS), ["it", "en"], "it"))
check("captions_off when off", CAPS.REGISTRY["captions_off"].execute({}).ok)
cc_src = open(os.path.join(LIB, "intelligence", "agent", "cap_captions.py"), encoding="utf-8").read()
check("cap_captions: SPDX", cc_src.startswith("# SPDX-License-Identifier"))
check("capabilities.py: one import line", open(os.path.join(LIB, "intelligence", "agent", "capabilities.py"),
                                                encoding="utf-8").read().count("import cap_captions") == 1)
ui_src = open(ui_path, encoding="utf-8").read()
check("bar: pending words dimmed", "PENDING_ALPHA" in ui_src and "markup_escape_text" in ui_src)
check("bar: --reload", "SIGUSR1" in ui_src and "SIGUSR1" in exe_src)
check("page: translate switch", 'tr("Translate the captions")' in page and '"--reload"' in page)
priv = open(os.path.join(LIB, "ui", "privacy_page.py"), encoding="utf-8").read()
check("privacy: what the computer plays", "stream.capture.sink" in priv and 'tr("What the computer plays")' in priv)
fr = open(os.path.join(LIB, "core", "firstrun.py"), encoding="utf-8").read()
check("first start: Super C", "Super C for captions" in fr)

shutil.rmtree(TMP, ignore_errors=True)
print("%d passed, %d failed" % (passed, failed))
if failed:
    sys.exit(1)
print("OK test_captions")
