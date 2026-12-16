#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for the voice conversation of 5.0 (usr/lib/zeta/intelligence:
conversation.py, the conversation parts of speech.py, speech_text.py,
voice.py and context.py; usr/libexec/zeta-kokoro --serve).

No microphone, no model, no audio: the recognizer, the assistant and the
voice are fakes written here; the synthesizer protocol is tested with the
real zeta-kokoro and a fake Kokoro module, the player is a script that
counts what it receives. The real thing (Vosk, the model, Kokoro, timings)
is measured in a container: .cache/v50/voice-loop/w1a, docs/AI.md "Voice".

    python3 tools/tests/test_conversation.py
"""
import json
import os
import shutil
import stat
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
CHROOT = os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot")
sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))
os.environ.setdefault("ZETA_I18N_DATA", os.path.join(CHROOT, "usr", "share", "zeta", "i18n-data"))
TMP = tempfile.mkdtemp(prefix="zeta-conversation-test-")
os.environ["HOME"] = TMP                       # nothing of the user's is read or written
os.environ["XDG_RUNTIME_DIR"] = os.path.join(TMP, "run")
os.makedirs(os.environ["XDG_RUNTIME_DIR"], mode=0o700)
for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG"):
    os.environ.pop(name, None)                 # ZETA's own phrases in English

from intelligence import context, conversation, speech, voice  # noqa: E402
from intelligence.speech_text import clause_cut, first_chunk  # noqa: E402

# the Italian sentences of this test are data: tools/tests/data/conversation.json
with open(os.path.join(HERE, "data", "conversation.json"), encoding="utf-8") as f:
    DATA = json.load(f)
passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
    else:
        failed += 1
        print("FAIL", name, detail)


def wait_for(cond, seconds=5.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.01)
    return cond()


# --- the first words of a reply (speech_text.first_chunk) ---------------------

def cut(text, final=False):
    c = first_chunk(text, final)
    return None if c is None else text[:c]


for text, expected in DATA["first"]:
    check("first_chunk %r" % text, cut(text) == expected, repr(cut(text)))
# the text is complete: whatever is there is said
for text, expected in DATA["first_final"]:
    check("first_chunk final %r" % text, cut(text, True) == expected, repr(cut(text, True)))
check("first_chunk waits for a whole word", cut(DATA["first_waits"]) is None)
# the rules do not depend on the language
check("first_chunk English", cut("A black hole is a region of space where") == "A black hole "
      and cut("Sure, here it is: the file") == "Sure, here it is: ")


# --- the pieces that follow (speech_text.clause_cut) ---------------------------

def clause(text, final=False, limit=0):
    c = clause_cut(text, final, limit)
    return None if c is None else text[:c]


for text, expected in DATA["clauses"]:
    check("clause_cut %r" % text, clause(text) == expected, repr(clause(text)))
check("clause_cut final", clause(DATA["clause_final"], True) == DATA["clause_final"])
for text, limit, expected in DATA["clause_limit"]:
    check("clause_cut limit %d %r" % (limit, text), clause(text, limit=limit) == expected,
          repr(clause(text, limit=limit)))
check("clause_cut no limit: waits", clause(DATA["clause_long"]) is None)
check("clause_cut English", clause("called Tycho, which was made") == "called Tycho, "
      and clause("which was made by a large meteorite that fell long ago", limit=6)
      == "which was made by a large ")


# --- Stream in conversation mode: what goes to the synthesizer ----------------

class Lines(speech.Stream):
    """A Stream that keeps its lines instead of starting a voice."""

    def __init__(self, conversation_mode):
        super().__init__("it", conversation=conversation_mode)
        self.lines = []

    def _write_line(self, clean):
        self.lines.append(clean)


def spoken_lines(reply, conversation_mode, step=3):
    s = Lines(conversation_mode)
    started = []
    s.on_audio = lambda: started.append(1)
    for i in range(0, len(reply), step):          # as the model writes it
        s.feed(reply[i:i + step])
    with s._lock:
        s._flush(final=True)
    return s.lines, started


REPLY = DATA["reply"]
check("conversation: long clauses are cut by default", 5 <= speech.TALK_PIECE_WORDS <= 12)
keep_words, speech.TALK_PIECE_WORDS = speech.TALK_PIECE_WORDS, 0
lines, started = spoken_lines(REPLY, True)
check("conversation: first line is the first words", lines[0] == DATA["reply_lines"][0], repr(lines))
check("conversation: no full stop added to the cut", not lines[0].endswith("."))
check("conversation: the rest follows clause by clause", lines == DATA["reply_lines"], repr(lines))
check("conversation: nothing lost", " ".join(lines) == REPLY, repr(lines))
check("conversation: on_audio once", started == [1])
plain, started = spoken_lines(REPLY, False)
check("outside a conversation: the first whole sentence, as before", plain == DATA["reply_plain"], repr(plain))
speech.TALK_PIECE_WORDS = DATA["reply_limit"][0]
lines, started = spoken_lines(REPLY, True)
speech.TALK_PIECE_WORDS = keep_words
check("conversation: a long clause is cut after some words, with no full stop",
      lines[2:4] == DATA["reply_limit"][1], repr(lines))
lines, _ = spoken_lines(DATA["short_clause"][0], True)
check("conversation: a short first clause is said whole", lines[0] == DATA["short_clause"][1], repr(lines))
lines, _ = spoken_lines(DATA["numbers"][0], True)
check("conversation: numbers are still read as words", lines[0].startswith(DATA["numbers"][1]), repr(lines))
lines, _ = spoken_lines(DATA["short_reply"][0], True)
check("conversation: a reply shorter than a clause", lines == DATA["short_reply"][1], repr(lines))
lines, _ = spoken_lines(DATA["code_reply"], True)
check("conversation: code is not read", lines and "ls" not in " ".join(lines), repr(lines))


# --- the note for the model (context.turn_note) -------------------------------

note = context.turn_note(reply_language="it", spoken=True).splitlines()
check("spoken note present", any(line.startswith("Voice conversation:") for line in note), repr(note))
check("reply language stays last", note[-1] == "Reply in Italian.", repr(note))
check("no spoken note outside a conversation",
      "Voice conversation" not in context.turn_note(reply_language="it"))
note = context.turn_note(spoken="it").splitlines()
check("heard language used when the question's is unclear", note[-1] == "Reply in Italian.", repr(note))
note = context.turn_note(reply_language="en", spoken="it").splitlines()
check("the question's own language wins", note[-1] == "Reply in English.", repr(note))
note = context.turn_note(spoken="it", always_language="Italian").splitlines()
check("no reply line when the language is fixed", note[-1].startswith("Voice conversation:"), repr(note))
for word in ("one or two short sentences", "no lists", "no Markdown", "no emoji"):
    check("spoken note asks for %s" % word, word in context.SPOKEN)
echo = "Sure. [" + context.turn_note(reply_language="it", spoken=True) + "]"
check("a copied note is still removed", context.strip_note_echo(echo) == "Sure.", context.strip_note_echo(echo))


# --- goodbye --------------------------------------------------------------------

for text in DATA["goodbye"]:
    check("goodbye %r" % text, conversation.is_goodbye(text))
for text in DATA["not_goodbye"]:
    check("not a goodbye %r" % text, not conversation.is_goodbye(text))
check("only interrupt words", all(conversation.only_interrupts(text) for text in DATA["interrupts"]))
check("more than interrupt words", not any(conversation.only_interrupts(text) for text in DATA["not_interrupts"]))


# --- the end of the person's turn (voice.Endpointer) ----------------------------

def run_endpointer(script, **kw):
    """script: (loud, partial, endpoint) for each 0.1 s chunk. The time (s)
    at which the turn is declared over, or None."""
    e = voice.Endpointer(["and", "that", "of"], **kw)
    for i, (loud, partial, endpoint) in enumerate(script):
        if e.feed(0.1, loud, partial, endpoint):
            return round((i + 1) * 0.1, 1)
    return None


SPEECH = [(True, "", False)] * 3 + [(True, "what is", False)] * 4 + [(True, "what is a black", False)] * 3
done = SPEECH + [(False, "what is a black", False), (False, "what is a black hole", False)] + \
    [(False, "what is a black hole", False)] * 20
check("silence and a stable partial end the turn after 0.6 s", run_endpointer(done) == 1.6, repr(run_endpointer(done)))
vosk_end = SPEECH + [(False, "what is a black hole", False)] * 4 + [(False, "what is a black hole", True)] * 10
check("Vosk's endpointer ends it sooner", run_endpointer(vosk_end) == 1.5, repr(run_endpointer(vosk_end)))
unfinished = SPEECH + [(False, "what is a black hole and", False)] * 5 + \
    [(False, "what is a black hole and", True)] * 20
check("an unfinished sentence keeps 1.1 s", run_endpointer(unfinished) == 2.1, repr(run_endpointer(unfinished)))
goes_on = SPEECH + [(False, "what is a black", False)] * 5 + [(True, "what is a black hole", False)] * 3 + \
    [(False, "what is a black hole", False)] * 20
check("a pause shorter than the limit does not end it", run_endpointer(goes_on) == 2.4, repr(run_endpointer(goes_on)))
noisy = [(True, "", False)] * 3 + [(True, "open firefox", False)] * 40
check("a noisy room: no new word for 1.5 s", run_endpointer(noisy) == 1.9, repr(run_endpointer(noisy)))
check("no words, no end", run_endpointer([(True, "", False)] * 20 + [(False, "", True)] * 60) is None)
check("still talking, no end", run_endpointer(
    [(True, " ".join(["word"] * (i + 1)), False) for i in range(50)]) is None)
check("barge-in needs two words", voice.barge_in("what is", ["stop"]) and not voice.barge_in("what", ["stop"]))
check("barge-in on a stop word", voice.barge_in("stop", ["stop"]) and not voice.barge_in("", ["stop"]))
LINKED = """alsa_output.pci:playback_FL
  |<- zeta-talk-playback:output_FL
