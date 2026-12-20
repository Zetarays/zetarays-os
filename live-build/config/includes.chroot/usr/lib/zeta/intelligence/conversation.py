# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS Intelligence: a voice conversation.

Press one key, talk, ZETA answers by voice and listens again by herself,
until the person says goodbye or stays silent. Everything is local: the
microphone is heard by Vosk, the answer comes from the local model and is
read by the voice of this computer.

Conversation is a small state machine, independent from the interface:

    idle -> listening -> thinking -> speaking -> listening -> ... -> idle

It tells what happens through callbacks, called from its own threads (a GTK
window passes them on with GLib.idle_add):

    on_state(state)     "idle" | "listening" | "thinking" | "speaking"
    on_heard(text)      what the person said
    on_reply(chunk)     what ZETA says, piece by piece as it is written
    on_answer(answer, turn)   then the complete text, with Assistant.last_turn
                        ({} for her own phrases: a goodbye, "say it again")
    on_end(reason)      "goodbye" | "silence" | "stopped" | "once" | "error" |
                        "busy" | "unavailable"; `message` says more when the
                        conversation could not start or failed

It ends on a goodbye phrase (language data: conversation.json), on `idle`
seconds of silence after ZETA finished speaking, on stop() or press() (the
key, Escape), or on an error, which is said aloud once in plain words.

press() is the key: while ZETA speaks it stops her and listens at once; in
every other state it ends the conversation. When PipeWire's echo canceller
can be started (voice.EchoCancel), talking over ZETA does the same as the
key; otherwise the microphone is closed while she speaks (half duplex).

One conversation at a time for each user: a lock file under
$XDG_RUNTIME_DIR/zeta. During the conversation the voice stays loaded
(speech.Session) and the model is asked for spoken answers (context.turn_note);
when it ends, the synthesizer, the echo canceller and the recording are all
gone: nothing keeps running.
"""
from __future__ import annotations

import fcntl
import json
import os
import re
import signal
import threading
import time

from i18n import speaking, tr
from i18n_data import load

IDLE = 12.0                 # seconds of silence after ZETA spoke that end the conversation
TAIL = 0.25                 # half duplex: the room is quiet again this long after her voice
UNCLEAR = 0.55              # below this confidence ZETA asks to repeat (as the microphone button)
SETTINGS = os.path.expanduser("~/.config/zeta/conversation.json")

_DATA = load("conversation")


# ----------------------------------------------------------------- settings
def settings() -> dict:
    """{"idle": seconds, "barge_in": bool} from ~/.config/zeta/conversation.json;
    a missing or damaged file gives the defaults."""
    out = {"idle": IDLE, "barge_in": True}
    try:
        with open(SETTINGS, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return out
    if isinstance(data, dict):
        idle = data.get("idle")
        if isinstance(idle, (int, float)) and not isinstance(idle, bool):
            out["idle"] = float(min(120.0, max(3.0, idle)))
        if isinstance(data.get("barge_in"), bool):
            out["barge_in"] = data["barge_in"]
    return out


# ------------------------------------------------------------------ goodbye
def _plain(text: str) -> str:
    """Lower case, no punctuation (the apostrophe stays), single spaces."""
    text = (text or "").lower().replace("’", "'")
    return " ".join(re.sub(r"[^\w' ]+", " ", text).split())


def _alternatives(phrases) -> str:
    return "|".join(re.escape(_plain(p)) for p in sorted(phrases, key=len, reverse=True))


def _goodbye_pattern(lang: str):
    bye = _alternatives(_DATA["goodbye"][lang])
    filler = _alternatives(_DATA["fillers"].get(lang, []))
    either = "%s|%s" % (bye, filler) if filler else bye
    lead = r"(?:(?:%s)\s+)*" % filler if filler else ""
    return re.compile(r"%s(?:%s)(?:\s+(?:%s))*" % (lead, bye, either))


_GOODBYE = {lang: _goodbye_pattern(lang) for lang in _DATA["goodbye"]}
_INTERRUPT = {lang: frozenset(_plain(w) for w in words) for lang, words in _DATA["interrupt"].items()}


def is_goodbye(text: str) -> bool:
    """The whole sentence is a goodbye ("that's all, thanks", "ok goodbye"):
    a goodbye phrase, with nothing around it but words such as "ok" or
    "thanks". "Stop the music" is not one."""
    words = _plain(text)
    if not words or len(words.split()) > 8:
        return False
    return any(p.fullmatch(words) for p in _GOODBYE.values())


def only_interrupts(text: str) -> bool:
    """Nothing but words that mean "stop talking" ("stop", "wait")."""
    words = _plain(text).split()
    return bool(words) and any(all(w in known for w in words) for known in _INTERRUPT.values())


def first_request(text: str) -> str:
    """The request passed with `zeta-core --talk --first TEXT`: one line of
    at most 200 characters, "" when it is empty or only a goodbye."""
    text = " ".join(str(text or "").split())[:200]
    return "" if not text or is_goodbye(text) else text


# --------------------------------------------------------- one at a time
def lock_path() -> str:
    runtime = os.environ.get("XDG_RUNTIME_DIR") or "/run/user/%d" % os.getuid()
    return os.path.join(runtime, "zeta", "conversation.lock")


def running():
    """(pid, takes_signal) of the process holding this user's conversation,
    or None when there is none."""
    try:
        f = open(lock_path(), "r+")
    except OSError:
        return None
    with f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            parts = f.read(64).split()
            if parts and parts[0].isdigit():
                return int(parts[0]), parts[1:] == ["key"]
            return 0, False
        fcntl.flock(f, fcntl.LOCK_UN)
    return None


def press_running() -> bool:
    """Tell the conversation of another program that the key was pressed
    (it is sent SIGUSR1, only if it said it handles it). False: there is
    none, or it can't be told."""
    holder = running()
    if not holder or not holder[0] or not holder[1] or holder[0] == os.getpid():
        return False
    try:
        if os.stat("/proc/%d" % holder[0]).st_uid != os.getuid():
            return False
        os.kill(holder[0], signal.SIGUSR1)
        return True
    except OSError:
        return False


