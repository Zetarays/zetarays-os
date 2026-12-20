# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS Intelligence — offline text-to-speech.

Natural voices, computed on the computer: Sara (Kokoro) for Italian, with
Nicola (Kokoro), the four Italian voices of Kitten (5.0), Serena and Paola
(Piper) as alternatives; Heart (Kokoro) and Lessac (Piper) for English.
Other languages use espeak-ng, which covers them all but sounds synthetic.
Kokoro and Kitten are read by the same helper, /usr/libexec/zeta-kokoro
(--engine kitten), with the same protocol.

Reads ZETA's answers aloud, on by default since 2.5. Everything is local: no
text leaves the computer. If neither Piper nor espeak-ng is usable,
`available()` is false and ZETA hides the button instead of pretending it
works.

Two ways in: say(text) reads a finished text (previews, "read again");
Stream reads a reply while the model is still writing it, sentence by
sentence, so the voice starts with the first sentence. One reading at a
time: a new one stops the previous one (stop(), pause(), resume()).

A voice conversation (conversation.py) uses a Session: the synthesizer is
started once and stays loaded until the conversation ends, its replies
start with their first few words instead of the first whole sentence, and
it runs at a better priority than the language model, so the voice does not
wait for the processor while the model is still writing.

Before synthesis the reply goes through speech_text.normalize(): Markdown,
URLs and emoji are removed, numbers, times, dates and units become words.
speech_text and voice_mood are imported with the first reply read aloud:
ZETA's window starts without them.
Settings › AI › Voice chooses the voice and the speaking speed; the choice is
stored in ~/.config/zeta/speech.json.
"""
from __future__ import annotations

import fcntl
import json
import os
import re
import shutil
import signal
import struct
import subprocess
import threading

from i18n import language, tr
from i18n_data import load



# The voice uses the same language the microphone listens in: getting an
# answer in Italian after speaking English is disorienting, and vice versa.
# The decision lives in a single place, voice.chosen_language(), which follows
# the system language (i18n.language()) unless the user chose otherwise.
# espeak-ng (with espeak-ng-data) has a voice for every ZETA language.
def _voice() -> str:
    try:
        from . import voice
        return voice.chosen_language()
    except Exception:  # noqa: BLE001 - the voice must never bring ZETA down
        return language()


VOICE = "en"   # fallback, if the language cannot be determined
SPEED = "165"        # espeak-ng words per minute: clear, not rushed
PITCH = "42"

_lock = threading.Lock()
_proc: "_Reading | None" = None
# Bumped by every stop(): say() keeps the value its own stop() gave it and
# claims its reading only if no stop() came after (M7). Else a Stop pressed,
# or a newer say(), while the synthesizer was starting was lost: the voice
# began after the user had silenced it.
_generation = 0

PIPER = "/usr/lib/zeta-piper/piper"
KOKORO = "/usr/libexec/zeta-kokoro"
VOICES_DIR = "/usr/share/zeta/voices"
SETTINGS = os.path.expanduser("~/.config/zeta/speech.json")

# The default natural voice of each language (files in VOICES_DIR). The
# choice is backed by tools/voice-bench (intelligibility measured with a
# speech recognizer, speed, size, license).
# A Kokoro voice is a small description file, <name>.onnx.json with
# "engine": "kokoro" (the model is shared, in VOICES_DIR/kokoro).
# 3.5: Heart (Kokoro, graded A by its authors) is the English default;
# Lessac (Piper) stays as the light voice used when memory is short.
VOICES = {"it": "it_IT-sara-kokoro", "en": "en_US-heart-kokoro"}
# Kokoro needs about 400 MB while it reads: with less free memory than this
# the next voice of the language (Piper, about 100 MB) reads instead.
KOKORO_MIN_FREE_MB = 900
# Kitten (5.0): same rule; it needs less memory than Kokoro (docs/AI.md, "Voice")
KITTEN_MIN_FREE_MB = 700
# the engines read by zeta-kokoro (one model loaded, the --serve protocol)
SERVED_ENGINES = ("kokoro", "kitten")
MIN_FREE_MB = {"kokoro": KOKORO_MIN_FREE_MB, "kitten": KITTEN_MIN_FREE_MB}

# Synthesis settings per voice: pace (length_scale, > 1 is slower), the
# variation of the voice (noise_scale) and of the rhythm (noise_w), and the
# pause after each sentence in seconds. Tuned with tools/voice-bench.
TUNING = {
    # model default 1.0/0.6/0.4: average WER 4.2% over 5 runs; 1.05/0.4-0.5/0.3
    # was clearer (WER 2.8%) with the same predicted MOS (4.4)
    "it_IT-serena-high": {"length_scale": 1.05, "noise_scale": 0.5, "noise_w": 0.3,
                          "sentence_silence": 0.25},
    "it_IT-serena-medium": {"length_scale": 1.05, "noise_scale": 0.5, "noise_w": 0.3,
                            "sentence_silence": 0.25},
    # model default 1.0/0.8/0.8: WER 5.5-9.2%; tuned: 1.8%
    "it_IT-paola-medium": {"length_scale": 1.05, "noise_scale": 0.5, "noise_w": 0.5,
                           "sentence_silence": 0.25},
    "en_US-lessac-high": {"length_scale": 1.0, "noise_scale": 0.667, "noise_w": 0.8,
                          "sentence_silence": 0.2},
    # Kokoro: the model's own pace; the pause is the one kokoro-onnx uses
    "it_IT-sara-kokoro": {"length_scale": 1.0, "sentence_silence": 0.25},
    "it_IT-nicola-kokoro": {"length_scale": 1.0, "sentence_silence": 0.25},
    "en_US-heart-kokoro": {"length_scale": 1.0, "sentence_silence": 0.2},
    "en_US-michael-kokoro": {"length_scale": 1.0, "sentence_silence": 0.2},
    "en_GB-george-kokoro": {"length_scale": 1.0, "sentence_silence": 0.2},
}
# A voice not listed here uses the "tuning" of its description file (the
# Kitten voices: the model's own pace, 0.2 s after each sentence).


# Speaking speed chosen in Settings: a factor on the voice's length_scale.
SPEEDS = {"slow": 1.15, "normal": 1.0, "fast": 0.87}
# Volume of the voice (Settings › AI › Voice), relative to the system volume
VOLUMES = (25, 50, 75, 100)

# Silence played before the first word. When the sound card wakes up from
# power saving, the first tenths of a second can be lost: the reply would
# start mid-word.
LEAD_IN = 0.25
# A larger pipe between synthesis and playback: Piper is never blocked while
# the previous sentence plays, so the next one is ready in time (no gaps).
PIPE_SIZE = 1 << 20


# --- settings ------------------------------------------------------------
def _settings() -> dict:
    from system import load_json
    return load_json(SETTINGS, {})


def _save_settings(data: dict) -> None:
    from system import save_json
    save_json(SETTINGS, data, indent=1)


def _voice_config(name: str) -> dict:
    try:
        with open(os.path.join(VOICES_DIR, name + ".onnx.json"), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _kokoro_ready() -> bool:
    try:
        from . import kokoro
        return os.access(KOKORO, os.X_OK) and kokoro.available()
    except Exception:  # noqa: BLE001 - the voice must never bring ZETA down
        return False


def _kitten_ready(cfg: dict) -> bool:
    try:
        from . import kitten
        language = str(cfg.get("kitten", {}).get("language", "it"))
        return os.access(KOKORO, os.X_OK) and kitten.available(language)
    except Exception:  # noqa: BLE001 - the voice must never bring ZETA down
        return False


def _engine_ready(cfg: dict) -> bool:
    """The engine of a voice description (Kokoro or Kitten) can run."""
    engine = cfg.get("engine")
    if engine == "kokoro":
        return _kokoro_ready()
    if engine == "kitten":
        return _kitten_ready(cfg)
    return False


def _usable(name: str) -> bool:
    """A Piper voice needs its model; a Kokoro or Kitten voice its engine."""
    if os.path.isfile(os.path.join(VOICES_DIR, name + ".onnx")):
        return True
    return _engine_ready(_voice_config(name))


def installed_voices(lang: str) -> list[str]:
    """Names of the natural voices installed for a language, default first."""
    prefix = (lang or "").split("_")[0] + "_"
    try:
        names = sorted(f[:-10] for f in os.listdir(VOICES_DIR)
                       if f.startswith(prefix) and f.endswith(".onnx.json"))
    except OSError:
        return []
    names = [n for n in names if _usable(n)]
    default = VOICES.get(prefix[:-1])
    return sorted(names, key=lambda n: (n != default, n))


def _tuning(name: str, cfg: dict | None = None) -> dict:
    """Synthesis settings of a voice: TUNING, else its description file."""
    if name in TUNING:
        return TUNING[name]
    tuning = (cfg if cfg is not None else _voice_config(name)).get("tuning", {})
    return tuning if isinstance(tuning, dict) else {}


def voice_label(name: str) -> str:
    """"Serena · high quality" for it_IT-serena-high; English voices also
    say their accent ("George · British · Kokoro"). A description file with
    a "name" gives the name (the Kitten files are named after the voice's
    slot in the model, it_IT-f1-kitten)."""
    parts = name.split("-")
    if len(parts) < 3:
        return name
    given = _voice_config(name).get("name")
    if isinstance(given, str) and given.strip():
        parts[1] = given.strip()
    quality = {"high": tr("high quality"), "medium": tr("medium quality"),
               "low": tr("low quality"), "x_low": tr("low quality"),
               "kokoro": "Kokoro", "kitten": "Kitten"}.get(parts[2], parts[2])
    accent = {"en_US": tr("American"), "en_GB": tr("British")}.get(parts[0])
    return " · ".join([parts[1].capitalize()] + ([accent] if accent else []) + [quality])


def chosen_voice(lang: str) -> str | None:
    """The voice the user chose for the language, else the default, else any."""
    base = (lang or "").split("_")[0]
    installed = installed_voices(base)
    choice = _settings().get("voices", {}).get(base)
    if choice in installed:
        return choice
    return installed[0] if installed else None


def set_voice(lang: str, name: str) -> None:
    data = _settings()
    data.setdefault("voices", {})[(lang or "").split("_")[0]] = name
    _save_settings(data)


def speed() -> str:
    value = _settings().get("speed", "normal")
    return value if value in SPEEDS else "normal"


def set_speed(value: str) -> None:
    if value not in SPEEDS:
        raise ValueError(value)
    data = _settings()
    data["speed"] = value
    _save_settings(data)


def volume() -> int:
    value = _settings().get("volume", 100)
    return value if value in VOLUMES else 100


def set_volume(value: int) -> None:
    if value not in VOLUMES:
        raise ValueError(value)
    data = _settings()
    data["volume"] = value
    _save_settings(data)


# --- availability ----------------------------------------------------------
def _free_mb() -> int:
    try:
        with open("/proc/meminfo") as f:
            for line in f:
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) // 1024
    except (OSError, ValueError, IndexError):
        pass
    return 1 << 20


def _natural_voice(lang: str, name: str | None = None, _skip: tuple = ()):
    """The natural voice that will read, as a dict (name, engine, model, rate,
    config), or None. A Kokoro or Kitten voice gives way to the next voice of
    the language (the default first: Sara) when its engine cannot run or
    memory is short; `_skip` holds the engines already given up."""
    name = name or chosen_voice(lang)
    if not name or not shutil.which("pw-play"):
        return None
    cfg = _voice_config(name)
    rate = int(cfg.get("audio", {}).get("sample_rate", 22050) or 22050)
    engine = cfg.get("engine")
    if engine in SERVED_ENGINES:
        if _engine_ready(cfg) and _free_mb() >= MIN_FREE_MB[engine]:
            return {"name": name, "engine": engine, "rate": rate, "config": cfg}
        skip = _skip + (engine,)
        others = [n for n in installed_voices(lang)
                  if n != name and _voice_config(n).get("engine") not in skip]
        return _natural_voice(lang, others[0], skip) if others else None
    model = os.path.join(VOICES_DIR, name + ".onnx")
    if not os.access(PIPER, os.X_OK) or not os.path.isfile(model):
        return None
    return {"name": name, "engine": "piper", "model": model, "rate": rate, "config": cfg}


def available() -> bool:
    return _natural_voice(_voice()) is not None or shutil.which("espeak-ng") is not None


def why_unavailable() -> str:
    if available():
        return ""
    return tr("Text-to-speech isn't installed. "
              "Install it with “sudo apt install espeak-ng” to let ZETA RAYS speak.")


def _clean(text: str, lang: str = "en") -> str:
    """The words to read aloud: no code, Markdown, symbols; numbers as words."""
    text = (text or "")[:4000]
    if len(text) == 4000:                 # cut at the end of a sentence
        end = max(text.rfind(". "), text.rfind("! "), text.rfind("? "), text.rfind("\n"))
        text = text[:end + 1] if end > 1000 else text
    from .speech_text import normalize
    return normalize(text, lang)


def piper_options(name: str, speed_name: str | None = None) -> list[str]:
    """Command-line options of the Piper binary for a voice at a speed."""
    tuning = TUNING.get(name, {})
    length = tuning.get("length_scale", 1.0) * SPEEDS.get(speed_name or speed(), 1.0)
    options = ["--length_scale", "%.3f" % length]
    for key in ("noise_scale", "noise_w", "sentence_silence"):
        if key in tuning:
            options += ["--" + key, str(tuning[key])]
    return options


# --- reading -------------------------------------------------------------
class _Reading:
    """A reading in progress: synthesis and playback, one process group."""

    def __init__(self, group: int, waited: subprocess.Popen, others=()):
        self.group = group
        self.waited = waited          # done when this process ends (playback)
        self.others = list(others)

    def running(self) -> bool:
        return self.waited.poll() is None

    def signal(self, sig) -> None:
        try:
            os.killpg(self.group, sig)
        except OSError:
            pass

    def kill(self) -> None:
        try:
            os.killpg(self.group, signal.SIGTERM)
        except OSError:
            for p in [self.waited] + self.others:
                try:
                    p.terminate()
                except OSError:
                    pass

    def reap(self) -> None:
        for p in self.others:
            try:
                p.wait(timeout=2)
            except (OSError, subprocess.SubprocessError):
                try:
                    p.kill()
                except OSError:
                    pass


def stop() -> int:
    """Stops the reading in progress (immediately: the whole group is killed).
    Returns the new generation (see _claim)."""
    global _proc, _paused, _generation
    with _lock:
        r, _proc = _proc, None
        _paused = False
        _generation += 1
        ticket = _generation
    if r and r.running():
        r.signal(signal.SIGCONT)          # a stopped process can't act on SIGTERM
        r.kill()
    return ticket


_paused = False


def _claim(reading: _Reading, ticket: int | None = None) -> bool:
    """Make `reading` the voice that speaks. Two voices never talk at once:
    a reading another thread started meanwhile (the conversation and the
    zeta-core readout can both start one, and stop() then start is not one
    step) is stopped here. So a new utterance always interrupts the current
    one, as say() has always meant, and never plays over it; a queue would
    read an old answer after the user has moved on.

    ticket: the generation stop() returned before the reading was started.
    When another stop() came meanwhile (the Stop button, or a newer say()),
    the reading is too late: it is stopped instead of claimed, and False is
    returned. Without a ticket the reading is always claimed."""
    global _proc, _paused
    with _lock:
        late = ticket is not None and ticket != _generation
        if not late:
            old, _proc = _proc, reading
            _paused = False
    if late:
        if reading.running():
            reading.signal(signal.SIGCONT)
            reading.kill()
        return False
    if old is not None and old is not reading and old.running():
        old.signal(signal.SIGCONT)        # a stopped process can't act on SIGTERM
        old.kill()
    return True


def pause() -> bool:
    """Pauses the reading (synthesis and playback are suspended)."""
    global _paused
    with _lock:
        r = _proc
        if r is None or not r.running() or _paused:
            return False
        _paused = True
    r.signal(signal.SIGSTOP)
    return True


def resume() -> bool:
    global _paused
    with _lock:
        r = _proc
        if r is None or not _paused:
            return False
        _paused = False
    r.signal(signal.SIGCONT)
    return True


def paused() -> bool:
    with _lock:
        return _paused and _proc is not None


def speaking() -> bool:
    with _lock:
        return _proc is not None and _proc.running()


def served_voice(cfg: dict) -> tuple[str, str]:
    """(voice, espeak or language) given to zeta-kokoro for a voice description."""
    if cfg.get("engine") == "kitten":
        k = cfg.get("kitten", {})
        return str(k.get("voice", "giulia")), str(k.get("language", "it"))
    k = cfg.get("kokoro", {})
    return str(k.get("voice", "if_sara")), str(k.get("espeak", "it"))


def kokoro_options(name: str, cfg: dict, speed_name: str | None = None) -> list[str]:
    """Command-line options of zeta-kokoro for a voice (Kokoro or Kitten) at a speed."""
    tuning = _tuning(name, cfg)
    length = tuning.get("length_scale", 1.0) * SPEEDS.get(speed_name or speed(), 1.0)
    voice, espeak = served_voice(cfg)
    engine = ["--engine", "kitten"] if cfg.get("engine") == "kitten" else []
    return engine + ["--voice", voice, "--espeak", espeak,
                     "--speed", "%.3f" % (1.0 / length),
                     "--pause", str(tuning.get("sentence_silence", 0.25))]


def _estimated_duration(text: str) -> float:
    """How long the reading should take, with a generous margin.

    Used by the watchdog: if the synthesis program hangs after it has
    finished speaking, it must be terminated, otherwise a stuck process stays
    around forever. This happens when the sound card does not report the end
    of playback — typical of virtual machines.
    """
    words = max(1, len(text.split()))
    seconds = words / (float(SPEED) / 60.0) * SPEEDS["slow"]
    return seconds * 1.5 + 3.0 + LEAD_IN


def _player_command(rate: int, target: str | None = None) -> list[str]:
    """pw-play for raw mono audio on its standard input; `target`: the name
    of the output to play on (the echo canceller's during a conversation)."""
    command = ["pw-play", "--raw", "--rate", str(rate), "--channels", "1",
               "--format", "s16", "--volume", "%.2f" % (volume() / 100.0)]
    if target:
        command += ["--target", target]
    return command + ["-"]


def _with_priority(command: list[str], priority: int) -> list[str]:
    """The command at `priority` (a nice level; 0 = like the desktop)."""
    if priority > 0 and shutil.which("nice"):
        return ["nice", "-n", str(priority)] + command
    return command


def _start_voice(voice: dict, text: str | None, priority: int = 5, threads: int = 0,
                 target: str | None = None):
    """Synthesis → pipe → pw-play: audio plays while it is being generated.

    With text None the synthesis program is left waiting for lines on its
    standard input, which is returned with the reading (Stream). `priority`,
    `threads` and `target` are set by a voice conversation (see Session)."""
    rate, name = voice["rate"], voice["name"]
    if voice["engine"] in SERVED_ENGINES:
        command = [KOKORO] + kokoro_options(name, voice["config"])
        if threads:
            command += ["--threads", str(threads)]
    else:
        command = [PIPER, "--model", voice["model"], "--output_raw", "-q"] + piper_options(name)
    read_end, write_end = os.pipe()
    try:
        try:
            fcntl.fcntl(write_end, fcntl.F_SETPIPE_SZ, PIPE_SIZE)
        except (OSError, AttributeError):
            pass                          # the default pipe works too
        os.write(write_end, b"\0" * (int(rate * LEAD_IN) * 2))
        # a little below the desktop's priority: the voice must never make
        # the windows stutter (the language model runs at the same level)
        command = _with_priority(command, priority)
        synth = subprocess.Popen(
            command, stdin=subprocess.PIPE, stdout=write_end, stderr=subprocess.DEVNULL,
            process_group=0)
        try:
            player = subprocess.Popen(
                _player_command(rate, target),
                stdin=read_end, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                process_group=synth.pid)
        except OSError:
            synth.kill()
            raise
    finally:
        os.close(read_end)
        os.close(write_end)
    reading = _Reading(synth.pid, player, [synth])
    if text is None:
        return reading, synth.stdin
    try:
        synth.stdin.write((text.replace("\n", " ") + "\n").encode("utf-8"))
        synth.stdin.close()
    except OSError:
        pass
    return reading


def say(text: str, on_done=None, lang: str | None = None, voice_name: str | None = None,
        mood: str | None = None) -> bool:
    """Reads the text without blocking. False if speech synthesis is unavailable.

    lang and voice_name are for previews (Settings): by default the language
    is the one ZETA listens in and the voice is the user's choice. mood:
    happy, sad or calm (voice_mood); None reads it in the mood of its words."""
    lang = (lang or _voice() or VOICE).split("_")[0]
    natural = _natural_voice(lang, voice_name)
    if natural is None and shutil.which("espeak-ng") is None:
        return False
    clean = _clean(text, lang)
    if not clean:
        return False
    ticket = stop()
    from . import voice_mood
    mood = voice_mood.valid(mood) or voice_mood.of_text(text)
    try:
        if natural is None:
            reading = _espeak(clean, lang, mood)
        elif mood and natural["engine"] in SERVED_ENGINES:
            reading, stdin = _start_voice(natural, None)
            try:
                stdin.write(("%sM %s\n%s\n" % (_CONTROL, mood, clean.replace("\n", " ")))
                            .encode("utf-8"))
                stdin.close()
            except OSError:
                pass
        else:
            reading = _start_voice(natural, clean)
    except OSError:
        return False
    # too late (a Stop or a newer say() came while it started): stopped
    # here, and still watched below so that on_done runs as for any reading
    # that was interrupted
    _claim(reading, ticket)

    limit = _estimated_duration(clean)
    if natural and natural["engine"] in SERVED_ENGINES:
        # loading the model takes a few seconds, and an old processor may
        # compute little faster than it speaks
        limit = limit * 2 + 15
    _watch(reading, limit, on_done)
    return True


def _watch(reading: _Reading, limit: float, on_done=None) -> None:
    """Wait for the reading to end (in a thread), with a watchdog."""
    def wait():
        global _proc
        import time
        left = limit
        try:
            # in slices: the time spent in pause is not counted, a long
            # pause never cuts the reading
            while True:
                t0 = time.monotonic()
                try:
                    reading.waited.wait(timeout=min(1.0, max(0.05, left)))
                    break
                except subprocess.TimeoutExpired:
                    if not (_paused and _proc is reading):
                        left -= time.monotonic() - t0
                    if left <= 0:
                        raise
        except subprocess.TimeoutExpired:
            # it finished speaking but does not exit: close it (the whole group)
            reading.kill()
            for operation in (reading.waited.terminate, reading.waited.kill):
                try:
                    operation()
                    reading.waited.wait(timeout=2)
                    break
                except (OSError, subprocess.SubprocessError):
                    continue
        if reading.waited.returncode not in (0, None):
            reading.kill()                # playback failed: do not leave Piper behind
        reading.reap()
        with _lock:
            if _proc is reading:
                _proc = None
        if on_done is not None:
            on_done()

    threading.Thread(target=wait, daemon=True).start()


def _espeak(text: str, lang: str, mood: str | None = None) -> _Reading:
    from . import voice_mood
    pace = voice_mood.SPEED.get(mood, 1.0)
    espeak_speed = str(int(int(SPEED) * pace / SPEEDS[speed()]))
    amplitude = str(int(100 * volume() / 100 * voice_mood.GAIN.get(mood, 1.0)))
    pitch = str(voice_mood.ESPEAK_PITCH.get(mood, PITCH))
    p = subprocess.Popen(
        ["espeak-ng", "-v", lang, "-s", espeak_speed, "-p", pitch, "-a", amplitude, "--", text],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, process_group=0)
    return _Reading(p.pid, p)


def sample_sentence(lang: str) -> str:
    """What the voice says in the Settings preview."""
    if (lang or "").startswith("it"):
        return load("speech")["preview"]["it"]
    return "Hi, I'm ZETA. It's 2:30 PM and the Wi-Fi is on."


def enabled() -> bool:
    """User preference: is the voice on? On by default since 2.5 (text and
    voice together); a choice the user made earlier ("0") is kept."""
    path = os.path.expanduser("~/.config/zeta/speech")
    try:
        return open(path).read().strip() != "0"
    except OSError:
        return True


def set_enabled(value: bool) -> None:
    path = os.path.expanduser("~/.config/zeta/speech")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write("1" if value else "0")



# --- a reply read while it is written ------------------------------------
# Where a reply can be cut into lines for the voice: after the end of a
# sentence (with any closing quote or bracket) or at a line break.
_CUT = re.compile(r"(?<=[.!?…:;])[\"'»”)\]]*\s+|\n+")
# a piece that ends with a mark of its own (see Stream._say_piece)
_ENDS_MARKED = re.compile(r"[.!?…:;,][\"'»”’)\]*_]*\s*$")
FIRST_PIECE = 12      # characters: a shorter first sentence waits for more
PIECE = 60            # later lines: fewer, longer lines sound more natural


class Stream:
    """A reply read aloud while the model is still writing it.

    prepare() starts the voice at once, so its model loads while the
    language model works; feed() receives the reply as it arrives, and every
    finished sentence is cleaned (speech_text.normalize) and written to the
    synthesis program as one line. Piper and zeta-kokoro synthesize line by
    line and pw-play plays while the next line is computed: the voice starts
    after the first sentence instead of after the whole reply. Code blocks
    are skipped. finish() says what is left; cancel() stops everything.

    conversation=True (a voice conversation): the first thing said is the
    first clause or the first few words of the reply (speech_text.first_chunk)
    instead of the first whole sentence, so the voice starts sooner; the rest
    follows clause by clause (speech_text.clause_cut), so she never waits
    for a whole long sentence in the middle of one. on_audio, if set, is
    called once when the voice starts. Without it nothing changes.
    """

    def __init__(self, lang: str | None = None, on_done=None, conversation: bool = False,
                 priority: int = 5, threads: int = 0, target: str | None = None):
        self.lang = (lang or _voice() or VOICE).split("_")[0]
        self.on_done = on_done
        self.on_audio = None
        self.conversation = conversation
        self._priority, self._threads, self._target = priority, threads, target
        self._short_first = False     # the piece being said was cut out of a clause
        self._started = False         # on_audio has been called
        self._raw = ""            # received, not yet spoken
        self._fenced = False      # inside a ``` code block
        self._spoken = ""         # everything given to the voice
        self._reading: _Reading | None = None
        self._stdin = None
        self._engine = ""
        self._espeak_text: list[str] | None = None
        # the mood of the reply (voice_mood): set by the caller from the
        # action it ran (the whole reply), else found in the words
        self.mood: str | None = None
        self._word_mood: str | None = None
        self._sent_mood: str | None = None      # the mood the synthesizer reads in
        self._closed = False
        self._lock = threading.Lock()

    def prepare(self) -> bool:
        """Start the voice now. False when no voice can read."""
        natural = _natural_voice(self.lang)
        stop()
        if natural is None:
            if shutil.which("espeak-ng") is None:
                return False
            self._espeak_text = []          # espeak-ng reads the whole text at the end
            return True
        try:
            self._reading, self._stdin = _start_voice(natural, None, self._priority,
                                                      self._threads, self._target)
        except OSError:
            return False
        self._engine = natural["engine"]
        _claim(self._reading)
        return True

    def feed(self, chunk: str) -> None:
        with self._lock:
            if self._closed:
                return
            self._raw += chunk or ""
            self._flush(final=False)

    def finish(self) -> None:
        """The reply is complete: say what is left, then let the voice end."""
        with self._lock:
            if self._closed:
                return
            self._flush(final=True)
            self._closed = True
        if self._espeak_text is not None:
            text = " ".join(self._espeak_text).strip()
            if not text:
                if self.on_done:
                    self.on_done()
                return
            from . import voice_mood
            try:
                reading = _espeak(text, self.lang, voice_mood.valid(self.mood) or self._word_mood)
            except OSError:
                if self.on_done:
                    self.on_done()
                return
            _claim(reading)
            _watch(reading, _estimated_duration(text), self.on_done)
            return
        if self._stdin is not None:
            try:
                self._stdin.close()
            except OSError:
                pass
        if self._reading is None:
            if self.on_done:
                self.on_done()
            return
        limit = _estimated_duration(self._spoken)
        if self._engine in SERVED_ENGINES:
            limit = limit * 2 + 15
        _watch(self._reading, limit + 15, self.on_done)

    def cancel(self) -> None:
        with self._lock:
            self._closed = True
        with _lock:
            mine = _proc is self._reading and self._reading is not None
        if mine:
            stop()

    @property
    def spoken(self) -> str:
        return self._spoken.strip()

    # --- text to lines -----------------------------------------------------
    def _flush(self, final: bool) -> None:
        while True:
            cut = self._next_cut(final)
            if cut is None:
                return
            piece, self._raw = self._raw[:cut], self._raw[cut:]
            self._say_piece(piece)

    def _next_cut(self, final: bool):
        if not self._raw.strip():
            if final:
                self._raw = ""
            return None
        if self.conversation:
            # a conversation: the first clause or the first few words at
            # once, then clause by clause
            from .speech_text import clause_cut, first_chunk
            if not self._spoken:
                cut = first_chunk(self._raw, final)
            else:
                cut = clause_cut(self._raw, final, TALK_PIECE_WORDS)
            if cut and self._raw[:cut].strip() and not self._inside_code(self._raw[:cut]):
                # words cut out of a clause, unless they are the whole reply
                self._short_first = bool(self._raw[cut:].strip()) or not final
                return cut
        minimum = FIRST_PIECE if not self._spoken else PIECE
        for m in _CUT.finditer(self._raw):
            if m.end() >= minimum and not self._inside_code(self._raw[:m.end()]):
                return m.end()
        return len(self._raw) if final else None

    def _inside_code(self, text: str) -> bool:
        return (int(self._fenced) + text.count("```")) % 2 == 1

    def _say_piece(self, piece: str) -> None:
        from . import voice_mood
        from .context import NOTE_ECHO
        from .speech_text import normalize
        if NOTE_ECHO.fullmatch(piece):               # the model copied ZETA's note back
            return
        raw = ("```" + piece) if self._fenced else piece   # a code block still open
        self._fenced = (int(self._fenced) + piece.count("```")) % 2 == 1
        clean = normalize(raw, self.lang)
        short, self._short_first = self._short_first, False
        if short and clean.endswith(".") and not _ENDS_MARKED.search(piece):
            # normalize() ends every line with a full stop; these words are
            # the beginning of a clause, and the voice must not drop its tone
            clean = clean[:-1].rstrip()
        if not clean:
            return
        self._spoken += " " + clean
        # the words as they are said (code blocks and links already left out)
        self._word_mood = voice_mood.of_text(clean) or self._word_mood
        if self._espeak_text is not None:
            self._espeak_text.append(clean)
            return
        mood = voice_mood.valid(self.mood) or self._word_mood
        if mood != self._sent_mood and self._engine in SERVED_ENGINES:
            self._write_line("%sM %s" % (_CONTROL, mood or "-"))
            self._sent_mood = mood
        self._write_line(clean)
        if not self._started:
            self._started = True
            self._voice_started()

    def _write_line(self, clean: str) -> None:
        try:
            self._stdin.write((clean + "\n").encode("utf-8"))
            self._stdin.flush()
        except (OSError, ValueError, AttributeError):
            pass                                # stopped meanwhile

    def _voice_started(self) -> None:
        """The first line went to the synthesizer: the closest this class can
        tell to "the voice starts" (Session's streams know the real moment)."""
        if self.on_audio is not None:
            self.on_audio()


# --- the voice of a conversation -------------------------------------------
# Priority (nice level) of the synthesizer during a voice conversation. The
# language model runs at 5: at the same level the two share the processors
# evenly and the voice, which has to keep ahead of what is being played,
# falls behind while the model writes. At 0 the voice gets the processor
# when it needs it; the model loses a little speed only while she speaks.
# Measured on 4 processors with the model at nice 5 (docs/AI.md, "Voice
# conversation"): the first sound of the answer comes after 4.0 s at nice 5
# and 3.0 s at nice 0, the model engine untouched.
TALK_PRIORITY = 0
# A piece of a conversation with no comma or full stop in sight is cut after
# this many words (0: never). The model writes about as fast as she speaks:
# waiting for the end of a long clause leaves her silent in the middle of a
# sentence (measured: 5 s of such silences in five answers, 0.8 s with 7).
TALK_PIECE_WORDS = 7
_CONTROL = "\x1e"           # starts a control line of zeta-kokoro (--serve, and "M" moods)
_FRAME = struct.Struct("<cII")


def talk_threads() -> int:
    """Processor threads of Kokoro during a conversation: two on a computer
    with four or more processors, one below. With one thread per core (the
    default outside conversations) the voice and the model, which uses every
    core, keep interrupting each other: measured, more and longer silences
    inside the answers. Two or three threads start equally soon; two leave
    more to the model."""
    try:
        cpus = len(os.sched_getaffinity(0))
    except (AttributeError, OSError):
        cpus = os.cpu_count() or 1
    return 2 if cpus >= 4 else 1


def _start_player(rate: int, target: str | None = None) -> subprocess.Popen:
    """pw-play waiting for audio on its standard input, with the lead-in
    already written."""
    player = subprocess.Popen(_player_command(rate, target), stdin=subprocess.PIPE,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              process_group=0)
    try:
        try:
            fcntl.fcntl(player.stdin.fileno(), fcntl.F_SETPIPE_SZ, PIPE_SIZE)
        except (OSError, AttributeError):
            pass
        player.stdin.write(b"\0" * (int(rate * LEAD_IN) * 2))
        player.stdin.flush()
    except OSError:
        player.kill()
        raise
    return player


class Session:
    """The voice of one conversation.

    open() starts Kokoro once (`zeta-kokoro --serve`) and keeps it loaded:
    no reload between replies. stream() gives the Stream of one reply;
    close() ends the synthesizer and frees its memory. When the voice of a
    reply is not Kokoro (Piper, espeak-ng, or too little free memory),
    stream() returns an ordinary Stream in conversation mode: the reply is
    still spoken, with that voice's own start-up time.

    The audio goes through this class (a thread copies it from the
    synthesizer to the player of the current reply): that is how a reply can
    be interrupted at once without stopping the synthesizer, and how the
    conversation knows when the voice really starts and ends.
    """

    def __init__(self, target: str | None = None):
        self.target = target          # where to play (the echo canceller's sink)
        self._synth: subprocess.Popen | None = None
        self._lock = threading.Lock()
        self._current: "_ServedStream | None" = None
        self._turns = 0
        self.engine = ""                      # the engine loaded: kokoro or kitten
        self.ready = threading.Event()        # the model is loaded

    # --- the synthesizer ---------------------------------------------------
    def open(self, lang: str | None = None) -> bool:
        """Start Kokoro (or Kitten) if it is the voice of `lang`. False: no
        synthesizer is kept (each reply starts its own voice)."""
        if self.alive():
            return True
        lang = (lang or _voice() or VOICE).split("_")[0]
        natural = _natural_voice(lang)
        if natural is None or natural["engine"] not in SERVED_ENGINES:
            return False
        command = _with_priority(
            [KOKORO, "--serve", "--threads", str(talk_threads())]
            + kokoro_options(natural["name"], natural["config"]), TALK_PRIORITY)
        try:
            self._synth = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                           stderr=subprocess.DEVNULL, process_group=0)
        except OSError:
            self._synth = None
            return False
        self.engine = natural["engine"]
        self.ready.clear()
        threading.Thread(target=self._relay, args=(self._synth,), daemon=True).start()
        return True

    def alive(self) -> bool:
        return self._synth is not None and self._synth.poll() is None

    def close(self) -> None:
        """End the synthesizer and whatever is still playing."""
        with self._lock:
            synth, self._synth = self._synth, None
            current, self._current = self._current, None
        if current is not None:
            current.cancel()
        if synth is None:
            return
        try:
            synth.stdin.close()               # its input ends: it leaves by itself
        except OSError:
            pass
        try:
            synth.wait(timeout=1.5)
        except subprocess.TimeoutExpired:
            for operation in (synth.terminate, synth.kill):
                try:
                    operation()
                    synth.wait(timeout=2)
                    break
                except (OSError, subprocess.SubprocessError):
                    continue
        try:
            synth.stdout.close()
        except OSError:
            pass

    # --- a reply -----------------------------------------------------------
    def stream(self, lang: str | None = None, on_done=None, on_audio=None) -> "Stream | None":
        """The Stream of the next reply, already prepared; None when nothing
        can speak. `on_audio` is called when the voice starts, `on_done`
        when it has finished."""
        lang = (lang or _voice() or VOICE).split("_")[0]
        name = chosen_voice(lang)
        cfg = _voice_config(name) if name else {}
        if (self.alive() and cfg.get("engine") == (self.engine or "kokoro")
                and shutil.which("pw-play")):
            # the loaded synthesizer reads it (its memory is already in use:
            # the free-memory check of _natural_voice is for a cold start)
            rate = int(cfg.get("audio", {}).get("sample_rate", 24000) or 24000)
            served = _ServedStream(self, {"name": name, "config": cfg, "rate": rate},
                                   lang, on_done, on_audio)
            if served.prepare():
                return served
        plain = Stream(lang, on_done, conversation=True, priority=TALK_PRIORITY,
                       threads=talk_threads(), target=self.target)
        plain.on_audio = on_audio
        return plain if plain.prepare() else None

    def say(self, text: str, lang: str | None = None, on_done=None) -> bool:
        """Read a finished text with the conversation's voice."""
        stream = self.stream(lang, on_done)
        if stream is None:
            return False
        stream.feed(text)
        stream.finish()
        return bool(stream.spoken)

    # --- used by the streams -----------------------------------------------
    def _begin(self, stream: "_ServedStream") -> bool:
        voice, espeak = served_voice(stream.voice["config"])
        tuning = _tuning(stream.voice["name"], stream.voice["config"])
        length = tuning.get("length_scale", 1.0) * SPEEDS.get(speed(), 1.0)
        with self._lock:
            self._turns += 1
            stream.turn = self._turns
            self._current = stream
            return self._write("%sT %d %s %s %.3f %s\n" % (
                _CONTROL, stream.turn, voice, espeak,
                1.0 / length, tuning.get("sentence_silence", 0.25)))

    def _send(self, stream: "_ServedStream", line: str) -> bool:
        with self._lock:
            if self._current is not stream:
                return False
            return self._write(line)

    def _drop(self, stream: "_ServedStream") -> None:
        """The reply was stopped: its audio is no longer wanted, and the
        synthesizer forgets what it had not read yet."""
        with self._lock:
            if self._current is not stream:
                return
            self._current = None
            self._turns += 1
            self._write("%sT %d\n" % (_CONTROL, self._turns))

    def _write(self, line: str) -> bool:
        synth = self._synth
        if synth is None or synth.poll() is not None:
            return False
        try:
            synth.stdin.write(line.encode("utf-8"))
            synth.stdin.flush()
            return True
        except (OSError, ValueError):
            return False

    def _relay(self, synth: subprocess.Popen) -> None:
        """Copy the audio of the current reply from the synthesizer to its
        player (a thread, for the whole conversation)."""
        out = synth.stdout

        def read(n: int) -> bytes:
            data = b""
            while len(data) < n:
                more = out.read(n - len(data))
                if not more:
                    raise EOFError
                data += more
            return data

        try:
            while True:
                kind, turn, size = _FRAME.unpack(read(_FRAME.size))
                content = read(size) if size else b""
                if kind == b"R":
                    self.ready.set()
                    continue
                with self._lock:
                    stream = self._current
                if stream is None or stream.turn != turn:
                    continue                  # audio of a reply that was stopped
                if kind == b"A":
                    stream._audio(content)
                elif kind == b"E":
                    stream._audio_ended()
        except (EOFError, OSError, ValueError, struct.error):
            pass
        # the synthesizer is gone (closed, or it failed): a reply still
        # waiting for audio must not wait forever
        with self._lock:
            stream = self._current if self._synth is synth or self._synth is None else None
        if stream is not None:
            stream._audio_ended()