alsa_input.pci:capture_FL
  |-> zeta-talk-capture:input_FL
zeta-talk-capture:input_FL
  |<- alsa_input.pci:capture_FL
zeta-talk-playback:output_FL
  |-> alsa_output.pci:playback_FL
"""
check("echo canceller: connected to microphone and speakers", voice.links_ready(LINKED))
check("echo canceller: nothing connected", not voice.links_ready(""))
check("echo canceller: listening to the speakers' monitor is not a microphone", not voice.links_ready(
    LINKED.replace("alsa_input.pci:capture_FL", "alsa_output.pci:monitor_FL")))
check("echo canceller: no speakers", not voice.links_ready(LINKED.split("zeta-talk-playback:output_FL\n  |->")[0]
                                                           .replace("alsa_output.pci:playback_FL\n  |<- zeta-talk-playback:output_FL\n", "")))
check("echo canceller: the devices it is connected to",
      voice.linked_devices(LINKED) == {"alsa_input.pci", "alsa_output.pci"})
DUMP = [{"info": {"props": {"node.name": "alsa_output.pci", "api.alsa.period-size": 1024}}},
        {"info": {"props": {"node.name": "alsa_input.pci"}}},
        {"info": {"props": {"node.name": "other", "api.alsa.period-size": 4096}}},
        {"info": None}, {}]
check("echo canceller: a device held to 1024-sample periods garbles it (VirtualBox, 9 Dec)",
      voice.coarse_devices(DUMP, voice.linked_devices(LINKED)) == ["alsa_output.pci"])
check("echo canceller: short periods or none are fine",
      voice.coarse_devices([{"info": {"props": {"node.name": "alsa_output.pci", "api.alsa.period-size": 256}}}],
                           {"alsa_output.pci"}) == []
      and voice.coarse_devices(DUMP[1:], voice.linked_devices(LINKED)) == []
      and voice.coarse_devices("bad", {"x"}) == [])
ITALIAN_RESULT = '{\n  "result" : [{\n      "conf" : 1,000000,\n      "end" : 2,220000,\n      "start" : 2,070000,\n      "word" : "what"\n    }],\n  "text" : "what time is it"\n}'
check("a Vosk result printed with decimal commas (the window's Italian locale) is read",
      voice.kaldi_json(ITALIAN_RESULT)["result"][0]["conf"] == 1.0
      and voice.kaldi_json(ITALIAN_RESULT)["text"] == "what time is it")
check("a normal Vosk result is read as it is", voice.kaldi_json('{"text": "a, b"}') == {"text": "a, b"})
check("the microphone button keeps 1.1 s", voice.END_SILENCE == 1.1 and voice.Recognizer().silence == 1.1)


# --- settings and the lock --------------------------------------------------------

check("default settings", conversation.settings() == {"idle": 12.0, "barge_in": True})
os.makedirs(os.path.dirname(conversation.SETTINGS), exist_ok=True)
with open(conversation.SETTINGS, "w") as f:
    f.write('{"idle": 500, "barge_in": false, "other": 1}')
check("settings read and bounded", conversation.settings() == {"idle": 120.0, "barge_in": False})
with open(conversation.SETTINGS, "w") as f:
    f.write("not json")
check("damaged settings give the defaults", conversation.settings() == {"idle": 12.0, "barge_in": True})
os.unlink(conversation.SETTINGS)
check("no conversation running", conversation.running() is None and not conversation.press_running())


# --- the state machine, with fakes -------------------------------------------------

class FakeListener:
    """Returns the scripted turns: a text, (text, confidence), an exception,
    or "" for silence. `block`: an event to wait on before returning."""

    def __init__(self, turns, barge_after=None):
        self.turns = list(turns)
        self.calls = []               # (time, duplex)
        self.last_confidence = 0.0
        self.barged = False
        self.stopped = threading.Event()
        self.block = None
        self.barge_after = barge_after      # in duplex: talk over her after this many seconds

    def stop(self):
        self.stopped.set()

    def listen(self, wait=6.0, on_state=None, speaking=None, on_barge=None):
        self.calls.append((time.monotonic(), speaking is not None, wait))
        self.barged = False
        if speaking is not None:
            start = time.monotonic()
            while speaking():
                if self.barge_after is not None and time.monotonic() - start >= self.barge_after:
                    self.barged = True
                    on_barge()
                    break
                if self.stopped.wait(0.01):
                    return ""
        if on_state:
            on_state("waiting")
        if self.block is not None:
            while not self.block.wait(0.01):
                if self.stopped.is_set():
                    return ""
        if self.stopped.is_set() or not self.turns:
            return ""
        turn = self.turns.pop(0)
        if isinstance(turn, Exception):
            raise turn
        if isinstance(turn, tuple):
            turn, self.last_confidence = turn
        else:
            self.last_confidence = 0.9
        return turn


class FakeStream:
    def __init__(self, owner, on_done, on_audio):
        self.owner, self.on_done, self.on_audio = owner, on_done, on_audio
        self.text = ""
        self.canceled = self.finished = False
        self.done_at = None

    def feed(self, chunk):
        if not self.text and self.on_audio:
            self.on_audio()
        self.text += chunk

    def finish(self):
        self.finished = True

        def end():
            # her goodbye is short, whatever the length of the other replies
            time.sleep(0.02 if self.text == "See you later." else self.owner.speak_for)
            if not self.canceled:
                self.done_at = time.monotonic()
                self.on_done()
        threading.Thread(target=end, daemon=True).start()

    def cancel(self):
        self.canceled = True

    @property
    def spoken(self):
        return self.text


class FakeVoice:
    def __init__(self, speak_for=0.05):
        self.speak_for = speak_for
        self.streams = []
        self.opened = self.closed = 0
        self.target = None

    def open(self, lang=None):
        self.opened += 1
        return True

    def stream(self, lang=None, on_done=None, on_audio=None):
        s = FakeStream(self, on_done, on_audio)
        self.streams.append(s)
        return s

    def say(self, text, lang=None, on_done=None):
        s = self.stream(lang, on_done)
        s.feed(text)
        s.finish()
        return True

    def close(self):
        self.closed += 1


class FakeAssistant:
    def __init__(self, replies=None, error="", whole=False, slow=0.0):
        self.replies = replies or {}
        self.error, self.whole, self.slow = error, whole, slow
        self.asked = []
        self.canceled = 0
        self.spoken_seen = []
        self.last_turn = {}
        self.spoken = False

    def cancel(self):
        self.canceled += 1

    def respond(self, text, confirm=None, consent=None, on_text=None):
        self.asked.append(text)
        self.spoken_seen.append(self.spoken)
        self.last_turn = {"canceled": False, "error": self.error}
        answer = self.replies.get(text, "Answer to: " + text + ".")
        if self.whole or self.error:
            return answer
        before = self.canceled
        for word in answer.split(" "):
            if self.canceled != before:
                self.last_turn["canceled"] = True
                return "Request canceled."
            on_text(word + " ")
            if self.slow:
                time.sleep(self.slow)
        return answer


class FakeEcho:
    SOURCE, SINK = "fake-source", "fake-sink"

    def __init__(self, works=True):
        self.works, self.started, self.stopped = works, 0, 0

    def start(self):
        self.started += 1
        return self.works

    def stop(self):
        self.stopped += 1


def converse(turns, assistant=None, voice_=None, echo=False, missing=lambda: "", **kw):
    log = {"states": [], "heard": [], "reply": [], "answers": [], "end": []}
    listener = turns if isinstance(turns, FakeListener) else FakeListener(turns)
    c = conversation.Conversation(
        assistant or FakeAssistant(), listener=listener, voice=voice_ or FakeVoice(), echo=echo,
        missing=missing,
        on_state=log["states"].append, on_heard=log["heard"].append, on_reply=log["reply"].append,
        on_answer=lambda a, t: log["answers"].append(a), on_end=log["end"].append, **kw)
    return c, log


# two turns, then a goodbye
c, log = converse(["what is a black hole", "and a shooting star", "thanks zeta see you later"])
check("a: ends on the goodbye", c.run() == "goodbye" and log["end"] == ["goodbye"], repr(log["end"]))
check("a: states", log["states"] == ["listening", "thinking", "speaking", "listening", "thinking", "speaking",
                                     "listening", "speaking", "idle"], repr(log["states"]))
check("a: heard", log["heard"] == ["what is a black hole", "and a shooting star", "thanks zeta see you later"])
check("a: the model is asked twice, not for the goodbye", c.assistant.asked == log["heard"][:2])
check("a: spoken answers asked for, in the language heard", c.assistant.spoken_seen == ["en", "en"],
      repr(c.assistant.spoken_seen))
check("a: spoken mode off at the end", c.assistant.spoken is False)
check("a: replies streamed and spoken",
      "".join(log["reply"]).startswith("Answer to: what is a black hole. ")
      and c.voice.streams[0].text.strip() == "Answer to: what is a black hole."
      and c.voice.streams[0].finished, repr(log["reply"]))
check("a: the complete answers, her goodbye last", log["answers"] == [
    "Answer to: what is a black hole.", "Answer to: and a shooting star.", "See you later."])
check("a: she says goodbye", c.voice.streams[-1].text == "See you later.", c.voice.streams[-1].text)
check("a: voice opened once, closed once", (c.voice.opened, c.voice.closed) == (1, 1))
check("a: half duplex, the lock is free again", c.duplex is False and conversation.running() is None)
check("a: silence allowed is the default", all(w == 12.0 for _t, _d, w in c.listener.calls))

# half duplex: the microphone is not opened while she speaks
v = FakeVoice(speak_for=0.3)
c, log = converse(["first", "second"], voice_=v)
c.run()
second_listen = c.listener.calls[1][0]
check("b: listens only after she finished (and a short pause)",
      v.streams[0].done_at is not None and second_listen >= v.streams[0].done_at + conversation.TAIL - 0.02,
      repr((second_listen, v.streams[0].done_at)))
check("b: never in duplex", not any(d for _t, d, _w in c.listener.calls))

# silence ends it
c, log = converse(["hello zeta how are you", ""])
check("c: ends on silence", c.run() == "silence" and log["states"][-1] == "idle", repr(log))
c, log = converse([""], idle=5)
check("c: nobody spoke at all", c.run() == "silence" and c.assistant.asked == []
      and c.listener.calls[0][2] == 5.0)

# one turn only
c, log = converse(["what time is it", "never heard"], once=True)
check("d: once", c.run() == "once" and c.assistant.asked == ["what time is it"] and len(c.listener.calls) == 1)
check("d: the answer was spoken to its end", c.voice.streams[0].done_at is not None)

# something is missing: say what, do not start
c, log = converse(["hello"], missing=lambda: "No microphone connected.")
check("e: unavailable", c.run() == "unavailable" and c.message == "No microphone connected."
      and c.listener.calls == [] and c.voice.opened == 0 and log["states"] == [], repr(log))

# the real check of what is missing: said aloud once, with the ordinary voice
told = []
keep_say, keep_missing = speech.say, conversation.Conversation._what_is_missing
speech.say = lambda text, on_done=None, **kw: (told.append(text), on_done and on_done(), True)[2]
conversation.Conversation._what_is_missing = lambda self: "No microphone connected."
c = conversation.Conversation(FakeAssistant(), listener=FakeListener(["hello"]), voice=FakeVoice(), echo=False)
check("e: what is missing is said aloud", c.run() == "unavailable" and told == ["No microphone connected."]
      and c.message == told[0] and c.voice.opened == 0, repr(told))
speech.say, conversation.Conversation._what_is_missing = keep_say, keep_missing

# one conversation at a time
first, _ = converse(FakeListener(["one"]))
first.listener.block = threading.Event()
first.start()
check("f: the first is listening", wait_for(lambda: first.state == "listening"))
check("f: seen as running", (conversation.running() or (0, 0))[0] == os.getpid())
second, log2 = converse(["two"])
check("f: the second is refused", second.run() == "busy" and second.message != "" and second.listener.calls == [])
check("f: the first goes on", first.active() and first.state == "listening")
first.press()                              # the key while she listens: the end
check("f: the key ends it", wait_for(lambda: not first.active()) and first.state == "idle")
check("f: lock released", conversation.running() is None)

# the key while she speaks: she stops and listens at once
v = FakeVoice(speak_for=5.0)
lst = FakeListener(["tell me a long story", "that's all"])
c, log = converse(lst, voice_=v)
c.start()
check("g: speaking", wait_for(lambda: c.state == "speaking" and v.streams and v.streams[0].finished))
t0 = time.monotonic()
c.press()
check("g: listening again at once", wait_for(lambda: len(lst.calls) == 2, 2.0) and time.monotonic() - t0 < 1.0)
check("g: her voice was stopped", v.streams[0].canceled)
check("g: the conversation went on to its goodbye", wait_for(lambda: not c.active()) and log["end"] == ["goodbye"],
      repr(log["end"]))

# the key while the answer is still being written
v = FakeVoice(speak_for=5.0)
a = FakeAssistant(slow=0.05, replies={"question": " ".join(["word"] * 100)})
lst = FakeListener(["question", "see you later"])
c, log = converse(lst, assistant=a, voice_=v)
c.start()
check("h: speaking while writing", wait_for(lambda: c.state == "speaking"))
c.press()
check("h: the model was stopped too", wait_for(lambda: a.canceled >= 1 and len(lst.calls) == 2, 2.0))
check("h: ends normally", wait_for(lambda: not c.active()) and log["end"] == ["goodbye"])
check("h: no complete answer for the stopped turn", log["answers"] == ["See you later."])

# stop() from the interface while thinking
a = FakeAssistant(slow=0.2, replies={"question": " ".join(["word"] * 50)})
c, log = converse(["question"], assistant=a, voice_=FakeVoice(speak_for=5.0))
c.start()
wait_for(lambda: a.asked)
c.stop()
check("i: stopped", wait_for(lambda: not c.active(), 3.0) and log["end"] == ["stopped"], repr(log["end"]))
check("i: everything closed", c.voice.closed == 1 and c.voice.streams[0].canceled and a.spoken is False)

# the model can't answer: said aloud once, then the end
a = FakeAssistant(error="setup", replies={"hello": "ZETA has no local model to answer with yet."})
c, log = converse(["hello", "never heard"], assistant=a)
check("j: error ends it", c.run() == "error" and len(c.listener.calls) == 1)
check("j: said aloud once", [s.text for s in c.voice.streams] == ["ZETA has no local model to answer with yet."])

# the microphone fails: said aloud, in its own words
c, log = converse([voice.MicrophoneError("The microphone isn't sending any sound.")])
check("k: microphone error", c.run() == "error" and c.message == "The microphone isn't sending any sound.")
check("k: said aloud", [s.text for s in c.voice.streams] == [c.message] and c.voice.closed == 1)
c, log = converse([RuntimeError("boom")])
check("k: any other failure in plain words", c.run() == "error" and "boom" in c.message
      and c.message.startswith("Something went wrong"), c.message)

# not sure of what was heard: ask again, do not answer
c, log = converse([("open fire fax", 0.3), ("open firefox", 0.9), "see you later"])
c.run()
check("l: asked to repeat", c.voice.streams[0].text.startswith("Sorry, I didn't catch that"))
check("l: only the clear sentence is answered", c.assistant.asked == ["open firefox"]
      and log["heard"] == ["open firefox", "see you later"], repr(log["heard"]))
c, log = converse([("one", 0.3), ("two", 0.3), ("three", 0.3), "goodbye"])
c.run()
check("l: after two requests the third is taken as heard", c.assistant.asked == ["three"], repr(c.assistant.asked))
c, log = converse([("goodbye", 0.3)])
check("l: a goodbye is never asked again", c.run() == "goodbye")

# a command's report comes whole: spoken and shown once
a = FakeAssistant(whole=True, replies={"open firefox": "Firefox is open."})
c, log = converse(["open firefox", "thanks zeta"], assistant=a)
c.run()
check("m: whole answer", log["reply"][0] == "Firefox is open." and c.voice.streams[0].text == "Firefox is open.")

# echo canceller available: the person can talk over her
v = FakeVoice(speak_for=5.0)
e = FakeEcho(True)
lst = FakeListener(["tell me about the moon", "wait tell me about mars", "see you later"], barge_after=0.1)
c, log = converse(lst, voice_=v, echo=e)
t0 = time.monotonic()
check("n: ends", c.run() == "goodbye")
check("n: duplex", c.duplex and e.started == 1 and e.stopped == 1 and v.target == "fake-sink")
check("n: listening while she speaks", [d for _t, d, _w in lst.calls] == [False, True, True], repr(lst.calls))
check("n: talking over stops her", v.streams[0].canceled and v.streams[1].canceled)
check("n: no waiting for her to finish", lst.calls[2][0] - t0 < 2.0, repr(lst.calls[2][0] - t0))
check("n: both questions answered", c.assistant.asked == ["tell me about the moon", "wait tell me about mars"])

# "stop" said over her voice: she is quiet, the conversation goes on
v = FakeVoice(speak_for=5.0)
lst = FakeListener(["tell me about the moon", "stop", "what time is it", ""], barge_after=0.1)
c, log = converse(lst, voice_=v, echo=FakeEcho(True))
check("o: goes on after a spoken stop", c.run() == "silence" and c.assistant.asked == ["tell me about the moon",
                                                                                      "what time is it"],
      repr((log["end"], c.assistant.asked)))
# the same word when she is not speaking is a goodbye
c, log = converse(["stop"])
check("o: stop in silence ends", c.run() == "goodbye")

# echo canceller not available: half duplex, and it is stopped anyway
e = FakeEcho(False)
c, log = converse(["hello", ""], echo=e)
c.run()
check("p: half duplex without the canceller", not c.duplex and e.started == 1 and c.voice.target is None
      and not any(d for _t, d, _w in c.listener.calls))
# barge-in turned off in the settings: the canceller is not even tried
with open(conversation.SETTINGS, "w") as f:
    json.dump({"barge_in": False, "idle": 7}, f)
c = conversation.Conversation(FakeAssistant(), listener=FakeListener([""]), voice=FakeVoice(), missing=lambda: "")
check("p: settings respected", c.echo is False and c.idle == 7.0 and c.run() == "silence" and not c.duplex)
os.unlink(conversation.SETTINGS)


# --- the synthesizer kept loaded (speech.Session, zeta-kokoro --serve) ----------

BIN = os.path.join(TMP, "bin")
PLAYED = os.path.join(TMP, "played")
os.makedirs(BIN)
os.makedirs(PLAYED)


def script(path, text):
    with open(path, "w") as f:
        f.write(text)
    os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR)


# the player: counts the bytes it is given, like pw-play it ends with its input
script(os.path.join(BIN, "pw-play"), """#!%s
import json, os, signal, sys, time
total = loud = 0
def leave(*_):
    with open(os.path.join(%r, "%%d.json" %% os.getpid()), "w") as f:
        json.dump({"bytes": total, "loud": loud, "args": sys.argv[1:], "at": time.time()}, f)
    sys.exit(0)
