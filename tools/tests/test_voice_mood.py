#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""The mood in ZETA's voice (intelligence/voice_mood.py): the words that carry
a mood, the mood of an action, the pitch and pace of the shaped audio, the
control line the speech module writes (Kokoro and Kitten only, never Piper)
and zeta-kokoro reading it without --serve.

    python3 tools/tests/test_voice_mood.py
"""
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
CHROOT = os.path.join(ROOT, "live-build/config/includes.chroot")
sys.path.insert(0, os.path.join(CHROOT, "usr/lib/zeta"))
# the sentences of this test are data: tools/tests/data/voice-mood.json
with open(os.path.join(HERE, "data", "voice-mood.json"), encoding="utf-8") as f:
    DATA = json.load(f)

import numpy as np  # noqa: E402

from intelligence import speech, voice_mood as V  # noqa: E402

passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
    else:
        failed += 1
        print("FAIL", name, detail)


# --- words ---------------------------------------------------------------------
# DATA["words"]: [reply, mood]; the later ones (audit of 10 Dec) only look like a mood
for text, want in DATA["words"]:
    got = V.of_text(text)
    check("words: %r" % text, got == want, repr(got))

# --- actions -------------------------------------------------------------------
check("action: none", V.of_action(None) is None)
check("action: ok, no mood", V.of_action({"ok": True}) is None)
# second audit of 10 Dec: a numbered list item is not a happy sentence
check("numbered list: no mood", V.of_text(DATA["numbered_list"]) is None)
check("numbered list after a colon: no mood", V.of_text(DATA["numbered_after_colon"]) is None)
check("action: failed", V.of_action({"ok": False}) == "sad")
check("action: worried", V.of_action({"ok": True, "mood": "worried"}) == "calm")
check("action: happy", V.of_action({"ok": True, "mood": "happy"}) == "happy")
check("valid", V.valid("happy") == "happy" and V.valid("angry") is None and V.valid(None) is None)

# --- the shaped audio ------------------------------------------------------------
RATE = 24000


def pitch(audio):
    """The main frequency (zero crossings), in Hz."""
    s = np.signbit(audio)
    return np.count_nonzero(s[1:] != s[:-1]) / 2 / (audio.size / RATE)


tone = np.sin(2 * np.pi * 200 * np.arange(RATE) / RATE).astype(np.float32)
check("neutral: untouched", V.shape(np, tone, None) is tone)
for mood in V.MOODS:
    out = V.shape(np, tone, mood)
    f = pitch(out)
    check("%s: pitch" % mood, abs(f - 200 * V.PITCH[mood]) < 2.0, "%.1f Hz" % f)
    check("%s: float32" % mood, out.dtype == np.float32)
    check("%s: loudness" % mood, abs(float(np.max(np.abs(out))) - V.GAIN[mood]) < 0.02)
    # the pace: model speed * stretch = the mood's pace
    model = V.model_speed(1.0, mood)
    pace = model * V.PITCH[mood]
    check("%s: pace" % mood, abs(pace - V.SPEED[mood]) < 1e-6, "%.3f" % pace)
check("happy is higher and quicker", V.PITCH["happy"] > 1 and V.SPEED["happy"] > 1)
check("sad is lower, slower, softer",
      V.PITCH["sad"] < 1 and V.SPEED["sad"] < 1 and V.GAIN["sad"] < 1)
check("model speed stays in range", 0.5 <= V.model_speed(0.5, "sad") <= 2.0
      and 0.5 <= V.model_speed(2.0, "happy") <= 2.0)
check("tiny audio", V.shape(np, np.zeros(1, dtype=np.float32), "sad").size == 1)

# --- the speech module's control lines -------------------------------------------


class Plain(speech.Stream):
    def __init__(self, engine):
        super().__init__("it")
        self._engine = engine
        self.lines = []

    def _write_line(self, clean):
        self.lines.append(clean)


s = Plain("kokoro")
s.feed(DATA["stream_sad_then_help"])
s.finish()
check("stream: mood line first", s.lines and s.lines[0] == "\x1eM sad", repr(s.lines))
check("stream: one mood line while it lasts", sum(l.startswith("\x1e") for l in s.lines) == 1, repr(s.lines))
s = Plain("kokoro")
s.feed(DATA["stream_happy"])
s.feed(DATA["stream_sad"])
s.finish()
moods = [l for l in s.lines if l.startswith("\x1e")]
check("stream: the mood changes with the words", moods == ["\x1eM happy", "\x1eM sad"], repr(s.lines))
s = Plain("kokoro")
s.mood = "happy"
s.feed(DATA["stream_sad_words"])
s.finish()
check("stream: the caller's mood wins", [l for l in s.lines if l.startswith("\x1e")] == ["\x1eM happy"],
      repr(s.lines))
s = Plain("kokoro")
s.feed(DATA["stream_neutral"])
s.finish()
check("stream: neutral, no control line", not any(l.startswith("\x1e") for l in s.lines), repr(s.lines))
s = Plain("piper")
s.feed(DATA["stream_short_sad"])
s.finish()
check("stream: Piper never gets a control line", not any("\x1e" in l for l in s.lines), repr(s.lines))

# --- zeta-kokoro without --serve: the mood line is read, never said ---------------
TMP = tempfile.mkdtemp(prefix="zeta-mood-")
FAKE = os.path.join(TMP, "fake_kokoro.py")
with open(FAKE, "w") as f:
    f.write("""