# ------------------------------------------------------------ conversation


def _action_mood(since: float):
    """The mood (voice_mood) of the action run since `since`, if any."""
    try:
        from .agent import agent
        from . import voice_mood
        return voice_mood.of_action(agent.last_action(since))
    except Exception:  # noqa: BLE001 - the voice stays neutral
        return None

class Conversation:
    """One voice conversation (see the module notes). run() holds it in the
    calling thread; start() runs it in a thread of its own."""

    def __init__(self, assistant=None, *, on_state=None, on_heard=None, on_reply=None,
                 on_answer=None, on_end=None, confirm=None, consent=None,
                 idle: float | None = None, once: bool = False, takes_signal: bool = False,
                 listener=None, voice=None, echo=None, missing=None, lock: bool = True,
                 first: str = ""):
        """`confirm` and `consent` are passed to Assistant.respond (actions
        that change the system, «Search the web?»); without them nothing is
        confirmed. `once`: one turn only. `takes_signal`: this program
        handles SIGUSR1 as the key (see press_running). `first`: a request
        already heard ("Hey ZETA, what time is it" in one breath, wake.py): the
        first turn answers it without listening first (first_request()).

        For tests: `listener` (voice.Listener), `voice` (speech.Session),
        `echo` (voice.EchoCancel, False for none), `missing` (a function
        that says what is missing to start, "" for nothing) and `lock`.
        """
        chosen = settings()
        self.assistant = assistant
        self.on_state, self.on_heard, self.on_reply = on_state, on_heard, on_reply
        self.on_answer, self.on_end = on_answer, on_end
        self.confirm, self.consent = confirm, consent
        self.idle = float(idle) if idle else chosen["idle"]
        self.once = once
        self.takes_signal = takes_signal
        self.listener, self.voice = listener, voice
        self.echo = echo if echo is not None else (None if chosen["barge_in"] else False)
        self._missing = missing
        self._use_lock = lock
        self.state = "idle"
        self.message = ""             # why it could not start, or what went wrong
        self.duplex = False           # the person can talk over ZETA (echo canceller on)
        self._guard = threading.Lock()
        self._stopping = False
        self._reason = "stopped"
        self._interrupted = False
        self._stream = None           # the reply being spoken
        self._done = None             # set when it has been spoken (or stopped)
        self._lock_file = None
        self._thread = None
        self._lang = None             # language of ZETA's own phrases
        self._first = first_request(first)

    # --- from the interface (any thread) ---------------------------------------
    def start(self) -> None:
        self._thread = threading.Thread(target=self.run, daemon=True)
        self._thread.start()

    def active(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def press(self) -> None:
        """The key, or Escape: while ZETA speaks, stop her and listen at
        once; otherwise end the conversation."""
        if self.state == "speaking":
            self.interrupt()
        else:
            self.stop()

    def interrupt(self) -> None:
        """Stop ZETA's voice (and the answer still being written)."""
        with self._guard:
            self._interrupted = True
            stream, done = self._stream, self._done
        self._quiet(stream, done)

    def stop(self, reason: str = "stopped") -> None:
        """End the conversation now."""
        with self._guard:
            if not self._stopping:
                self._stopping = True
                self._reason = reason
            stream, done = self._stream, self._done
        if self.listener is not None:
            self.listener.stop()
        self._quiet(stream, done)

    def _quiet(self, stream, done) -> None:
        assistant = self.assistant
        if assistant is not None:
            try:
                assistant.cancel()
            except Exception:  # noqa: BLE001 - a reply already over: nothing to cancel
                pass
        if stream is not None:
            stream.cancel()
        if done is not None:
            done.set()

    # --- the conversation -----------------------------------------------------
    def run(self) -> str:
        """The whole conversation. Returns the reason it ended."""
        reason = "error"
        try:
            reason = self._run()
        except Exception as e:  # noqa: BLE001 - said aloud once, then the end
            self._failed(e)
        finally:
            self._close()
            self._set_state("idle")
            if self.on_end:
                self.on_end(reason)
        return reason

    def _run(self) -> str:
        if self._use_lock and not self._take_lock():
            self.message = tr("A voice conversation is already in progress.")
            return "busy"
        missing = self._missing() if self._missing else self._what_is_missing()
        if missing:
            self.message = missing
            if not self._missing:
                self._tell(missing)
            return "unavailable"
        self._open()
        done = None           # the reply still being spoken
        unclear = 0
        while not self._stopping:
            if self._first:
                text, self._first, confidence = self._first, "", 1.0
            else:
                text = self._listen(done)
                confidence = getattr(self.listener, "last_confidence", 0.0)
            done = None
            if self._stopping:
                break
            if not text:
                return "silence"
            if confidence and confidence < UNCLEAR and unclear < 2 and not is_goodbye(text):
                # better to ask than to answer something that was not said
                unclear += 1
                with speaking(self._lang):
                    sorry = tr("Sorry, I didn't catch that. Can you say it again?")
                done = self._say(sorry)
                continue
            unclear = 0
            if self.on_heard:
                self.on_heard(text)
            if is_goodbye(text):
                if getattr(self.listener, "barged", False) and only_interrupts(text):
                    continue          # "stop" said over her voice: she is quiet, go on
                with speaking(self._lang):
                    bye = tr("See you later.")
                self._wait(self._say(bye))
                return "goodbye"
            done, failed = self._reply(text)
            if failed:
                self._wait(done)
                return "error"
            if self.once:
                self._wait(done)
                return "once"
        return self._reason

    def _what_is_missing(self) -> str:
        """"" when a conversation can start, else what is missing, in words."""
        from . import speech, voice
        status = voice.status()
        if not status["available"] or not status["source"]:
            return voice.why_unavailable()
        if not speech.available():
            return speech.why_unavailable()
        return ""

    def _tell(self, text: str) -> None:
        """The conversation cannot start: say why aloud, once, if there is a
        voice to say it with (the interface shows `message` in any case)."""
        from . import speech
        try:
            done = threading.Event()
            if not speech.say(text, on_done=done.set):
                return
            while not done.wait(0.1):
                if self._stopping:
                    speech.stop()
                    return
        except Exception:  # noqa: BLE001 - the message is still shown
            pass

    def _open(self) -> None:
        from . import speech, voice
        if self.assistant is None:
            from .assistant import Assistant
            self.assistant = Assistant()
        lang = voice.chosen_language()
        self._lang = lang if lang in ("it", "en") else None
        # spoken answers, in the language the person is heard in (context.turn_note)
        self.assistant.spoken = self._lang or True
        if self.voice is None:
            self.voice = speech.Session()
        self.voice.open()                     # the voice loads while the person talks
        threading.Thread(target=self._warm_up, daemon=True).start()
        threading.Thread(target=voice.preload, daemon=True).start()     # the speech model, once
        if self.echo is None:
            self.echo = voice.EchoCancel()
        self.duplex = bool(self.echo and self.echo.start())
        if self.duplex:
            self.voice.target = self.echo.SINK        # her voice goes through the canceller
        if self.listener is None:
            self.listener = voice.Listener(self.echo.SOURCE if self.duplex else None)

    def _warm_up(self) -> None:
        """A question is coming: have the model in memory for it."""
        try:
            provider = self.assistant.provider
            if provider.available():
                provider.preload()
        except Exception:  # noqa: BLE001 - the first question loads it anyway
            pass

    def _listen(self, done) -> str:
        """The person's turn. `done`: the reply still being spoken, if any."""
        duplex = self.duplex and done is not None and not done.is_set()
        if done is not None and not duplex:
            # half duplex: the microphone stays closed while she speaks
            self._wait(done)
            if self._stopping:
                return ""
            if not self._interrupted:
                time.sleep(TAIL)
        with self._guard:
            self._interrupted = False
            stream = self._stream
        if not duplex:
            from . import voice
            voice.preload()           # the first turn: she says she listens once the model is in memory
            self._set_state("listening")

        def barge():
            if stream is not None:
                stream.cancel()
            done.set()
            self._set_state("listening")

        def heard(state):
            if state == "waiting":
                self._set_state("listening")

        if duplex:
            return self.listener.listen(wait=self.idle, on_state=heard,
                                        speaking=lambda: not done.is_set(), on_barge=barge)
        return self.listener.listen(wait=self.idle, on_state=heard)

    def _reply(self, text: str):
        """ZETA's turn: think, speak. Returns (done, failed): the event set
        when she has finished speaking, and whether the answer was an error
        (said aloud: the conversation ends after it)."""
        self._set_state("thinking")
        done = threading.Event()
        stream = self._new_stream(done)
        streamed = []

        def on_text(chunk):
            streamed.append(chunk)
            if self.on_reply:
                self.on_reply(chunk)
            stream.feed(chunk)

        asked = time.time()
        answer = self.assistant.respond(text, confirm=self.confirm, consent=self.consent,
                                        on_text=on_text)
        turn = dict(getattr(self.assistant, "last_turn", None) or {})
        if self._interrupted or self._stopping or turn.get("canceled"):
            stream.cancel()
            done.set()
            return done, False
        if not streamed:
            # an answer that came whole: a command's report, an error
            if self.on_reply:
                self.on_reply(answer)
            stream.mood = _action_mood(asked)    # the voice of what she just did
            stream.feed(answer)
        if self.on_answer:
            self.on_answer(answer, turn)
        stream.finish()
        return done, bool(turn.get("error"))

    def _new_stream(self, done):
        stream = self.voice.stream(None, on_done=done.set,
                                   on_audio=lambda: self._speaking(done))
        if stream is None:
            from . import speech
            raise RuntimeError(speech.why_unavailable() or tr("The voice isn't available."))
        with self._guard:
            self._stream, self._done = stream, done
            self._interrupted = False
        return stream

    def _speaking(self, done) -> None:
        if not done.is_set() and not self._interrupted and not self._stopping:
            self._set_state("speaking")

    def _say(self, text: str):
        """ZETA says one of her own phrases. Returns the event set when she
        has finished."""
        done = threading.Event()
        stream = self._new_stream(done)
        if self.on_reply:
            self.on_reply(text)
        if self.on_answer:
            self.on_answer(text, {})
        stream.feed(text)
        stream.finish()
        return done

    def _wait(self, done) -> None:
        """Until the voice has finished, or was stopped."""
        while not done.wait(0.1):
            if self._stopping or self._interrupted:
                return

    def _failed(self, error: Exception) -> None:
        """Something broke: say it once, in plain words."""
        from . import voice
        if isinstance(error, voice.MicrophoneError):
            self.message = str(error)
        else:
            with speaking(self._lang):
                self.message = tr("Something went wrong, so I'm stopping here: {error}").format(
                    error=error)
        try:
            if self.voice is not None and not self._stopping:
                done = threading.Event()
                if self.voice.say(self.message, on_done=done.set):
                    done.wait(20)
        except Exception:  # noqa: BLE001 - it is already an error
            pass

    # --- state, cleanup ---------------------------------------------------------
    def _set_state(self, state: str) -> None:
        with self._guard:
            if state == self.state:
                return
            self.state = state
        if self.on_state:
            self.on_state(state)

    def _close(self) -> None:
        """Nothing stays behind: voice, echo canceller, recording, lock."""
        with self._guard:
            stream, self._stream = self._stream, None
        for step in ((lambda: self.listener.stop()) if self.listener is not None else None,
                     (lambda: stream.cancel()) if stream is not None else None,
                     (lambda: self.voice.close()) if self.voice is not None else None,
                     (lambda: self.echo.stop()) if self.echo else None):
            if step is None:
                continue
            try:
                step()
            except Exception:  # noqa: BLE001 - keep closing the rest
                pass
        if self.assistant is not None:
            self.assistant.spoken = False
        self._drop_lock()

    def _take_lock(self) -> bool:
        path = lock_path()
        try:
            os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
            f = open(path, "a+")
        except OSError:
            return True               # no runtime folder: nothing to share a lock with
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            f.close()
            return False
        f.seek(0)
        f.truncate()
        f.write("%d%s\n" % (os.getpid(), " key" if self.takes_signal else ""))
        f.flush()
        self._lock_file = f
        return True

    def _drop_lock(self) -> None:
        f, self._lock_file = self._lock_file, None
        if f is None:
            return
        try:
            f.seek(0)
            f.truncate()
            fcntl.flock(f, fcntl.LOCK_UN)
            f.close()
        except OSError:
            pass
