# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS Intelligence — offline speech recognition.

Uses Vosk with a model for the selected language. Everything happens
locally: no audio leaves the computer. If something is missing, `status()`
says exactly what, and ZETA explains it instead of pretending it works.

Points that were given special care:
  • the model is loaded ONCE and stays in memory (loading it for every
    sentence cost seconds of waiting);
  • reading from the microphone can never block: a timeout is used, so a
    microphone that produces no data does not hang ZETA;
  • recording stops as soon as the person has finished speaking, instead of
    always waiting the same number of seconds;
  • the recording process is closed in every case.

A voice conversation (conversation.py) listens with Listener instead of
Recognizer: the end of the person's turn is decided by the recognizer itself
(Vosk's endpointer and its partial results) rather than by a fixed 1.1 s of
low volume, and the same recording can watch for the person talking over
ZETA when PipeWire's echo canceller is available (EchoCancel).

Setup:
  1. install Vosk           (pip install vosk, or the ZETA RAYS package)
  2. download a model       into ~/.local/share/zeta/vosk/  or  /usr/share/vosk/
"""
from __future__ import annotations

import array
import glob
import json
import re
import os
import select
import shutil
import subprocess
import threading
import time

from i18n import language, tr
from i18n_data import load

# One model per language. Vosk loads only one and cannot tell by itself which
# language it is hearing: the system makes the choice (see chosen_language),
# not guesswork.
MODELS = {
    "it": ["/usr/share/vosk/model-it"],
    "en": ["/usr/share/vosk/model-en"],
}
# Folders searched anyway, for those who add a model by hand.
MODEL_DIRS = [
    os.path.expanduser("~/.local/share/zeta/vosk"),
    "/usr/share/vosk/model-it",
    "/usr/share/vosk/model-en",
    "/usr/share/vosk",
]
LANGUAGE_FILE = os.path.expanduser("~/.config/zeta/voice-language")

RATE = 16000
CHUNK = 3200                 # 0.1 s of audio at 16 kHz mono 16 bit
SPEECH_THRESHOLD = 450            # average level above which there is speech
INITIAL_WAIT = 6.0        # seconds of patience before someone speaks
MAX_DURATION = 15.0        # hard limit: never record forever
END_SILENCE = 1.1          # silence after speech = sentence finished
# In a voice conversation (Listener)
TALK_SILENCE = 0.6         # silence that ends a turn when the sentence looks complete
TALK_STABLE = 0.3          # ... and no new word arrived in this time
TALK_STALE = 1.5           # no new word for this long ends the turn even in a noisy room
TALK_MAXIMUM = 30.0        # a turn is never longer than this
NO_SOUND = 4.0             # the microphone sends nothing for this long: say so

_model = None
_model_language = None       # language of the loaded model (for the second pass)
_lock = threading.Lock()


# --------------------------------------------------------------- availability
def _is_valid(d: str) -> bool:
    return os.path.isdir(d) and os.path.isfile(os.path.join(d, "conf", "model.conf"))


def available_languages() -> list:
    """The languages for which a model is actually installed."""
    return [lang for lang, dirs in MODELS.items() if any(_is_valid(d) for d in dirs)]


def chosen_language() -> str:
    """The language to listen for: the chosen one, otherwise the system's.

    Someone using the system in English expects the microphone to understand
    English without having to say so. Anyone who wants otherwise writes it
    once in ~/.config/zeta/voice-language. The system language is the one ZETA
    is displayed in (i18n.language()); without a model for it, English is
    preferred.
    """
    try:
        with open(LANGUAGE_FILE) as f:
            choice = f.read().strip().lower()[:2]
        if choice in MODELS and any(_is_valid(d) for d in MODELS[choice]):
            return choice
    except OSError:
        pass
    system_language = language()
    if system_language in MODELS and any(_is_valid(d) for d in MODELS[system_language]):
        return system_language
    available = available_languages()
    if "en" in available:
        return "en"
    return available[0] if available else system_language


def _model_path() -> str | None:
    for d in MODELS.get(chosen_language(), []):
        if _is_valid(d):
            return d
    for d in MODEL_DIRS:
        if _is_valid(d):
            return d
    return None


def _language_of(path: str | None) -> str:
    """The language of a model, from its folder."""
    for lang, dirs in MODELS.items():
        if path in dirs:
            return lang
    return chosen_language()


def _has_vosk() -> bool:
    try:
        import vosk  # noqa: F401
        return True
    except Exception:  # noqa: BLE001
        return False


# PipeWire properties of ZETA's microphone stream: what the bar and
# Settings › Privacy show while ZETA listens (ui/privacy_page.py)
STREAM_PROPERTIES = '{ "application.name": "ZETA", "application.icon-name": "zeta-ai" }'


def _recorder(source: str | None = None) -> list | None:
    """Command that writes raw mono 16 kHz 16-bit audio to stdout. `source`:
    the name of a PipeWire source to record from (the echo canceller's)."""
    if shutil.which("pw-record"):
        # --raw: without it, a WAV header would be written, which the
        # recognizer would interpret as noise. -P: the bar's microphone sign
        # (Waybar's privacy module) names ZETA, not "pw-record" (5.0)
        return ["pw-record", "--raw", "--rate=%d" % RATE, "--channels=1",
                "--format=s16", "-P", STREAM_PROPERTIES] + (["--target", source] if source else []) + ["-"]
    if shutil.which("parec"):
        return ["parec", "--format=s16le", "--rate=%d" % RATE, "--channels=1", "--raw"]
    if shutil.which("arecord"):
        return ["arecord", "-q", "-f", "S16_LE", "-r", str(RATE), "-c", "1", "-t", "raw"]
    return None


def _microphone_present() -> bool:
    """True if the audio system exposes at least one source."""
    try:
        # LC_ALL=C: we look for the "Sources:", "Sinks"... headers
        out = subprocess.run(["wpctl", "status"], capture_output=True, text=True,
                             timeout=4, env=dict(os.environ, LC_ALL="C")).stdout
    except (OSError, subprocess.SubprocessError):
        return True          # without wpctl we cannot tell: do not block
    inside = False
    for line in out.splitlines():
        if "Sources:" in line:
            inside = True
            continue
        if inside:
            if "Filters" in line or "Sinks" in line:
                inside = False
                continue
            if line.strip(" │├─└\t") and any(c.isdigit() for c in line):
                return True
    return False


def status() -> dict:
    """Why speech recognition is or is not available."""
    mic = _recorder() is not None
    return {
        "vosk": _has_vosk(),
        "model": _model_path(),
        "mic": mic,
        "source": mic and _microphone_present(),
        "loaded": _model is not None,
        "available": _has_vosk() and _model_path() is not None and mic,
    }


def available() -> bool:
    return status()["available"]


def why_unavailable() -> str:
    s = status()
    if not s["mic"]:
        return tr("No audio recording tool is available on the system.")
    if not s["vosk"]:
        return tr("The offline speech engine (Vosk) isn't installed. "
                  "Typed commands already work; for voice, install Vosk and "
                  "a model for your language.")
    if not s["model"]:
        return tr("The speech model for your language is missing. Copy it to "
                  "~/.local/share/zeta/vosk/ to enable voice commands.")
    if not s["source"]:
        return tr("No microphone connected.")
    return tr("Speech recognition isn't available.")


# --------------------------------------------------------------------- model
def preload() -> bool:
    """Load the model into memory. Can be called from a background thread."""
    global _model, _model_language
    if _model is not None:
        return True
    if not available():
        return False
    with _lock:
        if _model is not None:
            return True
        try:
            import vosk
            vosk.SetLogLevel(-1)          # no noise on the terminal
            path = _model_path()
            _model = vosk.Model(path)
            _model_language = _language_of(path)
        except Exception:  # noqa: BLE001
            _model = None
            return False
    return True


def _level(data: bytes) -> int:
    """Average level of the audio chunk (0 = silence)."""
    if len(data) < 2:
        return 0
    samples = array.array("h")
    samples.frombytes(data[: len(data) // 2 * 2])
    if not samples:
        return 0
    return int(sum(abs(c) for c in samples) / len(samples))


def _confidence(result: dict) -> float:
    """How confident the engine is about what it understood (0 = not at all)."""
    words = result.get("result") or []
    if not words:
        return 0.0
    values = [p.get("conf", 0.0) for p in words]
    return sum(values) / len(values)


class MicrophoneError(Exception):
    pass


# ------------------------------------------------ second pass for commands
# The small free-vocabulary model often gets precisely the command words
# wrong (Italian "open firefox" heard as "app of firefox", "raise the volume"
# heard as "to-the volume": verified). When the first transcription is not a
# command, the same audio is re-read with a vocabulary restricted to command
# words and the names of installed apps. It is used only if a valid command comes out of it.
# One vocabulary per language: the one of the loaded model is used.
# The vocabularies are language data: voice.json (see i18n_data.py).
_COMMAND_WORDS = load("voice")["command_words"]


def _vocabulary() -> list:
    words = set(_COMMAND_WORDS.get(_model_language or chosen_language(), _COMMAND_WORDS["en"]))
    try:
        from .agent import state
        for a in state.installed_apps():
            if a.is_hidden:
                continue
            for n in list(a.names) + [a.name, a.binary]:
                for w in (n or "").lower().replace("-", " ").split():
                    if w.isalpha() and len(w) > 2:
                        words.add(w)
    except Exception:  # noqa: BLE001 - without app names only the commands are used
        pass
    return sorted(words) + ["[unk]"]


# Only commands with "closed" arguments (an installed app, a known folder, a
# number): the second pass replaces words it does not know with vocabulary
# words, and a file name meaning "trips" became the verb "start" (verified). Creating,
# moving, searching or deleting files: never from here.
_VOICE_ACTIONS = {"open_application", "close_application", "restart_application", "focus_application",
            "minimize_window", "maximize_window", "fullscreen_window", "open_folder", "open_settings",
            "set_volume", "set_brightness", "set_theme", "wifi_on", "wifi_off", "wifi_list",
            "network_status", "bluetooth_on", "bluetooth_off", "bluetooth_devices", "system_status",
            "list_processes", "list_running_applications", "current_time", "screenshot", "lock_screen"}


def _valid_command(actions) -> bool:
    """Every app mentioned actually exists (not "close video fox")."""
    from .agent import state
    for _name, args in actions:
        app = args.get("app")
        if app and not state.find_app(app):
            return False
    return True


_DECIMAL_COMMA = re.compile(r"(?<=\d),(?=\d)")


def kaldi_json(raw: str) -> dict:
    """A Vosk result as a dict. Kaldi prints its numbers (word confidence,
    start, end) with the C library's locale: in a GTK program (the ZETA
    window) LC_NUMERIC is the person's, so Italian gives "conf" : 1,000000,
    which is not JSON. Every spoken question was thrown away in the window,
    never in the terminal (9 Dec 2026). Words never contain digits."""
    try:
        return json.loads(raw)
    except ValueError:
        return json.loads(_DECIMAL_COMMA.sub(".", raw))


def _reread_command(audio: bytes, rate: int, first: str) -> tuple:
    """(text, confidence) if the same audio, re-read with only the command
    words, yields a command ZETA understands; otherwise ("", 0)."""
    if not audio or _model is None:
        return "", 0.0
    try:
        import vosk
        from .agent.understanding import understanding
        from .agent import capabilities
        vosk.SetLogLevel(-2)        # words missing from the model: useless warnings
        k = vosk.KaldiRecognizer(_model, rate, json.dumps(_vocabulary(), ensure_ascii=False))
        k.SetWords(True)
        k.AcceptWaveform(bytes(audio))
        r = kaldi_json(k.FinalResult())
    except Exception:  # noqa: BLE001
        return "", 0.0
    text = (r.get("text") or "").strip()
    conf = _confidence(r)
    if not text or "[unk]" in text or conf < 0.6:
        return "", 0.0
    actions = understanding(text)
    if not actions or any(n not in _VOICE_ACTIONS for n, _a in actions) or not _valid_command(actions):
        return "", 0.0
    # There must be a link with what was heard first (a word in common),
    # unless the command is a simple read-only query ("what time is it").
    common_words = {w for w in text.split() if len(w) > 3} & {w for w in first.lower().split() if len(w) > 3}
    read_only = all(capabilities.REGISTRY[n].risk == "read" for n, _a in actions if n in capabilities.REGISTRY)
    if not common_words and not read_only:
        return "", 0.0
    return text, conf


def transcribe(audio: bytes, rate: int = RATE) -> tuple:
    """(text, confidence) of already recorded audio (16-bit mono)."""
    if not preload():
        return "", 0.0
    import vosk
    k = vosk.KaldiRecognizer(_model, rate)
    k.SetWords(True)
    k.AcceptWaveform(bytes(audio))
    try:
        r = kaldi_json(k.FinalResult())
    except ValueError:
        return "", 0.0
    return _choose(r, audio, rate)


def _choose(result: dict, audio: bytes, rate: int) -> tuple:
    text = (result.get("text") or "").strip()
    conf = _confidence(result)
    try:
        from .agent.understanding import understanding
        actions = understanding(text) if text else None
        # a valid command is kept; a volume or brightness command without a
        # value (the verb was not heard) is almost always a lost verb: re-read it
        if actions and _valid_command(actions) and not (
                len(actions) == 1 and actions[0][0] in ("set_volume", "set_brightness") and not actions[0][1]):
            return text, conf
    except Exception:  # noqa: BLE001
        return text, conf
    alt, conf_alt = _reread_command(audio, rate, text)
    return (alt, conf_alt) if alt else (text, conf)


class Recognizer:
    """Record a sentence and transcribe it. Never blocks indefinitely."""

    def __init__(self, wait: float = INITIAL_WAIT,
                 maximum: float = MAX_DURATION,
                 silence: float = END_SILENCE):
        self.wait = wait
        self.maximum = maximum
        self.silence = silence

    def listen(self, on_state=None) -> str:
        """Return the recognized text ("" if nothing was understood).

        on_state, if given, receives "idle" | "listening" | "processing".
        """
        if not preload():
            raise MicrophoneError(why_unavailable())
        import vosk

        command = _recorder()
        try:
            proc = subprocess.Popen(command, stdout=subprocess.PIPE,
                                    stderr=subprocess.DEVNULL)
        except OSError as e:
            raise MicrophoneError(tr("Can't open the microphone: {error}").format(error=e)) from e

        kaldi = vosk.KaldiRecognizer(_model, RATE)
        kaldi.SetWords(True)        # needed to know how confident the result is
        audio = bytearray()         # for the second pass (see _reread_command)
        start = time.monotonic()
        last_speech = None
        has_spoken = False
        if on_state:
            on_state("idle")
        try:
            while True:
                now = time.monotonic()
                if now - start > self.maximum:
                    break
                if not has_spoken and now - start > self.wait:
                    break                      # nobody spoke
                if has_spoken and last_speech and now - last_speech > self.silence:
                    break                      # sentence finished
                # read with a timeout: a silent microphone must not block us
                ready, _, _ = select.select([proc.stdout], [], [], 0.25)
                if not ready:
                    continue
                data = proc.stdout.read(CHUNK)
                if not data:
                    break
                if _level(data) >= SPEECH_THRESHOLD:
                    if not has_spoken and on_state:
                        on_state("listening")
                    has_spoken = True
                    last_speech = time.monotonic()
                kaldi.AcceptWaveform(data)
                audio.extend(data)
        finally:
            try:
                proc.terminate()
                proc.wait(timeout=2)
            except (OSError, subprocess.SubprocessError):
                try:
                    proc.kill()
                except OSError:
                    pass

        if not has_spoken:
            return ""
        if on_state:
            on_state("processing")
        try:
            result = kaldi_json(kaldi.FinalResult())
        except ValueError:
            return ""
        text, self.last_confidence = _choose(result, audio, RATE)
        return text

    last_confidence = 0.0


# ------------------------------------------------ listening in a conversation
class Endpointer:
    """Decides when the person has finished their turn. No audio in here:
    it is fed what the recognizer and the volume say about each chunk.

    The turn is over when words were heard and
      - Vosk's own endpointer fires (the model heard its silence after a
        sentence it believes complete: 0.5 to 1 s, set by the model), or
      - TALK_SILENCE of low volume passed and no new word arrived, or
      - no new word arrived for TALK_STALE (a room too noisy for the volume
        to ever drop).
    When the last word is one a sentence does not end with ("and", "but",
    "of": `open_words`, language data), the person is thinking: the old
    END_SILENCE applies instead, and Vosk's endpointer is not enough.
    """

    def __init__(self, open_words=(), quick: float = TALK_SILENCE, slow: float = END_SILENCE,
                 stable: float = TALK_STABLE, stale: float = TALK_STALE):
        self.open_words = frozenset(open_words)
        self.quick, self.slow, self.stable, self.stale = quick, slow, stable, stale
        self.clock = 0.0              # seconds of audio heard
        self.partial = ""             # the words so far
        self._last_loud = 0.0
        self._last_change = 0.0

    def feed(self, seconds: float, loud: bool, partial: str, endpoint: bool = False) -> bool:
        """One chunk of audio: its length, whether it was above the speech
        level, the recognizer's partial result after it, and whether Vosk
        reported an endpoint. True when the turn is over."""
        self.clock += seconds
        if loud:
            self._last_loud = self.clock
        partial = " ".join((partial or "").split())
        if partial != self.partial:
            self.partial = partial
            self._last_change = self.clock
        if not partial:
            return False
        quiet = self.clock - self._last_loud
        still = self.clock - self._last_change
        if partial.split()[-1] in self.open_words:
            return (quiet >= self.slow and still >= self.stable) or still >= max(self.slow, self.stale)
        if endpoint:
            return True
        return (quiet >= self.quick and still >= self.stable) or still >= self.stale


def barge_in(partial: str, interrupt_words=()) -> bool:
    """The person is talking over ZETA: two words heard, or one of the words
    that mean "stop". One other word alone is not enough: what is left of
    ZETA's own voice after echo cancellation can produce it."""
    words = (partial or "").split()
    return len(words) >= 2 or (len(words) == 1 and words[0] in interrupt_words)


class Listener:
    """The microphone of a voice conversation: listen() returns what the
    person said in one turn ("" when nobody spoke)."""

    def __init__(self, source: str | None = None):
        self.source = source          # a PipeWire source name, None = the default one
        self.last_confidence = 0.0
        self.barged = False           # the last turn began by talking over ZETA
        self._stop = threading.Event()

    def stop(self) -> None:
        """From another thread: give up listening now (listen() returns "")."""
        self._stop.set()

    def listen(self, wait: float = INITIAL_WAIT, on_state=None, speaking=None,
               on_barge=None, maximum: float = TALK_MAXIMUM) -> str:
        """Record one turn and return its text.

        `wait`: seconds of patience before the first word. on_state receives
        "waiting" | "hearing" | "understanding". `speaking`, when given, is a
        function that is true while ZETA is still speaking: the recording
        then only watches for the person talking over her (`on_barge` is
        called once when they do), and the wait starts when she has finished.
        """
        if not preload():
            raise MicrophoneError(why_unavailable())
        import vosk

        self._stop.clear()
        self.last_confidence = 0.0
        self.barged = False
        data_ = load("conversation")
        lang = _model_language or chosen_language()
        open_words = data_.get("open_endings", {}).get(lang, [])
        interrupt = frozenset(data_.get("interrupt", {}).get(lang, []))
        try:
            proc = subprocess.Popen(_recorder(self.source), stdout=subprocess.PIPE,
                                    stderr=subprocess.DEVNULL)
        except OSError as e:
            raise MicrophoneError(tr("Can't open the microphone: {error}").format(error=e)) from e

        kaldi = vosk.KaldiRecognizer(_model, RATE)
        kaldi.SetWords(True)
        ending = Endpointer(open_words)
        audio = bytearray()
        held = speaking is not None       # she is speaking: only a barge-in counts
        clock = 0.0                       # seconds of audio received
        wait_from = 0.0
        first_word = None
        last_sound = time.monotonic()
        told = [None]

        def tell(state):
            if on_state and told[0] != state:
                told[0] = state
                on_state(state)

        if not held:
            tell("waiting")
        try:
            while True:
                if self._stop.is_set():
                    return ""
                ready, _, _ = select.select([proc.stdout], [], [], 0.25)
                if not ready:
                    if time.monotonic() - last_sound > NO_SOUND:
                        raise MicrophoneError(tr("The microphone isn't sending any sound."))
                    continue
                data = proc.stdout.read(CHUNK)
                if not data:
                    break                          # the recording ended by itself
                last_sound = time.monotonic()
                seconds = len(data) / (2.0 * RATE)
                clock += seconds
                endpoint = kaldi.AcceptWaveform(data)
                try:
                    partial = kaldi_json(kaldi.PartialResult()).get("partial", "")
                except ValueError:
                    partial = ""
                if held:
                    if barge_in(partial, interrupt):
                        held = False
                        self.barged = True
                        if on_barge:
                            on_barge()
                    elif not speaking():
                        # she finished and nobody spoke: start clean, what was
                        # picked up of her voice is not the person's turn
                        held = False
                        kaldi.Reset()
                        del audio[:]
                        ending = Endpointer(open_words)
                        wait_from = clock
                        tell("waiting")
                        continue
                    else:
                        audio.extend(data)
                        del audio[:-RATE * 2 * 10]         # keep the last 10 s only
                        continue
                audio.extend(data)
                over = ending.feed(seconds, _level(data) >= SPEECH_THRESHOLD, partial, endpoint)
                if ending.partial and first_word is None:
                    first_word = clock
                    tell("hearing")
                if over:
                    break
                if first_word is None and clock - wait_from > wait:
                    return ""                      # nobody spoke
                if first_word is not None and clock - first_word > maximum:
                    break
        finally:
            try:
                proc.terminate()
                proc.wait(timeout=2)
            except (OSError, subprocess.SubprocessError):
                try:
                    proc.kill()
                except OSError:
                    pass

        if first_word is None:
            return ""
        tell("understanding")
        try:
            result = kaldi_json(kaldi.FinalResult())
        except ValueError:
            return ""
        text, self.last_confidence = _choose(result, bytes(audio), RATE)
        return text


# ------------------------------------------------------------ echo canceller
def links_ready(listing: str, capture: str = "zeta-talk-capture",
                playback: str = "zeta-talk-playback") -> bool:
    """From the output of `pw-link -l`: the echo canceller listens to a
    microphone (not to the monitor of the speakers, which the session manager
    falls back to when there is no microphone) and plays on an output."""
    port, microphone, speakers = "", False, False
    for line in listing.splitlines():
        if not line.strip():
            continue
        if not line[0].isspace():
            port = line.strip()
            continue
        peer = line.strip().lstrip("|<->").strip()
        if port.startswith(capture + ":") and ":monitor_" not in peer:
            microphone = True
        elif port.startswith(playback + ":"):
            speakers = True
    return microphone and speakers


# The canceller works in blocks of 10 ms (480 samples at 48 kHz). A device
# held to longer periods keeps the whole graph at that size, and then the
# cleaned microphone comes out garbled: in a VirtualBox machine (period 1024)
# Vosk heard one wrong word for a three-word question, with a 48 kHz device at the
# graph's own size it heard every word (9 Dec 2026).
CANCELLER_PERIOD_LIMIT = 512


def linked_devices(listing: str, capture: str = "zeta-talk-capture",
                   playback: str = "zeta-talk-playback") -> set:
    """From the output of `pw-link -l`: the names of the nodes the echo
    canceller's capture and playback are connected to."""
    port, names = "", set()
    for line in listing.splitlines():
        if not line.strip():
            continue
        if not line[0].isspace():
            port = line.strip()
            continue
        if port.startswith((capture + ":", playback + ":")):
            peer = line.strip().lstrip("|<->").strip()
            names.add(peer.rsplit(":", 1)[0])
    return names


def coarse_devices(dump: list, names: set, limit: int = CANCELLER_PERIOD_LIMIT) -> list:
    """From `pw-dump`: the devices among `names` held to periods longer than
    `limit` samples (api.alsa.period-size), where the canceller garbles."""
    coarse = []
    for obj in dump if isinstance(dump, list) else []:
        props = ((obj or {}).get("info") or {}).get("props") or {}
        if props.get("node.name") in names:
            try:
                if int(props.get("api.alsa.period-size") or 0) > limit:
                    coarse.append(props["node.name"])
            except (TypeError, ValueError):
                pass
    return coarse


class EchoCancel:
    """PipeWire's echo canceller, for the length of one conversation.

    With it the microphone no longer hears ZETA's own voice from the
    speakers, so the person can talk over her. It is a separate `pipewire`
    process that only runs the echo-cancel module: it adds a source (the
    cleaned microphone) and a sink (where ZETA's voice must be played), and
    both disappear with the process. Nothing is loaded into the user's
    PipeWire service, and the two carry no priority, so they do not become
    the person's default devices. Nothing can stay behind: stop() ends the process,
    and so does the end of the program that started it, however it ends (a
    small shell holds a pipe from this program and ends the canceller when
    the pipe closes).
    """

    SOURCE = "zeta-talk-source"
    SINK = "zeta-talk-sink"
    # $@ is the canceller; it is ended when standard input closes
    _GUARD = ('exec 3<&0; "$@" & pid=$!; { read -r _ <&3; kill "$pid" 2>/dev/null; } & '
              'wait "$pid"')
    _MODULES = ("/usr/lib/*/pipewire-0.3/libpipewire-module-echo-cancel.so",
                "/usr/lib/*/spa-0.2/aec/libspa-aec-webrtc.so")
    _CONFIG = """\
# Written by ZETA RAYS for a voice conversation (intelligence/voice.py).
context.properties = {
    log.level = 0
}
context.spa-libs = {
    audio.convert.* = audioconvert/libspa-audioconvert
    support.*       = support/libspa-support
}
context.modules = [
    { name = libpipewire-module-rt
        args = { nice.level = -11 }
        flags = [ ifexists nofail ]
    }
    { name = libpipewire-module-protocol-native }
    { name = libpipewire-module-client-node }
    { name = libpipewire-module-adapter }
    { name = libpipewire-module-echo-cancel
        args = {
            library.name = aec/libspa-aec-webrtc
            monitor.mode = false
            capture.props = {
                node.name = "zeta-talk-capture"
                node.passive = true
            }
            source.props = {
                node.name = "%(source)s"
                node.description = "ZETA (microphone without echo)"
            }
            sink.props = {
                node.name = "%(sink)s"
                node.description = "ZETA (voice)"
            }
            playback.props = {
                node.name = "zeta-talk-playback"
                node.passive = true
            }
        }
    }
]
"""

    def __init__(self):
        self._proc: subprocess.Popen | None = None
        self._path = ""

    @classmethod
    def supported(cls) -> bool:
        """The programs and the modules are installed."""
        return (shutil.which("pipewire") is not None and shutil.which("pw-cli") is not None
                and shutil.which("pw-link") is not None
                and all(glob.glob(pattern) for pattern in cls._MODULES))

    def running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def start(self, timeout: float = 2.0) -> bool:
        """Start the canceller. True when its source and sink are there,
        connected to the microphone and the speakers, and those devices work
        in periods it can handle (False: the conversation takes turns)."""
        if self.running():
            return True
        if not self.supported():
            return False
        runtime = os.path.join(os.environ.get("XDG_RUNTIME_DIR") or "/run/user/%d" % os.getuid(),
                               "zeta")
        try:
            os.makedirs(runtime, mode=0o700, exist_ok=True)
            self._path = os.path.join(runtime, "talk-echo-cancel.conf")
            with open(self._path, "w", encoding="utf-8") as f:
                f.write(self._CONFIG % {"source": self.SOURCE, "sink": self.SINK})
            self._proc = subprocess.Popen(
                ["sh", "-c", self._GUARD, "zeta-talk-echo", "pipewire", "-c", self._path],
                stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError:
            self.stop()
            return False
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if not self.running():
                break
            if self._nodes_present() and self._linked():
                if self._coarse():
                    break                 # it would garble the person's words
                return True
            time.sleep(0.15)
        self.stop()
        return False

    def _nodes_present(self) -> bool:
        try:
            out = subprocess.run(["pw-cli", "ls", "Node"], capture_output=True, text=True,
                                 timeout=3).stdout
        except (OSError, subprocess.SubprocessError):
            return False
        return self.SOURCE in out and self.SINK in out

    def _linked(self) -> bool:
        """The session manager connected the canceller to a real microphone
        and to the speakers. Without these links nothing played on its sink
        would ever be heard, so the conversation must do without it."""
        try:
            out = subprocess.run(["pw-link", "-l"], capture_output=True, text=True,
                                 timeout=3).stdout
        except (OSError, subprocess.SubprocessError):
            return False
        return links_ready(out)

    def _coarse(self) -> bool:
        """The microphone or the speakers it is connected to run in periods
        too long for the canceller (see CANCELLER_PERIOD_LIMIT)."""
        try:
            listing = subprocess.run(["pw-link", "-l"], capture_output=True, text=True,
                                     timeout=3).stdout
            names = linked_devices(listing)
            if not names:
                return False
            dump = json.loads(subprocess.run(["pw-dump"], capture_output=True, text=True,
                                             timeout=5).stdout or "[]")
        except (OSError, subprocess.SubprocessError, ValueError):
            return False
        return bool(coarse_devices(dump, names))

    def stop(self) -> None:
        proc, self._proc = self._proc, None
        if proc is not None:
            try:
                proc.stdin.close()            # the shell ends the canceller, then itself
                proc.wait(timeout=3)
            except (OSError, ValueError, subprocess.SubprocessError):
                try:
                    proc.kill()
                    proc.wait(timeout=2)
                except (OSError, subprocess.SubprocessError):
                    pass
        if self._path:
            try:
                os.unlink(self._path)
            except OSError:
                pass
            self._path = ""