signal.signal(signal.SIGTERM, leave)
while True:
    data = os.read(0, 65536)
    if not data:
        break
    total += len(data)
    loud += len(data) - data.count(0)
leave()
""" % (sys.executable, PLAYED))
# the real zeta-kokoro, with a Kokoro that needs no model: 100 bytes of
# sound for each character, 0.02 s of work for each piece
FAKE_KOKORO = os.path.join(TMP, "fake_kokoro.py")
script(FAKE_KOKORO, """
import re, sys, time, types
k = types.ModuleType("intelligence.kokoro")
k.SAMPLE_RATE = 24000
k.VOCAB = ""
k.sentences = lambda text: [s.strip() for s in re.split(r"(?<=[.!?])\\s+", text or "") if s.strip()]
k.split_phonemes = lambda p: [p] if p else []
class NP:
    float32 = "f"
    @staticmethod
    def zeros(n, dtype=None):
        return b"\\0" * (2 * n)
class Synth:
    np = NP
    def __init__(self, voice, espeak, threads=0):
        self.voices = [(voice, espeak)]
        print("threads=%%d" %% threads, file=sys.stderr, flush=True)
    def set_voice(self, voice, espeak):
        if voice == "missing":
            raise RuntimeError("no voice")
        self.voices.append((voice, espeak))
    def phonemes(self, text):
        return text
    def audio(self, piece, speed=1.0):
        time.sleep(0.02)
        return b"\\x01\\x01" * (50 * len(piece))
