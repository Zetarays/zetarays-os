# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA's body: a cloud of light that takes shapes (numpy + Cairo, no GPU).

4096 particles are pulled by springs towards the points of a form and
pushed around by a smooth flow, so going from one form to the next is a
short storm that settles. The forms are made in the avatar studio and
stored in /usr/share/zeta/avatar/forms.npz (tools/pack-avatar-forms.py).
The picture is computed on the CPU at a small size, with trails and a glow,
and Cairo scales it up: it looks the same with or without graphics
acceleration, in a virtual machine too.

What she shows:
    idle        her symbol; while the window is in view it turns now and
                then into another form and back (next_wake(): one wake
                every few seconds, nothing in between, nothing after a
                few quiet minutes)
    listening   waves that follow the microphone
    processing  a brain that turns
    replying    the form of what she did (react()), then an oscilloscope
                whose trace is her voice, letter by letter (say())

Mood (react()): happy warms the color and quickens the motion, sad cools
and slows it, for a few seconds.

At rest it costs nothing: animated() is False once the particles have
settled, and the caller stops its timer.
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
IDLE_FOR = 300.0          # resting forms stop this long after the last activity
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


def scope_form(n):
    """The oscilloscope: most particles on the trace, one in six on a dotted
    grid behind it (7 horizontal and 11 vertical lines). Returns (points,
    mask of the trace particles)."""
    i = np.arange(n)
    trace = i % 6 != 0
    pts = np.zeros((n, 3), np.float32)
    pts[trace, 0] = np.linspace(-1.1, 1.1, int(trace.sum()))
    grid = np.flatnonzero(~trace)
    lines = [("h", y) for y in np.linspace(-0.6, 0.6, 7)] + [("v", x) for x in np.linspace(-1.1, 1.1, 11)]
    per = len(grid) // len(lines)
    for k, j in enumerate(grid):
        kind, at = lines[min(k // max(1, per), len(lines) - 1)]
        u = (k % max(1, per)) / max(1, per - 1)
        pts[j] = (-1.1 + 2.2 * u, at, 0) if kind == "h" else (at, -0.6 + 1.2 * u, 0)
    return pts, trace


# ---------------------------------------------------------------- body ----
class Particles:
    """The avatar. `box()`, `animated()` and `draw()` have the signatures the
    pyramid had (core/presence.py), so the window only swaps one object for
    the other."""

    def __init__(self, path=FORMS, seed=1):
        self.forms = load_forms(path)
        if "logo" not in self.forms:
            raise FileNotFoundError(path)
        n = len(self.forms["logo"])
        self.n = n
        rng = np.random.default_rng(seed)
        self._rng = rng
        self.rnd = rng.random((n, 4), dtype=np.float32)
        self.p = (rng.standard_normal((n, 3)) * 1.2).astype(np.float32)
        self.v = np.zeros((n, 3), np.float32)
        self.forms["scope"], self._trace = scope_form(n)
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
        self._t = None
        self._time = 0.0                 # the simulation's own clock
        self._rot_y = 0.0
        self._motion = 1.0
        self._palette_key = None
        self._base = None
        self._hot = None
        self._buf = None                 # the picture, kept for still frames
        self._color_used = None          # the color of that picture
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
        """Something happened (a question, a click): the resting forms go
        on for a while longer."""
        self._active_at = time.monotonic() if now is None else now

    def _wanted(self, state, now):
        self._shows = [s for s in self._shows if s[1] > now]
        if self._shows:
            return self._shows[0][0]
        if state in STATE_FORMS:
            return STATE_FORMS[state]
        if state == "replying" or (self.voice.on and not self.voice.done(now)):
            return "scope" if self.voice.on else "logo"
        return self._idle_form

    # ---- resting ----
    def next_wake(self, now=None):
        """Seconds until the next resting form, or None: no more for now
        (the caller wakes this object only while the window is in view)."""
        now = time.monotonic() if now is None else now
        if now - self._active_at > IDLE_FOR:
            if self._idle_form != "logo":
                return 0.0                       # one last change: back to the symbol
            return None
        return max(0.0, self._next_idle - now) if self._next_idle else IDLE_EVERY

    def idle_step(self, now=None):
        """Called by the caller's wake timer: the next resting form."""
        now = time.monotonic() if now is None else now
        if now - self._active_at > IDLE_FOR or self._idle_form != "logo":
            self._idle_form = "logo"
        else:
            self._idle_form = IDLE_FORMS[self._idle_i % len(IDLE_FORMS)]
            self._idle_i += 1
        self._next_idle = now + IDLE_EVERY
        self._set_form(self._idle_form)          # now: animated() turns True, the timer starts

    # ---- the timer ----
    def animated(self, state):
        """True while a timer is needed: any state but rest, a form still
        settling, a mood or a voice still fading."""
        if state != "idle" or self._shows or self.voice.on:
            return True
        return self.chaos > 0.04 or self._motion > 0.02 or self.amp > 0.01 \
            or abs(self.happy) > 0.01 or abs(self.sad) > 0.01

    # ---- simulation ----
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
        self._set_form(self._wanted(state, now))
        spinning = self.form in SPINNING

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

        to = self.to
        if self.form == "waves" or self.form == "scope":
            to = to.copy()
            x = to[:, 0]
            if self.form == "waves":
                to[:, 1] += ((np.sin(x * 6.5 - t * 2.6 + to[:, 2] * 30) * (0.07 + self.amp * 0.16)
                              + np.sin(x * 15 + t * 1.7) * (0.02 + self.amp * 0.05)) * (1 - np.abs(x) * 0.55))
            else:
                u = np.clip((x + 1.1) / 2.2, 0, 1) * (SCOPE_SAMPLES - 1)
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
        if push > 0.001:
            r = np.linalg.norm(p, axis=1)[:, None] + 1e-4
            acc += p / r * (push * self._push * (0.6 + 0.4 * np.sin(t * 9 + self.rnd[:, 3] * 6.28)))[:, None]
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

    # ---- picture ----
    def box(self, w, h):
        s = min(w, h)
        return (w - s) / 2.0, (h - s) / 2.0, s, s

    def _palette(self, color):
        h, _l, s = colorsys.rgb_to_hls(*color)
        # a color without a hue (the White accent, a gray) has hue 0, which
        # is red: it stays silver, only a hint of blue in the deep particles
        gray = s < 0.15
        hue = (215 if gray else h * 360) + 50 * self.happy - 45 * self.sad
        sat = (0.12 if gray else 0.85) + 0.1 * self.happy - (0.08 if gray else 0.45) * self.sad
        dim = 1 - 0.25 * self.sad
        key = (round(hue, 1), round(sat, 2), round(dim, 2))
        if key != self._palette_key:
            deep, mid = _hsl(hue - 12, sat, 0.32 * dim), _hsl(hue + 8, sat, 0.62 * dim)
            alt = _hsl(hue + 55, sat, 0.6 * dim)
            mix = _smoothstep(0.15, 0.9, self.rnd[:, 2])[:, None]
            base = deep + (mid - deep) * mix
            altm = (self.rnd[:, 1] > 0.9)[:, None] * 0.8
            self._base = (base + (alt - base) * altm).astype(np.float32)
            self._hot = _hsl(hue + 20, 0.15 if gray else 0.6, 0.78)
            self._palette_key = key

    def _rotation(self):
        t = self._time
        if self.form in SPINNING:
            ry = self._rot_y
            rx = math.sin(t * 0.21) * 0.16 + 0.25 + (0.75 if self.form == "galaxy" else 0)
        else:
            ry = math.sin(t * 0.33) * 0.16
            rx = math.sin(t * 0.21) * 0.05
        cy, sy, cx, sx = math.cos(ry), math.sin(ry), math.cos(rx), math.sin(rx)
        return np.array([[cy, 0, -sy], [sy * sx, cx, cy * sx], [sy * cx, -sx, cy * cx]], np.float32)

    def _render(self, size, keep):
        """Adds this frame's particles to the picture (size x size, RGB
        float) and returns it."""
        buf = self._buf
        if buf is None:
            buf = self._buf = np.zeros((3, size, size), np.float32)
            keep = 0.0
        elif buf.shape[1] != size:
            # a new size (the window was resized, ZETA mode): the trail is
            # carried over, scaled, so the light does not drop for a moment
            at = (np.arange(size) * buf.shape[1] // size).astype(np.intp)
            buf = self._buf = np.ascontiguousarray(buf[:, at][:, :, at])
        buf *= keep
        r = self.p @ self._rotation()          # the rows are the columns of the studio matrix
        z = r[:, 2] + 4.2
        k = 2.35 * 1.55 / z
        px = (r[:, 0] * k + 1) * 0.5 * size
        py = (1 - r[:, 1] * k) * 0.5 * size
        x0 = np.floor(px).astype(np.int32)
        y0 = np.floor(py).astype(np.int32)
        ok = (x0 >= 0) & (y0 >= 0) & (x0 < size - 1) & (y0 < size - 1)
        fx, fy = (px - x0)[ok], (py - y0)[ok]
        idx = (y0 * size + x0)[ok]
        heat = np.clip(np.linalg.norm(self.v, axis=1) * 0.55, 0, 1)[ok, None] * 0.85
        col = self._base[ok] + (self._hot - self._base[ok]) * heat
        shine = self._shine * (1 + self.amp * 0.6)
        if self.form == "scope":
            shine = np.where(self._trace, shine, shine * 0.3)      # the grid stays faint
        shine = shine[ok] * (4.2 / z[ok]) ** 2
        w = np.concatenate([(1 - fx) * (1 - fy), fx * (1 - fy), (1 - fx) * fy, fx * fy]) \
            * np.tile(shine, 4)
        at = np.concatenate([idx, idx + 1, idx + size, idx + size + 1])
        flat = buf.reshape(3, -1)
        for c in range(3):
            flat[c] += np.bincount(at, w * np.tile(col[:, c], 4), minlength=size * size).astype(np.float32)
        return buf

    @staticmethod
    def _blur(a):
        """A soft blur: two passes of a 1-4-6-4-1 filter on both axes."""
        for _ in range(2):
            for axis in (1, 2):
                p = np.pad(a, [(0, 0)] + [(2, 2) if ax == axis else (0, 0) for ax in (1, 2)], mode="edge")
                s = [slice(None)] * 3
                parts = []
                for o in range(5):
                    s[axis] = slice(o, o + a.shape[axis])
                    parts.append(p[tuple(s)])
                a = (parts[0] + parts[4] + 4 * (parts[1] + parts[3]) + 6 * parts[2]) / 16
        return a

    @staticmethod
    def _surface(rgb, gain):
        """RGB float -> a Cairo surface (premultiplied BGRA)."""
        _c, h, w = rgb.shape
        out = np.empty((h, w, 4), np.uint8)
        light = 1 - np.exp(-rgb * gain)
        out[..., 0] = light[2] * 255
        out[..., 1] = light[1] * 255
        out[..., 2] = light[0] * 255
        out[..., 3] = out[..., :3].max(axis=2)
        stride = cairo.ImageSurface.format_stride_for_width(cairo.FORMAT_ARGB32, w)
        if stride != w * 4:
            return None
        return cairo.ImageSurface.create_for_data(memoryview(out), cairo.FORMAT_ARGB32, w, h, stride), out

    def frame(self, t, state="idle", level=None, size=320, color=(0.23, 0.55, 1.0)):
        """Advance to time t (seconds, any origin) and return the picture,
        size x size RGB float; pure numpy, for tests and for draw()."""
        now = time.monotonic()
        dt = 0.0 if self._t is None else max(0.0, min(0.25, t - self._t))
        self._t = t
        keep = 1.0
        if dt > 0:
            steps = max(1, min(4, int(math.ceil(dt / (1 / 30)))))
            for _ in range(steps):
                self._step(dt / steps, state, level, now)
            keep = math.exp(-dt / (0.07 + 0.03 * self.chaos))
        elif self._buf is not None:
            if self._buf.shape[1] != size:
                # the same instant at a new size (a resize at rest): the
                # picture is only scaled, never dimmed or drawn twice
                at = (np.arange(size) * self._buf.shape[1] // size).astype(np.intp)
                self._buf = np.ascontiguousarray(self._buf[:, at][:, :, at])
            if color == self._color_used:
                return self._buf                   # the same instant: the same picture
            # a new accent while she rests (no motion, one still frame): the
            # same instant in the new color, as bright as the moving picture
            # (a few passes stand for the trail of the last frames)
            self._palette(color)
            self._color_used = color
            self._buf = None
            for _ in range(4):
                picture = self._render(size, 0.62)
            return picture
        self._palette(color)                       # after the step: the mood moves the colors
        self._color_used = color
        return self._render(size, keep if dt > 0 else 0.0)

    def draw(self, ctx, w, h, t, color=(0.23, 0.55, 1.0), state="idle", level=None):
        x, y, side, _ = self.box(w, h)
        try:
            sx, _sy = ctx.get_target().get_device_scale()
        except (AttributeError, cairo.Error):
            sx = 1.0
        # the picture is computed small and scaled up: the glow hides it
        size = int(min(360, max(96, side * sx * 0.6))) // 8 * 8
        if size < 96:
            return
        rgb = self.frame(t, state, level, size, color)
        small = rgb.reshape(3, size // 4, 4, size // 4, 4).mean(axis=(2, 4))
        glow = self._blur(small)
        made = self._surface(rgb, 1.15)
        halo = self._surface(glow, 2.2)
        if made is None or halo is None:
            return
        ctx.save()
        ctx.translate(x, y)
        ctx.rectangle(0, 0, side, side)
        ctx.clip()
        ctx.set_operator(cairo.OPERATOR_ADD)
        for (surface, _keep), n in ((halo, size // 4), (made, size)):
            ctx.save()
            ctx.scale(side / n, side / n)
            ctx.set_source_surface(surface, 0, 0)
            ctx.get_source().set_filter(cairo.FILTER_BILINEAR)
            ctx.paint()
            ctx.restore()
        ctx.restore()
