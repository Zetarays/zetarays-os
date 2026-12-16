# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS Intelligence: "Hey ZETA", the optional wake phrase (5.0).

Off by default. Settings › AI › Voice turns it on: that enables and starts
the user unit zeta-wake.service (usr/libexec/zeta-wake), and turning it off
disables and stops it. Nothing listens while the switch is off.

While on, the spotter records 16 kHz mono with pw-record (a stream named
"ZETA", so the bar's microphone indicator shows it) and gives the audio to
the offline recognizer (Vosk, the model already in the image) in grammar
mode: the only words it can hear are the wake phrases of the language
(i18n-data/wake.json) and "[unk]" for everything else. A quiet room costs
almost nothing: a level gate passes audio to the recognizer only while
someone is speaking. On the phrase: a short sound, then `zeta-core --talk`.

It pauses (the recorder is stopped, the microphone is free) while:
  - the screen is locked (the flag file of the hyprlock wrapper);
  - the computer is on battery below 20%;
  - a voice conversation or a dictation holds the microphone (their lock
    files under $XDG_RUNTIME_DIR/zeta);
and resumes by itself after. Everything is driven by events (inotify on the
runtime folders, UPower's signals on laptops): no polling loop.

This module holds the logic (phrases, matching, the gate, the pause rules,
the commands); the process is usr/libexec/zeta-wake. No audio and no text
leave the computer, nothing is written to disk but a small state file in
the runtime folder that Settings reads.
"""
from __future__ import annotations

import array
import json
import os
import re
import shutil
import subprocess
from collections import deque

from i18n import tr
from i18n_data import load

UNIT = "zeta-wake.service"
RATE = 16000
CHUNK = 3200                    # 0.1 s of 16-bit mono audio
LOW_BATTERY = 20                # percent: below it, on battery, the spotter pauses
MIN_CONFIDENCE = 0.70           # first check: every word of the phrase at least this sure (docs/AI.md)
TALK_GRACE = 20.0               # seconds to wait for the conversation to take the microphone
POWER_SUPPLY = "/sys/class/power_supply"
CHIME = ("/usr/share/sounds/freedesktop/stereo/message.oga",
         "/usr/share/sounds/freedesktop/stereo/bell.oga")
ZETA_CORE = "/usr/local/bin/zeta-core"

# The properties of the recording stream. The microphone indicator of the bar
# (Waybar's privacy module) shows application.name and its icon, the same as
# voice.py's recorder; node.name lets tools and tests find this stream.
STREAM = {"application.name": "ZETA", "application.icon-name": "zeta-ai",
          "application.id": "zeta-wake", "node.name": "zeta-wake", "media.name": "zeta-wake"}

# Pause reasons, most important first (the one shown is the first that holds).
LOCKED, BATTERY, CONVERSATION, DICTATION = "locked", "battery", "conversation", "dictation"
MICROPHONE = "microphone"        # a lock name only: its pause reads as CONVERSATION


def _runtime() -> str:
    return os.environ.get("XDG_RUNTIME_DIR") or "/run/user/%d" % os.getuid()


def runtime_dir() -> str:
    """ZETA's runtime folder, where the conversation and dictation locks live."""
    return os.path.join(_runtime(), "zeta")


def screen_flag() -> str:
    """Exists while the screen is locked (usr/local/bin/hyprlock writes it)."""
    return os.path.join(_runtime(), "zeta-screen-locked")


def lock_files() -> dict:
    """reason -> lock file of what holds the microphone."""
    d = runtime_dir()
    return {CONVERSATION: os.path.join(d, "conversation.lock"),
            DICTATION: os.path.join(d, "dictate.lock"),
            # the microphone button of ZETA's window (one sentence): it pauses
            # the spotter like a conversation does
            MICROPHONE: os.path.join(d, "microphone.lock")}


def state_path() -> str:
    return os.path.join(runtime_dir(), "wake.json")


# ------------------------------------------------------------------ phrases
def _plain(text: str) -> str:
    text = re.sub(r"[^\w' ]+", " ", (text or "").lower())
    return " ".join(text.split())


def phrases(lang: str) -> list:
    """The wake phrases of a language (English when it has none)."""
    data = load("wake")["phrases"]
    return [_plain(p) for p in data.get(lang) or data["en"]]


def grammar(lang: str) -> str:
    """The recognizer's grammar: the phrases and "[unk]" for anything else."""
    return json.dumps(phrases(lang) + ["[unk]"], ensure_ascii=False)


def heard(result: dict, wanted: list, min_confidence: float = MIN_CONFIDENCE) -> str:
    """The wake phrase in a Vosk result, or "". Every word of the phrase must
    be there, in order, next to each other and each at least
    `min_confidence` sure. A result without word details (SetWords off) is
    matched on its text alone."""
    words = result.get("result")
    if words is None:
        text = " %s " % _plain(result.get("text", ""))
        return next((p for p in wanted if " %s " % p in text), "")
    said = [(_plain(w.get("word", "")), float(w.get("conf", 0.0))) for w in words]
    for p in wanted:
        parts = p.split()
        n = len(parts)
        for i in range(len(said) - n + 1):
            window = said[i:i + n]
            if [w for w, _c in window] == parts and min(c for _w, c in window) >= min_confidence:
                return p
    return ""


# --------------------------------------------------------------------- gate
def level(data: bytes) -> int:
    """Average absolute level of 16-bit audio (0 = silence)."""
    samples = array.array("h")
    samples.frombytes(data[: len(data) // 2 * 2])
    if not samples:
        return 0
    return sum(map(abs, samples)) // len(samples)


class Gate:
    """Passes audio to the recognizer only while someone may be speaking.

    The noise floor of the room is followed (down at once, up slowly); a
    chunk louder than `factor` times the floor (and than `minimum`) opens the
    gate with the half second before it, and `hang` quiet chunks close it.
    push() returns (chunks for the recognizer, True when the gate just
    closed: time to ask for the final result)."""

    def __init__(self, minimum: int = 60, factor: float = 2.5, preroll: int = 5, hang: int = 10):
        self.minimum, self.factor, self.preroll, self.hang = minimum, factor, preroll, hang
        self.floor = None
        self.open = False
        self.quiet = 0
        self._before = []

    def threshold(self) -> float:
        return max(self.minimum, (self.floor or 0) * self.factor)

    def push(self, chunk: bytes):
        v = level(chunk)
        loud = v > self.threshold()
        if self.floor is None or v < self.floor:
            self.floor = v
        elif not self.open:
            self.floor += (v - self.floor) * 0.02
        if self.open:
            self.quiet = 0 if loud else self.quiet + 1
            if self.quiet >= self.hang:
                self.open = False
                self._before = []
                return [chunk], True
            return [chunk], False
        if loud:
            self.open, self.quiet = True, 0
            out, self._before = self._before + [chunk], []
            return out, False
        self._before = (self._before + [chunk])[-self.preroll:]
        return [], False


def confirmed(transcript: str, lang: str) -> bool:
    """The second check: in what the full recognizer (every word of the
    language, no grammar) heard, the name comes right after a calling word
    (the "leads" of wake.json: the first word of the phrase and the short
    words the recognizer often hears in its place). Near misses become other
    words here: another name after the calling word, or the name inside an
    ordinary sentence ("the zeta function")."""
    data = load("wake")
    names = set(data["names"].get(lang) or data["names"]["en"])
    leads = set(data["leads"].get(lang) or data["leads"]["en"])
    words = _plain(transcript).split()
    return any(w in names and i > 0 and words[i - 1] in leads for i, w in enumerate(words))


def second_check(lang: str) -> bool:
    """Whether the phrase must be confirmed by the full recognizer. Measured
    per language (docs/AI.md): the Italian model writes the name and turns
    near misses into other words; the small English model almost never
    writes "zeta" even when it was said, so English relies on the grammar
    alone."""
    return bool(load("wake").get("second_check", {}).get(lang, False))


def words_after(result: dict, phrase: str) -> int:
    """How many words the grammar heard after the phrase ([unk] for any
    word it does not know): more than none means a request followed."""
    words = [_plain(w.get("word", "")) or w.get("word", "") for w in result.get("result") or []]
    if not words:
        words = (result.get("text") or "").split()
    parts = phrase.split()
    for i in range(len(words) - len(parts) + 1):
        if [_plain(w) for w in words[i:i + len(parts)]] == parts:
            return len(words) - i - len(parts)
    return 0


MAX_REQUEST = 200                  # characters passed on as the first request


def after_wake(transcript: str, lang: str) -> str:
    """The request said after the wake phrase in the same breath: "hey zeta
    what time is it" -> "what time is it". The name is found after a calling
    word (wake.json "names" and "leads"); when the recognizer wrote some
    other word for the name (the small English model rarely writes "zeta"),
    a calling word at the start and the word after it are the phrase.
    Only letters, digits, apostrophes and spaces are kept: the text goes
    on a command line. "" when nothing (or only one word) follows."""
    data = load("wake")
    names = set(data["names"].get(lang) or data["names"]["en"])
    leads = set(data["leads"].get(lang) or data["leads"]["en"])
    words = _plain(transcript).split()
    rest = None
    for i, w in enumerate(words):
        if w in names and i > 0 and words[i - 1] in leads:
            rest = words[i + 1:]
            break
    if rest is None and len(words) >= 3 and words[0] in leads:
        rest = words[2:]
    if not rest:
        return ""
    text = " ".join(re.sub(r"[^\w' ]+", " ", " ".join(rest)).replace("'", "’").split())
    if len(text) > MAX_REQUEST:
        text = text[:MAX_REQUEST].rsplit(" ", 1)[0]
    return text if len(text.split()) >= 2 else ""


class Spotter:
    """The recognizer in grammar mode behind the gate. feed(chunk) returns
    the phrase heard, or "". `recognizer` is a vosk.KaldiRecognizer-like
    object (tests give a fake). `transcribe(audio) -> text`, when given, is
    the second check: the audio of the utterance where the phrase was found
    is heard again by the full recognizer and the phrase counts only when
    confirmed(text, lang) agrees.

    "Hey ZETA, what time is it" in one breath (5.1): when the grammar heard
    words after the phrase ([unk] after it), the request is what the full
    recognizer heard after the name (`request`, after_wake()); the second
    check's transcript is used when there is one, else `follow(audio)`."""

    MAX_UTTERANCE = 8 * RATE * 2       # the last 8 s are enough for the second check
    KEPT = 50                          # results kept: the listener runs all day

    def __init__(self, recognizer, wanted: list, gate: Gate | None = None,
                 min_confidence: float = MIN_CONFIDENCE, transcribe=None, lang: str = "en",
                 follow=None):
        self.rec = recognizer
        self.wanted = wanted
        self.gate = gate
        self.min_confidence = min_confidence
        self.transcribe = transcribe
        self.follow = follow
        self.request = ""                          # what was said after the phrase, in one breath
        self.lang = lang
        self.utterance = bytearray()
        self.results = deque(maxlen=self.KEPT)     # the latest final results (the bench reads them)
        self.rejected = deque(maxlen=self.KEPT)    # (phrase, transcript) the second check refused

    def _check(self, text: str) -> str:
        try:
            r = json.loads(text)
        except ValueError:
            # numbers printed with a decimal comma (a non-C LC_NUMERIC):
            # see voice.kaldi_json
            try:
                r = json.loads(re.sub(r"(?<=\d),(?=\d)", ".", text))
            except ValueError:
                r = {}
        audio, self.utterance = bytes(self.utterance), bytearray()
        if r.get("text"):
            self.results.append(r)
        found = heard(r, self.wanted, self.min_confidence)
        said = None
        if found and self.transcribe is not None:
            said = self.transcribe(audio)
            r["second"] = said
            if not confirmed(said, self.lang):
                self.rejected.append((found, said))
                return ""
        self.request = ""
        if found and words_after(r, found):
            if said is None and self.follow is not None:
                said = self.follow(audio)
            self.request = after_wake(said or "", self.lang)
        return found

    def feed(self, chunk: bytes) -> str:
        if self.gate is None:
            pieces, closed = [chunk], False
        else:
            pieces, closed = self.gate.push(chunk)
        found = ""
        for c in pieces:
            self.utterance += c
            if len(self.utterance) > self.MAX_UTTERANCE:
                del self.utterance[:len(self.utterance) - self.MAX_UTTERANCE]
            if self.rec.AcceptWaveform(c):
                found = found or self._check(self.rec.Result())
        if closed:
            found = found or self._check(self.rec.FinalResult())
        if found:
            self.reset()
        return found

    def reset(self) -> None:
        self.utterance = bytearray()
        try:
            self.rec.Reset()
        except AttributeError:
            self.rec.FinalResult()


def transcriber(model, rate: int = RATE):
    """transcribe(audio) for the second check: the full recognizer of the
    same model (already in memory), created for each check (rare)."""
    def transcribe(audio: bytes) -> str:
        import vosk
        k = vosk.KaldiRecognizer(model, rate)
        k.AcceptWaveform(audio)
        try:
            return json.loads(k.FinalResult()).get("text", "")
        except ValueError:
            return ""
    return transcribe


# --------------------------------------------------------------- pause rules
def battery_low(base: str = POWER_SUPPLY) -> bool:
    """True on battery below LOW_BATTERY. A plugged charger or a battery that
    is charging is never low; a desktop has no battery."""
    try:
        names = os.listdir(base)
    except OSError:
        return False
    low = False
    for name in sorted(names):
        d = os.path.join(base, name)
        kind = _read(os.path.join(d, "type"))
        if kind == "Mains" and _read(os.path.join(d, "online")) == "1":
            return False
        if kind == "Battery":
            status = _read(os.path.join(d, "status"))
            try:
                percent = int(_read(os.path.join(d, "capacity")) or "")
            except ValueError:
                continue
            if status == "Charging":
                return False
            if status in ("Discharging", "Not charging", "Unknown") and percent < LOW_BATTERY:
                low = True
    return low


def has_battery(base: str = POWER_SUPPLY) -> bool:
    try:
        return any(_read(os.path.join(base, n, "type")) == "Battery" for n in os.listdir(base))
    except OSError:
        return False


def _read(path: str) -> str:
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return ""


def held(path: str) -> bool:
    """True when another process holds the lock file (flock). Opened read
    only: the spotter watches writes in that folder and must not wake itself."""
    import fcntl
    try:
        f = open(path, "r")
    except OSError:
        return False
    with f:
        try:
            fcntl.flock(f, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except OSError:
            return True
        fcntl.flock(f, fcntl.LOCK_UN)
    return False


def pause_reason(locked: bool, low_battery: bool, conversation: bool, dictation: bool) -> str:
    """Why the spotter must not listen now ("" = it listens)."""
    if locked:
        return LOCKED
    if low_battery:
        return BATTERY
    if conversation:
        return CONVERSATION
    if dictation:
        return DICTATION
    return ""


def current_reason(base: str = POWER_SUPPLY, talk_pending: bool = False) -> str:
    locks = lock_files()
    return pause_reason(os.path.exists(screen_flag()), battery_low(base),
                        talk_pending or held(locks[CONVERSATION]) or held(locks[MICROPHONE]),
                        held(locks[DICTATION]))


# ------------------------------------------------------------------ commands
def recorder_command(target: str | None = None) -> list | None:
    """pw-record: raw 16 kHz mono, with the stream properties of ZETA."""
    if not shutil.which("pw-record"):
        return None
    props = "{ %s }" % " ".join('%s = "%s"' % kv for kv in STREAM.items())
    return (["pw-record", "--raw", "--rate=%d" % RATE, "--channels=1", "--format=s16", "-P", props]
            + (["--target", target] if target else []) + ["-"])


def chime_command() -> list | None:
    """The short sound that says ZETA heard her name."""
    if not shutil.which("pw-play"):
        return None
    path = next((p for p in CHIME if os.path.exists(p)), None)
    return ["pw-play", path] if path else None


def session_env(show_environment: str, base: dict | None = None) -> dict:
    """The environment for starting the conversation, from the output of
    `systemctl --user show-environment`: the spotter may have started before
    the desktop exported WAYLAND_DISPLAY and HYPRLAND_INSTANCE_SIGNATURE."""
    env = dict(base if base is not None else os.environ)
    wanted = ("WAYLAND_DISPLAY", "HYPRLAND_INSTANCE_SIGNATURE", "DISPLAY", "XDG_CURRENT_DESKTOP",
              "LANG", "LANGUAGE", "LC_ALL", "LC_MESSAGES", "PATH")
    for line in (show_environment or "").splitlines():
        key, sep, value = line.partition("=")
        if sep and key in wanted:
            if value.startswith("$'") and value.endswith("'"):
                continue                  # escaped value: keep ours
            env[key] = value
    return env


def talk_commands(first: str = "") -> list:
    """Ways to start the conversation, best first: through Hyprland, exactly
    as Super + J does (the window is the desktop's child at normal
    priority), else as a transient user unit. `first`: the request said in
    the same breath as the phrase (after_wake: words, digits, apostrophes
    and spaces only), passed as `--first`, quoted for the shell Hyprland
    runs the command with."""
    first = " ".join(re.sub(r"[^\w’ ]+", " ", first or "").split())[:MAX_REQUEST]
    if not first:
        return [["hyprctl", "dispatch", 'hl.dsp.exec_cmd("zeta-core --talk")'],
                ["systemd-run", "--user", "--quiet", "--collect", "--", ZETA_CORE, "--talk"]]
    return [["hyprctl", "dispatch", 'hl.dsp.exec_cmd("zeta-core --talk --first \'%s\'")' % first],
            ["systemd-run", "--user", "--quiet", "--collect", "--", ZETA_CORE, "--talk", "--first", first]]


def start_talk(run=subprocess.run, first: str = "") -> bool:
    """Start `zeta-core --talk` (with the request said in one breath, when
    there is one). True when one of the ways was accepted."""
    try:
        shown = run(["systemctl", "--user", "show-environment"], capture_output=True,
                    text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        shown = ""
    env = session_env(shown)
    for cmd in talk_commands(first):
        try:
            r = run(cmd, capture_output=True, text=True, timeout=10, env=env)
        except (OSError, subprocess.SubprocessError):
            continue
        out = (r.stdout or "").strip().lower()
        if r.returncode == 0 and (cmd[0] != "hyprctl" or out in ("", "ok")):
            return True
    return False


# ------------------------------------------------------- the switch (Settings)
def unit_command(on: bool) -> list:
    """The command the switch runs: the unit is enabled and started, or
    disabled and stopped; it is never left running while off."""
    return ["systemctl", "--user", "enable" if on else "disable", "--now", UNIT]


def set_enabled(on: bool, run=subprocess.run):
    """(ok, error text)."""
    try:
        r = run(unit_command(on), capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.SubprocessError) as e:
        return False, str(e)
    if r.returncode != 0:
        return False, (r.stderr or r.stdout or "").strip() or "systemctl: %d" % r.returncode
    return True, ""


def enabled(run=subprocess.run) -> bool:
    try:
        r = run(["systemctl", "--user", "is-enabled", UNIT], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return False
    return (r.stdout or "").strip() == "enabled"


# ------------------------------------------------------------- shared state
def write_state(state: str, reason: str = "") -> None:
    """listening / paused (with the reason) / unavailable (with the text)."""
    path = state_path()
    try:
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        from system import atomic_file
        with atomic_file(path) as f:
            json.dump({"state": state, "reason": reason, "pid": os.getpid()}, f)
    except OSError:
        pass


def clear_state() -> None:
    try:
        os.unlink(state_path())
    except OSError:
        pass


def read_state() -> dict:
    try:
        with open(state_path()) as f:
            s = json.load(f)
        os.kill(int(s.get("pid", 0)), 0)
        return s
    except (OSError, ValueError, TypeError, OverflowError):
        return {}


def describe(state: dict, on: bool) -> str:
    """The subtitle of the switch in Settings."""
    rule = tr("Paused on battery below 20% and while the screen is locked.")
    if not on:
        return tr("Off: nothing listens. When on, say “Hey ZETA” to start talking.") + " " + rule
    s = state.get("state")
    reason = state.get("reason", "")
    if s == "listening":
        return tr("On: listening for “Hey ZETA”. The microphone indicator stays on.") + " " + rule
    if s == "paused":
        return {LOCKED: tr("Paused while the screen is locked."),
                BATTERY: tr("Paused: on battery below 20%."),
                CONVERSATION: tr("Paused during the conversation."),
                DICTATION: tr("Paused during dictation.")}.get(reason, rule)
    if s == "unavailable":
        return reason or tr("Speech recognition isn't available.")
    return tr("On: starting.") + " " + rule


class MicrophoneHold:
    """Held by ZETA's window while its microphone button records one sentence:
    the "Hey ZETA" spotter pauses (zeta-wake watches this folder with
    inotify; writing the pid after the lock is what it sees). A context
    manager; any error just means no pause."""

    def __init__(self):
        self._f = None

    def __enter__(self):
        import fcntl
        path = lock_files()[MICROPHONE]
        try:
            os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
            f = open(path, "w")
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            f.write("%d\n" % os.getpid())
            f.flush()
            self._f = f
        except OSError:
            self._f = None
        return self

    def __exit__(self, *_exc):
        if self._f is not None:
            try:
                self._f.close()          # closing releases the lock (and is seen)
            except OSError:
                pass
            self._f = None
        return False
