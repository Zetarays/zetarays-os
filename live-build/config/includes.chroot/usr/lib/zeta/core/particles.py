# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA's body: a cloud of light that takes shapes (numpy, no GPU needed).

4096 particles are pulled by springs towards the points of a form and
pushed around by a smooth flow, so going from one form to the next is a
short storm that settles. The forms are made in the avatar studio and
stored in /usr/share/zeta/avatar/forms.npz (tools/pack-avatar-forms.py).

The picture is computed on the CPU, with trails and a glow, over the whole
view she lives in (the full screen in ZETA mode): nothing is ever cut at
the side of a square, and the light fades out softly at the edges of the
view. Only the part where there is light is computed and handed to the
window (picture()), so a full screen costs about what her face costs. The
window scales it up (core/face_view.py): it looks the same with or without
graphics acceleration, in a virtual machine too.

What she shows:
    idle        her symbol, alive (it breathes and sways); every few seconds
                another form and back; while the person types, the form of
                what they are writing («a folder», «the weather»...) and a
                ripple at every key (typing())
    listening   waves that follow the microphone, across the whole view
    processing  the form of what was asked (hear()), else a network that
                thinks
    replying    the form of what she did (react()), then an oscilloscope
                across the whole view whose trace is her voice, letter by
                letter (say())

Mood (react(), feel()): happy brightens the color and quickens the motion, sad
cools and slows it, for a few seconds.