import re, sys, types
import numpy
k = types.ModuleType("intelligence.kokoro")
k.SAMPLE_RATE = 24000
k.VOCAB = ""
k.sentences = lambda text: [s.strip() for s in re.split(r"(?<=[.!?])\\\\s+", text or "") if s.strip()]
k.split_phonemes = lambda p: [p] if p else []
class Synth:
    np = numpy
    def __init__(self, voice, espeak, threads=0):
        pass
    def phonemes(self, text):
        return text
    def audio(self, piece, speed=1.0):
        print("said=%%s speed=%%.3f" %% (piece, speed), file=sys.stderr, flush=True)
        return numpy.full(1000, 0.5, dtype=numpy.float32)
k.Synth = Synth
k.to_pcm16 = lambda np, audio: (audio * 32767).astype("<i2").tobytes()
sys.modules["intelligence.kokoro"] = k
import intelligence
intelligence.kokoro = k
import runpy
sys.argv = ["zeta-kokoro"] + sys.argv[1:]
runpy.run_path(%r, run_name="__main__")
""" % os.path.join(CHROOT, "usr/libexec/zeta-kokoro"))
env = dict(os.environ, PYTHONPATH=os.path.join(CHROOT, "usr/lib/zeta"))
p = subprocess.run([sys.executable, FAKE, "--pause", "0"], env=env, capture_output=True,
                   input=("%s\n\x1eM sad\n%s\n\x1eM -\n%s\n" % tuple(DATA["kokoro_pieces"])).encode(), timeout=60)
err = p.stderr.decode()
said = [l for l in err.splitlines() if l.startswith("said=")]
check("kokoro: runs", p.returncode == 0, err)
check("kokoro: the control line is not said", len(said) == 3 and not any("\x1e" in l or "M sad" in l for l in said),
      repr(said))
if len(said) == 3:
    check("kokoro: neutral speed", said[0].endswith("speed=1.000"), said[0])
    check("kokoro: sad speed", said[1].endswith("speed=%.3f" % V.model_speed(1.0, "sad")), said[1])
    check("kokoro: neutral again", said[2].endswith("speed=1.000"), said[2])
pcm = np.frombuffer(p.stdout, dtype="<i2")
# three pieces of 1000 samples; the sad one is stretched and softer
check("kokoro: the sad piece is longer", pcm.size == 2000 + int(1000 / V.PITCH["sad"]), pcm.size)
check("kokoro: the sad piece is softer", abs(int(pcm[1500]) - int(0.5 * V.GAIN["sad"] * 32767)) < 2, pcm[1500])

import shutil  # noqa: E402
shutil.rmtree(TMP, ignore_errors=True)
print("OK %d checks" % passed if not failed else "%d passed, %d FAILED" % (passed, failed))
sys.exit(1 if failed else 0)
