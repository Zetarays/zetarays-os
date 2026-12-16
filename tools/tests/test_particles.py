#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA's particle avatar (core/particles.py): the forms file, the voice of
the oscilloscope, what she shows in each state, the resting cycle (alive
while in view, never stopping), what she shows for what is typed or asked
(i18n-data/avatar-words.json), the picture over a whole wide view (no square
cut at the sides, soft edges) and, where Cairo is installed, the drawing.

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
# the resting cycle runs on the real clock: here it moves only when a check
# asks for it (b._next_idle), however slow the machine running the test
P.IDLE_EVERY = 1e6
b = P.Particles(FORMS)
now = time.monotonic()


def run(state, secs, fps=30, level=None, size=96):
    t = getattr(run, "t", 0.0)
    for i in range(int(secs * fps)):
        b.frame(t + i / fps, state, level, size)
    run.t = t + secs + 1 / fps


run("idle", 6)
check("at rest she shows her symbol", b.form == "logo")
check("at rest she settles: a calm pace is enough", not b.busy("idle"))
check("she is alive at rest too (never a frozen picture)", b.animated("idle"))
check("any other state: full speed", b.busy("listening") and b.busy("processing") and b.busy("replying"))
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
check("after reading: back to rest, then settled", b.form == "logo" and not b.busy("idle"))

# ---- resting: alive, never stopping ----
a1 = b.frame(run.t, "idle", None, 96).copy()
a2 = b.frame(run.t + 0.5, "idle", None, 96).copy()
check("settled at rest she still moves (breathes, sways)", float(np.abs(a1 - a2).sum()) > 0.5)
b._next_idle = time.monotonic() - 1
run("idle", 0.2)
check("every few seconds another form, by itself", b.form == P.IDLE_FORMS[0] and b.busy("idle"))
check("the next one is planned", b._next_idle > time.monotonic() + 1000)
b._next_idle = time.monotonic() - 1
run("idle", 0.2)
check("then back to her symbol", b.form == "logo")
b._active_at = time.monotonic() - 3600
b._next_idle = time.monotonic() - 1
run("idle", 0.2)
check("after an hour of quiet she still changes form (no stop)", b.form == P.IDLE_FORMS[1])
check("...and the window knows it has been quiet", b.idle_for() > 3000)
b._next_idle = time.monotonic() - 1
run("idle", 6)

# ---- what is typed or asked ----
check("words: the weather", P.words_form(DATA["weather_question"]) == "sky")
check("words: a folder", P.words_form(DATA["folder_typed"]) == "folder")
check("words: a folder with a name of its own", P.words_form(DATA["folder_named"]) == "folder"
      and P.words_form("create a folder Trip") == "folder" and P.words_form("open the file World map") == "file")
check("words: Saturn, in English", P.words_form("What is Saturn, in one short sentence?") == "saturn")
check("words: nothing to show for a greeting", P.words_form(DATA["no_topic"]) is None)
check("words: empty text", P.words_form("") is None and P.words_form(None) is None)
check("words: every pattern names a form that exists",
      all(f in forms for f, _p in __import__("i18n_data").load("avatar-words")["forms"]))
b.typing(DATA["folder_typed"])
run("idle", 0.3)
check("while typing: the form of what is written", b.form == "folder" and b.busy("idle"))
check("a key sends a ring of light", b.ripple > 0.02)
b.typing("")
run("idle", 0.3)
check("the field emptied: back to rest", b.form == "logo")
b.hear(DATA["weather_question"])
run("processing", 0.5)
check("a question: the form of what it is about while she thinks", b.form == "sky")
run("replying", 0.5)
check("...and while she answers without the voice", b.form == "sky")
b.say(DATA["greeting"])
run("replying", 0.5)
check("her voice: the oscilloscope", b.form == "scope")
b.quiet()
b.hear(DATA["no_topic"])
run("processing", 0.5)
check("a question about nothing in particular: the thinking network", b.form == "net")
b.react(True, None, "shield")
run("processing", 0.3)
check("an action still shows its own form first", b.form == "shield")
b._shows = []
run("idle", 8)

# ---- the picture ----
pic = b.frame(run.t + 1, "idle", None, 160).copy()
check("the picture has light", float(pic.sum()) > 10)
check("the same instant gives the same picture (a still frame)",
      np.array_equal(b.frame(run.t + 1, "idle", None, 160), pic))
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
    check("drawn with Cairo: light in the middle, dark at the edges of the view",
          int(px[100:200, 150:250, :3].max()) > 40 and int(px[:, :3, :3].max()) < 40)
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
# (all the light: the same particles, as bright, on more pixels)
_before = float(_pz.frame(2.0, "idle", None, 200).sum())
_after = float(_pz.frame(2.0, "idle", None, 360).sum())
check("a resize at rest keeps the light (%.0f -> %.0f)" % (_before, _after), _after > _before * 0.8)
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
      _blue[2] > _blue[0] and _red[0] > _red[2] and _red.max() > 0.6 * _blue.max())
_white = _pc.frame(19 / 30, "idle", None, 160, (1.0, 1.0, 1.0)).mean(axis=(1, 2))
check("White gives silver particles, not red (%s)" % _white.round(3),
      _white[0] < 1.15 * _white[2] and _white[2] < 1.6 * _white[0])

# 11 Dec: the whole view, never a square cut at the sides
_pw = P.Particles(FORMS)
W, H, FOCUS = 1920, 1080, (960, 330, 518)


def wide(state, secs, t0):
    pic = None
    for _i in range(int(secs * 30)):
        pic = _pw.picture(t0 + _i / 30, state, None, W, H, FOCUS, 1.0)
    return pic, t0 + secs