She never freezes while she is in view: busy() tells the window when to
draw at full speed and when a calm pace is enough; a hidden window draws
nothing at all.
"""
import colorsys
import math
import time

import cairo
import numpy as np

FORMS = "/usr/share/zeta/avatar/forms.npz"

# forms that turn around (3D); the others face the user and sway a little
SPINNING = frozenset({
    "brain", "neurons", "globe", "network", "virus", "servers", "cpu", "wheel", "qubit",
    "dna", "sphere", "cube", "crystal", "icosa", "octa", "galaxy", "dust", "smoke",
    "solar", "saturn", "starfield", "helix", "torus"})
# what she turns into while resting, between two returns to her symbol
# (with 4096 particles the brain, the torus and the globe read as blurs: not used)
IDLE_FORMS = ("crystal", "bits", "atom", "folder", "galaxy", "terminal", "cube", "shield",
              "dna", "ascii", "saturn", "circuit", "icosa", "sky", "solar", "file", "octa",
              "radar", "padlock", "cpu", "fingerprint", "binary", "net")
STATE_FORMS = {"listening": "waves", "processing": "net"}
# the form of an action, from the name of the capability (first match);
# a capability can choose its own with Outcome.data["form"]
ACTION_FORMS = (
    ("scan_device", "radar"), ("network_devices", "network"), ("internet_connections", "network"),
    ("open_ports", "padlock"), ("block_address", "shield"), ("security", "shield"),
    ("lock", "padlock"), ("guest_mode", "padlock"), ("forget", "padlock"),
    ("wifi", "radar"), ("hotspot", "radar"), ("network", "network"), ("bluetooth", "radar"),
    ("search_web", "network"), ("news", "network"), ("open_url", "network"), ("read_page", "network"),
    ("download", "network"), ("weather", "sky"), ("show_location", "network"), ("set_place", "network"),
    ("folder", "folder"), ("_file", "file"), ("_item", "folder"), ("tidy", "folder"),
    ("find_in_files", "file"), ("search_files", "file"), ("open_found", "file"),
    ("empty_trash", "folder"), ("draft", "text"), ("rewrite", "text"), ("note", "text"),
    ("read_aloud", "text"), ("replace_selection", "text"),
    ("install", "cpu"), ("package", "cpu"), ("windows_program", "cpu"), ("process", "cpu"),
    ("system", "cpu"), ("uptime", "cpu"), ("cache", "cpu"), ("vacuum", "cpu"),
    ("restore_point", "backup"), ("undo", "backup"), ("memor", "net"), ("remember", "net"),
    ("screen", "monitor"), ("screenshot", "monitor"), ("display", "monitor"),
    ("close", "winclose"), ("minimize", "winclose"), ("open_", "winopen"), ("focus", "winopen"),
    ("maximize", "winopen"), ("fullscreen", "winopen"), ("restart_application", "winopen"),
)


def action_form(name, form=None):
    """The form for an action: its own choice, else one from its name, else
    None (the caller shows a check mark or a cross)."""
    if form:
        return form
    for part, shown in ACTION_FORMS:
        if part in (name or ""):
            return shown
    return None

IDLE_EVERY = 9.0          # seconds between two resting forms
HEAR_FOR = 60.0           # the form of a question is shown while she thinks (at most)
PREVIEW_FOR = 5.0         # a form found while typing, after the last key
SHOW_FOR = 2.6            # seconds a form of an action is held
SHOW_WHILE_SPEAKING = 1.3 # ...when she reads the answer aloud at the same time
MOOD_FOR = 8.0            # seconds a mood lasts
CHARS_PER_SECOND = 14.0   # how fast the voice reads, for the oscilloscope
SCOPE_SAMPLES = 256
VOWELS = {"a": (800, 1250), "e": (480, 1850), "i": (300, 2300), "o": (500, 900),
          "u": (330, 780), "y": (300, 2200)}
_ACCENTS = str.maketrans("àáâäèéêëìíîïòóôöùúûü", "aaaaeeeeiiiioooouuuu")


# ---------------------------------------------------------------- voice ----
def phoneme(text, i):
    """What the letter at `i` sounds like, roughly: (voiced 0-1, formants,
    gain, noise 0-1, hiss 0-1, burst, trill, pause). Pure: tested."""
    ch = (text[i] if i < len(text) else " ").lower().translate(_ACCENTS)
    nx = (text[i + 1] if i + 1 < len(text) else "").lower()
    if ch in VOWELS:
        return (1.0, VOWELS[ch], 1.0, 0.0, 0.5, False, False)
    if ch in "mn":
        return (0.55, (260, 1100), 0.5, 0.0, 0.5, False, False)
    if ch in "lr":
        return (0.7, (380, 1400), 0.62, 0.0, 0.5, False, ch == "r")
    if ch in "vwj":
        return (0.45, (330, 1600), 0.45, 0.25, 0.5, False, False)
    if ch in "szx" or (ch == "c" and nx in ("e", "i")):
        return (0.3 if ch == "z" else 0.0, (300, 1800), 0.42, 1.0, 0.9, False, False)
    if ch in "fh":
        return (0.0, (300, 1500), 0.08 if ch == "h" else 0.28, 1.0, 0.45, False, False)
    if ch in "ptkcqbdg":
        return (0.3 if ch in "bdg" else 0.0, (400, 1500), 0.5, 1.0, 0.7, True, False)
    if ch.isdigit():
        return (1.0, VOWELS["e"], 0.9, 0.0, 0.5, False, False)
    return None                                   # space, punctuation: silence


class Voice:
    """A believable voice signal made from the letters of the sentence being
    read: vowels with their formants, hiss for s and f, bursts for p and t,
    silence at spaces and stops. It drives the oscilloscope; it is never
    played."""

    def __init__(self, seed=7):
        self.text = ""
        self.t0 = 0.0
        self.on = False
        self.env = 0.0
        self._gain = 0.0
        self._f = [500.0, 1500.0]
        self._noise = 0.0
        self._hiss = 0.5
        self.wave = np.zeros(SCOPE_SAMPLES, np.float32)
        self._rng = np.random.default_rng(seed)
        self._n = np.arange(SCOPE_SAMPLES, dtype=np.float32) / SCOPE_SAMPLES

    def say(self, text, now=None):
        self.text = " ".join((text or "").split())[:2000]
        self.t0 = time.monotonic() if now is None else now
        self.on = bool(self.text)

    def extend(self, text, now=None):
        """More of the same reply arrived (it is read while it is written):
        the signal goes on where it is, it does not start again."""
        text = " ".join((text or "").split())[:2000]
        now = time.monotonic() if now is None else now
        if not self.text or not text.startswith(self.text[:40]):
            self.say(text, now)
            return
        self.text = text
        if (now - self.t0) * CHARS_PER_SECOND < len(text):
            self.on = True

    def stop(self):
        # the text goes too: a new reply that starts like the last one
        # («Sure! Here...») is a new reading, never its continuation
        self.on = False
        self.text = ""

    def done(self, now=None):
        now = time.monotonic() if now is None else now
        return not self.on or (now - self.t0) * CHARS_PER_SECOND >= len(self.text)

    def step(self, dt, happy=0.0, sad=0.0, now=None):
        """Advance by dt seconds; returns the loudness (0-1) and leaves one
        frame of the signal in self.wave."""
        now = time.monotonic() if now is None else now
        target, ph = 0.0, None
        if self.on and self.text:
            pos = (now - self.t0) * CHARS_PER_SECOND
            i = int(pos)
            frac = pos - i
            if i < len(self.text):
                ph = phoneme(self.text, i)
                if ph is not None:
                    voiced, f, gain, noise, hiss, burst, trill = ph
                    target = (0.04 if frac < 0.55 else gain * (1.4 - frac)) if burst \
                        else gain * (0.85 + 0.15 * math.sin(now * 20))
                    if trill:
                        target *= 0.7 + 0.3 * math.sin(now * 160)
            else:
                self.on = False
        self._gain += (target - self._gain) * min(1.0, dt * 28)
        self.env += (self._gain - self.env) * min(1.0, dt * 10)
        w = self.wave
        w[:] = 0.0
        voiced = 0.0
        if ph is not None:
            voiced, f, _g, noise, hiss, _b, _t = ph
            k = min(1.0, dt * 22)
            self._f[0] += (f[0] - self._f[0]) * k
            self._f[1] += (f[1] - self._f[1]) * k
            self._noise += (noise - self._noise) * min(1.0, dt * 30)
            self._hiss = hiss
        else:
            self._noise *= 0.02 ** dt
        if voiced > 0:
            # three periods of the fundamental, harmonics shaped by the formants
            f0 = 185 + 45 * happy - 40 * sad + 6 * math.sin(now * 5)
            f1, f2 = self._f
            for k in range(1, 23):
                hf = k * f0
                amp = (1 / (1 + ((hf - f1) / 110) ** 2) + 0.55 / (1 + ((hf - f2) / 160) ** 2)
                       + 0.12 / (1 + ((hf - 2900) / 260) ** 2))
                if amp >= 0.01:
                    w += amp * np.sin(6.2831853 * k * 3 * self._n + (k * k * 0.7 + now * 0.4 * k))
            peak = max(1e-3, float(np.abs(w).max()))
            w *= voiced / peak
        if self._noise > 0.01:
            # hiss: white noise, smoothed more for the softer sounds
            noise = self._rng.uniform(-1, 1, SCOPE_SAMPLES).astype(np.float32)
            a = 1 - (1 - self._hiss * 0.85)
            for _ in range(2):
                noise[1:] = noise[1:] * a + noise[:-1] * (1 - a)
            w += noise * self._noise * (1.6 - self._hiss * 0.5)
        w *= self.env * 0.95
        w += self._rng.uniform(-0.006, 0.006, SCOPE_SAMPLES).astype(np.float32)
        return self.env


# ------------------------------------------------------------- helpers ----
def _hsl(h, s, l):
    return np.array(colorsys.hls_to_rgb((h / 360.0) % 1.0, max(0, min(1, l)), max(0, min(1, s))),
                    np.float32)


def _smoothstep(a, b, x):
    t = np.clip((x - a) / (b - a), 0, 1)
    return t * t * (3 - 2 * t)


def _curl_sin(x, y, z, t):
    a = y * 1.31 + t * 0.23
    b = z * 1.73 - t * 0.19
    c = z * 1.17 + t * 0.29
    d = x * 1.53 - t * 0.21
    e = x * 1.07 + t * 0.17
    f = y * 1.61 - t * 0.27
    return (1.61 * np.cos(f) - 1.17 * np.cos(c),
            1.73 * np.cos(b) - 1.07 * np.cos(e),
            1.53 * np.cos(d) - 1.31 * np.cos(a))


def curl(p, t):
    """A divergence-free flow: particles swirl without bunching up."""
    x, y, z = p[:, 0], p[:, 1], p[:, 2]
    a = _curl_sin(x * 1.1, y * 1.1, z * 1.1, t)
    qx, qy, qz = (x * 0.8 + z * 0.6) * 2.3 + 4.1, y * 2.3 + 4.1, (-x * 0.6 + z * 0.8) * 2.3 + 4.1
    b = _curl_sin(qx, qy, qz, t * 1.4)
    c = _curl_sin(x * 4.7 - 2.3, y * 4.7 - 2.3, z * 4.7 - 2.3, t * 2.0)
    return np.stack([a[i] + 0.55 * b[i] + 0.3 * c[i] for i in range(3)], axis=1)


def load_forms(path=FORMS):
    """{name: (N, 3) float32}; {} if the file is missing or broken."""
    try:
        with np.load(path, allow_pickle=False) as z:
            return {k[5:]: z[k].astype(np.float32) for k in z.files if k.startswith("form_")}
    except (OSError, ValueError, KeyError):
        return {}


def scope_form(n, half=1.1):
    """The oscilloscope: most particles on the trace, one in six on a dotted
    grid behind it (7 horizontal lines and vertical lines every 0.22). The
    trace goes from -half to +half (the width of the view). Returns
    (points, mask of the trace particles)."""
    half = max(1.1, float(half))
    i = np.arange(n)
    trace = i % 6 != 0
    pts = np.zeros((n, 3), np.float32)
    pts[trace, 0] = np.linspace(-half, half, int(trace.sum()))
    grid = np.flatnonzero(~trace)
    columns = max(11, int(round(2 * half / 0.22)) + 1)
    lines = [("h", y) for y in np.linspace(-0.6, 0.6, 7)] + \
        [("v", x) for x in np.linspace(-half, half, columns)]
    # the horizontal lines are longer: they get their share of the points
    weight = np.array([2 * half if kind == "h" else 1.2 for kind, _ in lines])
    counts = np.floor(weight / weight.sum() * len(grid)).astype(int)
    counts[0] += len(grid) - counts.sum()
    k = 0
    for (kind, at), m in zip(lines, counts):
        u = np.linspace(0, 1, max(1, m))
        idx = grid[k:k + m]
        if kind == "h":
            pts[idx, 0], pts[idx, 1] = -half + 2 * half * u[:len(idx)], at
        else:
            pts[idx, 0], pts[idx, 1] = at, -0.6 + 1.2 * u[:len(idx)]
        k += m
    return pts, trace


# ------------------------------------------------------- what is said ----
_WORDS = None


def _normal(text):
    """Lowercase, no accents, one space: the text the words are found in."""
    import unicodedata
    text = unicodedata.normalize("NFKD", text or "")
    text = "".join(c for c in text if not unicodedata.combining(c))
    return " ".join(text.lower().replace("\u2019", "'").split())


def words_form(text, forms=None):
    """The form for what the person wrote or said («create a folder» ->
    folder, «what's the weather» -> sky), or None. The words of every
    language are data: i18n-data/avatar-words.json, a list of
    [form, pattern], the first match wins."""
    global _WORDS
    if _WORDS is None:
        import re
        try:
            from i18n_data import load
            _WORDS = [(form, re.compile(pattern)) for form, pattern in load("avatar-words")["forms"]]
        except Exception:  # noqa: BLE001 - no words: she shows the usual forms
            _WORDS = []
    text = _normal(text)
    if not text:
        return None
    for form, pattern in _WORDS:
        if (forms is None or form in forms) and pattern.search(text):
            return form
    return None


# ---------------------------------------------------------------- body ----
FLAT = frozenset({"scope", "waves"})   # instruments across the view: no sway, no turn
K0 = 2.35 * 1.55 / 4.2                  # the projection of a point at depth 0
EDGE = 0.05                             # the light fades over this share of the view at its edges
GLOW_PAD = 16                           # buffer pixels the glow reaches beyond a particle
TRAIL_SECONDS = 0.45                    # how long a trail can still be seen


def _upsample4(a):
    """(h, w, 3) -> (4h, 4w, 3), bilinear with the pixel centers kept (the
    glow is computed at a quarter): strided writes, no gather."""
    h, w, c = a.shape

    def up(src, axis):
        n = src.shape[axis]
        pad = [(0, 0)] * 3
        pad[axis] = (1, 1)
        e = np.pad(src, pad, mode="edge")
        sl = [slice(None)] * 3

        def take(start):
            sl[axis] = slice(start, start + n)
            return e[tuple(sl)]
        prev, here, nxt = take(0), take(1), take(2)
        shape = list(src.shape)
        shape[axis] = 4 * n
        out = np.empty(shape, np.float32)
        for k, (wa, wb, other) in enumerate(((0.375, 0.625, prev), (0.125, 0.875, prev),
                                             (0.125, 0.875, nxt), (0.375, 0.625, nxt))):
            sl[axis] = slice(k, None, 4)
            np.multiply(other, np.float32(wa), out=out[tuple(sl)])
            out[tuple(sl)] += here * np.float32(wb)
        return out
    return up(up(a, 1), 0)


def _quarter(a):
    """(h, w, 3) -> (h/4, w/4, 3): the mean of each 4 x 4 block."""
    rows = a[0::4] + a[1::4]
    rows += a[2::4]
    rows += a[3::4]
    out = rows[:, 0::4] + rows[:, 1::4]
    out += rows[:, 2::4]
    out += rows[:, 3::4]
    out *= np.float32(1 / 16)
    return out


def _channel_max(a):
    """The brightest of the 3 channels of an (h, w, 3) picture, as (h, w, 1).

    Same values as a.max(axis=2, keepdims=True), but numpy reduces a short
    last axis one pixel at a time: two element-wise maximums over the
    channel planes are about 10 times faster (measured 7.4 ms -> 0.6 ms on a
    1152 x 648 picture), and this runs two or three times per frame of the
    face."""
    top = np.maximum(a[..., 0], a[..., 1])
    np.maximum(top, a[..., 2], out=top)
    return top[..., None]


def _per_channel(op, a, g, out):
    """op(a, g) for an (h, w, 3) picture and a gain g that broadcasts over
    the channels ((h, w, 1) or (1, w, 1)), written to `out` (may be `a`).

    Same values as op(a, g, out=out), but broadcasting a gain over the short
    channel axis is slow in numpy; one call per channel plane is about 2.8
    times faster (measured 0.84 ms -> 0.30 ms on a 1120 x 224 region)."""
    g = g[..., 0]
    for c in range(3):
        op(a[..., c], g, out=out[..., c])
    return out


def _toned(a, k):
    """Light that piles up, brought into 0-1 without changing its color:
    the brightest channel follows 1 - e^(-k a) and the others keep their
    ratio to it. Toning each channel on its own would push every dense spot
    towards white: a red accent would look pink."""
    top = _channel_max(a)
    gain = top * np.float32(-k)
    np.exp(gain, out=gain)
    np.subtract(np.float32(1.0), gain, out=gain)
    np.maximum(top, np.float32(1e-6), out=top)
    gain /= top
    return _per_channel(np.multiply, a, gain, np.empty_like(a))     # a * gain, faster


def _fade(n, edge):
    """1 inside, 0 at both ends, smooth over `edge` pixels."""
    d = np.minimum(np.arange(n), np.arange(n)[::-1]).astype(np.float32)
    return _smoothstep(0, max(1.0, edge), d).astype(np.float32)


class Particles:
    """The avatar. picture() gives the window what to show; react(),
    feel(), say(), extend(), quiet(), hear() and typing() tell her what
    happens; busy() tells the window how fast to draw."""

    def __init__(self, path=FORMS, seed=1):
        self.forms = load_forms(path)
        if "logo" not in self.forms:
            raise FileNotFoundError(path)
        n = len(self.forms["logo"])
        self.n = n
        rng = np.random.default_rng(seed)
        self._rng = rng
        self.rnd = rng.random((n, 4), dtype=np.float32)
        self.p = (rng.standard_normal((n, 3)) * 0.7).astype(np.float32)
        self.v = np.zeros((n, 3), np.float32)
        self._half = 1.1                 # half the width of the view, in form units
        self.forms["scope"], self._trace = scope_form(n, self._half)
        self._waves = self.forms.get("waves")
        self._k = (7 + 9 * self.rnd[:, 0]) ** 2 * 0.08                  # spring strength
        self._swirl = 0.8 + 1.2 * self.rnd[:, 1]
        self._push = 0.5 + 1.1 * self.rnd[:, 2]
        self._drag = 3.2 + 2.3 * self.rnd[:, 3]
        self._shine = (0.35 + 0.65 * self.rnd[:, 3]) * np.where(self.rnd[:, 0] > 0.99, 2.2, 1.0)
        self.form = None
        self.to = None
        self.chaos = 1.2
        self.voice = Voice()
        self._shows = []                 # [(form, until)] from react()
        self._topic = None               # (form, until): what was asked (hear())
        self._preview = None             # (form, until): what is being typed (typing())
        self._idle_form = "logo"
        self._idle_i = 0
        self._next_idle = 0.0
        self._active_at = time.monotonic()
        self._mood = None
        self._mood_until = 0.0
        self.happy = 0.0
        self.sad = 0.0
        self.amp = 0.0
        self.energy = 0.0
        self.ripple = 0.0                # a key was pressed: a ring of light goes out
        self._t = None
        self._time = 0.0                 # the simulation's own clock
        self._rot_y = 0.0
        self._sway = 1.0                 # 1: the form sways; 0: an instrument, still
        self._motion = 1.0
        self._palette_key = None
        self._base = None
        self._hot = None
        self._buf = None                 # the light of the view (h, w, 3), with its trails
        self._canvas = None              # (w, h, cx, cy, S) of that buffer, buffer pixels
        self._boxes = []                 # [(time, x0, y0, x1, y1)] where the particles were
        self._region = None              # the part of the buffer last computed
        self._fades = None
        self._color_used = None
        self._still = None               # the last picture, for a frame at the same instant
        self._set_form("logo")

    # ---- what she shows ----
    def _set_form(self, name):
        if name == self.form or name not in self.forms:
            return
        self.form = name
        self.to = self.forms[name]
        self.chaos = 1.0
        self._motion = 1.0

    def react(self, ok=True, mood=None, form=None, now=None):
        """What she just did: shows its form for a moment (a cross when it
        failed, a check mark when it has no form) and takes the mood."""
        now = time.monotonic() if now is None else now
        self._active_at = now
        if mood == "worried":
            mood = "sad"                       # something to look at: cooler and calmer
        if not ok:
            mood = mood or "sad"
        shown = form if ok and form in self.forms else ("yes" if ok else "no")
        self._shows = [(shown, now + SHOW_FOR)]
        if mood in ("happy", "sad"):
            self._mood, self._mood_until = mood, now + MOOD_FOR

    def feel(self, mood, now=None):
        """The mood of her words (no action, no form): happy, sad or calm
        (intelligence/voice_mood.py; calm looks like sad: cooler, quieter)."""
        now = time.monotonic() if now is None else now
        mood = "sad" if mood == "calm" else mood
        if mood in ("happy", "sad"):
            self._active_at = now
            self._mood, self._mood_until = mood, now + MOOD_FOR

    def hear(self, text, now=None):
        """A question, typed or spoken: she takes the form of what it is
        about while she thinks («the weather» -> the sky), and a small burst
        shows she heard it."""
        now = time.monotonic() if now is None else now
        self._active_at = now
        self._preview = None
        form = words_form(text, self.forms)
        self._topic = (form, now + HEAR_FOR) if form else None
        self._shows = []
        self.chaos = max(self.chaos, 0.6)
        self.ripple = max(self.ripple, 0.8)

    def typing(self, text, now=None):
        """The person is typing: a ring of light at every key, and the form
        of what they are writing as soon as it is recognized."""
        now = time.monotonic() if now is None else now
        self._active_at = now
        if text.strip():
            self.ripple = min(1.0, self.ripple + 0.3)
        form = words_form(text, self.forms) if text.strip() else None
        self._preview = (form, now + PREVIEW_FOR) if form else None

    def say(self, text, now=None):
        """She starts reading `text` aloud: the oscilloscope follows it."""
        now = time.monotonic() if now is None else now
        self._active_at = now
        # the voice starts now, with the sound: the form of the action is
        # cut short so the oscilloscope shows the words as they are heard
        self._shows = [(f, min(until, now + SHOW_WHILE_SPEAKING)) for f, until in self._shows]
        self.voice.say(text, now)

    def extend(self, text, now=None):
        """More words of the reply she is reading (streamed replies)."""
        now = time.monotonic() if now is None else now
        if not self.voice.on and not self.voice.text:
            self.say(text, now)
            return
        self._active_at = now
        self.voice.extend(text, now)

    def quiet(self):
        """The voice stopped (or was stopped)."""
        self.voice.stop()

    def touch(self, now=None):
        """Something happened (a question, a click)."""
        self._active_at = time.monotonic() if now is None else now

    def idle_for(self, now=None):
        """Seconds since anything happened (the window slows down after a
        while, it never stops while she is in view)."""
        return (time.monotonic() if now is None else now) - self._active_at

    def _alive(self, item, now):
        return item is not None and item[1] > now and item[0] in self.forms

    def _wanted(self, state, now):
        self._shows = [s for s in self._shows if s[1] > now]
        if self._shows:
            return self._shows[0][0]
        if state == "listening":
            return STATE_FORMS["listening"]
        if state == "processing":
            return self._topic[0] if self._alive(self._topic, now) else STATE_FORMS["processing"]
        if state == "replying" or (self.voice.on and not self.voice.done(now)):
            if self.voice.on:
                return "scope"
            return self._topic[0] if self._alive(self._topic, now) else "logo"
        if self._alive(self._preview, now):
            return self._preview[0]
        return self._idle_form

    # ---- resting ----
    def idle_step(self, now=None):
        """The next resting form: another one, then her symbol again."""
        now = time.monotonic() if now is None else now
        if self._idle_form != "logo":
            self._idle_form = "logo"
        else:
            self._idle_form = IDLE_FORMS[self._idle_i % len(IDLE_FORMS)]
            self._idle_i += 1
        self._next_idle = now + IDLE_EVERY

    # ---- the timer ----
    def busy(self, state, now=None):
        """True while something happens (draw at full speed): any state but
        rest, a form shown or still settling, a key, a mood, the voice."""
        now = time.monotonic() if now is None else now
        if state != "idle" or self._shows or self.voice.on or self._alive(self._preview, now):
            return True
        return self.chaos > 0.04 or self._motion > 0.02 or self.amp > 0.01 or self.ripple > 0.02 \
            or abs(self.happy) > 0.01 or abs(self.sad) > 0.01

    def animated(self, state):
        """She is alive while in view: the caller draws her at a calm pace
        at rest (busy() is False) and stops only when she is hidden."""
        return True

    # ---- simulation ----
    def _wide(self, half):
        """The instruments (oscilloscope, waves) span the width of the view."""
        half = max(1.1, min(8.0, half * 0.94))
        if abs(half - self._half) < 0.02:
            return
        self._half = half
        scope, trace = scope_form(self.n, half)
        self.forms["scope"], self._trace = scope, trace
        if self._waves is not None:
            waves = self._waves.copy()
            span = float(np.abs(waves[:, 0]).max()) or 1.0
            waves[:, 0] *= half / span
            self.forms["waves"] = waves
        if self.form in FLAT:
            self.to = self.forms[self.form]

    def _step(self, dt, state, level, now):
        mood = self._mood if now < self._mood_until else None
        k = min(1.0, dt * 1.2)
        self.happy += ((mood == "happy") - self.happy) * k
        self.sad += ((mood == "sad") - self.sad) * k
        if self.happy < 0.002 and mood != "happy":
            self.happy = 0.0
        if self.sad < 0.002 and mood != "sad":
            self.sad = 0.0
        speed = 1 + 0.4 * self.happy - 0.4 * self.sad
        self._time += dt * speed
        t = self._time
        if state == "idle" and not self._shows and not self._alive(self._preview, now):
            if not self._next_idle:
                self._next_idle = now + IDLE_EVERY
            elif now >= self._next_idle:
                self.idle_step(now)
        else:
            # something happens: her symbol first when it is over, the
            # resting forms a while later
            self._idle_form = "logo"
            self._next_idle = now + IDLE_EVERY
        self._set_form(self._wanted(state, now))
        spinning = self.form in SPINNING
        flat = self.form in FLAT
        self._sway += ((0.0 if flat else 1.0) - self._sway) * min(1.0, dt * 3)

        env = self.voice.step(dt, self.happy, self.sad, now)
        if state == "listening":
            target = 0.35 + 0.15 * math.sin(t * 2.6) if level is None else 0.2 + 0.8 * level
        elif state == "replying" or self.voice.on:
            target = env * 0.95
        else:
            target = 0.0
        self.amp += (target - self.amp) * min(1.0, dt * 16)
        if self.amp < 0.003 and target == 0.0:
            self.amp = 0.0
        busy = state != "idle"
        self.energy += ((1.0 if busy else 0.0) - self.energy) * min(1.0, dt * 2)
        if self.energy < 0.003 and not busy:
            self.energy = 0.0
        self.chaos *= (0.05 if self.form == "scope" else 0.5 if spinning else 0.2) ** dt
        self.ripple *= 0.04 ** dt
        if self.ripple < 0.003:
            self.ripple = 0.0

        to = self.to
        if self.form == "waves" or self.form == "scope":
            to = to.copy()
            x = to[:, 0]
            if self.form == "waves":
                edge = 1 - np.abs(x) / (self._half * 1.8)
                to[:, 1] += ((np.sin(x * 6.5 - t * 2.6 + to[:, 2] * 30) * (0.07 + self.amp * 0.16)
                              + np.sin(x * 15 + t * 1.7) * (0.02 + self.amp * 0.05)) * edge)
            else:
                u = np.clip((x + self._half) / (2 * self._half), 0, 1) * (SCOPE_SAMPLES - 1)
                to[self._trace, 1] = np.clip(np.interp(u[self._trace], np.arange(SCOPE_SAMPLES),
                                                       self.voice.wave) * 0.55, -0.62, 0.62)
        p, v = self.p, self.v
        flow = {"neurons": 0.03, "smoke": 0.55, "dust": 0.12, "brain": 0.05}.get(self.form, 0.012)
        flow += 0.04 * self.energy * (1 if spinning else 0.3)
        calm = 1 - 0.35 * self.sad
        acc = (to - p) * (self._k * calm * calm)[:, None]
        acc += curl(p * 1.2 + self.rnd[:, 1:] * 0.15, t) * (flow + self.chaos * self._swirl)[:, None]
        push = self.amp * (0.25 if not spinning and self.form != "waves" else 1.0)
        if self.form == "scope":
            push = 0.0                    # an instrument: the beam moves, the screen does not
        r = None
        if push > 0.001:
            r = np.linalg.norm(p, axis=1)[:, None] + 1e-4
            acc += p / r * (push * self._push * (0.6 + 0.4 * np.sin(t * 9 + self.rnd[:, 3] * 6.28)))[:, None]
        if self.ripple > 0.003 and not flat:
            # a key: a ring that runs out from the middle
            if r is None:
                r = np.linalg.norm(p, axis=1)[:, None] + 1e-4
            acc += p / r * (self.ripple * 1.6 * np.sin(r[:, 0] * 7 - t * 16))[:, None]
        v += acc * dt
        v *= np.exp(-dt * self._drag)[:, None]
        p += v * dt
        if self.form == "scope":
            # the trace follows the signal at once, like a real beam; the
            # grid settles quickly and stays still
            d = np.abs(to - p).max(axis=1)
            near = self._trace & (d < 0.6)
            p[near] += (to[near] - p[near]) * 0.55
            v[near] *= 0.5
            grid = ~self._trace & (d < 0.8)
            p[grid] += (to[grid] - p[grid]) * 0.25
            v[grid] *= 0.6
        self._motion = float(np.abs(v).mean())
        self._rot_y += dt * (0.16 + 0.2 * self.energy) * speed

    def _advance(self, t, state, level):
        """Moves the simulation to time t; returns how much of the light of
        the last frame stays (the trails), or None for the same instant."""
        now = time.monotonic()
        dt = 0.0 if self._t is None else max(0.0, min(0.25, t - self._t))
        self._t = t
        if dt <= 0:
            return None
        steps = max(1, min(4, int(math.ceil(dt / (1 / 30)))))
        for _ in range(steps):
            self._step(dt / steps, state, level, now)
        return math.exp(-dt / (0.07 + 0.03 * self.chaos))

    # ---- picture ----
    def box(self, w, h):
        """The square of her face in a view of w x h (the pyramid's API)."""
        s = min(w, h)
        return (w - s) / 2.0, (h - s) / 2.0, s, s

    def _palette(self, color):
        h, l, s = colorsys.rgb_to_hls(*color)
        # a color without a hue (the White accent, a gray) has hue 0, which
        # is red: it stays white, with only a hint of blue in the deep particles
        gray = s < 0.15
        # Every particle is the accent itself, only darker or brighter: the
        # same mix of red, green and blue. A lighter tint would add white (a
        # red accent turns pink) and a shifted hue would leave the accent
        # (red towards magenta), so neither is used. The mood only nudges it.
        hue = (215 if gray else h * 360) + 12 * self.happy - 12 * self.sad
        sat = (0.06 if gray else s) * (1 + 0.1 * self.happy - 0.35 * self.sad)
        dim = 1 - 0.25 * self.sad
        # the lightness too: two colors with the same hue and saturation
        # (a blue and a paler blue) are not the same palette
        key = (round(hue, 1), round(sat, 2), round(l, 3), round(dim, 2))
        if key != self._palette_key:
            if gray:
                deep, mid, hot = _hsl(hue, sat, 0.32 * dim), _hsl(hue, sat, 0.62 * dim), \
                    _hsl(hue, sat, 0.78)
            else:
                pure = _hsl(hue, sat, l)
                pure /= max(float(pure.max()), 1e-6)       # the accent at full light
                deep, mid, hot = pure * (0.45 * dim), pure * (0.8 * dim), pure
            mix = _smoothstep(0.15, 0.9, self.rnd[:, 2])[:, None]
            self._base = (deep + (mid - deep) * mix).astype(np.float32)
            self._hot = hot
            self._palette_key = key

    def _rotation(self):
        t = self._time
        if self.form in SPINNING:
            ry = self._rot_y
            rx = math.sin(t * 0.21) * 0.16 + 0.25 + (0.75 if self.form == "galaxy" else 0)
        else:
            ry = math.sin(t * 0.33) * 0.16 * self._sway
            rx = math.sin(t * 0.21) * 0.05 * self._sway
        cy, sy, cx, sx = math.cos(ry), math.sin(ry), math.cos(rx), math.sin(rx)
        return np.array([[cy, 0, -sy], [sy * sx, cx, cy * sx], [sy * cx, -sx, cy * cx]], np.float32)

    def _use_canvas(self, canvas):
        """A view of a new size or place: a fresh buffer (primed by the
        caller, so the light never drops for a moment)."""
        w, h, _cx, _cy, S = canvas
        self._canvas = canvas
        self._buf = np.zeros((h, w, 3), np.float32)
        self._boxes = []
        self._region = None
        edge = EDGE * min(w, h)
        self._fades = (_fade(w, edge), _fade(h, edge))
        self._wide((w / 2.0) / (K0 * S / 2.0))

    def _splat(self, keep, now):
        """Adds this frame's particles to the buffer and returns the part
        of the buffer that holds light: (x0, y0, x1, y1), multiples of 4."""
        w, h, cx, cy, S = self._canvas
        buf = self._buf
        r = self.p @ self._rotation()          # the rows are the columns of the studio matrix
        z = r[:, 2] + 4.2
        k = 2.35 * 1.55 / z
        px = cx + r[:, 0] * k * (S * 0.5)
        py = cy - r[:, 1] * k * (S * 0.5)
        x0 = np.floor(px).astype(np.int32)
        y0 = np.floor(py).astype(np.int32)
        ok = (x0 >= 0) & (y0 >= 0) & (x0 < w - 1) & (y0 < h - 1)
        if ok.any():
            self._boxes.append((now, int(x0[ok].min()), int(y0[ok].min()),
                                int(x0[ok].max()) + 2, int(y0[ok].max()) + 2))
        self._boxes = [b for b in self._boxes if now - b[0] <= TRAIL_SECONDS] or self._boxes[-1:]
        if not self._boxes:
            return (0, 0, 0, 0)                # nothing has ever been in view: no light
        bx0 = min(b[1] for b in self._boxes) - GLOW_PAD
        by0 = min(b[2] for b in self._boxes) - GLOW_PAD
        bx1 = max(b[3] for b in self._boxes) + GLOW_PAD
        by1 = max(b[4] for b in self._boxes) + GLOW_PAD
        region = (max(0, bx0 // 4 * 4), max(0, by0 // 4 * 4),
                  min(w, -(-bx1 // 4) * 4), min(h, -(-by1 // 4) * 4))
        rx0, ry0, rx1, ry1 = region
        prev = self._region
        if prev is not None and prev != region:
            # what fell outside: cleared, so it never comes back later
            px0, py0, px1, py1 = prev
            if py0 < ry0:
                buf[py0:min(py1, ry0), px0:px1] = 0
            if py1 > ry1:
                buf[max(py0, ry1):py1, px0:px1] = 0
            my0, my1 = max(py0, ry0), min(py1, ry1)
            if my1 > my0:
                if px0 < rx0:
                    buf[my0:my1, px0:min(px1, rx0)] = 0
                if px1 > rx1:
                    buf[my0:my1, max(px0, rx1):px1] = 0
        self._region = region
        sub = buf[ry0:ry1, rx0:rx1]
        sub *= keep
        rw, rh = rx1 - rx0, ry1 - ry0
        if ok.any() and rw > 0 and rh > 0:
            fx, fy = (px - x0)[ok], (py - y0)[ok]
            idx = (y0[ok] - ry0) * rw + (x0[ok] - rx0)
            heat = np.clip(np.linalg.norm(self.v, axis=1) * 0.55, 0, 1)[ok, None] * 0.85
            col = self._base[ok] + (self._hot - self._base[ok]) * heat
            shine = self._shine * (1 + self.amp * 0.6 + self.ripple * 0.35)
            if self.form == "scope":
                shine = np.where(self._trace, shine, shine * 0.3)      # the grid stays faint
            shine = shine[ok] * (4.2 / z[ok]) ** 2
            wts = np.concatenate([(1 - fx) * (1 - fy), fx * (1 - fy), (1 - fx) * fy, fx * fy]) \
                * np.tile(shine, 4)
            at = np.concatenate([idx, idx + 1, idx + rw, idx + rw + 1]) * 3
            cols = np.tile(col, (4, 1))                   # (4m, 3): the color of each corner
            light = np.bincount(np.concatenate([at, at + 1, at + 2]),
                                np.concatenate([wts * cols[:, 0], wts * cols[:, 1], wts * cols[:, 2]]),
                                minlength=rw * rh * 3)[:rw * rh * 3]
            sub += light.reshape(rh, rw, 3).astype(np.float32)
        return region

    def _render(self, t, state, level, canvas, color):
        """Advances to t and draws the buffer for this view; returns the
        region with light, or None when nothing changed (same instant,
        same view, same color)."""
        keep = self._advance(t, state, level)
        now = time.monotonic()
        fresh = canvas != self._canvas or color != self._color_used
        if keep is None and not fresh:
            return None
        if canvas != self._canvas:
            self._use_canvas(canvas)
        self._palette(color)                       # after the step: the mood moves the colors
        self._color_used = color
        if fresh:
            # a new view or a new accent: the same instant drawn a few times,
            # standing for the trail of the last frames (never a dim frame)
            self._buf[:] = 0
            self._boxes, self._region = [], None
            region = None
            for _ in range(4):
                region = self._splat(0.62, now)
            return region
        return self._splat(keep, now)

    @staticmethod
    def _blur(a):
        """A soft blur: two passes of a 1-4-6-4-1 filter on both axes of an
        (h, w, 3) picture."""
        for _ in range(2):
            for axis in (0, 1):
                pad = [(0, 0)] * 3
                pad[axis] = (2, 2)
                p = np.pad(a, pad, mode="edge")
                s = [slice(None)] * 3
                parts = []
                for o in range(5):
                    s[axis] = slice(o, o + a.shape[axis])
                    parts.append(p[tuple(s)])
                a = (parts[0] + parts[4] + 4 * (parts[1] + parts[3]) + 6 * parts[2]) * (1 / 16)
        return a

    def _tone(self, region):
        """The light of a region as 8-bit RGB rows: the particles, their
        glow, and the soft edges of the view."""
        rx0, ry0, rx1, ry1 = region
        sub = self._buf[ry0:ry1, rx0:rx1]
        # the glow: a quarter of the size, blurred and toned there (it is
        # smooth), then brought back to full size
        light = _upsample4(_toned(self._blur(_quarter(sub)), 2.2))
        light += _toned(sub, 1.15)
        # where glow and particles together pass full light: scaled down as
        # a whole, so the color keeps its hue instead of clipping to white
        top = _channel_max(light)            # see _channel_max: much faster than max(axis=2)
        np.maximum(top, np.float32(1.0), out=top)
        _per_channel(np.divide, light, top, light)       # light /= top, faster
        # the soft edges of the view: only the strips that need them
        fx, fy = self._fades
        w, h = len(fx), len(fy)
        edge = int(math.ceil(EDGE * min(w, h))) + 1
        if ry0 < edge or ry1 > h - edge:
            light *= fy[ry0:ry1, None, None]
        if rx0 < edge or rx1 > w - edge:
            _per_channel(np.multiply, light, fx[None, rx0:rx1, None], light)
        light *= np.float32(255)
        np.clip(light, 0, 255, out=light)
        return light.astype(np.uint8)

    def frame(self, t, state="idle", level=None, size=320, color=(0.23, 0.55, 1.0)):
        """Advance to time t (seconds, any origin) and return the light of a
        square view, (3, size, size) RGB float; pure numpy, for the tests."""
        size = int(size) // 4 * 4
        self._render(t, state, level, (size, size, size / 2.0, size / 2.0, size), color)
        return self._buf.transpose(2, 0, 1)

    def picture(self, t, state, level, w, h, focus=None, scale=1.0, color=(0.23, 0.55, 1.0)):
        """What the window shows, for a view of w x h (logical pixels) where
        her face is the square `focus` = (cx, cy, side): (rgb bytes, width,
        height, (x, y, w, h) where they go in the view), or None when there
        is no light at all. `scale`: device pixels per logical pixel."""
        if w < 8 or h < 8:
            return None
        cx, cy, side = focus if focus else (w / 2.0, h / 2.0, min(w, h))
        side = max(8.0, float(side))
        S = min(360.0, max(96.0, side * max(1.0, scale) * 0.6))   # buffer pixels across her face
        ppx = S / side
        bw = max(8, int(math.ceil(w * ppx / 4.0)) * 4)
        bh = max(8, int(math.ceil(h * ppx / 4.0)) * 4)
        canvas = (bw, bh, round(cx * ppx, 2), round(cy * ppx, 2), round(S, 2))
        region = self._render(t, state, level, canvas, color)
        if region is None:
            return self._still                  # the same instant: the same picture
        self._still = None
        rx0, ry0, rx1, ry1 = region
        if rx1 <= rx0 or ry1 <= ry0:
            return None
        rgb = self._tone(region)
        self._still = (rgb.tobytes(), rx1 - rx0, ry1 - ry0,
                       (rx0 / ppx, ry0 / ppx, (rx1 - rx0) / ppx, (ry1 - ry0) / ppx))
        return self._still

    def draw(self, ctx, w, h, t, color=(0.23, 0.55, 1.0), state="idle", level=None, focus=None):
        """The same picture with Cairo (tests, and windows without the
        texture view): added to what is below, like light."""
        try:
            sx, _sy = ctx.get_target().get_device_scale()
        except (AttributeError, cairo.Error):
            sx = 1.0
        pic = self.picture(t, state, level, w, h, focus, sx, color)
        if pic is None:
            return
        data, pw, ph, (x, y, rw, rh) = pic
        rgb = np.frombuffer(data, np.uint8).reshape(ph, pw, 3)
        out = np.empty((ph, pw, 4), np.uint8)
        out[..., 0], out[..., 1], out[..., 2] = rgb[..., 2], rgb[..., 1], rgb[..., 0]
        out[..., 3] = _channel_max(rgb)[..., 0]   # same as rgb.max(axis=2), faster
        stride = cairo.ImageSurface.format_stride_for_width(cairo.FORMAT_ARGB32, pw)
        if stride != pw * 4:
            return
        surface = cairo.ImageSurface.create_for_data(memoryview(out), cairo.FORMAT_ARGB32, pw, ph, stride)
        ctx.save()
        ctx.translate(x, y)
        ctx.scale(rw / pw, rh / ph)
        ctx.set_operator(cairo.OPERATOR_ADD)
        ctx.set_source_surface(surface, 0, 0)
        ctx.get_source().set_filter(cairo.FILTER_BILINEAR)
        ctx.paint()
        ctx.restore()