k.Synth = Synth
k.to_pcm16 = lambda np, audio: audio
vm = types.ModuleType("intelligence.voice_mood")
vm.valid = lambda m: m if m in ("happy", "sad", "calm") else None
vm.model_speed = lambda s, m: s
def shape(np, audio, mood):
    print("mood=%%s" %% mood, file=sys.stderr, flush=True)
    return audio
vm.shape = shape
pkg = types.ModuleType("intelligence")
pkg.kokoro = k
pkg.voice_mood = vm
sys.modules["intelligence"] = pkg
sys.modules["intelligence.kokoro"] = k
sys.modules["intelligence.voice_mood"] = vm
import runpy
sys.argv = ["zeta-kokoro"] + sys.argv[1:]
runpy.run_path(%r, run_name="__main__")
""" % os.path.join(CHROOT, "usr", "libexec", "zeta-kokoro"))
KOKORO_ERR = os.path.join(TMP, "kokoro.err")
script(os.path.join(BIN, "zeta-kokoro"), "#!/bin/sh\nexec %s %s \"$@\" 2>>%s\n" % (
    sys.executable, FAKE_KOKORO, KOKORO_ERR))

os.environ["PATH"] = BIN + os.pathsep + os.environ["PATH"]
speech.KOKORO = os.path.join(BIN, "zeta-kokoro")
VOICE_CFG = {"engine": "kokoro", "audio": {"sample_rate": 24000},
             "kokoro": {"voice": "if_sara", "espeak": "it"}}
speech.chosen_voice = lambda lang: "it_IT-sara-kokoro" if lang == "it" else None
speech._voice_config = lambda name: VOICE_CFG if name == "it_IT-sara-kokoro" else {}
speech._natural_voice = lambda lang, name=None: (
    {"name": "it_IT-sara-kokoro", "engine": "kokoro", "rate": 24000, "config": VOICE_CFG}
    if lang == "it" else None)
speech._voice = lambda: "it"
LEAD = int(24000 * speech.LEAD_IN) * 2


def played():
    out = []
    for name in sorted(os.listdir(PLAYED), key=lambda n: os.path.getmtime(os.path.join(PLAYED, n))):
        with open(os.path.join(PLAYED, name)) as f:
            out.append(json.load(f))
    return out


def synth_alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


session = speech.Session()
check("s: opens", session.open() and session.alive())
check("s: the model is loaded once", session.ready.wait(5))
pid = session._synth.pid
events = []
done1 = threading.Event()
s1 = session.stream(on_done=done1.set, on_audio=lambda: events.append("audio1"))
check("s: a served stream", isinstance(s1, speech._ServedStream))
for piece in ("A black hole is a region of space ", "where gravity is strong. ", "Not even light gets out."):
    s1.feed(piece)
s1.finish()
check("s: first reply spoken to its end", done1.wait(10) and events == ["audio1"], repr(events))
check("s: what was said", s1.spoken == "A black hole is a region of space where gravity is strong. "
      "Not even light gets out.", s1.spoken)
first = played()
# 100 bytes for each character of the lines, plus the pauses (0.25 s after
# each of the two sentences; none after words cut out of a clause) and the lead-in
said = ["A black hole", "is a region of space where gravity", "is strong.", "Not even light gets out."]
expected = LEAD + sum(100 * len(x) for x in said) + 2 * int(24000 * 0.25) * 2
check("s: all the audio reached the player", len(first) == 1 and first[0]["bytes"] == expected,
      repr((first, expected)))
check("s: only her voice is loud", first[0]["loud"] == sum(100 * len(x) for x in said))

# a second reply: the same process, no reload
done2 = threading.Event()
s2 = session.stream(on_done=done2.set, on_audio=lambda: events.append("audio2"))
s2.feed("Sure. " + "This is a very long sentence that takes time. " * 40)
check("s: second reply starts", wait_for(lambda: "audio2" in events))
check("s: same synthesizer", session._synth.pid == pid and synth_alive(pid))
s2.cancel()                                    # stopped while she speaks
# the fake player is a Python process that writes its record when its input
# ends: on a busy shared machine (the GitHub runner) that alone can take more
# than two seconds, so the wait is generous. What matters is checked below:
# the stopped reply was cut, not played to its end.
check("s: stopped", wait_for(lambda: len(played()) == 2, 10.0))
check("s: the stopped reply was not played to its end",
      len(played()) > 1 and played()[1]["bytes"] < LEAD + 100 * 2000)   # no crash if the line above failed
check("s: the synthesizer survives a stopped reply", synth_alive(pid))

# the next reply is not mixed with what was left of the stopped one
done3 = threading.Event()
s3 = session.stream(on_done=done3.set)
s3.feed("All right.")
s3.finish()
check("s: third reply spoken", done3.wait(10) and wait_for(lambda: len(played()) >= 3, 10.0))
third = played()[2] if len(played()) > 2 else {}
check("s: only its own audio", third.get("bytes") == LEAD + 100 * len("All right.") + int(24000 * 0.25) * 2,
      repr(third))

# speech.stop() (the window's stop button, Escape) silences a served reply too
done4 = threading.Event()
s4 = session.stream(on_done=done4.set)
s4.feed("A first long sentence to say. " * 30)
wait_for(lambda: s4._heard)
speech.stop()
check("s: speech.stop() stops the player", wait_for(lambda: len(played()) == 4, 10.0))
s5 = session.stream()
s5.feed("Still here.")
done5 = threading.Event()
s5.on_done = done5.set
s5.finish()
check("s: and the session still speaks", done5.wait(10) and wait_for(lambda: len(played()) >= 5, 10.0)
      and played()[4]["loud"] == 100 * len("Still here."))

# an empty reply ends at once
done6 = threading.Event()
s6 = session.stream(on_done=done6.set)
s6.feed("```\ncode only\n```")
s6.finish()
check("s: nothing to say", done6.wait(5) and s6.spoken == "")

# where to play (the echo canceller's sink)
session.target = "zeta-talk-sink"
done7 = threading.Event()
s7 = session.stream(on_done=done7.set)
s7.feed("Hello.")
s7.finish()
done7.wait(5)
check("s: the player is told where to play", played()[-1]["args"][-3:-1] == ["--target", "zeta-talk-sink"],
      repr(played()[-1]["args"]))

# moods (voice_mood): the words of a reply, and the caller's mood for a whole reply
done9 = threading.Event()
s9 = session.stream(on_done=done9.set)
s9.feed(DATA["mood_sad_reply"])
s9.finish()
done9.wait(5)
done10 = threading.Event()
s10 = session.stream(on_done=done10.set)
s10.mood = "happy"
s10.feed(DATA["mood_caller_reply"])
s10.finish()
done10.wait(5)

session.close()
check("s: closed, the synthesizer is gone", wait_for(lambda: not synth_alive(pid), 5.0) and not session.alive())
with open(KOKORO_ERR) as f:
    errors = f.read()
check("s: threads passed", "threads=%d" % speech.talk_threads() in errors, errors)
check("s: sad words, sad voice", "mood=sad" in errors, errors)
check("s: the caller's mood", "mood=happy" in errors, errors)
check("s: neutral replies are not shaped",
      {l for l in errors.splitlines() if l.startswith("mood=")} == {"mood=sad", "mood=happy"}
      and errors.index("mood=sad") < errors.index("mood=happy"), errors)
check("s: priority chosen for conversations", speech.TALK_PRIORITY < 5)

# the synthesizer dies in the middle: the reply ends, the next one falls back
session = speech.Session()
session.open()
session.ready.wait(5)
done8 = threading.Event()
s8 = session.stream(on_done=done8.set)
s8.feed("A sentence that will never end. " * 50)
wait_for(lambda: s8._heard)
session._synth.kill()
s8.finish()
check("s: a lost synthesizer does not hang the reply", done8.wait(10))
check("s: not alive", wait_for(lambda: not session.alive()))
session.close()

# a language without Kokoro: an ordinary stream in conversation mode, or None
session = speech.Session()
check("s: nothing kept for another voice", session.open("de") is False)
had = shutil.which("espeak-ng")
plain = session.stream("de")
check("s: falls back", plain is None if not had else (isinstance(plain, speech.Stream) and plain.conversation))
if plain is not None:
    plain.cancel()
session.close()


shutil.rmtree(TMP, ignore_errors=True)
print("OK %d checks" % passed if not failed else "%d passed, %d FAILED" % (passed, failed))
sys.exit(1 if failed else 0)
