#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for ZETA's episodic memory (package 5.1, item 5): the saved
conversation searchable (store.turns_fts, FTS5 trigram), added to a 5.0
memory.db when it is opened, and recall_conversation in
agent/cap_memory.py: "what did we talk about yesterday?", "what did I tell
you about the mortgage last week?". The Italian sentences are in
data/a2.json ("turns", "episodic_phrases").

The migration is checked on a database written by the 5.0 store itself
(the copy kept in .cache/v50/bugfix-backup, schema 1); without that copy
the same tables are written by hand. Retention, secure_delete, guest mode
and "Forget everything" keep working.

    python3 tools/tests/test_a2_episodic.py
"""
import importlib.util
import json
import os
import shutil
import sqlite3
import sys
import tempfile
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..", "..")
CHROOT = os.path.join(ROOT, "live-build", "config", "includes.chroot")
sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))
os.environ.setdefault("ZETA_I18N_DATA", os.path.join(CHROOT, "usr", "share", "zeta", "i18n-data"))
TMP = tempfile.mkdtemp(prefix="zeta-a2-episodic-")
os.environ["HOME"] = TMP                       # nothing of the user's is read or written
os.environ["XDG_RUNTIME_DIR"] = TMP
os.environ.pop("XDG_CONFIG_HOME", None)
for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES"):
    os.environ.pop(name, None)
os.environ["LANG"] = "C"
with open(os.path.join(HERE, "data", "a2.json"), encoding="utf-8") as f:
    DATA = json.load(f)
P = DATA["episodic_phrases"]              # the Italian sentences of this file
TURNS = [t[1:] for t in DATA["turns"]]   # (asked, answered): terminal, mortgage cost, bank, weather, old
TOPIC, OLD, CITY, TERMINAL = P["topic"], P["old_word"], P["city"], P["terminal_word"]

passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
        print("OK", name)
    else:
        failed += 1
        print("FAIL", name, detail)


def ts(text):
    return datetime.strptime(text, "%Y-%m-%d %H:%M").timestamp()


# ================================================================ a 5.0 database
OLD_DB = os.path.join(TMP, "old", "memory.db")
os.makedirs(os.path.dirname(OLD_DB))
OLD_STORE = os.path.join(ROOT, ".cache", "v50", "bugfix-backup", "live-build", "config", "includes.chroot",
                         "usr", "lib", "zeta", "intelligence", "store.py")
from pathlib import Path  # noqa: E402

if os.path.isfile(OLD_STORE):
    spec = importlib.util.spec_from_file_location("intelligence.store_5_0", OLD_STORE)
    old = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = old
    spec.loader.exec_module(old)
    check("migration: the 5.0 store is schema 1", old.SCHEMA == 1)
    old.add_fact("My daughter is called Giulia", path=Path(OLD_DB), slot="rel:daughter", auto=True)
    old.add_fact("I like tea", path=Path(OLD_DB))
    with old.opened(Path(OLD_DB)) as db:
        for when, asked, answered in DATA["turns"]:
            db.executemany("INSERT INTO turns(t, role, content, action) VALUES (?,?,?,0)",
                           [(ts(when), "user", asked), (ts(when), "assistant", answered)])
    made_by = "the 5.0 store"
else:
    # the tables of a 5.0 file; facts_fts has been next to facts since 2.5,
    # and deleting a fact its index lacks makes FTS5 report a damaged file
    con = sqlite3.connect(OLD_DB)
    con.executescript("""
        CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
        INSERT INTO meta VALUES ('schema', '1');
        CREATE TABLE turns (id INTEGER PRIMARY KEY, t REAL, role TEXT, content TEXT, action INTEGER DEFAULT 0);
        CREATE TABLE facts (id INTEGER PRIMARY KEY, text TEXT, key TEXT UNIQUE, created REAL,
                            used REAL DEFAULT 0, slot TEXT DEFAULT '', auto INTEGER DEFAULT 0,
                            uses INTEGER DEFAULT 0);
        INSERT INTO facts(text, key, created, slot, auto) VALUES ('My daughter is called Giulia', 'k1', 1, 'rel:daughter', 1);
        INSERT INTO facts(text, key, created) VALUES ('I like tea', 'k2', 2);
        CREATE VIRTUAL TABLE facts_fts USING fts5(text, content='facts', content_rowid='id', tokenize='trigram');
        INSERT INTO facts_fts(facts_fts) VALUES ('rebuild');
    """)
    for when, asked, answered in DATA["turns"]:
        con.executemany("INSERT INTO turns(t, role, content, action) VALUES (?,?,?,0)",
                        [(ts(when), "user", asked), (ts(when), "assistant", answered)])
    con.commit()
    con.close()
    made_by = "hand-written schema 1 tables"
print("migration from:", made_by)
con = sqlite3.connect(OLD_DB)
names = {r[0] for r in con.execute("SELECT name FROM sqlite_master")}
con.close()
check("migration: no turns_fts before", "turns_fts" not in names and "corrections" not in names, str(names))

from intelligence import memory as M, store  # noqa: E402
from intelligence.agent import cap_memory as CM  # noqa: E402

store._checked.discard(str(Path(OLD_DB))) if isinstance(getattr(store, "_checked", None), set) else None
found = store.search_turns(TOPIC, 0, ts("2027-01-01 00:00"), 10, path=Path(OLD_DB)) \
    if "path" in store.search_turns.__code__.co_varnames else None
con = sqlite3.connect(OLD_DB)
names = {r[0] for r in con.execute("SELECT name FROM sqlite_master")}
schema = con.execute("SELECT value FROM meta WHERE key='schema'").fetchone()
facts = [r[0] for r in con.execute("SELECT text FROM facts ORDER BY id")]
turns = con.execute("SELECT count(*) FROM turns").fetchone()[0]
indexed = con.execute("SELECT count(*) FROM turns_fts WHERE turns_fts MATCH 'mutuo'").fetchone()[0] \
    if "turns_fts" in names else 0
con.close()
check("migration: turns_fts and corrections added", {"turns_fts", "corrections"} <= names, str(names))
check("migration: schema 2", schema and schema[0] == "2", str(schema))
check("migration: the facts kept", facts == ["My daughter is called Giulia", "I like tea"], str(facts))
check("migration: the turns kept", turns == 2 * len(DATA["turns"]), str(turns))
check("migration: the old turns are found", indexed == 3, str(indexed))
if found is not None:
    check("migration: search_turns on the old database", len(found) == 3, str(found))

# the user's own database: the migrated copy, at the real place
os.makedirs(str(store.STATE_DIR), exist_ok=True)
shutil.copy(OLD_DB, str(store.DB_FILE))
with store.opened() as db:
    check("secure_delete on", db.execute("PRAGMA secure_delete").fetchone()[0] == 1)

# ================================================================ the questions
for sentence, day, about in DATA["recall"]:
    got = CM.understand(sentence)
    check("understood %r" % sentence, got == [("recall_conversation", {"about": about, "day": day})], str(got))
for sentence in DATA["not_recall"]:
    got = CM.understand(sentence)
    check("not a recall %r" % sentence, not got or got[0][0] != "recall_conversation", str(got))

NOW = datetime(2026, 12, 14, 15, 0)            # a Monday
CM.NOW = lambda: NOW
M.Memory().set_retention(365) if hasattr(M.Memory, "set_retention") else None


def ask(sentence):
    return CM.run(sentence) or ""


got = ask(P["yesterday"])
check("yesterday: the questions", TURNS[0][0] in got and TURNS[1][0] in got, got)
check("yesterday: the day said", got.startswith("You asked me yesterday"), got)
check("yesterday: with the time", "09:00" in got and "20:00" in got, got)
check("yesterday: not today", CITY not in got, got)
got = ask(P["mortgage_last_week"])
check("mortgage last week: found", TURNS[2][0] in got and "last week" in got, got)
check("mortgage last week: the day", "December 8" in got, got)
check("mortgage last week: the answer too", TURNS[2][1] in got, got)
check("mortgage last week: Sunday the 13th is last week too", TURNS[1][0] in got, got)
check("mortgage last week: not October", OLD not in got, got)
got = ask("what did I ask you this morning?")
check("this morning", TURNS[3][0] in got and TERMINAL not in got, got)
got = ask(P["yesterday_evening"])
check("yesterday evening", TOPIC in got and TERMINAL not in got, got)
got = ask(P["no_day"])
check("no day: today", CITY in got and TERMINAL not in got, got)
got = ask(P["last_monday"])
check("last Monday: nothing", "We didn't talk" in got and "December 7" in got, got)
got = ask(P["never_said"])
check("about something never said", "I found nothing about" in got, got)
got = ask("what did I tell you about the mortgage last week?")
check("english about: trigram on 'mortgage' finds nothing in Italian turns", "I found nothing" in got, got)

# the old question is beyond the retention period: prune removes it from the index too
old_found = store.search_turns(OLD, 0, NOW.timestamp(), 5)
check("before prune: the old turn is found", len(old_found) == 1, str(old_found))
store.prune(30)
check("retention: the old turn left the index", store.search_turns(OLD, 0, NOW.timestamp(), 5) == [])
check("retention: the recent turns stay", len(store.search_turns(TOPIC, 0, NOW.timestamp(), 5)) == 2)

# ================================================================ off, guest, forget everything
mem = M.Memory()
mem.set_enabled(False)
got = ask(P["yesterday"])
check("memory off: said so", "memory is off" in got, got)
mem.set_enabled(True)
flag = os.path.join(TMP, "zeta", M.PAUSE_FLAG)
os.makedirs(os.path.dirname(flag), exist_ok=True)
open(flag, "w").close()
got = ask(P["yesterday"])
check("guest/paused: nothing told", TERMINAL not in got and got, got)
os.unlink(flag)
store.add_correction("open taxes", "open taxes", "open_folder", {"folder": "Taxes"})
mem.clear("facts")                             # "Forget everything" of the memory page
check("forget everything: facts gone", store.list_facts() == [])
check("forget everything: corrections gone", store.list_corrections() == [])
check("forget everything: the conversation is kept", len(store.search_turns(TOPIC, 0, NOW.timestamp(), 5)) == 2)
mem.clear("conversation")
check("clear conversation: nothing found", store.search_turns(TOPIC, 0, NOW.timestamp(), 5) == [])
got = ask(P["no_day"])
check("clear conversation: said so", "We haven't talked yet" in got, got)
with open(str(store.DB_FILE), "rb") as f:
    raw = f.read()
check("secure_delete: the words left the file", TURNS[0][0].encode("utf-8") not in raw)

shutil.rmtree(TMP, ignore_errors=True)
print("test_a2_episodic: %d passed, %d failed" % (passed, failed))
if failed:
    sys.exit(1)
print("OK")
