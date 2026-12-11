# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS Intelligence: live captions of what the computer plays (5.0).

Super + C (or Settings › Accessibility) turns them on and off. A small bar at
the bottom of the screen shows, in two lines, the words of what is playing:
a video, a call, a podcast. Everything is recognized on this computer by the
offline recognizer already in the image (Vosk, the Italian and English
models); no audio and no text leave the computer and nothing is written to
disk (the audio goes through a pipe, the words only to the screen).

Three processes, all ended with the captions:
  - the bar (core/captions_ui.py, through usr/libexec/zeta-captions), at
    normal priority, almost always asleep;
  - the listener (`zeta-captions --listen`), started at nice 10: one
    pw-record stream on the monitor of the default output (it follows the
    output when it changes) into the recognizer, behind a level gate. After
    30 s with nothing playing it ends by itself: the recognizer's memory is
    freed and the output may go to sleep;
  - while the listener is not running, `pw-dump --monitor` tells the bar when
    a program starts playing (an event, not a timer); then the listener
    starts again.

Translated captions (an option, off by default): the words are recognized
with the model of the language that is spoken, then each finished sentence is
translated into the system language by the LOCAL chat model (the engine of
registry.py, ZETA CORE or Ollama on this computer), with a short fixed
prompt. The original is shown dimmed until its translation arrives. It costs
a few seconds per sentence (docs/AI.md, "Live captions"), hence off by
default.

This module holds the logic, without GTK and without Vosk: the language and
the model, the commands, the gate, the listener's words, the translation
queue, the watcher's events, the caption lines.
"""
from __future__ import annotations

import array
import json
import os
import shutil
import threading

from i18n_data import load

RATE = 16000
CHUNK = 3200                 # 0.1 s of 16-bit mono audio
IDLE_AFTER = 30.0            # seconds with nothing playing: the listener ends
QUIET = 25                   # average level under which the output is silent (about -62 dBFS)
HANG = 8                     # quiet chunks (0.8 s) that end an utterance
PREROLL = 3                  # chunks kept before the sound starts
NICE = 10                    # the listener's priority
HOLD = 7.0                   # seconds a finished caption stays on screen
EXE = "/usr/libexec/zeta-captions"
CONFIG = os.path.expanduser("~/.config/zeta/captions.json")
DEFAULTS = {"language": "auto", "x": 0.5, "bottom": 96, "translate": False, "target": "auto"}
KEEP_WORDS = 80              # words kept at most while translations are awaited
MERGE_AT_MOST = 4            # sentences waiting together go to the model as one request
TRANSLATE_WAIT = 25.0        # seconds the listener waits for the last translations before it ends
# English names for the model's instruction (small models follow English best)
LANGUAGE_NAMES = {"en": "English", "it": "Italian", "fr": "French", "de": "German", "es": "Spanish",
                  "pt": "Portuguese", "nl": "Dutch", "pl": "Polish", "ru": "Russian",
                  "uk": "Ukrainian", "zh": "Chinese", "ja": "Japanese", "ar": "Arabic",
                  "el": "Greek", "ro": "Romanian", "tr": "Turkish", "sv": "Swedish"}
# One model per language, the same folders as voice.py (the image's models)
MODELS = {"it": ["/usr/share/vosk/model-it"], "en": ["/usr/share/vosk/model-en"]}

# The recording stream. stream.capture.sink: record what the default output
# plays (its monitor); with no target, WirePlumber follows the default output
# when it changes (headphones plugged in). NOT stream.monitor = true: PipeWire
# then resamples with its "peaks" converter (made for level meters) and the
# recognizer got 47% of the words wrong instead of 1.6%
# (.cache/v50/captions-bench). So the bar's microphone indicator shows "ZETA"
# while the captions listen, as it does for every ZETA recording.
STREAM = {"application.name": "ZETA", "application.icon-name": "zeta-ai",
          "application.id": "zeta-captions", "node.name": "zeta-captions",
          "media.name": "zeta-captions", "stream.capture.sink": "true"}


# ------------------------------------------------------------------ settings
def load_config(path: str = CONFIG) -> dict:
    """The saved choices; old or broken files give the defaults."""
    cfg = dict(DEFAULTS)
    try:
        with open(path, encoding="utf-8") as f:
            saved = json.load(f)
    except (OSError, ValueError):
        return cfg
    if not isinstance(saved, dict):
        return cfg
    if saved.get("language") in ("auto",) + tuple(MODELS):
        cfg["language"] = saved["language"]
    cfg["translate"] = saved.get("translate") is True
    if saved.get("target") in ("auto",) + tuple(LANGUAGE_NAMES):
        cfg["target"] = saved["target"]
    try:
        cfg["x"] = min(1.0, max(0.0, float(saved.get("x", cfg["x"]))))
        cfg["bottom"] = int(min(4000, max(0, int(saved.get("bottom", cfg["bottom"])))))
    except (TypeError, ValueError):
        cfg["x"], cfg["bottom"] = DEFAULTS["x"], DEFAULTS["bottom"]
    return cfg


def save_config(cfg: dict, path: str = CONFIG) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({k: cfg.get(k, v) for k, v in DEFAULTS.items()}, f)
    os.replace(tmp, path)


# ------------------------------------------------------------ language, model
def _is_model(d: str) -> bool:
    return os.path.isfile(os.path.join(d, "conf", "model.conf"))


def model_path(lang: str, models: dict | None = None) -> str | None:
    for d in (models or MODELS).get(lang, []):
        if _is_model(d):
            return d
    return None


def available_languages(models: dict | None = None) -> list:
    models = models or MODELS
    return [lang for lang in models if model_path(lang, models)]


def choose_language(choice: str, system: str, available: list) -> str | None:
    """The user's choice when its model is there, else the system language,
    else English, else any model; None when there is no model at all."""
    if choice in available:
        return choice
    if system in available:
        return system
    if "en" in available:
        return "en"
    return available[0] if available else None


def source_language(cfg: dict, system: str, available: list) -> str | None:
    """The language the bar recognizes. With translation on and the language
    left to "auto", the system language would have nothing to translate
    (Italian audio into Italian): then the other model, English first."""
    if cfg.get("translate") and cfg.get("language") not in available:
        target = cfg.get("target") if cfg.get("target") not in (None, "", "auto") else system
        others = [lang for lang in available if lang != target]
        if others:
            return "en" if "en" in others else others[0]
    return choose_language(cfg.get("language"), system, available)


def translation_target(cfg: dict, source: str, system: str) -> str | None:
    """The language the captions are translated into, or None: translation
    off, no name for the language, or the audio already in that language."""
    if not cfg.get("translate"):
        return None
    target = cfg.get("target") if cfg.get("target") not in (None, "", "auto") else system
    if target not in LANGUAGE_NAMES or target == source:
        return None
    return target


def next_language(current: str, available: list) -> str:
    """The language the bar's language button switches to."""
    if not available:
        return current
    if current not in available:
        return available[0]
    return available[(available.index(current) + 1) % len(available)]


