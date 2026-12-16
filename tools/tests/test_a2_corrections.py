#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for learning from corrections (package 5.1, item 6):
agent/cap_learn.py, followup.correction()/unwrap(), the corrections table
of store.py, the hook at the top of understanding.understanding() and the
list on the memory page.

"open taxes" opens an app called "taxes"; "no, I meant the Taxes folder"
opens the folder and keeps the pair; "open taxes" then opens the folder at
once. The Italian sentences are in data/a2.json ("corrections_phrases"). Never for actions that ask first, never in guest mode,
never when memory or "Remember by herself" is off.

No real app or folder is opened: the capabilities used are replaced by
recorders.

    python3 tools/tests/test_a2_corrections.py
"""
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
CHROOT = os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot")
sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))
os.environ.setdefault("ZETA_I18N_DATA", os.path.join(CHROOT, "usr", "share", "zeta", "i18n-data"))
TMP = tempfile.mkdtemp(prefix="zeta-a2-corrections-")
os.environ["HOME"] = TMP                       # nothing of the user's is read or written
os.environ["XDG_RUNTIME_DIR"] = TMP
os.environ.pop("XDG_CONFIG_HOME", None)
for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES"):
    os.environ.pop(name, None)
os.environ["LANG"] = "C"
with open(os.path.join(HERE, "data", "a2.json"), encoding="utf-8") as f:
    DATA = json.load(f)
P = DATA["corrections_phrases"]           # the Italian sentences of this file
REQ, APP, FOLDER, FIX = P["request"], P["app"], P["folder"], P["correction"]

from intelligence import memory as M, store  # noqa: E402
from intelligence.agent import agent, capabilities as K, cap_learn as L, cap_memory as CM  # noqa: E402
from intelligence.agent import followup  # noqa: E402
from intelligence.agent.capabilities import Outcome  # noqa: E402
from intelligence.agent.understanding import understanding  # noqa: E402
from ui import memory_page  # noqa: E402

passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
        print("OK", name)
    else:
        failed += 1
        print("FAIL", name, detail)


RAN = []
for _name in ("open_application", "open_folder", "open_file", "empty_trash"):
    K.REGISTRY[_name].execute = (lambda n: lambda a: (RAN.append((n, dict(a))),
                                                      Outcome(True, "done %s" % n))[1])(_name)
    K.REGISTRY[_name].check = None


def turn(sentence, confirm=lambda _r: True):
    actions = understanding(sentence)
    if actions:
        return actions, agent.run_all(actions, confirm)
    return None, ""


def reset():
    RAN.clear()
    agent.remember([])
    agent._tried = {"at": 0.0, "actions": []}
    L._heard.update(text="", at=0.0)
    for c in store.list_corrections():
        store.delete_correction(c.id)


# ================================================================ the words
for sentence, thing in DATA["corrections"]:
    check("correction %r" % sentence, followup.correction(sentence) == thing, repr(followup.correction(sentence)))
for sentence in DATA["not_corrections"]:
    check("not a correction %r" % sentence, followup.correction(sentence) == "", repr(followup.correction(sentence)))
check("normalize", L.normalize(P["request_spaced"]) == L.normalize(REQ) == REQ)
check("unwrap", followup.unwrap([("apply_correction", {"capability": "open_folder",
                                                       "arguments": {"folder": FOLDER}})])
      == [("open_folder", {"folder": FOLDER})])
check("learnable: open a folder", L.learnable("open_folder"))
check("learnable: never a confirm-level action", not L.learnable("empty_trash"))
check("learnable: never a reminder (the user's words)", not L.learnable("add_reminder"))
check("learnable: never undo", not L.learnable("undo_last"))
check("learnable: never memory", not L.learnable("remember_fact"))

# ================================================================ the flow, in Italian
reset()
acts, said = turn(REQ)
check("it: first the app", acts == [("open_application", {"app": APP})], str(acts))
acts, said = turn(FIX)
check("it: the correction redone", RAN[-1] == ("open_folder", {"folder": FOLDER}), str(RAN))
check("it: learned and said so", "next time “%s”" % REQ in said, said)
got = store.list_corrections()
check("it: one correction kept", len(got) == 1 and got[0].said == REQ
      and got[0].capability == "open_folder" and got[0].arguments == {"folder": FOLDER}, str(got))
acts, said = turn(P["request_loud"])
check("it: next time at once", acts == [("open_folder", {"folder": FOLDER})], str(acts))
check("it: the use counted", store.list_corrections()[0].uses == 1, str(store.list_corrections()))
check("it: only the exact words", understanding(P["near"]) != [("open_folder", {"folder": FOLDER})])
rows = memory_page.correction_rows(store.list_corrections())
check("page: the row", rows and rows[0][1] == "“%s”" % REQ and rows[0][2].startswith("open the folder " + FOLDER),
      str(rows))
check("forget: understood", CM.understand(P["forget"]) == [("forget_correction", {})])
said = CM.run(P["forget"])
check("forget: done", "understood as before" in said and store.list_corrections() == [], said)
said = CM.run("forget this correction")
check("forget: nothing left", "haven't learned any correction" in said, said)
acts, _ = turn(REQ)
check("forget: as before", acts == [("open_application", {"app": APP})], str(acts))

# ================================================================ the flow, in English
reset()
turn("open taxes")
acts, said = turn("no, I meant the Taxes folder")
check("en: redone", RAN[-1] == ("open_folder", {"folder": "Taxes"}), str(RAN))
check("en: learned", [c.said for c in store.list_corrections()] == ["open taxes"])
acts, _ = turn("open taxes")
check("en: next time", acts == [("open_folder", {"folder": "Taxes"})], str(acts))
acts = understanding("close it")
check("en: «close it» is about the folder, not the wrapper", not acts or acts[0][0] != "apply_correction", str(acts))

# ================================================================ when nothing is learned
reset()
check("no previous command: not a correction", understanding(FIX) is None)
# a confirm-level action is never learned (nor offered as a correction)
store.add_correction(P["trash"], P["trash"], "empty_trash", {})
check("lookup: a confirm-level action is never run from a correction",
      understanding(P["trash"]) != [("empty_trash", {})])
reset()
mem = M.Memory()
mem.set_auto(False) if hasattr(mem, "set_auto") else mem._save_pref("auto", False)
turn(REQ)
turn(FIX)
check("auto off: redone", RAN[-1] == ("open_folder", {"folder": FOLDER}), str(RAN))
check("auto off: not learned", store.list_corrections() == [])
mem.set_auto(True) if hasattr(mem, "set_auto") else mem._save_pref("auto", True)
reset()
flag = os.path.join(TMP, "zeta", M.PAUSE_FLAG)
os.makedirs(os.path.dirname(flag), exist_ok=True)
open(flag, "w").close()
turn(REQ)
turn(FIX)
check("guest/paused: redone", RAN[-1] == ("open_folder", {"folder": FOLDER}), str(RAN))
check("guest/paused: not learned", store.list_corrections() == [])
store.add_correction(REQ, REQ, "open_folder", {"folder": FOLDER})
check("guest/paused: nothing read", understanding(REQ) == [("open_application", {"app": APP})])
os.unlink(flag)
check("forget everything: corrections gone", (M.Memory().clear("facts"), store.list_corrections())[1] == [])

# ================================================================ the table
reset()
old = store.MAX_CORRECTIONS
store.MAX_CORRECTIONS = 3
try:
    for i in range(4):
        said = P["sentence"].format(n=i)
        store.add_correction(said, said, "open_folder", {"folder": "F%d" % i})
    check("cap: at most MAX_CORRECTIONS", len(store.list_corrections()) == 3)
    said = P["sentence"].format(n=3)
    store.add_correction(said, said, "open_folder", {"folder": P["new_folder"]})
    check("same words: replaced", store.find_correction(said) == ("open_folder", {"folder": P["new_folder"]}))
    check("export has the corrections", "corrections" in json.dumps(store.stats()))
finally:
    store.MAX_CORRECTIONS = old

# ================================================================ after a command that failed
# «open work»: no app of that name. The failed command is the one the
# correction is about (seen in the VM: it was not learned).
reset()
_real = K.REGISTRY["open_application"].execute
K.REGISTRY["open_application"].execute = lambda a: (RAN.append(("open_application", dict(a))),
                                                    Outcome(False, "not found"))[1]
try:
    turn("open taxes")
    check("failed: not remembered for follow-ups", agent.previous() == [])
    acts, said = turn("no, I meant the Taxes folder")
    check("failed: redone", RAN[-1] == ("open_folder", {"folder": "Taxes"}), str(RAN))
    check("failed: learned", [c.said for c in store.list_corrections()] == ["open taxes"],
          str(store.list_corrections()))
    acts, _ = turn("open taxes")
    check("failed: next time", acts == [("open_folder", {"folder": "Taxes"})], str(acts))
finally:
    K.REGISTRY["open_application"].execute = _real

shutil.rmtree(TMP, ignore_errors=True)
print("test_a2_corrections: %d passed, %d failed" % (passed, failed))
if failed:
    sys.exit(1)
print("OK")
