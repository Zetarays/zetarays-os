#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for intelligence/speech.py: two voices never talk at once (5.0
update of 14 Dec). say() stopped the old reading and only later recorded the
new one, so two say() at the same moment (the conversation thread and the
zeta-core readout) could both play, and Stop silenced only one. Now the
reading that starts last stops any other one (speech._claim): a new
utterance interrupts the current one, it is never queued behind it.

No synthesizer and no player run: the readings are fakes.

    python3 tools/tests/test_speech_overlap.py
"""
import os
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
CHROOT = os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot")
sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))
os.environ.setdefault("ZETA_I18N_DATA", os.path.join(CHROOT, "usr", "share", "zeta", "i18n-data"))
for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES"):
    os.environ.pop(name, None)
os.environ["LANG"] = "C"

from intelligence import speech as S  # noqa: E402

passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
    else:
        failed += 1
        print("FAIL", name, detail)


NO_GROUP = 2_000_000_000          # no such process group: killpg fails, the fake is terminated


class FakeProc:
    def __init__(self):
        self.killed = False

    def poll(self):
        return 0 if self.killed else None

    def terminate(self):
        self.killed = True

    kill = terminate


def reading():
    return S._Reading(NO_GROUP, FakeProc())


# ---- _claim: the newest reading stops the one before
a, b = reading(), reading()
S._claim(a)
check("first reading speaks", S._proc is a and a.running())
S._claim(b)
check("a second reading stops the first", S._proc is b and not a.running() and b.running())
S._claim(b)
check("claiming the same reading again does not stop it", b.running())
S.stop()
check("stop silences it", S._proc is None and not b.running())

# ---- two say() at the same moment: only one voice is left
started = []


def slow_start(voice, text, *args, **kw):
    time.sleep(0.05)              # the synthesizer takes a moment to start
    r = reading()
    started.append(r)
    return r


S._natural_voice = lambda lang, name=None, _skip=(): {"engine": "piper", "name": "x", "rate": 22050, "model": ""}
S._start_voice = slow_start
S._watch = lambda r, limit, on_done=None: None
for attempt in range(5):
    started.clear()
    gate = threading.Barrier(2)

    def talk(text):
        gate.wait()
        S.say(text)
    threads = [threading.Thread(target=talk, args=(t,)) for t in ("First sentence.", "Second sentence.")]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    running = [r for r in started if r.running()]
    check("two say() at once: one voice (try %d)" % attempt, len(started) == 2 and len(running) == 1
          and S._proc is running[0], "%d running" % len(running))
    S.stop()
    check("and Stop silences every voice (try %d)" % attempt, not any(r.running() for r in started))

print("test_speech_overlap: %d passed, %d failed" % (passed, failed))
if failed:
    sys.exit(1)
print("OK")