# ------------------------------------------------------------------ commands
def recorder_command() -> list | None:
    """pw-record: what the computer plays, raw 16 kHz mono, to stdout."""
    if not shutil.which("pw-record"):
        return None
    props = "{ %s }" % " ".join('%s = "%s"' % kv for kv in STREAM.items())
    return ["pw-record", "--raw", "--rate=%d" % RATE, "--channels=1", "--format=s16", "-P", props, "-"]


def listener_command(lang: str, exe: str = EXE, translate: str | None = None) -> list:
    """The listener, at nice 10 from its first instruction; with `translate`,
    its finished sentences are also translated into that language."""
    return (["nice", "-n", str(NICE), exe, "--listen", "--language", lang]
            + (["--translate", translate] if translate else []))


def watcher_command() -> list | None:
    """Prints a JSON batch each time PipeWire's objects change (nothing while
    nothing changes): how the bar knows that a program started playing."""
    if not shutil.which("pw-dump"):
        return None
    return ["pw-dump", "--monitor", "--no-colors"]


# ---------------------------------------------------------------------- gate
def level(data: bytes) -> int:
    """Average absolute level of 16-bit audio (0 = silence)."""
    samples = array.array("h")
    samples.frombytes(data[: len(data) // 2 * 2])
    if not samples:
        return 0
    return sum(map(abs, samples)) // len(samples)


class Gate:
    """Gives the recognizer only the audio around sound. The monitor of an
    output is digital silence when nothing plays, so a fixed low threshold
    is enough (no noise floor to follow, as a microphone needs).

    push(chunk) -> (chunks for the recognizer, True when the sound just
    ended: time to ask for the final words). `silent` counts the seconds
    since the last sound (idle() says when the listener may end)."""

    def __init__(self, quiet: int = QUIET, hang: int = HANG, preroll: int = PREROLL,
                 chunk_seconds: float = CHUNK / 2 / RATE):
        self.quiet, self.hang, self.preroll = quiet, hang, preroll
        self.step = chunk_seconds
        self.open = False
        self.calm = 0
        self.silent = 0.0
        self._before = []

    def push(self, chunk: bytes):
        loud = level(chunk) > self.quiet
        self.silent = 0.0 if loud else self.silent + self.step
        if self.open:
            self.calm = 0 if loud else self.calm + 1
            if self.calm >= self.hang:
                self.open = False
                return [chunk], True
            return [chunk], False
        if loud:
            self.open, self.calm = True, 0
            out, self._before = self._before + [chunk], []
            return out, False
        self._before = (self._before + [chunk])[-self.preroll:]
        return [], False

    def idle(self, after: float = IDLE_AFTER) -> bool:
        return self.silent >= after - 1e-9


# ------------------------------------------------------------------ listener
def tidy(text: str, lang: str) -> str:
    """A recognized utterance as it is shown: nothing when it is only noise
    words (what the small models write for music or a cough:
    i18n-data/captions.json), otherwise with a capital first letter."""
    words = (text or "").split()
    noise = set(load("captions").get("noise_words", {}).get(lang, []))
    if not words or all(w in noise for w in words):
        return ""
    s = " ".join(words)
    return s[:1].upper() + s[1:]


class Listener:
    """The gate and the recognizer together. feed(chunk) returns the events
    for the bar: {"partial": text} while a sentence is being said (only when
    it changed), {"final": text, "id": n} when it ended. `recognizer` is a
    vosk.KaldiRecognizer-like object (the tests give a fake)."""

    def __init__(self, recognizer, lang: str, gate: Gate | None = None):
        self.rec = recognizer
        self.lang = lang
        self.gate = gate or Gate()
        self.partial = ""
        self.count = 0              # sentence ids, for their translations

    def _final(self, raw: str) -> list:
        try:
            text = json.loads(raw).get("text", "")
        except (ValueError, AttributeError):
            text = ""
        self.partial = ""
        text = tidy(text, self.lang)
        if not text:
            return []
        self.count += 1
        return [{"final": text, "id": self.count}]

    def feed(self, chunk: bytes) -> list:
        pieces, ended = self.gate.push(chunk)
        events = []
        for c in pieces:
            if self.rec.AcceptWaveform(c):
                events += self._final(self.rec.Result())
            else:
                try:
                    p = json.loads(self.rec.PartialResult()).get("partial", "")
                except (ValueError, AttributeError):
                    p = ""
                p = tidy(p, self.lang)
                if p != self.partial:
                    self.partial = p
                    events.append({"partial": p})
        if ended:
            events += self._final(self.rec.FinalResult())
        return events

    def idle(self) -> bool:
        return self.gate.idle()


def event_line(event: dict) -> str:
    """One line of the listener's output (JSON, one event per line)."""
    return json.dumps(event, ensure_ascii=False) + "\n"


def parse_event(line) -> dict:
    if isinstance(line, bytes):
        line = line.decode("utf-8", "replace")
    try:
        e = json.loads(line)
    except ValueError:
        return {}
    return e if isinstance(e, dict) else {}


# --------------------------------------------------------------- translation
def translation_system(source: str, target: str) -> str:
    """The fixed instruction of the local model: translate, nothing else."""
    return ("You translate live subtitles from %s into %s. Reply with the translation only: "
            "no notes, no quotes, no explanations. If a word was misheard, translate the "
            "most likely meaning." % (LANGUAGE_NAMES.get(source, source), LANGUAGE_NAMES.get(target, target)))


def answer_tokens(text: str) -> int:
    """Room for the translation of `text` (a few tokens per word), bounded."""
    return min(256, 24 + 3 * len((text or "").split()))


class Translator:
    """The sentences waiting for their translation, translated one request at
    a time in a thread (the recognizer never waits for the model). Sentences
    that wait together are sent as one request (at most MERGE_AT_MOST), so a
    slow model falls behind by one request, not by a growing queue.

    translate(text) -> translation is given (tests give a fake; the listener
    gives the local model). emit(event) gets {"translation": text, "ids": [...]}
    or, when the model fails, {"untranslated": [...], "error": text}: from then
    on every sentence is passed back untranslated at once (no retry storm)."""

    def __init__(self, translate, emit, merge: int = MERGE_AT_MOST):
        self.translate, self.emit, self.merge = translate, emit, merge
        self.pending = []
        self.failed = False
        self.closed = False
        self.cond = threading.Condition()
        self.thread = None

    def put(self, seg, text: str) -> None:
        if self.failed:
            self.emit({"untranslated": [seg]})
            return
        with self.cond:
            self.pending.append((seg, text))
            self.cond.notify()

    def step(self) -> bool:
        """Translate what waits now (one request). False when nothing waited."""
        with self.cond:
            batch, self.pending = self.pending[:self.merge], self.pending[self.merge:]
        if not batch:
            return False
        ids = [seg for seg, _t in batch]
        text = " ".join(t for _s, t in batch)
        if self.failed:
            self.emit({"untranslated": ids})
            return True
        try:
            out = " ".join((self.translate(text) or "").split())
        except Exception as e:  # noqa: BLE001 - the captions go on untranslated
            self.failed = True
            self.emit({"untranslated": ids, "error": str(e)[:300]})
            return True
        if out:
            self.emit({"translation": out, "ids": ids})
        else:
            self.emit({"untranslated": ids})
        return True

    def _run(self):
        while True:
            with self.cond:
                while not self.pending and not self.closed:
                    self.cond.wait()
                if not self.pending and self.closed:
                    return
            self.step()

    def start(self) -> "Translator":
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()
        return self

    def close(self, wait: float = TRANSLATE_WAIT) -> None:
        """No more sentences: the ones waiting are still translated, for at
        most `wait` seconds."""
        with self.cond:
            self.closed = True
            self.cond.notify()
        if self.thread is not None:
            self.thread.join(wait)


# ------------------------------------------------------------------- watcher
class Batches:
    """Splits what `pw-dump --monitor` prints into its JSON batches (one
    array of changed objects each); feed() takes any piece of the stream."""

    def __init__(self):
        self.text = ""
        self._dec = json.JSONDecoder()

    def feed(self, data) -> list:
        if isinstance(data, bytes):
            data = data.decode("utf-8", "replace")
        self.text += data
        out = []
        while True:
            s = self.text.lstrip()
            if not s:
                self.text = ""
                return out
            try:
                obj, end = self._dec.raw_decode(s)
            except ValueError:
                self.text = s
                return out              # a batch still arriving
            self.text = s[end:]
            if isinstance(obj, list):
                out.append(obj)


class Playback:
    """Follows the state of the playback streams across the watcher's
    batches. update(batch) returns True when a program starts playing: a
    playback stream becomes "running" (new, or after being paused). The
    first batch only records the states (streams already running then were
    silent when the listener ended; counting them would start it again and
    again for a program that keeps a silent stream open)."""

    CLASS = "Stream/Output/Audio"

    def __init__(self):
        self.state = {}
        self.first = True

    def update(self, batch) -> bool:
        started = False
        for o in batch or []:
            if not isinstance(o, dict) or o.get("type", "PipeWire:Interface:Node") != "PipeWire:Interface:Node":
                continue
            oid = o.get("id")
            info = o.get("info")
            if info is None:
                self.state.pop(oid, None)          # removed
                continue
            cls = (info.get("props") or {}).get("media.class")
            if cls is not None and cls != self.CLASS:
                self.state.pop(oid, None)
                continue
            if cls is None and oid not in self.state:
                continue                           # not a playback stream we know
            now = info.get("state")
            if now is None:
                continue
            before = self.state.get(oid)
            self.state[oid] = now
            if now == "running" and before != "running" and not self.first:
                started = True
        self.first = False
        return started


# ------------------------------------------------------------------ captions
def wrap_items(items: list, width: float, measure=len, word=lambda x: x) -> list:
    """Items (words, or (word, ...) records with `word` giving the word) into
    lines no wider than `width` (measured by `measure` on the line's text).
    A word wider than a line gets a line of its own."""
    lines, line, text = [], [], ""
    for it in items:
        w = word(it)
        candidate = (text + " " + w) if line else w
        if line and measure(candidate) > width:
            lines.append(line)
            line, text = [it], w
        else:
            line.append(it)
            text = candidate
    if line:
        lines.append(line)
    return lines


def wrap(words: list, width: float, measure=len) -> list:
    """Words into lines (strings) no wider than `width` (measured by
    `measure`: characters by default, pixels in the bar)."""
    return [" ".join(line) for line in wrap_items(words, width, measure)]


class Captions:
    """What the bar shows: the last `rows` lines of the recent words, the
    words still being said at the end. A finished sentence may wait for its
    translation ("pending": shown dimmed); translated() puts the translation
    in its place. Finished words are kept only as long as they can still be
    on screen, or are still waiting for a translation (at most KEEP_WORDS).
    clear_after(now) empties it when nothing new came for HOLD seconds."""

    def __init__(self, width: float, measure=len, rows: int = 2, hold: float = HOLD):
        self.width, self.measure, self.rows, self.hold = width, measure, rows, hold
        self.done = []                # [word, sentence id, pending]
        self.partial = []
        self.partial_pending = False
        self.changed_at = None

    def _touch(self, now):
        self.changed_at = now

    def final(self, text: str, now: float = 0.0, seg=None, pending: bool = False) -> None:
        self.done += [[w, seg, pending] for w in text.split()]
        self.partial = []
        self._trim()
        self._touch(now)

    def partial_text(self, text: str, now: float = 0.0, pending: bool = False) -> None:
        words = text.split()
        if words != self.partial:
            self.partial = words
            self.partial_pending = pending
            self._touch(now)

    def translated(self, segs, text: str, now: float = 0.0) -> bool:
        """The translation of the sentences `segs` replaces them (where the
        first of them is). False when they are no longer kept."""
        segs = set(segs)
        at = next((i for i, w in enumerate(self.done) if w[1] in segs), None)
        if at is None:
            return False
        new = [[w, None, False] for w in text.split()]
        before = [w for w in self.done[:at] if w[1] not in segs]
        after = [w for w in self.done[at:] if w[1] not in segs]
        self.done = before + new + after
        self._trim()
        self._touch(now)
        return True

    def untranslated(self, segs, now: float = 0.0) -> None:
        """No translation will come for `segs`: shown as they are."""
        for w in self.done:
            if w[1] in segs:
                w[2] = False
        self._touch(now)

    def _trim(self):
        lines = wrap_items(self.done, self.width, self.measure, word=lambda w: w[0])
        keep = sum(len(line) for line in lines[-self.rows:])
        first_pending = next((i for i, w in enumerate(self.done) if w[2]), None)
        if first_pending is not None:
            keep = max(keep, len(self.done) - first_pending)
        keep = min(keep, max(KEEP_WORDS, sum(len(line) for line in lines[-self.rows:])))
        self.done = self.done[len(self.done) - keep:] if keep else []

    def _items(self):
        return ([(w[0], w[2]) for w in self.done]
                + [(w, self.partial_pending) for w in self.partial])

    def lines(self) -> list:
        """At most `rows` lines (strings); the newest line last."""
        return [" ".join(w for w, _p in line) for line in self.runs_lines()]

    def runs_lines(self) -> list:
        """The same lines as lists of (word, pending)."""
        return wrap_items(self._items(), self.width, self.measure, word=lambda w: w[0])[-self.rows:]

    def runs(self) -> list:
        """Each line as [(text, pending)] runs: what the bar draws, the
        pending runs dimmed."""
        out = []
        for line in self.runs_lines():
            line_runs = []
            for w, p in line:
                if line_runs and line_runs[-1][1] == p:
                    line_runs[-1] = (line_runs[-1][0] + " " + w, p)
                else:
                    line_runs.append(((" " if line_runs else "") + w, p))
            out.append(line_runs)
        return out

    def waiting(self) -> bool:
        return any(w[2] for w in self.done)

    def resize(self, width: float, measure=None) -> None:
        self.width = width
        if measure is not None:
            self.measure = measure

    def clear(self) -> None:
        self.done, self.partial, self.changed_at = [], [], None

    def clear_after(self, now: float) -> bool:
        """Empty when nothing changed for `hold` seconds (and nothing is
        being said or translated; a translation is waited for four times as
        long). True when it was emptied now."""
        if self.changed_at is None or self.partial:
            return False
        limit = self.hold * (4 if self.waiting() else 1)
        if now - self.changed_at < limit:
            return False
        self.clear()
        return True
