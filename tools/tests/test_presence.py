#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA's body (core/presence.py): the levels of light per state and, where
Cairo is installed, what the picture really looks like in each state.

    python3 tools/tests/test_presence.py [OUTDIR]

With OUTDIR the rendered states are saved as PNG files to look at.
"""
import os
import struct
import sys
import types

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CHROOT = os.path.join(ROOT, "live-build/config/includes.chroot")
sys.path.insert(0, os.path.join(CHROOT, "usr/lib/zeta"))

try:
    import cairo
    HAVE_CAIRO = True
except ImportError:                       # the pure part is tested anyway
    sys.modules["cairo"] = types.ModuleType("cairo")
    HAVE_CAIRO = False

from core import presence as P  # noqa: E402

failed = 0


def check(name, ok, detail=""):
    global failed
    print("%s %s%s" % ("OK  " if ok else "FAIL", name, (" (%s)" % detail) if detail and not ok else ""))
    failed += 0 if ok else 1


# ---------------------------------------------------------------- pure levels
check("rest draws no light", P.state_levels("idle", 3.0) == (0, 0, 0, 0, 0))
check("an unknown state is rest", P.state_levels("whatever", 1.0) == (0, 0, 0, 0, 0))
quiet = P.state_levels("listening", 1.0, 0.0)
loud = P.state_levels("listening", 1.0, 1.0)
check("listening follows the microphone", loud[0] > quiet[0] * 1.5 and loud[2] > quiet[2])
check("listening has no core when silent", quiet[2] == 0.0)
beats = [P.state_levels("processing", t / 10.0)[2] for t in range(40)]
check("thinking beats", max(beats) > 0.95 and min(beats) < 0.5)
check("replying follows the voice", P.state_levels("replying", 0.0, 1.0)[0] > P.state_levels("replying", 0.0, 0.0)[0] * 1.8)
check("replying is the brightest", P.state_levels("replying", 0.0, 1.0)[0] > max(P.state_levels("listening", t / 7.0, 0.0)[0] for t in range(30)))
env = [P.voice_envelope(t / 30.0) for t in range(600)]
check("made-up voice stays in 0-1 and has pauses", 0.0 <= min(env) and max(env) <= 1.0 and min(env) < 0.1 and max(env) > 0.8)
p = P.Presence(image="/nonexistent.png")
check("at rest no timer is needed", not p.animated("idle"))
check("any other state needs a timer", p.animated("listening") and p.animated("replying"))
(ax, ay), (lx, ly), (rx, ry) = P.TRIANGLE
check("the triangle is inside the picture, apex on top", 0 < lx < ax < rx < 1 and 0 < ay < ly <= 1 and abs(ly - ry) < 0.05)

# ---------------------------------------------------------------- rendering
if not HAVE_CAIRO:
    print("SKIP rendering (python3-cairo is not installed here)")
else:
    image = os.path.join(CHROOT, "usr/share/zeta/brand/zeta-presence.png")
    out = sys.argv[1] if len(sys.argv) > 1 else None
    W, H = 576, 450

    def render(state, t=0.0, color=(0.23, 0.55, 1.0), level=None, obj=None):
        s = cairo.ImageSurface(cairo.FORMAT_ARGB32, W, H)
        ctx = cairo.Context(s)
        ctx.set_source_rgb(0, 0, 0)
        ctx.paint()
        (obj or P.Presence(image)).draw(ctx, W, H, t, color, state, level)
        s.flush()
        return s

    def px(s, fx, fy):
        """(r, g, b) at a point given as fractions of the picture."""
        d = s.get_data()
        o = int(fy * H) * s.get_stride() + int(fx * W) * 4
        b, g, r, _a = struct.unpack_from("BBBB", d, o)
        return r, g, b

    def mean(s, fx0, fy0, fx1, fy1):
        tot = [0, 0, 0]; n = 0
        for j in range(int(fy0 * H), int(fy1 * H), 3):
            for i in range(int(fx0 * W), int(fx1 * W), 3):
                r, g, b = px(s, i / W, j / H)
                tot[0] += r; tot[1] += g; tot[2] += b; n += 1
        return tuple(v / n for v in tot)

    shots = {st: render(st, 0.3, level=(1.0 if st == "replying" else None)) for st in P.LEVELS}
    inside = {st: mean(s, 0.40, 0.50, 0.60, 0.72) for st, s in shots.items()}
    corner = {st: mean(s, 0.02, 0.02, 0.12, 0.12) for st, s in shots.items()}
    check("the picture is there", sum(inside["idle"]) > 30, str(inside["idle"]))
    r, g, b = inside["idle"]
    check("at rest the glass is gray, not colored", abs(b - r) < 12, str(inside["idle"]))
    r, g, b = inside["replying"]
    check("speaking: the inside turns blue and bright", b > 150 and b > r + 25 and sum(inside["replying"]) > 2.0 * sum(inside["idle"]), str(inside["replying"]))
    check("listening is between rest and speaking", sum(inside["idle"]) < sum(inside["listening"]) < sum(inside["replying"]))
    check("thinking has a bright core", sum(px(shots["processing"], P.CENTER[0], P.CENTER[1])) > sum(px(shots["listening"], P.CENTER[0], P.CENTER[1])) + 60)
    check("the light stays inside the glass (top corner dark)", all(sum(c) < 40 for c in corner.values()), str(corner))
    red = mean(render("replying", 0.3, color=(0.94, 0.27, 0.27), level=1.0), 0.40, 0.50, 0.60, 0.72)
    check("the light takes the accent color", red[0] > red[2] + 25, str(red))
    # the light fades instead of jumping, then the timer can stop
    obj = P.Presence(image)
    render("replying", 0.0, level=1.0, obj=obj)
    half = mean(render("idle", 0.15, obj=obj), 0.40, 0.50, 0.60, 0.72)
    check("going back to rest fades", sum(inside["idle"]) < sum(half) < sum(inside["replying"]), str(half))
    for i in range(1, 40):
        render("idle", 0.15 + i * 0.1, obj=obj)
    check("after the fade the timer stops", not obj.animated("idle"))
    # the picture is scaled once per size, not at every frame
    obj = P.Presence(image)
    render("idle", 0.0, obj=obj)
    first = obj._pic
    render("replying", 0.1, level=1.0, obj=obj)
    check("the scaled picture is kept between frames", first is not None and obj._pic is first)
    big = cairo.ImageSurface(cairo.FORMAT_ARGB32, W * 2, H * 2)
    obj.draw(cairo.Context(big), W * 2, H * 2, 0.2, (0.23, 0.55, 1.0), "idle")
    check("a new size makes a new one", obj._pic is not first and obj._pic.get_width() == W * 2)
    x, y, bw, bh = obj.box(1000, 300)
    check("the box is centered and keeps the proportions",
          abs(x + bw / 2 - 500) < 1 and y == 0 and bh == 300 and abs(bw / bh - 1152 / 900) < 0.01)
    missing = render("replying", 0.3, level=1.0, obj=P.Presence("/nonexistent.png"))
    check("a missing picture still shows the light, no crash", sum(mean(missing, 0.40, 0.50, 0.60, 0.72)) > 40)
    if out:
        os.makedirs(out, exist_ok=True)
        for st, s in shots.items():
            s.write_to_png(os.path.join(out, "presence-%s.png" % st))
        render("replying", 0.3, color=(0.94, 0.27, 0.27), level=1.0).write_to_png(os.path.join(out, "presence-replying-red.png"))
        print("pictures in", out)

print("%d failed" % failed)
sys.exit(1 if failed else 0)