_pic, _t = wide("idle", 4, 0.0)
data, pw, ph, (x, y, rw, rh) = _pic
check("the picture is RGB rows of its size", len(data) == pw * ph * 3)
check("it covers only where there is light (%dx%d of a %dx%d view)" % (rw, rh, W, H),
      rw * rh < W * H * 0.35 and x >= 0 and y >= 0 and x + rw <= W + 1 and y + rh <= H + 1)
_cx = x + rw / 2
check("her face is where the view says (%.0f, %.0f)" % (_cx, y + rh / 2), abs(_cx - FOCUS[0]) < 60)
_pw.say(DATA["blocked"] + " " + DATA["summary_longer"])
_pic, _t = wide("replying", 2.5, _t)
data, pw, ph, (x, y, rw, rh) = _pic
check("her voice spans the whole width (%.0f..%.0f of %d), not a square" % (x, x + rw, W),
      x < W * 0.06 and x + rw > W * 0.94)
_rgb = np.frombuffer(data, np.uint8).reshape(ph, pw, 3)
_cols = _rgb.max(axis=(0, 2))
check("the light fades out at the edges of the view (edge %d, middle %d)" % (max(_cols[0], _cols[-1]), _cols.max()),
      max(_cols[0], _cols[-1]) < 0.25 * _cols.max())
_start = time.perf_counter()
for _i in range(30):
    _pw.picture(_t + _i / 30, "replying", None, W, H, FOCUS, 1.0)
_ms = (time.perf_counter() - _start) / 30 * 1000
check("a full-screen frame costs little (%.1f ms)" % _ms, _ms < 40)
_pw.quiet()
_pic2 = _pw.picture(_t + 31 / 30, "replying", None, 1280, 720, (640, 220, 345), 1.0)
check("a new view size: the light stays", _pic2 is not None and max(_pic2[0]) > 100)
_pw.idle_step()
_pic3 = _pw.picture(_t + 31 / 30, "idle", None, 1280, 720, (640, 220, 345), 1.0)
check("the same instant: the same picture", _pic3 is _pic2 or _pic3 == _pic2)
check("a tiny view: nothing, no error", _pw.picture(_t + 2, "idle", None, 4, 4) is None)

# ---- the accent color, exactly ----
# Every lit pixel has the mix of red, green and blue of the accent: dense
# light must not drift to white (a red accent turned pink) or to another hue.
for _name, _c in (("red", (0xC8 / 255, 0x10 / 255, 0x2E / 255)), ("blue", (0x3A / 255, 0x8D / 255, 1.0)),
                  ("green", (0x4C / 255, 0xC9 / 255, 0x4A / 255)), ("purple", (0x7C / 255, 0x3A / 255, 0xED / 255))):
    _pa = P.Particles(FORMS)
    for _i in range(30):
        _pc = _pa.picture(_i / 20, "idle", None, 800, 600, (400, 300, 500), 1.0, _c)
    _px = np.frombuffer(_pc[0], np.uint8).reshape(_pc[2], _pc[1], 3).astype(np.float32) / 255
    _px = _px[_px.max(axis=2) > 0.25]
    _err = np.abs(_px / _px.max(axis=1, keepdims=True) - np.array(_c) / max(_c)).max(axis=1)
    check("the %s accent stays %s, never paler (error %.2f)" % (_name, _name, np.percentile(_err, 95)),
          len(_px) > 1000 and np.percentile(_err, 95) < 0.06)

# a new accent with the same hue and saturation, only lighter (a pale blue,
# then the blue): the palette follows it, it is not kept from before
_pb = P.Particles(FORMS)
_pb._palette(tuple(1 - 0.5 * (1 - c) for c in (0x3A / 255, 0x8D / 255, 1.0)))   # halfway to white
_pb._palette((0x3A / 255, 0x8D / 255, 1.0))
check("an accent of the same hue, only darker: a new palette",
      np.allclose(_pb._hot, (0x3A / 255, 0x8D / 255, 1.0), atol=0.01))

# ---- the fast channel helpers give exactly numpy's own results ----
# (_channel_max and _per_channel replace max(axis=2) and broadcasting over
# the 3 channels, which numpy does slowly: same values, less CPU per frame)
_rng = np.random.default_rng(3)
_a = _rng.random((37, 53, 3), dtype=np.float32) * 3
_g = _rng.random((37, 53, 1), dtype=np.float32) + 0.1
check("_channel_max equals max(axis=2, keepdims=True)",
      np.array_equal(P._channel_max(_a), _a.max(axis=2, keepdims=True)))
check("_channel_max on 8-bit rows too", np.array_equal(
    P._channel_max((_a * 80).astype(np.uint8))[..., 0], (_a * 80).astype(np.uint8).max(axis=2)))
check("_per_channel multiply equals a * g",
      np.array_equal(P._per_channel(np.multiply, _a, _g, np.empty_like(_a)), _a * _g))
_b = _a.copy()
P._per_channel(np.divide, _b, _g, _b)
check("_per_channel divide in place equals a / g", np.array_equal(_b, _a / _g))
_row = _rng.random(53, dtype=np.float32)
_b = _a.copy()
P._per_channel(np.multiply, _b, _row[None, :, None], _b)
check("_per_channel with a row of gains equals a * row", np.array_equal(_b, _a * _row[None, :, None]))
_sub = _a[3:30, 5:40]                       # a view, as the face's region is
check("_toned on a view: the same as the plain numpy formula", np.allclose(
    P._toned(_sub, 1.15),
    _sub * ((1 - np.exp(-1.15 * _sub.max(axis=2, keepdims=True)))
            / np.maximum(_sub.max(axis=2, keepdims=True), 1e-6)), rtol=1e-6, atol=1e-7))

print("%d failed" % failed)
sys.exit(1 if failed else 0)
