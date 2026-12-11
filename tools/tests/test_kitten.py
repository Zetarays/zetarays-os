#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for the Kitten voices (5.0): usr/lib/zeta/intelligence/kitten.py, the
engine choice in speech.py and `zeta-kokoro --engine kitten`.

  1. text -> phonemes -> tokens on fixed sentences, with espeak-ng's raw
     output given (tie bars, language flags, punctuation), so the test runs
     without espeak-ng; with espeak-ng installed, real Italian sentences too;
  2. tokens, style row, trimming (kittenml's _chunk);
  3. voice packs: the real voices_it.npz when cache/kitten has it;
  4. engine choice: a Kitten voice reads when its engine can run, otherwise
     the default (Sara, Kokoro), otherwise Piper; labels and options;
  5. the --serve protocol of zeta-kokoro unchanged with --engine kitten (a
     stand-in Kitten that needs no model), and speech.Session with a Kitten
     voice.

    python3 tools/tests/test_kitten.py
"""
import ctypes.util
import json
import os
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..", "..")
CHROOT = os.path.join(ROOT, "live-build", "config", "includes.chroot")
sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))
os.environ.setdefault("ZETA_I18N_DATA", os.path.join(CHROOT, "usr", "share", "zeta", "i18n-data"))
TMP = os.path.realpath(tempfile.mkdtemp(prefix="zeta-kitten-test-"))
os.environ["HOME"] = TMP
for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES"):
    os.environ.pop(name, None)
os.environ["LANG"] = "C"

from intelligence import kitten, speech  # noqa: E402

passed = failed = 0


def check(label, ok, detail=""):
    global passed, failed
    if ok:
        passed += 1
    else:
        failed += 1
        print("FAIL %s %s" % (label, detail))


def wait_for(cond, limit=5.0):
    end = time.monotonic() + limit
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.02)
    return cond()


with open(os.path.join(CHROOT, "usr", "share", "zeta", "voices", "kokoro", "vocab.json"),
          encoding="utf-8") as f:
    KOKORO_VOCAB = json.load(f)
KITTEN_VOCAB_PATH = os.path.join(ROOT, "cache", "kitten", "vocab.json")
if os.path.isfile(KITTEN_VOCAB_PATH):
    with open(KITTEN_VOCAB_PATH, encoding="utf-8") as f:
        VOCAB = json.load(f)
else:
    # the Kitten vocabulary is Kokoro's plus a few symbols (the brackets
    # included, 12 and 13 as in Kokoro): enough for these tests
    VOCAB = dict(KOKORO_VOCAB)
    VOCAB.update({"ʕ": 7, "ħ": 8, "ˤ": 26, "ʑ": 27, "ʏ": 28, "ʉ": 29})

# --- 1. text to phonemes ----------------------------------------------------------
with open(os.path.join(HERE, "data", "kitten.json"), encoding="utf-8") as f:
    DATA = json.load(f)
RAW = DATA["raw"]          # what espeak-ng 1.52 prints for these chunks in tie mode


def fake_tied(espeak, chunk):
    return RAW[chunk.strip()]


real_tied = kitten.text_to_phonemes_tied
kitten.text_to_phonemes_tied = fake_tied

check("clean_line: tie becomes ^, words end with a space",
      kitten.clean_line("t͡ʃˈaʊ kˈome") == "t^ʃˈaʊ kˈome ", repr(kitten.clean_line("t͡ʃˈaʊ kˈome")))
check("clean_line: language flags removed", kitten.clean_line("il (en)wˈaɪfaɪ(it)") == "il wˈaɪfaɪ ")
check("clean_line: stray separators", kitten.clean_line("a_ b") == "a b ")
check("e2m: affricates are one symbol",
      kitten.fixup_other("t^ʃˈao d^ʒˈorno pˈit^sa ɡˈad^za") == "ʧˈao ʤˈorno pˈiʦa ɡˈaʣa")
check("e2m: hyphens and ties go, ASCII g folds", kitten.fixup_other("pre-ezi g^") == "preezi ɡ")
check("fold: apostrophes and angle quotes go", kitten.fixup_other("l'a «b»") == "la (b)")

for text, expected, label in DATA["phonemize"]:
    ps = kitten.phonemize(None, text, "it", VOCAB)
    check("phonemize: " + label, ps == expected, repr(ps))
check("prepare_text: brackets become angle quotes",
      kitten.prepare_text("a (b) «c»") == "a «b» “c”")
check("phonemize: only symbols of the vocabulary", all(c in VOCAB for c in kitten.phonemize(
    None, DATA["vocab_only"], "it", VOCAB)))

# English: misaki's espeak fallback (American)
check("english fixups", kitten.fixup_english("həlˈo^ʊ wˈɜːld") == "həlˈO wˈɜɹld",
      repr(kitten.fixup_english("həlˈo^ʊ wˈɜːld")))
check("english fixups: diphthongs, r, flap", kitten.fixup_english("ðe^ɪ ɹa^ɪt bˈʌɾɚ") == "ðA ɹIt bˈʌTəɹ",
      repr(kitten.fixup_english("ðe^ɪ ɹa^ɪt bˈʌɾɚ")))
kitten.text_to_phonemes_tied = real_tied

# with espeak-ng in the system (inside ZETA RAYS or a Debian container): real sentences
if ctypes.util.find_library("espeak-ng"):
    from intelligence import kokoro
    es = kokoro.Espeak("it")
    real = kitten.phonemize(es, DATA["espeak"], "it", VOCAB)
    check("espeak: affricates folded", "ʧ" in real and "ʣ" in real and "ʤ" in real, real)
    check("espeak: no tie or flag left", "͡" not in real and "(" not in real, real)
    check("espeak: punctuation kept", real.count("?") == 1 and real.endswith("."), real)
    print("espeak-ng: %s" % real)
else:
    print("espeak-ng not installed here: real phonemes are checked in the container bench")

# --- 2. tokens, style, trimming ---------------------------------------------------------
tok = kitten.tokens("ʧˈao, (a)", VOCAB)
check("tokens: pads and end token", tok[0] == 0 and tok[-2:] == [kitten.END_TOKEN, 0])
check("tokens: brackets have their own ids", tok[7] == VOCAB["("] and tok[9] == VOCAB[")"] and tok.count(VOCAB[","]) == 1, tok)
no_brackets = {k: v for k, v in VOCAB.items() if k not in "()"}
check("tokens: brackets read as commas when the vocabulary lacks them",
      kitten.tokens("(a)", no_brackets) == [0, VOCAB[","], VOCAB["a"], VOCAB[","], 10, 0])
check("tokens: unknown symbols dropped", kitten.tokens("a☃b", VOCAB) == [0, VOCAB["a"], VOCAB["b"], 10, 0])
check("end token is the ellipsis", VOCAB.get("…") == kitten.END_TOKEN)

try:
    import numpy as np
except ImportError:
    np = None
if np is not None:
    pack = np.arange(510 * 2, dtype=np.float32).reshape(510, 2)
    check("style: row of the token count minus one", kitten.style_row(pack, 5)[0, 0] == 8.0)
    check("style: long inputs use the last row", kitten.style_row(pack, 900).shape == (1, 2)
          and kitten.style_row(pack, 900)[0, 0] == pack[509, 0])
    # 10 tokens, 100 samples per frame: start pause 3 frames, end 2 frames
    dur = np.array([3, 1, 1, 1, 1, 1, 1, 1, 1, 2])
    wav = np.full(1300, 0.5, dtype=np.float32)
    wav[0] = 3.0
    out = kitten.trim(np, wav, dur)
    check("trim: start pause and end frames cut", len(out) == 1300 - 200 - 100, len(out))
    check("trim: fades", out[0] == 0.0 and out[-1] == 0.0 and abs(out[len(out) // 2] - 0.5) < 1e-6)
    kept = kitten.trim(np, wav, dur, keep_start=True)
    check("trim: keep_start keeps the start", len(kept) == 1300 - 100)
    check("trim: clipped to full scale", float(np.max(kitten.trim(np, wav * 4, dur))) <= 1.0)
    check("trim: tiny output untouched", len(kitten.trim(np, np.ones(50, np.float32), np.array([30, 30]))) == 50)
    check("pcm16 shared with Kokoro", kitten.to_pcm16(np, np.zeros(3, np.float32)) == b"\0" * 6)

# --- 3. voice packs ----------------------------------------------------------------------
check("split: pieces within the context", all(len(p) <= kitten.MAX_PHONEMES for p in
                                               kitten.split_phonemes(("ˈa bˈe, " * 80).strip())))
check("voice keys are lowercase names", kitten.voice_key(" Giulia ") == "giulia")
PACKS = os.path.join(ROOT, "cache", "kitten", "voices_it.npz")
if np is not None and os.path.isfile(PACKS):
    s = object.__new__(kitten.Synth)
    s.np, s._packs = np, {}
    old_file = kitten.voices_file
    kitten.voices_file = lambda lang: os.path.join(ROOT, "cache", "kitten", "voices_%s.npz" % lang)
    packs = s._load_pack("it")
    check("voice pack: the four Italian voices", len({"giulia", "marco", "luca"} & set(packs)) == 3 and len(set(packs)) >= 4, sorted(packs))
    check("voice pack: 510 rows of 256", packs["giulia"].shape == (510, 256) and packs["giulia"].dtype == np.float32)
    check("voice pack: loaded once", s._load_pack("it") is packs)
    try:
        s._load_pack("xx")
        check("voice pack: missing language refused", False)
    except RuntimeError:
        check("voice pack: missing language refused", True)
    kitten.voices_file = old_file
else:
    print("cache/kitten/voices_it.npz or numpy missing: voice pack test skipped")

# --- 4. engine choice -------------------------------------------------------------------------
VOICES = os.path.join(TMP, "voices")
os.makedirs(VOICES)
for name in ("it_IT-sara-kokoro", "it_IT-nicola-kokoro", "it_IT-f1-kitten", "it_IT-m1-kitten"):
    shutil.copy(os.path.join(CHROOT, "usr", "share", "zeta", "voices", name + ".onnx.json"), VOICES)
for name in ("it_IT-serena-high",):
    open(os.path.join(VOICES, name + ".onnx"), "w").close()
    with open(os.path.join(VOICES, name + ".onnx.json"), "w") as f:
        json.dump({"audio": {"sample_rate": 22050}}, f)
speech.VOICES_DIR = VOICES
speech.SETTINGS = os.path.join(TMP, "speech.json")
state = {"kokoro": True, "kitten": True, "free": 4000}
speech._kokoro_ready = lambda: state["kokoro"]
speech._kitten_ready = lambda cfg: state["kitten"]
speech._free_mb = lambda: state["free"]
speech.PIPER = sys.executable                 # any executable: Piper "is installed"
real_which = shutil.which
speech.shutil.which = lambda name: "/usr/bin/" + name if name == "pw-play" else real_which(name)

inst = speech.installed_voices("it")
check("installed: Sara first, Kitten voices listed", inst[0] == "it_IT-sara-kokoro"
      and {"it_IT-f1-kitten", "it_IT-m1-kitten"} <= set(inst), inst)
check("label: the name in the description file", speech.voice_label("it_IT-f1-kitten") == "Giulia · Kitten",
      speech.voice_label("it_IT-f1-kitten"))
check("label: Kokoro unchanged", speech.voice_label("it_IT-sara-kokoro") == "Sara · Kokoro")
check("default stays Sara", speech.chosen_voice("it") == "it_IT-sara-kokoro")
speech.set_voice("it", "it_IT-f1-kitten")
check("chosen: Giulia", speech.chosen_voice("it") == "it_IT-f1-kitten")
v = speech._natural_voice("it")
check("Kitten reads", v and v["engine"] == "kitten" and v["name"] == "it_IT-f1-kitten" and v["rate"] == 24000, v)
opts = speech.kokoro_options(v["name"], v["config"], "normal")
check("options: --engine kitten, voice and language",
      opts[:6] == ["--engine", "kitten", "--voice", "giulia", "--espeak", "it"], opts)
check("pause from the description file", opts[-2:] == ["--pause", "0.2"], opts)
check("options: Kokoro unchanged", speech.kokoro_options(
    "it_IT-sara-kokoro", speech._voice_config("it_IT-sara-kokoro"), "normal")
    == ["--voice", "if_sara", "--espeak", "it", "--speed", "1.000", "--pause", "0.25"])
check("served voice", speech.served_voice(v["config"]) == ("giulia", "it"))
state["kitten"] = False
v = speech._natural_voice("it")
check("Kitten missing: Sara reads", v and v["name"] == "it_IT-sara-kokoro" and v["engine"] == "kokoro", v)
check("Kitten missing: its voices are not offered",
      not any(n.endswith("-kitten") for n in speech.installed_voices("it")))
state["kitten"] = True
state["free"] = 800                            # enough for Kitten, not for Kokoro
v = speech._natural_voice("it")
check("little memory: Kitten still reads", v and v["engine"] == "kitten", v)
speech.set_voice("it", "it_IT-sara-kokoro")
v = speech._natural_voice("it")
check("little memory, Sara chosen: a lighter voice reads", v and v["engine"] != "kokoro", v)
state["free"] = 300
speech.set_voice("it", "it_IT-f1-kitten")
v = speech._natural_voice("it")
check("very little memory: Piper", v and v["engine"] == "piper" and v["name"] == "it_IT-serena-high", v)
os.remove(os.path.join(VOICES, "it_IT-serena-high.onnx"))
os.remove(os.path.join(VOICES, "it_IT-serena-high.onnx.json"))
check("nothing light enough: no natural voice, no loop", speech._natural_voice("it") is None)
state["free"] = 4000
speech.set_voice("it", "it_IT-nicola-kokoro")
check("Nicola still chosen like before", speech._natural_voice("it")["name"] == "it_IT-nicola-kokoro")

# the real availability check: model files missing here, so not available
check("kitten.available() false without the model", kitten.available("it") is False
      or os.path.isfile(kitten.MODEL))

# --- 5. zeta-kokoro --engine kitten: the --serve protocol -------------------------------------
BIN = os.path.join(TMP, "bin")
PLAYED = os.path.join(TMP, "played")
os.makedirs(BIN)
os.makedirs(PLAYED)


def script(path, text):
    with open(path, "w") as f:
        f.write(text)
    os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR)


# a Kitten that needs no model: 100 bytes per character; it records its voices
FAKE = os.path.join(TMP, "fake_kitten.py")
script(FAKE, """
import re, sys, time, types
kokoro = types.ModuleType("intelligence.kokoro")
kitten = types.ModuleType("intelligence.kitten")
kitten.SAMPLE_RATE = 24000
kitten.VOCAB = ""
kitten.sentences = lambda text: [s.strip() for s in re.split(r"(?<=[.!?])\\s+", text or "") if s.strip()]
kitten.split_phonemes = lambda p: [p] if p else []
class NP:
    float32 = "f"
    @staticmethod
    def zeros(n, dtype=None):
        return b"\\0" * (2 * n)
class Synth:
    np = NP
    def __init__(self, voice, language, threads=0):
        print("init %%s %%s threads=%%d" %% (voice, language, threads), file=sys.stderr, flush=True)
    def set_voice(self, voice, language):
        print("voice %%s %%s" %% (voice, language), file=sys.stderr, flush=True)
    def phonemes(self, text):
        return text
    def audio(self, piece, speed=1.0):
        time.sleep(0.01)
        return b"\\x01\\x01" * (50 * len(piece))
kitten.Synth = Synth
kitten.to_pcm16 = lambda np, audio: audio
class Wrong:
    def __init__(self, *a, **k):
        raise SystemExit("Kokoro was loaded instead of Kitten")
kokoro.Synth = Wrong
pkg = types.ModuleType("intelligence")
pkg.kokoro, pkg.kitten = kokoro, kitten
sys.modules.update({"intelligence": pkg, "intelligence.kokoro": kokoro, "intelligence.kitten": kitten})
import runpy
sys.argv = ["zeta-kokoro"] + sys.argv[1:]
runpy.run_path(%r, run_name="__main__")
""" % os.path.join(CHROOT, "usr", "libexec", "zeta-kokoro"))
ERR = os.path.join(TMP, "kitten.err")
script(os.path.join(BIN, "zeta-kokoro"), "#!/bin/sh\nexec %s %s \"$@\" 2>>%s\n" % (sys.executable, FAKE, ERR))

FRAME = struct.Struct("<cII")
p = subprocess.Popen([os.path.join(BIN, "zeta-kokoro"), "--engine", "kitten", "--serve", "--threads", "2",
                      "--voice", "giulia", "--espeak", "it", "--pause", "0.25"],
                     stdin=subprocess.PIPE, stdout=subprocess.PIPE)


def frame():
    head = p.stdout.read(FRAME.size)
    kind, turn, size = FRAME.unpack(head)
    return kind, turn, p.stdout.read(size) if size else b""


check("serve: ready frame first", frame() == (b"R", 0, b""))
p.stdin.write(("\x1eT 1 luca it 1.000 0.25\n%s\n\x1eE\n" % DATA["serve"]).encode())
p.stdin.flush()
got = [frame() for _ in range(3)]
check("serve: audio of the reply", got[0][0] == b"A" and got[0][1] == 1 and len(got[0][2]) == 100 * len(DATA["serve"]), got[0][:2])
check("serve: pause after the sentence", got[1][0] == b"A" and len(got[1][2]) == int(24000 * 0.25) * 2)
check("serve: end frame", got[2][:2] == (b"E", 1))
p.stdin.close()
check("serve: ends when its input closes", p.wait(5) == 0)
with open(ERR) as f:
    log = f.read()
check("serve: Kitten loaded with the voice, threads and language", "init giulia it threads=2" in log, log)
check("serve: voice changed by the turn line", "voice luca it" in log, log)

# plain reading: raw audio on standard output
r = subprocess.run([os.path.join(BIN, "zeta-kokoro"), "--engine", "kitten", "--voice", "marco",
                    "--espeak", "it", "--pause", "0"], input=b"Ok.\n", capture_output=True, timeout=10)
check("plain: raw audio", r.returncode == 0 and len(r.stdout) == 100 * len("Ok."), (r.returncode, len(r.stdout)))

# speech.Session with a Kitten voice: one synthesizer, voice given by each turn
script(os.path.join(BIN, "pw-play"), """#!%s
import json, os, sys
total = 0
while True:
    data = os.read(0, 65536)
    if not data:
        break
    total += len(data)
with open(os.path.join(%r, "%%d.json" %% os.getpid()), "w") as f:
    json.dump({"bytes": total}, f)
""" % (sys.executable, PLAYED))
os.environ["PATH"] = BIN + os.pathsep + os.environ["PATH"]
speech.shutil.which = real_which
speech.KOKORO = os.path.join(BIN, "zeta-kokoro")
speech.set_voice("it", "it_IT-f1-kitten")
speech._voice = lambda: "it"
session = speech.Session()
check("session: opens Kitten", session.open("it") and session.engine == "kitten")
check("session: loaded", session.ready.wait(5))
done = threading.Event()
heard = []
st = session.stream("it", on_done=done.set, on_audio=lambda: heard.append(1))
check("session: a served stream", isinstance(st, speech._ServedStream) and st._engine == "kitten")
st.feed(DATA["reply"])
st.finish()
check("session: reply spoken", done.wait(10) and heard == [1])
check("session: audio reached the player", wait_for(lambda: len(os.listdir(PLAYED)) == 1))
session.close()
with open(ERR) as f:
    log = f.read()
check("session: Kitten started with --engine kitten and 2 threads or fewer",
      "init giulia it threads=%d" % speech.talk_threads() in log, log[-300:])
check("session: the turn names the Kitten voice", log.count("voice giulia it") >= 1, log[-300:])

# Sara chosen while a Kitten session is open: an ordinary stream, not the loaded synthesizer
session = speech.Session()
session.open("it")
session.ready.wait(5)
speech.set_voice("it", "it_IT-sara-kokoro")
st = session.stream("it")
check("session: another engine is not sent to the loaded one", not isinstance(st, speech._ServedStream))
if st is not None:
    st.cancel()
session.close()
speech.stop()

shutil.rmtree(TMP, ignore_errors=True)
print("OK %d checks" % passed if not failed else "%d passed, %d FAILED" % (passed, failed))
sys.exit(1 if failed else 0)
