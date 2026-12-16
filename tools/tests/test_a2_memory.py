#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for the 5.1 memory that understands more (package 5.1, item 4):
diet, likes, team, languages and the reply style learned by themselves
(intelligence/memory.py, i18n-data/character.json), the style in the
system prompt and not in recall, recall ranked by relation, the 500-fact
cap that drops the least used automatic fact, and the memory page title.

    python3 tools/tests/test_a2_memory.py
"""
import json
import os
import shutil
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
CHROOT = os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot")
sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))
os.environ.setdefault("ZETA_I18N_DATA", os.path.join(CHROOT, "usr", "share", "zeta", "i18n-data"))
TMP = tempfile.mkdtemp(prefix="zeta-a2-memory-")
os.environ["HOME"] = TMP                       # nothing of the user's is read or written
os.environ["XDG_RUNTIME_DIR"] = TMP
os.environ.pop("XDG_CONFIG_HOME", None)
for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES"):
    os.environ.pop(name, None)
os.environ["LANG"] = "C"
with open(os.path.join(HERE, "data", "a2.json"), encoding="utf-8") as f:
    DATA = json.load(f)
P = DATA["memory_phrases"]                # the Italian sentences of this file

from intelligence import memory as M, registry, store  # noqa: E402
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


def fresh():
    store.clear("everything")
    for f in store.list_facts():
        store.delete_fact(f.id)


# ================================================================ what is learned
for sentence, slot, value in DATA["learn"]:
    got = [(x.slot, x.value) for x in M.extract(sentence)]
    check("learn %r" % sentence, (slot, value) in got, str(got))
for sentence in DATA["not_learned"]:
    got = [(x.kind, x.slot, x.value) for x in M.extract(sentence)]
    check("not learned %r" % sentence, got == [], str(got))
for sentence, value in DATA["still_learned"]:
    got = [x.value for x in M.extract(sentence)]
    check("still learned %r" % sentence, value in got, str(got))

# ================================================================ the reply style
fresh()
mem = M.Memory()
check("style: nothing said", M.reply_style() == "")
said = mem.learn(P["style_short"])
check("style: learned", bool(said) and said[0].slot == "style", str(said))
check("style: the prompt line", M.reply_style() == M.STYLE_LINES["short"], M.reply_style())
prompt = registry.current_system_prompt({})
check("style: in the system prompt", M.STYLE_LINES["short"] in prompt)
check("style: not in recall", all(P["style_word"] not in f for f in mem.recall(P["style_words"])),
      str(mem.recall(P["style_words"])))
mem.learn("I prefer detailed answers")
check("style: the newest wins", M.reply_style() == M.STYLE_LINES["detailed"], M.reply_style())
flag = os.path.join(TMP, "zeta", M.PAUSE_FLAG)
if True:
    os.makedirs(os.path.dirname(flag), exist_ok=True)
    open(flag, "w").close()
    check("style: paused (guest) says nothing", M.reply_style() == "")
    check("style: paused prompt has no style", M.STYLE_LINES["detailed"] not in registry.current_system_prompt({}))
    os.unlink(flag)
mem.set_enabled(False)
check("style: memory off says nothing", M.reply_style() == "")
mem.set_enabled(True)

# ================================================================ recall ranked by relation
fresh()
mem = M.Memory()
mem.learn(P["son_name"])
mem.learn(P["daughter_name"])
mem.learn(P["vegetarian"])
got = mem.recall(DATA["recall_questions"]["daughter"])
check("recall: the daughter first", got and "Giulia" in got[0], str(got))
check("recall: not the son", all("Marco" not in f for f in got), str(got))
got = mem.recall(DATA["recall_questions"]["son"])
check("recall: the son first", got and "Marco" in got[0], str(got))
before = {f.id: f.uses for f in store.list_facts()}
got = mem.recall(DATA["recall_questions"]["daughter"])
after = {f.id: f.uses for f in store.list_facts()}
giulia = next(f for f in store.list_facts() if "Giulia" in f.text)
check("recall: counts the use", after[giulia.id] == before[giulia.id] + 1, str((before, after)))
check("recall: used written", giulia.used > 0)
got = mem.recall(DATA["recall_questions"]["diet"])
check("recall: the diet", any("vegetarian" in f.lower() for f in got), str(got))

# ================================================================ the 500-fact cap
fresh()
old_cap = store.MAX_FACTS
store.MAX_FACTS = 4
try:
    a, _ = store.add_fact("I like tea", auto=False)
    b, _ = store.add_fact(DATA["cap_facts"]["jazz"], slot="like:jazz", auto=True)
    time.sleep(0.01)
    c, _ = store.add_fact(DATA["cap_facts"]["team"], slot="team", auto=True)
    d, _ = store.add_fact(DATA["cap_facts"]["languages"], slot="languages", auto=True)
    store.touch_facts([b.id])              # the jazz was used, the team and the languages not
    e, outcome = store.add_fact(DATA["cap_facts"]["diet"], slot="diet:vegetarian", auto=True)
    ids = {f.id for f in store.list_facts()}
    check("cap: the new fact kept", e is not None and outcome == "added", outcome)
    check("cap: the oldest unused automatic fact dropped", c.id not in ids and d.id in ids, str(ids))
    check("cap: the used one stays", b.id in ids)
    check("cap: a fact said by the user never dropped", a.id in ids)
    store.touch_facts([d.id, e.id, d.id])
    f, outcome = store.add_fact(P["pizza"], slot="like:pizza", auto=True)
    ids = {x.id for x in store.list_facts()}
    check("cap: the least used goes next", b.id not in ids and d.id in ids and e.id in ids, str(ids))
    fresh()
    for said in ("The car is blue", "Ostriches run fast", "Keys under the mat", "Bins go out Tuesday"):
        store.add_fact(said, auto=False)
    g, outcome = store.add_fact(P["blues"], slot="like:blues", auto=True)
    check("cap: only facts said by the user: full", g is None and outcome == "full", outcome)
finally:
    store.MAX_FACTS = old_cap

# ================================================================ the memory page
fresh()
store.add_fact(DATA["cap_facts"]["jazz"], slot="like:jazz", auto=True)
store.add_fact("I like tea", auto=False)
rows = memory_page.rows(store.list_facts())
auto = [r for r in rows if r[2] == DATA["cap_facts"]["jazz"]][0]
said = [r for r in rows if r[2] == "I like tea"][0]
check("page: learned by ZETA on <date>", auto[1].startswith("learned by ZETA on 20"), auto[1])
check("page: said by the user, only the date", "ZETA" not in said[1], said[1])

shutil.rmtree(TMP, ignore_errors=True)
print("test_a2_memory: %d passed, %d failed" % (passed, failed))
if failed:
    sys.exit(1)
print("OK")
