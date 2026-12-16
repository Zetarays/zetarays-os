#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for "Hey ZETA, what time is it" in one breath (5.1): the words after
the wake phrase become the first request (intelligence/wake.py after_wake,
words_after, Spotter.request, talk_commands), `zeta-core --talk --first`
and Conversation(first=...) (intelligence/conversation.py).

Transcripts only (tools/tests/data/a3.json): no microphone, no model, the
recognizer is a fake.

    python3 tools/tests/test_a3_wake_first.py
"""
import json
import os
import re
import sys
import tempfile
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
CHROOT = os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot")
sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))
os.environ.setdefault("ZETA_I18N_DATA", os.path.join(CHROOT, "usr", "share", "zeta", "i18n-data"))
TMP = tempfile.mkdtemp(prefix="zeta-a3-wake-")
os.environ["HOME"] = TMP
os.environ["XDG_RUNTIME_DIR"] = os.path.join(TMP, "run")
os.makedirs(os.environ["XDG_RUNTIME_DIR"], mode=0o700)
for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG"):
    os.environ.pop(name, None)

from intelligence import conversation, wake  # noqa: E402

FAILED = []
with open(os.path.join(HERE, "data", "a3.json"), encoding="utf-8") as _f:
    D = json.load(_f)["wake"]


def check(name, cond, detail=""):
    if cond:
        print("ok   " + name)
    else:
        FAILED.append(name)
        print("FAIL " + name + ("  " + repr(detail) if detail else ""))


# ---------------------------------------------------------------- after_wake
for said, lang, want in D["after_wake"]:
    got = wake.after_wake(said, lang)
    check("after_wake %r" % said, got == want, got)
check("request bounded", len(wake.after_wake(D["phrase"] + " " + D["long_word"] * 100, "it")) <= wake.MAX_REQUEST)

# ---------------------------------------------------------------- words_after
r = {"text": D["phrase"] + " [unk] [unk]",
     "result": [{"word": w, "conf": 1} for w in D["phrase"].split()] + [{"word": "[unk]", "conf": 1}] * 2}
check("words after the phrase", wake.words_after(r, D["phrase"]) == 2)
check("nothing after", wake.words_after({"text": D["phrase"]}, D["phrase"]) == 0)
check("phrase not there", wake.words_after({"text": D["not_the_phrase"]}, D["phrase"]) == 0)


# ---------------------------------------------------------------- Spotter
class FakeRec:
    def __init__(self, results):
        self.results = list(results)

    def AcceptWaveform(self, c):
        return c[:1] == b"E"

    def Result(self):
        return json.dumps(self.results.pop(0) if self.results else {"text": ""})

    FinalResult = Result

    def Reset(self):
        pass


END = b"E" + b"\1" * (wake.CHUNK - 1)
it = wake.phrases("it")
phrase = it[0]
words = [{"word": w, "conf": 1.0} for w in phrase.split()]
with_rest = {"text": phrase + " [unk] [unk] [unk]", "result": words + [{"word": "[unk]", "conf": 1.0}] * 3}
alone = {"text": phrase, "result": words}

sp = wake.Spotter(FakeRec([with_rest]), it, transcribe=lambda a: phrase + " " + D["request"], lang="it")
check("one breath: phrase found", sp.feed(END) == phrase)
check("one breath: request from the second check", sp.request == D["request"], sp.request)
followed = []
sp = wake.Spotter(FakeRec([with_rest]), it, lang="en",
                  follow=lambda a: followed.append(a) or "hey zeta what time is it")
check("follow used without a second check", sp.feed(END) == phrase and sp.request == "what time is it"
      and followed == [END], sp.request)
followed.clear()
sp = wake.Spotter(FakeRec([alone]), it, lang="en", follow=lambda a: followed.append(a) or "x")
check("phrase alone: no transcription, no request", sp.feed(END) == phrase and sp.request == "" and followed == [])
sp = wake.Spotter(FakeRec([with_rest, alone]), it, transcribe=lambda a: phrase + " " + D["request"], lang="it")
sp.feed(END)
sp.feed(END)
check("request not kept for the next time", sp.request == "")

# ---------------------------------------------------------------- start_talk
cmds = wake.talk_commands(D["request"])
check("hyprland command with --first", cmds[0][2] == 'hl.dsp.exec_cmd("zeta-core --talk --first \'%s\'")' % D["request"],
      cmds[0])
check("transient unit argv with --first", cmds[1][-3:] == ["--talk", "--first", D["request"]])
check("no request: unchanged", wake.talk_commands("") == wake.talk_commands())
bad = wake.talk_commands("x'; rm -rf ~; echo \"$(id)\" `id`")
check("quotes and shell signs cannot reach the command", not re.search(r"[;$`\"]", bad[0][2].split("--first", 1)[1][:-2])
      and bad[0][2].count("'") == 2, bad[0][2])


class R:
    def __init__(self, rc=0, out=""):
        self.returncode, self.stdout = rc, out


ran = []


def run(cmd, **kw):
    ran.append(cmd)
    return R(0, "") if cmd[0] != "systemctl" else R(0, "PATH=/usr/bin\n")


check("start_talk passes first", wake.start_talk(run, first=D["request"]) and "--first" in ran[-1][2])

# ---------------------------------------------------------------- zeta-core and zeta-wake
core = open(os.path.join(CHROOT, "usr", "local", "bin", "zeta-core"), encoding="utf-8").read()
check("zeta-core parses --talk --first", 'args[1:2] == ["--first"]' in core and "toggle_talk(first)" in core)
check("zeta-core passes first to the conversation", "first=first if isinstance(first, str)" in core)
zw = open(os.path.join(CHROOT, "usr", "libexec", "zeta-wake"), encoding="utf-8").read()
check("zeta-wake passes the request", "wake.start_talk(first=spotter.request)" in zw)

# ---------------------------------------------------------------- Conversation(first=...)
check("first_request: goodbye is no request", conversation.first_request("see you later") == "")
check("first_request: one line", conversation.first_request(D["two_lines"]) == D["request"])


class Listener:
    def __init__(self, turns):
        self.turns, self.calls, self.last_confidence, self.barged = list(turns), 0, 0.9, False

    def stop(self):
        pass

    def listen(self, wait=6.0, on_state=None, speaking=None, on_barge=None):
        self.calls += 1
        return self.turns.pop(0) if self.turns else ""


class Stream:
    def __init__(self, on_done):
        self.on_done, self.text = on_done, ""

    def feed(self, chunk):
        self.text += chunk

    def finish(self):
        threading.Timer(0.01, self.on_done).start() if self.on_done else None

    def cancel(self):
        pass

    @property
    def spoken(self):
        return self.text


class Voice:
    def open(self, lang=None):
        return True

    def stream(self, lang=None, on_done=None, on_audio=None):
        return Stream(on_done)

    def say(self, text, lang=None, on_done=None):
        s = self.stream(lang, on_done)
        s.feed(text)
        s.finish()
        return True

    def close(self):
        pass


class Assistant:
    def __init__(self):
        self.asked, self.last_turn, self.spoken = [], {}, False

    def cancel(self):
        pass

    def respond(self, text, confirm=None, consent=None, on_text=None):
        self.asked.append(text)
        self.last_turn = {"canceled": False, "error": ""}
        on_text("It is noon. ")
        return "It is noon."


a = Assistant()
lis = Listener(["see you later"])
c = conversation.Conversation(a, listener=lis, voice=Voice(), echo=False, missing=lambda: "",
                              first="what time is it", lock=False)
end = c.run()
check("first request answered before listening", a.asked == ["what time is it"], a.asked)
check("then she listens as usual", lis.calls == 1 and end == "goodbye", (lis.calls, end))
a = Assistant()
lis = Listener([""])
c = conversation.Conversation(a, listener=lis, voice=Voice(), echo=False, missing=lambda: "", lock=False)
check("without first: listens first", c.run() == "silence" and a.asked == [] and lis.calls == 1)

print("FAILED: %d" % len(FAILED) if FAILED else "OK")
sys.exit(1 if FAILED else 0)
