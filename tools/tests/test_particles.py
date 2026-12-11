#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA's particle avatar (core/particles.py): the forms file, the voice of
the oscilloscope, what she shows in each state, the resting cycle, that she
settles (no timer at rest) and, where Cairo is installed, the picture.

    python3 tools/tests/test_particles.py [OUTDIR]

With OUTDIR some frames are saved as PNG files to look at.
"""
import json
import os
import sys
import time
import types

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
CHROOT = os.path.join(ROOT, "live-build/config/includes.chroot")
FORMS = os.path.join(CHROOT, "usr/share/zeta/avatar/forms.npz")
sys.path.insert(0, os.path.join(CHROOT, "usr/lib/zeta"))
# the Italian sentences of this test are data: tools/tests/data/particles.json
with open(os.path.join(HERE, "data", "particles.json"), encoding="utf-8") as f:
    DATA = json.load(f)

try:
    import cairo
    HAVE_CAIRO = True
except ImportError:                       # the numpy part is tested anyway
    sys.modules["cairo"] = types.ModuleType("cairo")
    HAVE_CAIRO = False

import numpy as np  # noqa: E402

from core import particles as P  # noqa: E402

failed = 0


def check(name, ok):
    global failed
    if not ok:
        failed += 1
    print(("ok  " if ok else "FAIL") + "  " + name)


# ---- the forms file ----
forms = P.load_forms(FORMS)
check("the forms file loads", len(forms) >= 50)
check("every form has the same 4096 points", all(f.shape == (4096, 3) for f in forms.values()))
check("every form is finite and inside the view", all(np.isfinite(f).all() and np.abs(f).max() < 2 for f in forms.values()))
used = set(P.IDLE_FORMS) | set(P.STATE_FORMS.values()) | {f for _n, f in P.ACTION_FORMS} | {"logo", "yes", "no"}
check("every form ZETA uses exists: " + ", ".join(sorted(used - set(forms))), used <= set(forms))
check("a missing file gives no forms, no crash", P.load_forms("/nonexistent.npz") == {})
try:
    P.Particles("/nonexistent.npz")
    check("without forms the window falls back to the pyramid", False)
except FileNotFoundError:
    check("without forms the window falls back to the pyramid", True)

# ---- the forms of the actions ----
check("block_address -> shield", P.action_form("block_address") == "shield")
check("unblock_address -> shield too", P.action_form("unblock_address") == "shield")
check("lock_screen -> padlock (before 'screen')", P.action_form("lock_screen") == "padlock")
check("open_folder -> folder (before 'open_')", P.action_form("open_folder") == "folder")
check("open_application -> a window opening", P.action_form("open_application") == "winopen")
check("close_window -> a window closing", P.action_form("close_window") == "winclose")
check("a capability's own choice wins", P.action_form("block_address", "attack") == "attack")
check("no form for the time: a check mark", P.action_form("current_time") is None)

# ---- the voice of the oscilloscope ----
check("a vowel is voiced", P.phoneme("a", 0)[0] == 1.0)
check("an accented vowel too", P.phoneme(DATA["accented_vowel"], 0)[0] == 1.0)
check("s hisses", P.phoneme("s", 0)[3] == 1.0)
check("c before e hisses, before a it bursts", P.phoneme("ce", 0)[3] == 1.0 and P.phoneme("ca", 0)[5])
check("a space is silence", P.phoneme("a b", 1) is None)
check("past the end is silence", P.phoneme("ab", 5) is None)
v = P.Voice()
t0 = 1000.0
v.say(DATA["greeting"], t0)
peaks = []
for i in range(40):
    v.step(1 / 30, now=t0 + i / 30)
    peaks.append(float(np.abs(v.wave).max()))
check("while reading the trace moves", max(peaks) > 0.3)
check("the trace never leaves the screen", max(peaks) <= 1.2)
for i in range(40, 200):
    v.step(1 / 30, now=t0 + i / 30)
check("after the sentence the voice is off and the line almost flat", not v.on and float(np.abs(v.wave).max()) < 0.05)
v.say("", t0)
check("an empty sentence does not start the voice", not v.on)

# ---- the body ----
b = P.Particles(FORMS)
now = time.monotonic()


def run(state, secs, fps=30, level=None, size=96):
    t = getattr(run, "t", 0.0)
    for i in range(int(secs * fps)):
        b.frame(t + i / fps, state, level, size)
    run.t = t + secs + 1 / fps


run("idle", 6)
check("at rest she shows her symbol", b.form == "logo")
check("at rest she settles: no timer needed", not b.animated("idle"))
check("any other state needs the timer", b.animated("listening") and b.animated("processing"))
run("listening", 0.5)
check("listening: waves", b.form == "waves")
run("processing", 0.5)
check("thinking: the neural network", b.form == "net")
b.react(True, "happy", "shield")
run("replying", 0.5)
check("after an action: its form", b.form == "shield")
check("happy: the mood rises", b.happy > 0.2)
b.react(False)
run("replying", 0.5)
check("a failure: a cross, and she is sad", b.form == "no" and b.sad > 0.2)
b.react(True, "worried", "firewall")
check("worried counts as sad", b._mood == "sad")
shows = list(b._shows)
b.feel("happy")
check("the mood of her words: no form shown", b._shows == shows and b._mood == "happy")
b.feel("calm")
check("calm looks sad", b._mood == "sad")
b.feel(None)
check("no mood: unchanged", b._mood == "sad")
b.react(True, None, "shield")
b.say(DATA["blocked"])
check("reading aloud cuts the action's form short (the voice starts now)",
      b._shows and b._shows[0][1] <= time.monotonic() + P.SHOW_WHILE_SPEAKING + 0.01
      and b.voice.t0 >= time.monotonic() - 0.5)
b._shows = []
run("replying", 1.0)
check("while she reads: the oscilloscope", b.form == "scope")
b.quiet()
b._mood_until = 0
run("idle", 12)
check("after reading: back to rest, then settled", b.form == "logo" and not b.animated("idle"))

# ---- resting ----
b._active_at = time.monotonic()
b._next_idle = 0.0
check("the first resting form comes after a few seconds", b.next_wake() == P.IDLE_EVERY)
b.idle_step()
check("a resting form starts at once (the timer starts)", b.form == P.IDLE_FORMS[0] and b.animated("idle"))
b.idle_step()
check("then back to her symbol", b.form == "logo")
b._active_at = time.monotonic() - P.IDLE_FOR - 1
check("after quiet minutes: no more wakes", b.next_wake() is None)
b._idle_form = P.IDLE_FORMS[1]
check("...except one to go back to her symbol", b.next_wake() == 0.0)
b.idle_step()
check("and that one is the symbol", b._idle_form == "logo" and b.next_wake() is None)

# ---- the picture ----
pic = b.frame(run.t + 1, "idle", None, 160)
check("the picture has light", float(pic.sum()) > 10)
check("the same instant gives the same picture (a still frame)", b.frame(run.t + 1, "idle", None, 160) is pic)
start = time.perf_counter()
for i in range(30):
    b.frame(run.t + 2 + i / 30, "processing", None, 320)
ms = (time.perf_counter() - start) / 30 * 1000
# audit of 10 Dec: a reply read while it is written: the scope goes on to its end
v = P.Voice()
v.say(DATA["reply_start"], now=100.0)
v.extend(DATA["reply_longer"], now=100.5)
check("a longer reply: the scope does not start again and reads to its end",
      v.t0 == 100.0 and not v.done(now=100.0 + 20 / P.CHARS_PER_SECOND))
v.extend(DATA["reply_other"], now=200.0)
check("a different reply: it starts again", v.t0 == 200.0)
# audit of 10 Dec: a new size or an action does not dim her for a moment
t0 = run.t + 2 + 30 / 30
steady = float(b.frame(t0 + 1 / 30, "idle", None, 320).sum())
after = float(b.frame(t0 + 2 / 30, "idle", None, 240).sum())
b.react(True, now=time.monotonic())
reacted = float(b.frame(t0 + 3 / 30, "idle", None, 240).sum())
check("resized and reacting: the light stays (%.0f, %.0f, %.0f)" % (steady, after, reacted),
      after > steady * 0.5 and reacted > steady * 0.5)
check("a frame costs little (%.1f ms)" % ms, ms < 40)
if HAVE_CAIRO:
    s = cairo.ImageSurface(cairo.FORMAT_ARGB32, 400, 300)
    c = cairo.Context(s)
    b.draw(c, 400, 300, run.t + 3, (0.49, 0.23, 0.93), "idle", None)
    s.flush()
    px = np.frombuffer(s.get_data(), np.uint8).reshape(300, s.get_stride() // 4, 4)
    check("drawn with Cairo: light in the middle, none outside the square",
          int(px[100:200, 150:250, :3].max()) > 40 and int(px[:, :40, :3].max()) == 0)
    out = sys.argv[1] if len(sys.argv) > 1 else ""
    if out:
        os.makedirs(out, exist_ok=True)
        s.write_to_png(os.path.join(out, "particles.png"))
        print("picture in", out)

# second audit of 10 Dec: a resize at rest (same instant) keeps the light;
# a new reply that starts like the last one still shows the scope
_pz = P.Particles(FORMS)
for k in range(60):
    _pz.frame(k / 30, "idle", None, 200)
_before = float(_pz.frame(2.0, "idle", None, 200).mean())
_after = float(_pz.frame(2.0, "idle", None, 360).mean())
check("a resize at rest keeps the light (%.4f -> %.4f)" % (_before, _after), _after > _before * 0.8)
_pz.say(DATA["summary"])
_pz.quiet()
_pz.extend(DATA["summary_longer"])
check("a new reply that starts like the last one is read with the scope", _pz.voice.on)
# 10 Dec: a new accent while ZETA rests (a still frame, the same instant)
# repaints the picture in the new color; White is silver, never red
_pc = P.Particles(FORMS)
for _i in range(20):
    _pc.frame(_i / 30, "idle", None, 160, (0.23, 0.55, 1.0))
_blue = _pc.frame(19 / 30, "idle", None, 160, (0.23, 0.55, 1.0)).mean(axis=(1, 2))
_red = _pc.frame(19 / 30, "idle", None, 160, (0.78, 0.06, 0.18)).mean(axis=(1, 2))
check("a still frame follows a new accent (blue %s -> red %s)" % (_blue.round(3), _red.round(3)),
      _blue[2] > _blue[0] and _red[0] > _red[2] and _red.sum() > 0.6 * _blue.sum())
_white = _pc.frame(19 / 30, "idle", None, 160, (1.0, 1.0, 1.0)).mean(axis=(1, 2))
check("White gives silver particles, not red (%s)" % _white.round(3),
      _white[0] < 1.15 * _white[2] and _white[2] < 1.6 * _white[0])
print("%d failed" % failed)
sys.exit(1 if failed else 0)
