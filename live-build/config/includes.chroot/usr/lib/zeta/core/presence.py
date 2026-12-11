# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA's body: the glass pyramid, lit from inside (pure Cairo, no GTK).

The picture is the pyramid of the black wallpaper (brand/zeta-presence.png,
made by tools/gen-presence.py); the light is drawn here, inside the glass,
in the user's accent color. Four states, the same names the ZETA window has
always used:

    idle        the glass as it is: nothing is drawn over it, nothing moves
    listening   a thread of light that breathes, and follows the microphone
    processing  the light gathers in the middle and beats slowly
    replying    the pyramid lights up and follows her voice

The light is what a real light inside dark glass does: the bright facets of
the picture flare (color dodge), the dark ones take a tint (screen). That is
why it looks like the photograph and not like a drawing over it.

At rest the pyramid costs nothing: `animated()` is False once the light has
faded, and the caller stops its timer until the state changes.
"""
import math

import cairo

IMAGE = "/usr/share/zeta/brand/zeta-presence.png"
# apex, left and right corner of the glass, as fractions of the picture
# (printed by tools/gen-presence.py: keep the two in step)
TRIANGLE = ((0.4980, 0.0720), (0.1313, 0.8400), (0.8688, 0.8320))
CENTER = (0.5, 0.60)            # where the light sits inside the glass

# how strong each layer is in each state:
# flare (color dodge), tint (screen), core, halo around the glass, floor
LEVELS = {
    "idle":       (0.00, 0.00, 0.00, 0.00, 0.00),
    "listening":  (0.38, 0.30, 0.00, 0.30, 0.25),
    "processing": (0.50, 0.20, 1.00, 0.25, 0.30),
    "replying":   (1.00, 0.75, 0.80, 1.00, 1.00),
}
SETTLE = 0.28                   # seconds for the light to follow a change of state
_QUIET = 0.004                  # below this a layer is not drawn at all


def lighten(c, k):
    return tuple(v + (1 - v) * k for v in c)


def darken(c, k):
    return tuple(v * k for v in c)


def voice_envelope(t):
    """A made-up speech envelope (0-1), for when the real level of the voice
    is not known: syllables with short pauses."""
    s = abs(math.sin(t * 9.1)) * 0.55 + abs(math.sin(t * 5.3 + 1.0)) * 0.45
    return min(1.0, s * (1.0 if math.sin(t * 1.7) > -0.72 else 0.15))


def state_levels(state, t, level=None):
    """The five layer strengths for a state at time `t` (pure: tested).

    `level` is the loudness of the microphone (listening) or of the voice
    (replying), 0-1; None when it is not known."""
    flare, tint, core, halo, floor = LEVELS.get(state, LEVELS["idle"])
    if state == "listening":
        breath = 0.85 + 0.15 * math.sin(t * 2.6)
        heard = 0.0 if level is None else max(0.0, min(1.0, level))
        k = breath + 0.9 * heard
        return (flare * k, tint * k, 0.25 * heard, halo * k, floor * k)
    if state == "processing":
        beat = 0.5 + 0.5 * math.sin(t * 5.7)
        return (flare * (0.8 + 0.2 * beat), tint, core * (0.45 + 0.55 * beat), halo, floor)
    if state == "replying":
        env = voice_envelope(t) if level is None else max(0.0, min(1.0, level))
        k = 0.5 + 0.5 * env
        return (flare * k, tint * k, core * (0.35 + 0.65 * env), halo * k, floor * k)
    return (flare, tint, core, halo, floor)


class Presence:
    """The pyramid. `draw()` has the signature the sphere had, so the window
    only swaps one object for the other."""

    def __init__(self, image=IMAGE):
        self._path = image
        self._img = None
        self._missing = False
        self._now = [0.0] * 5        # the light as it is drawn (follows the state smoothly)
        self._t = None
        self._pic = None             # the picture at the size it is drawn, made once per size
        self._pic_key = None

    def _image(self):
        if self._img is None and not self._missing:
            try:
                self._img = cairo.ImageSurface.create_from_png(self._path)
            except (OSError, MemoryError, cairo.Error):
                self._missing = True
        return self._img

    def _size(self):
        img = self._image()
        if img is None:
            return 1152.0, 900.0
        return float(img.get_width()), float(img.get_height())

    def box(self, w, h):
        """Where the picture goes in a w x h area: (x, y, width, height),
        centered and as large as fits."""
        iw, ih = self._size()
        s = min(w / iw, h / ih)
        return (w - iw * s) / 2.0, (h - ih * s) / 2.0, iw * s, ih * s

    def _scaled(self, ctx, img, pw, ph):
        """The picture scaled once to the size it is drawn at, in device
        pixels: scaling 1152x900 pixels at every frame was most of the cost
        of a frame on computers without graphics acceleration."""
        try:
            sx, sy = ctx.get_target().get_device_scale()
        except (AttributeError, cairo.Error):
            sx = sy = 1.0
        key = (int(round(pw * sx)), int(round(ph * sy)), sx, sy)
        if key != self._pic_key:
            if key[0] < 1 or key[1] < 1:
                return None
            pic = cairo.ImageSurface(cairo.FORMAT_ARGB32, key[0], key[1])
            c = cairo.Context(pic)
            c.scale(key[0] / img.get_width(), key[1] / img.get_height())
            c.set_source_surface(img, 0, 0)
            c.get_source().set_filter(cairo.FILTER_GOOD)
            c.paint()
            pic.flush()
            try:
                pic.set_device_scale(sx, sy)
            except (AttributeError, cairo.Error):
                pass
            self._pic, self._pic_key = pic, key
        return self._pic

    def animated(self, state):
        """True while a timer is needed: any state but rest, or the light of
        the previous state still fading."""
        return state != "idle" or max(self._now) > _QUIET

    def _follow(self, target, t):
        dt = 0.0 if self._t is None else max(0.0, min(0.5, t - self._t))
        self._t = t
        a = 1.0 if dt == 0.0 and max(self._now) == 0.0 else 1.0 - math.exp(-dt / SETTLE)
        self._now = [n + (g - n) * a for n, g in zip(self._now, target)]
        return self._now

    @staticmethod
    def _glow(ctx, cx, cy, rx, ry, stops):
        """An elliptical radial glow painted over the current clip."""
        ctx.save()
        ctx.translate(cx, cy)
        ctx.scale(rx, ry)
        g = cairo.RadialGradient(0, 0, 0, 0, 0, 1)
        for pos, (r, gr, b), a in stops:
            g.add_color_stop_rgba(pos, r, gr, b, a)
        ctx.set_source(g)
        ctx.paint()
        ctx.restore()

    def draw(self, ctx, w, h, t, color=(0.23, 0.55, 1.0), state="idle", level=None):
        img = self._image()
        flare, tint, core, halo, floor = self._follow(state_levels(state, t, level), t)
        iw, ih = self._size()
        x, y, pw, ph = self.box(w, h)
        s = pw / iw
        ctx.save()
        ctx.translate(x, y)
        ctx.rectangle(0, 0, pw, ph)
        ctx.clip()

        pic = self._scaled(ctx, img, pw, ph) if img is not None else None
        if pic is not None:
            ctx.set_source_surface(pic, 0, 0)
            ctx.paint()
            if flare > _QUIET:                 # lit glass is brighter all over
                ctx.set_operator(cairo.OPERATOR_ADD)
                ctx.paint_with_alpha(min(0.5, 0.35 * flare))
                ctx.set_operator(cairo.OPERATOR_OVER)
        ctx.scale(s, s)

        cx, cy = CENTER[0] * iw, CENTER[1] * ih
        bright, mid, deep = lighten(color, 0.72), lighten(color, 0.18), darken(color, 0.62)

        # the light inside the glass
        if max(flare, tint, core) > _QUIET:
            ctx.save()
            (ax, ay), (lx, ly), (rx, ry) = TRIANGLE
            ctx.move_to(ax * iw, ay * ih)
            ctx.line_to(lx * iw, ly * ih)
            ctx.line_to(rx * iw, ry * ih)
            ctx.close_path()
            ctx.clip()
            if tint > _QUIET:
                ctx.set_operator(cairo.OPERATOR_SCREEN)
                self._glow(ctx, cx, cy, 0.34 * iw, 0.50 * ih,
                           ((0.0, lighten(color, 0.35), 0.75 * tint), (0.4, color, 0.42 * tint),
                            (0.78, deep, 0.14 * tint), (1.0, deep, 0.0)))
            if flare > _QUIET:
                ctx.set_operator(cairo.OPERATOR_COLOR_DODGE)
                self._glow(ctx, cx, cy - 0.02 * ih, 0.38 * iw, 0.52 * ih,
                           ((0.0, bright, flare), (0.34, mid, 0.9 * flare),
                            (0.66, deep, 0.5 * flare), (1.0, darken(color, 0.4), 0.2 * flare)))
            if core > _QUIET:
                ctx.set_operator(cairo.OPERATOR_SCREEN)
                k = 0.06 + 0.05 * min(1.0, core)
                self._glow(ctx, cx, cy, k * iw, k * 1.5 * ih,
                           ((0.0, (1.0, 1.0, 1.0), 0.95 * min(1.0, core)),
                            (0.4, lighten(color, 0.7), 0.55 * min(1.0, core)), (1.0, color, 0.0)))
            ctx.restore()

        # the light that leaves the glass: around it and on the floor
        if halo > _QUIET:
            ctx.set_operator(cairo.OPERATOR_SCREEN)
            self._glow(ctx, 0.5 * iw, 0.5 * ih, 0.46 * iw, 0.60 * ih,
                       ((0.0, color, 0.30 * halo), (0.55, color, 0.10 * halo), (0.8, color, 0.0)))
        if floor > _QUIET:
            ctx.set_operator(cairo.OPERATOR_SCREEN)
            self._glow(ctx, 0.5 * iw, 0.875 * ih, 0.34 * iw, 0.085 * ih,
                       ((0.0, lighten(color, 0.3), 0.55 * floor), (0.55, color, 0.18 * floor),
                        (1.0, color, 0.0)))
        ctx.restore()
