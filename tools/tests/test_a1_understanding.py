#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for the local understanding of the 5.1 actions (agent A1):
exact answers, media, scheduled shutdown, airplane mode, archives, ZETA's
voice, bare document questions and the small promises (Tab key, food
timers, updates, wallpaper, brighter, version). Each sentence goes through
understanding.understanding(), as ZETA does; nothing runs.

What the person says is data (tools/tests/data/a1_phrases.json). Also: the
look-alikes must not be taken, the requests that worked before must keep
their action, and every new capability has words for the model.

    python3 tools/tests/test_a1_understanding.py
"""
import json
import os
import re
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
CHROOT = os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot")
sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))
os.environ.setdefault("ZETA_I18N_DATA", os.path.join(CHROOT, "usr", "share", "zeta", "i18n-data"))
TMP = os.path.realpath(tempfile.mkdtemp(prefix="zeta-a1-understanding-test-"))
os.environ["HOME"] = TMP
os.environ["XDG_DATA_HOME"] = os.path.join(TMP, ".local", "share")
os.environ.pop("XDG_CONFIG_HOME", None)
for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LC_TIME"):
    os.environ.pop(name, None)
os.environ["LANG"] = "C"

from i18n_data import load  # noqa: E402
from intelligence.agent import capabilities as C  # noqa: E402
from intelligence.agent import understanding as U  # noqa: E402

with open(os.path.join(HERE, "data", "a1_phrases.json"), encoding="utf-8") as f:
    DATA = json.load(f)
passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
    else:
        failed += 1
        print("FAIL", name, detail)


for said, capability, args in DATA["understood"]:
    got = U.understanding(said)
    ok = bool(got) and len(got) == 1 and got[0][0] == capability and (args is None or got[0][1] == args)
    check("understood: %r" % said, ok, str(got))

for said, never in DATA["not_ours"]:
    got = U.understanding(said) or []
    check("not ours: %r" % said, all(g[0] != never for g in got), str(got))

for said, capability in DATA["kept"]:
    got = U.understanding(said) or []
    check("kept: %r" % said, len(got) == 1 and got[0][0] == capability, str(got))

# every new capability is registered, and the model may pick it only with its words
NEW = ("exact_answer", "now_playing", "play_music", "media_volume", "schedule_shutdown", "cancel_shutdown",
       "shutdown_status", "airplane_mode", "compress_item", "extract_archive", "list_archive",
       "voice_settings", "find_document", "os_version", "next_wallpaper")
words = load("agent")["words"]
for name in NEW:
    check("registered: %s" % name, name in C.REGISTRY)
    check("words for the model: %s" % name, name in words and re.compile(words[name]) is not None)
check("the scheduled shutdown always asks", C.REGISTRY["schedule_shutdown"].risk == "confirm")
check("cancel needs no confirmation (Undo runs it)", C.REGISTRY["cancel_shutdown"].risk == "normal")
for name in ("exact_answer", "now_playing", "list_archive", "find_document", "os_version", "shutdown_status"):
    check("read only: %s" % name, C.REGISTRY[name].risk == "read")

# a compound request with a new action in it still becomes a plan
got = U.understanding(DATA["compound"]) or []
check("compound: pause, then lock", [g[0] for g in got] == ["media_control", "lock_screen"], str(got))

print("OK a1 understanding: %d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
