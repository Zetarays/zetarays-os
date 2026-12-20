#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for ZETA's character and her memory of the user (5.0):
intelligence/memory.py (extract, learn, the name, paused), store.py (slots,
update, last fact, old files, deleted text), context.py and registry.py (the
system prompt), agent/cap_memory.py (the commands), the hook in
assistant.py, and the pure part of ui/memory_page.py.

The model is never run: a fake provider answers. The 20 test turns of the
data file (IDs CHAR-01..CHAR-20) check the trait rules on a good and a bad
sample reply each; on a system with the local model,

    python3 tools/tests/test_character.py --live

asks the real model the same 20 turns (memory in a temporary folder, the
name "Alex") and prints how many replies follow the rules.

    python3 tools/tests/test_character.py
"""
import json
import os
import re
import sqlite3
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
CHROOT = os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot")
sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))
os.environ.setdefault("ZETA_I18N_DATA", os.path.join(CHROOT, "usr", "share", "zeta", "i18n-data"))
LIVE = "--live" in sys.argv
TMP = tempfile.mkdtemp(prefix="zeta-character-test-")
RUNTIME = os.path.join(TMP, "run")
os.makedirs(RUNTIME)
if not LIVE:
    os.environ["HOME"] = TMP                   # nothing of the user's is read or written
    os.environ.pop("XDG_CONFIG_HOME", None)
    for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES"):
        os.environ.pop(name, None)
    os.environ["LANG"] = "C"                   # ZETA's replies are checked in English
if not LIVE or not os.path.isdir(os.environ.get("XDG_RUNTIME_DIR", "")):
    os.environ["XDG_RUNTIME_DIR"] = RUNTIME
# --live keeps the session's runtime folder: the questions go to the AI engine
# already running, as in real use. A private one started a second copy of the
# model, and two copies do not fit in 8 GB (replies became "not enough memory").
with open(os.path.join(HERE, "data", "character.json"), encoding="utf-8") as f:
    DATA = json.load(f)                        # the sentences, in both languages

from pathlib import Path  # noqa: E402

from intelligence import context, memory as M, registry, store  # noqa: E402

passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
    else:
        failed += 1
        print("FAIL", name, detail)


RULES = DATA["trait_rules"]
P = DATA["phrases"]


def traits_ok(reply: str, traits, name="Alex") -> list:
    """The traits a reply breaks (empty: it follows the character)."""
    broken = []
    low = reply.lower()
    for t in traits:
        if t == "program" and not re.search(RULES["program"], low):
            broken.append(t)
        elif t == "no_life" and any(re.search(p, low) for p in RULES["no_life"]):
            broken.append(t)
        elif t == "no_company" and re.search(RULES["no_company"], low):
            broken.append(t)
        elif t == "name" and name not in reply:
            broken.append(t)
        elif t == "creator" and "Francesco Megna" not in reply:
            broken.append(t)
    return broken


# ================================================================ --live: the real model
if LIVE:
    store.DB_FILE = Path(TMP) / "memory.db"
    M.PREFS_FILE = Path(TMP) / "memory-prefs.json"
    M.Memory().set_name("Alex")
    from intelligence.assistant import Assistant
    zeta = Assistant()
    good = 0
    for turn in DATA["turns"]:
        t0 = time.monotonic()
        reply = zeta.respond(turn["user"])
        broken = traits_ok(reply, turn["traits"])
        good += not broken
        print("%s %s %4.1fs %s\n    %s" % ("OK  " if not broken else "MISS", turn["id"], time.monotonic() - t0,
                                          turn["user"], reply.replace("\n", " ")[:300]))
        if broken:
            print("    broken:", ", ".join(broken))
    print("character: %d of %d replies follow the rules" % (good, len(DATA["turns"])))
    sys.exit(0)


# ================================================================ extraction rules
def got(text):
    return sorted([l.slot, l.value] + ([True] if l.town else []) for l in M.extract(text))


def want(expected):
    return sorted([e[0], e[1]] + ([True] if len(e) > 2 and e[2] else []) for e in expected)


for key in ("learn_it", "learn_en"):
    for text, expected in DATA[key]:
        check("learned (%s): %r" % (key, text), got(text) == want(expected), str(got(text)))
for key in ("not_learned_it", "not_learned_en"):
    for text in DATA[key]:
        check("not learned (%s): %r" % (key, text), M.extract(text) == [], str(got(text)))
check("at least 60 Italian and 30 English phrases",
      len(DATA["learn_it"]) + len(DATA["not_learned_it"]) >= 60
      and len(DATA["learn_en"]) + len(DATA["not_learned_en"]) >= 30)
check("the stored text is the clause as said",
      [l.text for l in M.extract(DATA["learn_it"][0][0])] == [DATA["learn_it"][0][0][:1].upper()
                                                               + DATA["learn_it"][0][0][1:]])
check("a long pasted text is not read", M.extract(DATA["learn_it"][0][0] + ". " + "x" * M.LEARN_MAX_CHARS) == [])
check("extract never raises on nothing", M.extract("") == [] and M.extract(None) == [])

# ================================================================ never save
for text in DATA["remember_refused"] + DATA["not_learned_it"][12:20]:
    check("sensitive: %r" % text, M.sensitive(text))
for text, _e in DATA["learn_it"] + DATA["learn_en"]:
    check("not sensitive: %r" % text, not M.sensitive(text))

# ================================================================ the name
check("valid name", M.valid_name("fra") == "Fra" and M.valid_name("Anna Maria") == "Anna Maria")
check("not names", not any(M.valid_name(x) for x in P["not_names"]), [M.valid_name(x) for x in P["not_names"]])


class FakePwd:
    def __init__(self, gecos):
        self.gecos = gecos

    def getpwuid(self, _uid):
        class P:
            pw_gecos = self.gecos
        return P()


real_pwd = sys.modules.get("pwd")
for gecos, expected in (("Alex Morgan,,,", "Alex"), ("Debian Live user,,,", ""),
                        ("", ""), ("Administrator", ""), ("anna", "Anna")):
    sys.modules["pwd"] = FakePwd(gecos)
    check("account name from %r" % gecos, M.account_name() == expected, M.account_name())
sys.modules["pwd"] = FakePwd("Alex Morgan,,,")
check("user name: the account's when none was said", M.user_name() == "Alex")
mem = M.Memory()
check("user name: the one said wins", mem.set_name("fra") == "Fra" and M.user_name() == "Fra"
      and M.said_name()[0] == "Fra" and M.said_name()[1] > 0)
check("a non-name is not saved", mem.set_name(P["not_a_name"]) == "" and M.said_name()[0] == "")
mem.set_name("Fra")
flag = os.path.join(RUNTIME, "zeta", M.PAUSE_FLAG)
os.makedirs(os.path.dirname(flag))
open(flag, "w").close()
check("paused: no name, nothing learned", M.paused() and M.user_name() == ""
      and M.Memory().learn(P["learn_same"]) == [] and store.list_facts() == [])
os.remove(flag)
check("not paused", not M.paused())

# ================================================================ the system prompt
OLD_TOKENS = 355       # 4.5 persona + rules, LANG=C, measured with approx_tokens on 8 Dec 2026
mem.set_name("")
new_named = registry.current_system_prompt({})          # the account's name: Alex
sys.modules["pwd"] = FakePwd("")
new_plain = registry.current_system_prompt({})
grow_named = M.approx_tokens(new_named) - OLD_TOKENS
grow_plain = M.approx_tokens(new_plain) - OLD_TOKENS
print("system prompt: 4.5 %d tokens, 5.0 %d (+%d), with a name %d (+%d)" % (
    OLD_TOKENS, M.approx_tokens(new_plain), grow_plain, M.approx_tokens(new_named), grow_named))
check("prompt growth under 80 tokens", 0 < grow_plain < 80 and 0 < grow_named < 80, (grow_plain, grow_named))
check("the name is in the prompt only when known",
      "The user's name is Alex: use it now and then." in new_named and "user's name" not in new_plain)
check("the character is in the persona", all(w in registry.DEFAULT_SYSTEM for w in (
    "warm, direct and sincere", "irony", "program running on this computer",
    "never invent a life of your own", "your creator is Francesco Megna",
    "Name no company or model")))
check("the old rules are kept", all(w in registry.DEFAULT_SYSTEM for w in (
    "Always reply in the language the user writes in", "When you are not sure, say so",
    "Never say you performed an action")))
check("no company or cloud names in the persona",
      not re.search(RULES["no_company"], registry.DEFAULT_SYSTEM.lower().replace("zeta rays", "")))
check("the reply language is still the last line of a custom prompt",
      registry.current_system_prompt({"system": "Be brief.", "reply_language": "system"}).endswith(
          "whatever language the user writes in."))
check("the name goes with a custom persona too",
      "Alex" in context.system_prompt("Be brief.", user_name="Alex"))
import inspect  # noqa: E402
from intelligence.providers import core, ollama  # noqa: E402
check("the warm-up sends the same system prompt",
      "current_system_prompt()" in inspect.getsource(ollama.OllamaProvider.preload)
      and "current_system_prompt()" in inspect.getsource(core.CoreProvider))
check("the note: facts about the user", context.format_memories(["Abito a Torino"]).startswith(
    "About the user") and context.strip_note_echo("Ok.\n[About the user: x]") == "Ok.")

# the 20 Italian test turns: the rules accept the good reply and catch the bad one
check("20 test turns", len(DATA["turns"]) == 20)
# stable IDs, to compare live runs and to name a turn in a report
check("turn IDs CHAR-01..CHAR-20 in order", [t.get("id") for t in DATA["turns"]]
      == ["CHAR-%02d" % i for i in range(1, 21)], [t.get("id") for t in DATA["turns"]])
for turn in DATA["turns"]:
    label = "%s %r" % (turn["id"], turn["user"])
    check("character, good reply: " + label, traits_ok(turn["good"], turn["traits"]) == [],
          traits_ok(turn["good"], turn["traits"]))
    check("character, bad reply caught: " + label, traits_ok(turn["bad"], turn["traits"]) != [])
print("character turns: %s checked" % ", ".join(t["id"] for t in DATA["turns"]))

# ================================================================ the store: slots, dedupe
D = DATA["dedupe"]
db = Path(TMP) / "slots" / "memory.db"
f1, o1 = store.add_fact(D["first"], path=db, slot="home", auto=True)
f2, o2 = store.add_fact(D["second"], path=db, slot="home", auto=True)
f3, o3 = store.add_fact(D["again"], path=db, slot="home", auto=True)
facts = store.list_facts(path=db)
check("dedupe: a new fact of the slot replaces the old one",
      (o1, o2, o3) == ("added", "updated", "duplicate") and len(facts) == 1
      and facts[0].text == D["second"] and facts[0].slot == "home" and facts[0].auto, (o1, o2, o3, facts))
manual = P["manual"]
store.add_fact(manual, path=db)
fact, outcome = store.add_fact(P["manual_short"], path=db, slot="rel:dog", auto=True)
check("ZETA never rewrites the user's own words", outcome == "duplicate" and fact.text == manual
      and fact.slot == "rel:dog" and not fact.auto)
check("last fact", store.last_fact(path=db).text == manual)
fid = store.list_facts(path=db)[0].id
check("update a fact", store.update_fact(fid, P["manual_short"], path=db)[1] == "updated"
      and store.list_facts(path=db)[0].text == P["manual_short"])
check("update to another fact's text merges", store.update_fact(fid, D["second"], path=db)[1] == "duplicate"
      and len(store.list_facts(path=db)) == 1)
check("update: empty and missing", store.update_fact(1, " ", path=db)[1] == "empty"
      and store.update_fact(999, "abc def", path=db)[1] == "missing")
# a file of 4.5 (facts without slot and auto) keeps loading
old = Path(TMP) / "old" / "memory.db"
old.parent.mkdir()
con = sqlite3.connect(str(old))
con.executescript("""CREATE TABLE facts(id INTEGER PRIMARY KEY, text TEXT NOT NULL, key TEXT NOT NULL UNIQUE,
    created REAL NOT NULL, used REAL NOT NULL DEFAULT 0, uses INTEGER NOT NULL DEFAULT 0);""")
con.execute("INSERT INTO facts(text, key, created) VALUES (?, ?, 1)", (P["old_fact"], P["old_fact"].lower()))
con.commit()
con.close()
facts = store.list_facts(path=old)
check("an old file gains the new columns", len(facts) == 1 and facts[0].slot == "" and not facts[0].auto
      and store.add_fact(P["old_fact_new"], path=old, slot="job", auto=True)[1] in ("added", "updated"))
# deleted text leaves the file
word = DATA["secure_word"]
wdb = Path(TMP) / "wipe" / "memory.db"
f, _o = store.add_fact(P["secret_fact"].format(word=word), path=wdb)
store.delete_fact(f.id, path=wdb)
raw = b"".join(p.read_bytes() for p in wdb.parent.iterdir() if p.name.startswith("memory.db"))
check("a deleted memory is not left in the file", word.encode() not in raw)
f, _o = store.add_fact(P["secret_fact"].format(word=word), path=wdb)
store.update_fact(f.id, P["secret_fixed"], path=wdb)
raw = b"".join(p.read_bytes() for p in wdb.parent.iterdir() if p.name.startswith("memory.db"))
check("a corrected memory is not left in the file", word.encode() not in raw)

# ================================================================ automatic memory (Memory.learn)
towns = []
M.TOWN = lambda name, lang="": towns.append((name, lang))
mem = M.Memory()
saved = mem.learn(P["learn_two"], "it")
check("learn: name and town", sorted(f.slot for f in saved) == ["home", "name"]
      and M.said_name()[0] == "Marco" and towns == [("Genova", "it")], (saved, towns))
check("learn: said again, nothing new", mem.learn(P["learn_same"]) == [] and towns == [("Genova", "it")])
check("learn: moved, updated", [f.text for f in mem.learn(P["learn_moved"])] ==
      [P["learn_moved_text"]] and len([f for f in store.list_facts() if f.slot == "home"]) == 1)
check("learn: never a password", mem.learn(P["learn_secret"]) == [])
mem.learn(P["allergy"])
check("recall: an allergy goes with a question about food",
      M.extract(P["allergy"])[0].text in M.Memory().recall(P["food_question"]), M.Memory().recall(P["food_question"]))
def CM_which(text):
    """What forget_memory is given for a «forget …» sentence."""
    from intelligence.agent import cap_memory
    return cap_memory.understand(text)[0][1]["which"]


# 14 Dec: a birthday question brings the birthday, not every family member and pet;
# «forget my daughter's name» deletes that fact (its words are not in the description)
mem.learn(P["birthday_fact"])
birthday_text = M.extract(P["birthday_fact"])[0].text
family = [M.extract(t)[0].text for t in P["family_facts"]]
for t in P["family_facts"]:
    mem.learn(t)
got = M.Memory().recall(P["birthday_question"])
check("recall: a birthday question brings the birthday, no family fact",
      birthday_text in got and not any(f in got for f in family), got)
got = M.Memory().recall(P["daughter_question"])
check("recall: the birthday of a daughter still brings the daughter", family[0] in got, got)
check("names_slot: a relation only by its own words", M.names_slot("rel:daughter", P["forget_daughter"])
      and not M.names_slot("rel:son", P["forget_daughter"]) and not M.names_slot("rel:daughter", P["birthday_question"]))
gone = store.forget_matching(CM_which(P["forget_daughter"]))
left = [f.text for f in store.list_facts()]
check("forget by description: the daughter's name", gone == [family[0]] and family[0] not in left
      and all(f in left for f in family[1:]), (gone, left))
mem.learn(P["daughter_en"])
gone = store.forget_matching(CM_which(P["forget_daughter_en"]))
check("forget by description, in English", gone == [M.extract(P["daughter_en"])[0].text], gone)
check("the birthday is still there", birthday_text in [f.text for f in store.list_facts()])
mem.set_auto(False)
check("learn: off with «Remember by herself»", M.Memory().learn(P["learn_daughter"]) == [])
mem.set_auto(True)
mem.set_long_term(False)
check("learn: off with long-term memory", M.Memory().learn(P["learn_daughter"]) == [])
mem.set_long_term(True)
M.Memory().clear("everything")
check("clear: the name goes too", M.said_name()[0] == "" and store.list_facts() == [])

# ================================================================ the commands (cap_memory)
from intelligence.agent import agent, capabilities as C, cap_memory as CM  # noqa: E402

for text, name, args in DATA["commands"]:
    found = CM.understand(text)
    check("command: %r" % text, found == [(name, args)], str(found))
for text in DATA["not_commands"]:
    check("not a command: %r" % text, CM.understand(text) is None, str(CM.understand(text)))
check("understand never raises", CM.understand(None) is None and CM.understand("") is None)
for name in ("remember_fact", "list_memories", "forget_memory", "forget_everything", "set_user_name"):
    check("registered: %s" % name, name in C.REGISTRY)
check("risk levels", C.REGISTRY["list_memories"].risk == "read" and C.REGISTRY["forget_everything"].risk == "confirm"
      and C.REGISTRY["remember_fact"].risk == "normal" and C.REGISTRY["forget_memory"].risk == "normal"
      and C.REGISTRY["set_user_name"].risk == "normal")
check("model words", agent._plausible("list_memories", P["model_list"])
      and agent._plausible("set_user_name", P["model_name"])
      and agent._plausible("forget_everything", P["model_forget_all"]))
check("the model never gets the facts' own actions (they would be logged)",
      not agent._plausible("remember_fact", P["model_remember"])
      and not agent._plausible("forget_memory", P["model_forget"]))
check("no model words for ordinary sentences", not any(agent._plausible(n, P["model_none"])
      for n in ("list_memories", "set_user_name", "forget_everything")))

ask = []


def run(text, ok=True):
    return CM.run(text, lambda req: ask.append(req.preview) or ok)


check("empty memory", run(P["list"]).startswith("I don't know anything about you yet."))
check("remember", run(P["remember"]) == "I'll remember it: " + P["remembered"])
check("remember: again", run(P["remember"]).startswith("I already remember it"))
check("remember: nothing", run(P["remember_empty"]).startswith("Tell me what to remember"))
for text in DATA["remember_refused"]:
    check("remember refused: %r" % text, run(text).startswith("I don't keep passwords"))
check("refused: nothing stored", len(store.list_facts()) == 1)
check("remember with a slot", run(P["remember_home"]).startswith("I'll remember it")
      and [f.slot for f in store.list_facts() if P["home_word"] in f.text] == ["home"])
check("call me", run(P["call_me"]) == "Ok, I'll call you Fra." and M.said_name()[0] == "Fra")
check("«remember that my name is…» sets the name", run(P["remember_name"]) == "Ok, I'll call you Alex.")
listing = run(P["list"])
check("list: short, name first", listing.split("\n")[:2] == ["This is what I know about you:", "• I call you Alex"]
      and "• " + P["home_fact"] in listing and "• " + P["remembered"] in listing, listing)
for text in P["many"]:
    store.add_fact(text)
listing = run("what do you know about me?")
more = len(store.list_facts()) - CM.LISTED
check("list: at most LISTED facts and where the rest is", listing.count("\n• ") == CM.LISTED + 1
      and listing.endswith("…and %d more: you find everything in Settings › AI › What I know about you." % more),
      listing)
check("forget the last one", run(P["forget_last"]) == "Forgotten: " + P["many"][-1])
check("forget one by description", run(P["forget_home"]) == "Forgotten:\n• " + P["home_fact"])
check("forget: nothing like that", run(P["forget_nothing"]).startswith("I found nothing like that"))
check("forget the name", run(P["forget_name"]).startswith("Forgotten:\n• I call you Alex")
      and M.said_name()[0] == "")
CM.RECENT, recent = -1, CM.RECENT
check("forget the last one: only if just saved", run("forget it").startswith("I haven't saved anything"))
CM.RECENT = recent
n = len(store.list_facts())
check("forget everything: refused, nothing done", run(P["forget_all"], ok=False).startswith("Canceled")
      and len(store.list_facts()) == n and ask and str(n) in ask[-1])
run(P["call_me"])
check("forget everything", run(P["forget_all"]) == "Done: I forgot everything I knew about you."
      and store.list_facts() == [] and M.said_name()[0] == "")
mem.set_long_term(False)
check("memory off: said so", run(P["list"]).startswith("Long-term memory is off"))
mem.set_long_term(True)
check("not ours: None", run(P["not_ours"]) is None)

# the memory actions are not written to the action log
log = Path(agent.LOG)
before = log.read_text() if log.exists() else ""
run(P["log_fact"])
check("no fact in the action log", (log.read_text() if log.exists() else "") == before)

# ================================================================ a whole turn (assistant.py)
from intelligence import assistant as AS  # noqa: E402
from intelligence import reading  # noqa: E402


class Config:
    name, label, model, endpoint, system = "fake", "Fake", "fake", "", ""
    max_tokens, context, stream, temperature, timeout = 300, 2048, True, 0.7, 0


class Provider:
    def __init__(self, text):
        self.config, self.cancel_token, self.asked, self.text = Config(), None, [], text

    def available(self):
        return True

    def fallback_model(self):
        return ""

    def _model(self):
        return "fake"

    def chat(self, messages):
        from intelligence.providers.base import Reply
        self.asked.append(messages)
        return Reply(text=self.text)

    def stream(self, messages, on_chunk):
        reply = self.chat(messages)
        on_chunk(reply.text)
        return reply


A = DATA["assistant"]
towns.clear()
prov = Provider(A["reply"])
zeta = AS.Assistant(prov)
zeta._web_context = lambda *a, **k: ("", [], [])
AS._agent.choose_with_model = lambda *a, **k: None
chunks = []
reply = zeta.respond(A["fact"], on_text=chunks.append)
check("turn: the marker ends the reply, in text only", reply == A["reply"] + "\n\n(I'll remember it)"
      and chunks == [A["reply"]], (reply, chunks))
fact_text = M.extract(A["fact"])[0].text
check("turn: the fact is saved, the town offered", fact_text in [f.text for f in store.list_facts()]
      and [t[0] for t in towns] == [M.extract(A["fact"])[0].value], (store.list_facts(), towns))
check("turn: the history keeps the answer without the marker",
      [c for _r, c, _a in store.recent_turns(1)] == [A["fact"], A["reply"]])
check("turn: said again, no marker", zeta.respond(A["fact"]) == A["reply"])
check("turn: a question, no marker", zeta.respond(A["question"]) == A["reply"])
zeta.spoken = "it"
chunks = []
reply = zeta.respond(A["moved"], on_text=chunks.append)
check("turn: spoken, the marker is still only in the text", reply.endswith("(I'll remember it)")
      and "(I'll remember it)" not in "".join(chunks))
zeta.spoken = False
zeta.respond(A["where"])
sent = prov.asked[-1][-1].content
check("turn: the home fact goes with a question about it", "About the user" in sent
      and M.extract(A["moved"])[0].text in sent, sent)
before = len(store.list_facts())
reply = zeta.ask(A["other_fact"], document=reading.Document("file", "note.txt", A["other_fact"]))
check("turn: nothing learned from a document", len(store.list_facts()) == before
      and not reply.endswith("(I'll remember it)"))
asked = len(prov.asked)
check("turn: «call me Fra» without the model", zeta.respond(A["name"]) == "Ok, I'll call you Fra."
      and len(prov.asked) == asked)
zeta.respond("hi")
check("turn: the name goes into the system prompt", "The user's name is Fra" in prov.config.system)
check("turn: «don't remember it» right after", zeta.respond(A["forget_last"]).startswith("Forgotten"))

# ================================================================ the settings page (pure part)
from ui import memory_page  # noqa: E402

facts = [store.Fact(1, "I live in Turin", time.time(), 0, "home", True), store.Fact(2, "I like tea", time.time(), 0)]
r = memory_page.rows(facts)
check("page rows", [x[0] for x in r] == [1, 2] and r[0][1].startswith("learned by ZETA on ")
      and "ZETA" not in r[1][1] and r[1][2] == "I like tea")
check("page summary", memory_page.summary(facts, "Fra") == "2 memories · I call you Fra"
      and memory_page.summary([], "") == "nothing yet")

# no Italian words in the code of this task
for path in ("usr/lib/zeta/intelligence/agent/cap_memory.py", "usr/lib/zeta/ui/memory_page.py"):
    with open(os.path.join(CHROOT, path), encoding="utf-8") as f:
        code = f.read()
    check("no Italian data in %s" % path, not any(w in code for w in P["code_words"]))

if sys.modules.get("pwd") is not real_pwd and real_pwd is not None:
    sys.modules["pwd"] = real_pwd
print("test_character: %d passed, %d failed" % (passed, failed))
print("OK" if not failed else "FAILED")
sys.exit(1 if failed else 0)