class _ServedStream(Stream):
    """One reply read by the synthesizer of a Session."""

    def __init__(self, session: Session, voice: dict, lang: str, on_done=None, on_audio=None):
        super().__init__(lang, on_done, conversation=True)
        self.on_audio = on_audio
        self.voice = voice
        self.turn = 0
        self._session = session
        self._player: subprocess.Popen | None = None
        self._heard = False           # audio has reached the player
        self._ended = False

    def prepare(self) -> bool:
        stop()
        try:
            self._player = _start_player(self.voice["rate"], self._session.target)
        except OSError:
            return False
        self._reading = _Reading(self._player.pid, self._player)
        self._engine = self.voice["config"].get("engine", "kokoro")
        _claim(self._reading)
        if not self._session._begin(self):
            self._reading.kill()
            return False
        return True

    def _write_line(self, clean: str) -> None:
        self._session._send(self, clean + "\n")

    def _voice_started(self) -> None:
        pass                          # on_audio waits for the real audio (_audio)

    def finish(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._flush(final=True)
            self._closed = True
        if not self._spoken.strip() or not self._session._send(self, _CONTROL + "E\n"):
            self._audio_ended()       # nothing to say, or no synthesizer left

    def cancel(self) -> None:
        with self._lock:
            self._closed = True
        self._session._drop(self)
        with _lock:
            mine = _proc is self._reading
        if mine:
            stop()
        elif self._reading is not None and self._reading.running():
            self._reading.kill()

    # --- called by the session's thread --------------------------------------
    def _audio(self, data: bytes) -> None:
        first, self._heard = not self._heard, True
        if first and self.on_audio is not None:
            self.on_audio()
        try:
            self._player.stdin.write(data)
            self._player.stdin.flush()
        except (OSError, ValueError):
            self._session._drop(self)         # the player was stopped

    def _audio_ended(self) -> None:
        """Everything has been synthesized: the player ends when it has
        played it, and on_done follows."""
        with self._lock:
            if self._ended:
                return
            self._ended = True
        try:
            self._player.stdin.close()
        except (OSError, ValueError):
            pass
        _watch(self._reading, _estimated_duration(self._spoken) * 2 + 30, self.on_done)
