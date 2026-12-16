# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS Intelligence — the local memory store (one SQLite file).

Everything ZETA remembers lives in ~/.local/share/zeta/memory.db, readable by
the user only, and never leaves the computer:

  turns      the conversation (it used to be history.jsonl). Only the latest
             turns go back to the model (memory.trim_history); older ones are
             deleted after the retention period chosen in Settings › AI.
  facts      long-term memories: the ones the user asked for ("remember
             that…", or added in Settings › AI) and, since 5.0, the durable
             personal facts the user stated about themselves, picked by local
             rules (memory.extract; the switch "Remember by herself" turns
             it off). A fact with a slot ("home", "job", "rel:daughter"...)
             replaces the older fact of the same slot. Each question gets at
             most a few of them, the ones that match it, never the whole
             list. At the cap (MAX_FACTS) the oldest automatic fact that
             was used the least (`uses`, counted at each recall) makes room.
  corrections  since 5.1, what ZETA learned when the user corrected her
             ("no, I meant the Work folder", agent/cap_learn.py): the
             request as said, normalized, and the action it means.
  knowledge  reference material with its provenance: the verified facts
             shipped with ZETA RAYS (reference.json, with the date they were
             checked), the sources found by the web lookup (address,
             publication and retrieval date), documents the user imported.

Search is SQLite full-text search (FTS5) with the trigram tokenizer: it
matches parts of words, so "presidente", "presidenza" and "president" meet
on "presid" without a stemmer for each language, and it costs a fraction of
a millisecond for thousands of rows. Since 5.1 the conversation has its
own index too (turns_fts: "what did we talk about yesterday?"), added to an
older file the first time it is opened. No server, no extra model in memory.

One connection per call: the assistant works in its own thread and Settings
in the window's thread; SQLite in WAL mode lets them read and write without
blocking each other. A damaged file is set aside (memory.db.damaged-<time>)
and a new one is started: ZETA keeps working and says what happened.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path

from i18n_data import load

STATE_DIR = Path(os.path.expanduser("~/.local/share/zeta"))
DB_FILE = STATE_DIR / "memory.db"
OLD_HISTORY = STATE_DIR / "history.jsonl"          # 2.1 and earlier
REFERENCE_FILE = "/usr/share/zeta/knowledge/reference.json"
SCHEMA = 2                        # 2: turns_fts and corrections (5.1)

# Retention of the conversation (Settings › AI › Memory)
RETENTION_DAYS = 30
RETENTION_CHOICES = (1, 7, 30, 90, 365)
MAX_TURN_ROWS = 4000              # hard cap whatever the period
MAX_FACTS = 500
MAX_FACT_CHARS = 400
WEB_KNOWLEDGE_DAYS = 30           # web sources older than this are not reused
MAX_WEB_ROWS = 300
MAX_CORRECTIONS = 200

_checked: set = set()             # databases already verified in this process


@dataclass
class Fact:
    id: int
    text: str
    created: float
    used: float
    slot: str = ""          # what the fact is about ("home", "job"...): one per slot
    auto: bool = False      # saved by ZETA herself, not asked for
    uses: int = 0           # how many times it went with a question (recall)


_FACT_COLUMNS = "id, text, created, used, slot, auto, uses"


@dataclass
class Exchange:
    """One turn of the conversation: what the user said and the answer."""
    t: float
    asked: str
    answered: str
    action: bool = False


@dataclass
class Correction:
    id: int
    said: str               # the request as the user said it
    capability: str
    arguments: dict
    created: float
    uses: int = 0


@dataclass
class Knowledge:
    id: int
    title: str
    body: str
    url: str
    published: str      # ISO date, "" when unknown
    retrieved: str      # ISO date: when it was checked or fetched
    origin: str         # "reference" | "web" | "document"


# --- opening ---------------------------------------------------------------
def _create(db: sqlite3.Connection) -> None:
    # a file of 5.0 or older has no index of the conversation yet: it is
    # made from the turns already there, once (a few milliseconds for the
    # 4000 rows the store keeps at most)
    had_turns_index = db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='turns_fts'").fetchone() is not None
    db.executescript("""
        CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE IF NOT EXISTS turns(
            id INTEGER PRIMARY KEY, t REAL NOT NULL, role TEXT NOT NULL,
            content TEXT NOT NULL, action INTEGER NOT NULL DEFAULT 0);
        CREATE INDEX IF NOT EXISTS turns_t ON turns(t);
        CREATE VIRTUAL TABLE IF NOT EXISTS turns_fts USING fts5(
            content, content='turns', content_rowid='id', tokenize='trigram');
        CREATE TRIGGER IF NOT EXISTS turns_ai AFTER INSERT ON turns BEGIN
            INSERT INTO turns_fts(rowid, content) VALUES (new.id, new.content); END;
        CREATE TRIGGER IF NOT EXISTS turns_ad AFTER DELETE ON turns BEGIN
            INSERT INTO turns_fts(turns_fts, rowid, content) VALUES ('delete', old.id, old.content); END;
        CREATE TABLE IF NOT EXISTS corrections(
            id INTEGER PRIMARY KEY, request TEXT NOT NULL UNIQUE, said TEXT NOT NULL,
            capability TEXT NOT NULL, arguments TEXT NOT NULL DEFAULT '{}',
            created REAL NOT NULL, used REAL NOT NULL DEFAULT 0, uses INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS facts(
            id INTEGER PRIMARY KEY, text TEXT NOT NULL, key TEXT NOT NULL UNIQUE,
            created REAL NOT NULL, used REAL NOT NULL DEFAULT 0,
            uses INTEGER NOT NULL DEFAULT 0, slot TEXT NOT NULL DEFAULT '',
            auto INTEGER NOT NULL DEFAULT 0);
        CREATE VIRTUAL TABLE IF NOT EXISTS facts_fts USING fts5(
            text, content='facts', content_rowid='id', tokenize='trigram');
        CREATE TRIGGER IF NOT EXISTS facts_ai AFTER INSERT ON facts BEGIN
            INSERT INTO facts_fts(rowid, text) VALUES (new.id, new.text); END;
        CREATE TRIGGER IF NOT EXISTS facts_ad AFTER DELETE ON facts BEGIN
            INSERT INTO facts_fts(facts_fts, rowid, text) VALUES ('delete', old.id, old.text); END;
        CREATE TRIGGER IF NOT EXISTS facts_au AFTER UPDATE OF text ON facts BEGIN
            INSERT INTO facts_fts(facts_fts, rowid, text) VALUES ('delete', old.id, old.text);
            INSERT INTO facts_fts(rowid, text) VALUES (new.id, new.text); END;
        CREATE TABLE IF NOT EXISTS knowledge(
            id INTEGER PRIMARY KEY, title TEXT NOT NULL, body TEXT NOT NULL,
            url TEXT NOT NULL DEFAULT '', published TEXT NOT NULL DEFAULT '',
            retrieved TEXT NOT NULL DEFAULT '', origin TEXT NOT NULL,
            key TEXT NOT NULL UNIQUE, added REAL NOT NULL);
        CREATE INDEX IF NOT EXISTS knowledge_origin ON knowledge(origin, added);
        CREATE VIRTUAL TABLE IF NOT EXISTS knowledge_fts USING fts5(
            title, body, content='knowledge', content_rowid='id', tokenize='trigram');
        CREATE TRIGGER IF NOT EXISTS knowledge_ai AFTER INSERT ON knowledge BEGIN
            INSERT INTO knowledge_fts(rowid, title, body) VALUES (new.id, new.title, new.body); END;
        CREATE TRIGGER IF NOT EXISTS knowledge_ad AFTER DELETE ON knowledge BEGIN
            INSERT INTO knowledge_fts(knowledge_fts, rowid, title, body)
            VALUES ('delete', old.id, old.title, old.body); END;
    """)
    if not had_turns_index:
        db.execute("INSERT INTO turns_fts(turns_fts) VALUES ('rebuild')")
    db.execute("INSERT OR REPLACE INTO meta VALUES ('schema', ?)", (str(SCHEMA),))
    # files made before 5.0: the facts gain their slot and origin (old rows
    # keep "" and 0, so nothing changes for them)
    have = {r[1] for r in db.execute("PRAGMA table_info(facts)")}
    if "slot" not in have:
        db.execute("ALTER TABLE facts ADD COLUMN slot TEXT NOT NULL DEFAULT ''")
    if "auto" not in have:
        db.execute("ALTER TABLE facts ADD COLUMN auto INTEGER NOT NULL DEFAULT 0")


def _set_aside(path: Path) -> None:
    stamp = time.strftime("%Y%m%d-%H%M%S")
    for suffix in ("", "-wal", "-shm"):
        p = Path(str(path) + suffix)
        if p.exists():
            p.rename(Path("%s.damaged-%s%s" % (path, stamp, suffix)))


def connect(path: Path | None = None) -> sqlite3.Connection:
    """A connection to the store, created and checked on first use."""
    path = Path(path or DB_FILE)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path.parent, 0o700)
    except OSError:
        pass
    new = not path.exists()
    if new:
        # created readable by the user only, before anything is written
        os.close(os.open(str(path), os.O_WRONLY | os.O_CREAT, 0o600))
    db = sqlite3.connect(str(path), timeout=5.0)
    try:
        if str(path) not in _checked:
            ok = db.execute("PRAGMA quick_check").fetchone()[0] == "ok"
            if not ok:
                raise sqlite3.DatabaseError("quick_check failed")
            db.execute("PRAGMA journal_mode=WAL")
            with db:
                _create(db)
            _checked.add(str(path))
            if path == DB_FILE:
                _import_old_history(db)
                _load_reference(db)
        db.execute("PRAGMA synchronous=NORMAL")
        # a deleted memory is overwritten in the file, not only unlinked
        db.execute("PRAGMA secure_delete=ON")
        return db
    except sqlite3.DatabaseError:
        db.close()
        _set_aside(path)
        return connect(path)


@contextlib.contextmanager
def opened(path: Path | None = None):
    db = connect(path)
    try:
        with db:
            yield db
    finally:
        db.close()


def _import_old_history(db: sqlite3.Connection) -> None:
    """history.jsonl (2.1 and earlier) moved into the store, once."""
    if not OLD_HISTORY.exists():
        return
    rows = []
    try:
        with open(OLD_HISTORY, encoding="utf-8") as f:
            for line in f:
                try:
                    d = json.loads(line)
                    rows.append((float(d.get("t") or 0), str(d["role"]), str(d["content"]),
                                 1 if d.get("action") else 0))
                except (ValueError, KeyError, TypeError):
                    continue
    except OSError:
        return
    with db:
        db.executemany("INSERT INTO turns(t, role, content, action) VALUES (?,?,?,?)", rows)
    count = db.execute("SELECT count(*) FROM turns").fetchone()[0]
    if count >= len(rows):                     # all of it is in: the old file can go
        try:
            OLD_HISTORY.unlink()
        except OSError:
            pass


def _load_reference(db: sqlite3.Connection, file: str | None = None) -> None:
    """The verified facts shipped with ZETA RAYS, reloaded when the file changes."""
    try:
        with open(file or REFERENCE_FILE, "rb") as f:
            raw = f.read()
    except OSError:
        return
    digest = hashlib.sha256(raw).hexdigest()
    row = db.execute("SELECT value FROM meta WHERE key='reference'").fetchone()
    if row and row[0] == digest:
        return
    try:
        entries = json.loads(raw.decode("utf-8"))["entries"]
    except (ValueError, KeyError, UnicodeDecodeError):
        return
    with db:
        db.execute("DELETE FROM knowledge WHERE origin='reference'")
        for e in entries:
            db.execute("INSERT OR REPLACE INTO knowledge(title, body, url, published, retrieved, "
                       "origin, key, added) VALUES (?,?,?,?,?,'reference',?,?)",
                       # the keywords (in the languages ZETA speaks) are searched
                       # with the title: an Italian question finds an English entry
                       (" | ".join([e["title"]] + list(e.get("keywords", []))), e["text"],
                        e.get("url", ""), e.get("published", ""), e.get("verified", ""),
                        "ref:" + e["id"], time.time()))
        db.execute("INSERT OR REPLACE INTO meta VALUES ('reference', ?)", (digest,))


# --- search ------------------------------------------------------------------
def _stopwords() -> set:
    data = load("memory").get("stopwords", {})
    return {w for words in data.values() for w in words}


def terms(text: str) -> list[str]:
    """The searchable parts of a question: words of 3+ letters that carry
    meaning, cut to a common stem (the trigram index matches substrings)."""
    stop = _stopwords()
    out = []
    for w in re.findall(r"\w{3,}", (text or "").lower()):
        if w in stop or w.isdigit() and len(w) < 4:
            continue
        stem = w[:max(4, len(w) - 2)] if len(w) > 5 else w
        if stem not in out:
            out.append(stem)
    return out[:12]


def _match(text: str) -> str:
    """An FTS5 query: any of the terms (each one quoted, so no syntax leaks)."""
    return " OR ".join('"%s"' % t.replace('"', "") for t in terms(text))


def _hits(text: str, found: str) -> int:
    low = found.lower()
    return sum(1 for t in terms(text) if t in low)


def _needed(query: str) -> int:
    """How many terms of the question a row must contain: one word in common
    is chance when the question has several ("president of France" must not
    bring back the president of the United States)."""
    return 1 if len(terms(query)) <= 1 else 2


def search_facts(query: str, limit: int = 3, path: Path | None = None, touch: bool = True) -> list[Fact]:
    """The long-term memories that match a question, best first. `touch`:
    count them as used (memory.recall counts only the ones it keeps)."""
    q = _match(query)
    if not q:
        return []
    with opened(path) as db:
        rows = db.execute(
            "SELECT f.id, f.text, f.created, f.used, f.slot, f.auto, f.uses FROM facts_fts "
            "JOIN facts f ON f.id = facts_fts.rowid "
            "WHERE facts_fts MATCH ? ORDER BY bm25(facts_fts) LIMIT ?", (q, limit * 3)).fetchall()
        need = _needed(query)
        found = [_fact(r) for r in rows if _hits(query, r[1]) >= need][:limit]
    if found and touch:
        touch_facts([f.id for f in found], path)
    return found


def touch_facts(ids, path: Path | None = None) -> None:
    """The facts went with a question: `used` is when, `uses` how many
    times (the cap of MAX_FACTS drops the automatic fact used least)."""
    ids = [i for i in ids if i]
    if not ids:
        return
    now = time.time()
    with opened(path) as db:
        db.executemany("UPDATE facts SET used=?, uses=uses+1 WHERE id=?", [(now, i) for i in ids])


def search_knowledge(query: str, limit: int = 2, origins=("reference", "web", "document"),
                     path: Path | None = None) -> list[Knowledge]:
    """Reference material that matches a question; web sources only while recent."""
    q = _match(query)
    if not q:
        return []
    marks = ",".join("?" * len(origins))
    oldest = time.time() - WEB_KNOWLEDGE_DAYS * 86400
    with opened(path) as db:
        rows = db.execute(
            "SELECT k.id, k.title, k.body, k.url, k.published, k.retrieved, k.origin "
            "FROM knowledge_fts JOIN knowledge k ON k.id = knowledge_fts.rowid "
            "WHERE knowledge_fts MATCH ? AND k.origin IN (%s) "
            "AND (k.origin != 'web' OR k.added >= ?) "
            "ORDER BY bm25(knowledge_fts, 4.0, 1.0) LIMIT ?" % marks,
            (q, *origins, oldest, limit * 3)).fetchall()
    need = _needed(query)
    return [Knowledge(*r) for r in rows if _hits(query, r[1] + " " + r[2]) >= need][:limit]


def fresh(day: str, max_days: int) -> bool:
    """True when an ISO date ("2026-10-24") is at most max_days old."""
    try:
        t = time.mktime(time.strptime(day[:10], "%Y-%m-%d"))
    except (ValueError, TypeError):
        return False
    return 0 <= time.time() - t <= max_days * 86400


# --- facts -------------------------------------------------------------------
def _key(text: str) -> str:
    return " ".join(re.findall(r"\w+", text.lower()))


def _similar(a: str, b: str) -> float:
    """Share of trigrams in common (0..1): "I live in Rome" ~ "I live in Rome now"."""
    def grams(s):
        s = " %s " % _key(s)
        return {s[i:i + 3] for i in range(len(s) - 2)}
    ga, gb = grams(a), grams(b)
    return len(ga & gb) / max(1, len(ga | gb))


def _purge(db: sqlite3.Connection) -> None:
    """After a memory is deleted or rewritten: merge the full-text index, so
    the old words leave its pages too (with secure_delete they are then
    overwritten in the file). A few milliseconds for hundreds of facts."""
    db.execute("INSERT INTO facts_fts(facts_fts) VALUES ('optimize')")


def _fact(row) -> Fact:
    return Fact(row[0], row[1], row[2], row[3], row[4] or "", bool(row[5]),
                int(row[6] or 0) if len(row) > 6 else 0)


def _clean_fact(text: str) -> str:
    return " ".join((text or "").split())[:MAX_FACT_CHARS].strip(" .")


def add_fact(text: str, path: Path | None = None, slot: str = "",
             auto: bool = False) -> tuple[Fact | None, str]:
    """Store a memory. Returns (fact, "added" | "updated" | "duplicate" |
    "empty" | "full").

    `slot`: what the fact is about ("home", "job", "rel:daughter"): a new
    fact of a slot replaces the older one ("I live in Turin" after "I live
    in Milan"). `auto`: saved by ZETA herself (memory.Memory.learn)."""
    text = _clean_fact(text)
    if len(_key(text)) < 3:
        return None, "empty"
    now = time.time()
    with opened(path) as db:
        key = _key(text)
        row = db.execute("SELECT %s FROM facts WHERE key=?" % _FACT_COLUMNS, (key,)).fetchone()
        same = (db.execute("SELECT %s FROM facts WHERE slot=? ORDER BY created DESC" % _FACT_COLUMNS,
                           (slot,)).fetchone() if slot else None)
        if row:
            if slot and row[4] != slot:
                # the same words said again: they now own the slot
                if same is not None and same[0] != row[0]:
                    db.execute("DELETE FROM facts WHERE id=?", (same[0],))
                    _purge(db)
                db.execute("UPDATE facts SET slot=? WHERE id=?", (slot, row[0]))
                return _fact(row[:4] + (slot,) + row[5:]), "updated" if same is not None else "duplicate"
            return _fact(row), "duplicate"
        target = same[0] if same is not None else None
        if target is None:
            # the same memory said again with a detail more: replace, don't pile up
            q = _match(text)
            if q:
                for fid, old in db.execute(
                        "SELECT f.id, f.text FROM facts_fts JOIN facts f ON f.id = facts_fts.rowid "
                        "WHERE facts_fts MATCH ? ORDER BY bm25(facts_fts) LIMIT 5", (q,)).fetchall():
                    if _similar(old, text) >= 0.6:
                        target = fid
                        break
            if target is not None and auto:
                # ZETA never rewrites what the user said in their own words
                if slot:
                    db.execute("UPDATE facts SET slot=? WHERE id=?", (slot, target))
                got = db.execute("SELECT %s FROM facts WHERE id=?" % _FACT_COLUMNS, (target,)).fetchone()
                return _fact(got), "duplicate"
        if target is not None:
            if slot:
                db.execute("UPDATE facts SET text=?, key=?, created=?, slot=?, auto=? WHERE id=?",
                           (text, key, now, slot, int(auto), target))
            else:
                db.execute("UPDATE facts SET text=?, key=?, created=? WHERE id=?",
                           (text, key, now, target))
            got = db.execute("SELECT %s FROM facts WHERE id=?" % _FACT_COLUMNS, (target,)).fetchone()
            _purge(db)
            return _fact(got), "updated"
        if db.execute("SELECT count(*) FROM facts").fetchone()[0] >= MAX_FACTS:
            # full: the oldest automatic fact among the ones used least makes
            # room; what the user asked to remember is never dropped
            old = db.execute("SELECT id FROM facts WHERE auto=1 ORDER BY uses, created, id LIMIT 1").fetchone()
            if old is None:
                return None, "full"
            db.execute("DELETE FROM facts WHERE id=?", (old[0],))
            _purge(db)
        cur = db.execute("INSERT INTO facts(text, key, created, slot, auto) VALUES (?,?,?,?,?)",
                         (text, key, now, slot, int(auto)))
        return Fact(cur.lastrowid, text, now, 0.0, slot, auto), "added"


def update_fact(fact_id: int, text: str, path: Path | None = None) -> tuple[Fact | None, str]:
    """The text of a memory corrected by the user (Settings). Returns (fact,
    "updated" | "duplicate" | "empty" | "missing"); a text equal to another
    memory merges the two."""
    text = _clean_fact(text)
    if len(_key(text)) < 3:
        return None, "empty"
    key = _key(text)
    with opened(path) as db:
        row = db.execute("SELECT %s FROM facts WHERE id=?" % _FACT_COLUMNS, (fact_id,)).fetchone()
        if row is None:
            return None, "missing"
        other = db.execute("SELECT %s FROM facts WHERE key=? AND id!=?" % _FACT_COLUMNS,
                           (key, fact_id)).fetchone()
        if other is not None:
            db.execute("DELETE FROM facts WHERE id=?", (fact_id,))
            _purge(db)
            return _fact(other), "duplicate"
        # corrected by hand: it is the user's own words now, no longer automatic
        db.execute("UPDATE facts SET text=?, key=?, auto=0 WHERE id=?", (text, key, fact_id))
        _purge(db)
        return Fact(row[0], text, row[2], row[3], row[4] or "", False, int(row[6] or 0)), "updated"


def last_fact(path: Path | None = None) -> Fact | None:
    """The memory saved (or updated) most recently."""
    with opened(path) as db:
        row = db.execute("SELECT %s FROM facts ORDER BY created DESC, id DESC LIMIT 1"
                         % _FACT_COLUMNS).fetchone()
    return _fact(row) if row else None


def slot_facts(path: Path | None = None, limit: int = 60) -> list[Fact]:
    """The facts that have a slot, newest first (memory.recall)."""
    with opened(path) as db:
        return [_fact(r) for r in db.execute(
            "SELECT %s FROM facts WHERE slot != '' ORDER BY created DESC LIMIT ?" % _FACT_COLUMNS,
            (limit,)).fetchall()]


def list_facts(path: Path | None = None) -> list[Fact]:
    with opened(path) as db:
        return [_fact(r) for r in db.execute(
            "SELECT %s FROM facts ORDER BY created DESC, id DESC" % _FACT_COLUMNS).fetchall()]


def delete_fact(fact_id: int, path: Path | None = None) -> bool:
    with opened(path) as db:
        gone = db.execute("DELETE FROM facts WHERE id=?", (fact_id,)).rowcount > 0
        if gone:
            _purge(db)
        return gone


def forget_matching(text: str, path: Path | None = None) -> list[str]:
    """Delete the memories that match a description ("forget where I live").
    When no fact shares its words, the slot it names ("forget my daughter's
    name": rel:daughter), by the same words as memory.recall."""
    from .memory import names_slot, best_fit       # here: memory imports this module
    found = best_fit(search_facts(text, limit=5, path=path, touch=False), text)
    if not found:
        found = best_fit([f for f in slot_facts(path) if names_slot(f.slot, text)], text)[:5]
    with opened(path) as db:
        db.executemany("DELETE FROM facts WHERE id=?", [(f.id,) for f in found])
        if found:
            _purge(db)
    return [f.text for f in found]


# --- conversation ------------------------------------------------------------
def save_turn(user_text: str, assistant_text: str, operation: bool = False,
              path: Path | None = None) -> None:
    now = time.time()
    with opened(path) as db:
        db.executemany("INSERT INTO turns(t, role, content, action) VALUES (?,?,?,?)",
                       [(now, "user", user_text, int(operation)),
                        (now, "assistant", assistant_text, int(operation))])


def _exchanges(db, times) -> list[Exchange]:
    """The turns saved at these moments (a question and its answer share
    the moment save_turn wrote them), oldest first."""
    out = []
    for t in sorted(set(times)):
        asked, answered, action = [], [], False
        for role, content, act in db.execute(
                "SELECT role, content, action FROM turns WHERE t=? ORDER BY id", (t,)):
            (asked if role == "user" else answered).append(content)
            action = action or bool(act)
        out.append(Exchange(t, "\n".join(asked), "\n".join(answered), action))
    return out


def search_turns(about: str, start: float, end: float, limit: int = 5,
                 path: Path | None = None) -> list[Exchange]:
    """The exchanges between `start` and `end` (epoch seconds) whose
    question or answer talks about `about`, oldest first ("what did I
    tell you about the mortgage last week?")."""
    q = _match(about)
    if not q:
        return []
    need = _needed(about)
    with opened(path) as db:
        rows = db.execute(
            "SELECT t.t, t.content FROM turns_fts JOIN turns t ON t.id = turns_fts.rowid "
            "WHERE turns_fts MATCH ? AND t.t >= ? AND t.t < ? ORDER BY bm25(turns_fts) LIMIT ?",
            (q, start, end, limit * 6)).fetchall()
        times = []
        for t, content in rows:
            if _hits(about, content) >= need and t not in times:
                times.append(t)
        return _exchanges(db, times[:limit])


def turns_between(start: float, end: float, limit: int = 8, path: Path | None = None) -> list[Exchange]:
    """The last `limit` exchanges between `start` and `end`, oldest first
    ("what did we talk about yesterday?")."""
    with opened(path) as db:
        times = [r[0] for r in db.execute(
            "SELECT DISTINCT t FROM turns WHERE t >= ? AND t < ? ORDER BY t DESC LIMIT ?",
            (start, end, limit))]
        return _exchanges(db, times)


def last_turn_time(before: float, path: Path | None = None) -> float:
    """When the newest saved turn before `before` was said (0: none)."""
    with opened(path) as db:
        row = db.execute("SELECT max(t) FROM turns WHERE t < ?", (before,)).fetchone()
    return float(row[0] or 0.0)


def recent_turns(pairs: int, path: Path | None = None) -> list[tuple[str, str, bool]]:
    """The latest messages, oldest first: (role, content, was_an_action)."""
    with opened(path) as db:
        rows = db.execute("SELECT role, content, action FROM turns ORDER BY id DESC LIMIT ?",
                          (pairs * 2,)).fetchall()
    return [(r, c, bool(a)) for r, c, a in reversed(rows)]


def prune(retention_days: int = RETENTION_DAYS, path: Path | None = None) -> int:
    """Delete the conversation older than the retention period (and beyond
    the row cap), and web sources nobody will reuse. Returns rows deleted."""
    oldest = time.time() - max(1, retention_days) * 86400
    with opened(path) as db:
        n = db.execute("DELETE FROM turns WHERE t < ?", (oldest,)).rowcount
        n += db.execute("DELETE FROM turns WHERE id NOT IN "
                        "(SELECT id FROM turns ORDER BY id DESC LIMIT ?)", (MAX_TURN_ROWS,)).rowcount
        n += db.execute("DELETE FROM knowledge WHERE origin='web' AND id NOT IN "
                        "(SELECT id FROM knowledge WHERE origin='web' ORDER BY added DESC LIMIT ?)",
                        (MAX_WEB_ROWS,)).rowcount
        if n:
            # the words of the deleted turns leave the index pages too
            db.execute("INSERT INTO turns_fts(turns_fts) VALUES ('optimize')")
    return n


def clear(what: str = "conversation", path: Path | None = None) -> None:
    """"conversation", "facts" or "everything" (the reference facts stay).
    The corrections ZETA learned go with the facts: they are what she knows
    about the user too."""
    with opened(path) as db:
        if what in ("conversation", "everything"):
            db.execute("DELETE FROM turns")
            db.execute("INSERT INTO turns_fts(turns_fts) VALUES ('rebuild')")
        if what in ("facts", "everything"):
            db.execute("DELETE FROM facts")
            db.execute("DELETE FROM corrections")
        if what == "everything":
            db.execute("DELETE FROM knowledge WHERE origin != 'reference'")
    with contextlib.closing(connect(path)) as db:
        db.execute("VACUUM")                    # deleted text really leaves the disk file


# --- corrections (agent/cap_learn.py) ------------------------------------------
def _correction(row) -> Correction:
    try:
        args = json.loads(row[3] or "{}")
    except ValueError:
        args = {}
    return Correction(row[0], row[1], row[2], args if isinstance(args, dict) else {}, row[4], int(row[5] or 0))


_CORRECTION_COLUMNS = "id, said, capability, arguments, created, uses"


def add_correction(request: str, said: str, capability: str, arguments: dict,
                   path: Path | None = None) -> Correction:
    """Learn that `request` (normalized) means this action; the same request
    learned again replaces the older action. At most MAX_CORRECTIONS: the
    one used least, then the oldest, makes room."""
    now = time.time()
    data = json.dumps(arguments or {}, ensure_ascii=False, sort_keys=True)
    said = " ".join((said or "").split())[:MAX_FACT_CHARS]
    with opened(path) as db:
        db.execute("DELETE FROM corrections WHERE request=?", (request,))
        extra = db.execute("SELECT count(*) FROM corrections").fetchone()[0] - MAX_CORRECTIONS + 1
        if extra > 0:
            db.execute("DELETE FROM corrections WHERE id IN (SELECT id FROM corrections "
                       "ORDER BY uses, created, id LIMIT ?)", (extra,))
        cur = db.execute("INSERT INTO corrections(request, said, capability, arguments, created) "
                         "VALUES (?,?,?,?,?)", (request, said, capability, data, now))
        return Correction(cur.lastrowid, said, capability, dict(arguments or {}), now)


def find_correction(request: str, path: Path | None = None):
    """(capability, arguments) learned for exactly this normalized request,
    or None. Counts the use."""
    if not request:
        return None
    with opened(path) as db:
        row = db.execute("SELECT %s FROM corrections WHERE request=?" % _CORRECTION_COLUMNS,
                         (request,)).fetchone()
        if row is None:
            return None
        db.execute("UPDATE corrections SET used=?, uses=uses+1 WHERE id=?", (time.time(), row[0]))
    c = _correction(row)
    return c.capability, c.arguments


def list_corrections(path: Path | None = None) -> list[Correction]:
    with opened(path) as db:
        return [_correction(r) for r in db.execute(
            "SELECT %s FROM corrections ORDER BY created DESC, id DESC" % _CORRECTION_COLUMNS)]


def delete_correction(correction_id: int, path: Path | None = None) -> bool:
    with opened(path) as db:
        return db.execute("DELETE FROM corrections WHERE id=?", (correction_id,)).rowcount > 0


def delete_last_correction(path: Path | None = None) -> str | None:
    """Forget the newest correction: the request it was for, or None."""
    with opened(path) as db:
        row = db.execute("SELECT id, said FROM corrections ORDER BY created DESC, id DESC LIMIT 1").fetchone()
        if row is None:
            return None
        db.execute("DELETE FROM corrections WHERE id=?", (row[0],))
    return row[1]


# --- knowledge ---------------------------------------------------------------
def remember_sources(sources, path: Path | None = None) -> None:
    """Keep the web sources of an answer, with their provenance, so the same
    question asked again soon can be answered from them even offline."""
    now = time.time()
    with opened(path) as db:
        for s in sources:
            url = getattr(s, "url", "")
            if not url:
                continue
            db.execute("DELETE FROM knowledge WHERE key=?", ("web:" + url,))
            db.execute("INSERT INTO knowledge(title, body, url, published, retrieved, origin, key, added) "
                       "VALUES (?,?,?,?,?,'web',?,?)",
                       (getattr(s, "title", "") or url, getattr(s, "snippet", "") or "", url,
                        getattr(s, "published", "") or "", getattr(s, "retrieved", "") or "",
                        "web:" + url, now))


def import_document(title: str, text: str, origin_path: str = "", path: Path | None = None,
                    chunk: int = 1200) -> int:
    """A text the user chose to give ZETA as reference, cut into passages."""
    text = text.replace("\r", "")
    parts, cur = [], ""
    for para in re.split(r"\n\s*\n", text):
        para = para.strip()
        if not para:
            continue
        if cur and len(cur) + len(para) > chunk:
            parts.append(cur)
            cur = ""
        cur = (cur + "\n\n" + para).strip()
        while len(cur) > chunk * 2:
            parts.append(cur[:chunk])
            cur = cur[chunk:]
    if cur:
        parts.append(cur)
    day = time.strftime("%Y-%m-%d")
    with opened(path) as db:
        db.execute("DELETE FROM knowledge WHERE origin='document' AND url=?", (origin_path,))
        for i, p in enumerate(parts):
            db.execute("INSERT INTO knowledge(title, body, url, published, retrieved, origin, key, added) "
                       "VALUES (?,?,?,'',?,'document',?,?)",
                       (title, p, origin_path, day, "doc:%s#%d" % (origin_path or title, i), time.time()))
    return len(parts)


def export(dest: str, path: Path | None = None) -> bool:
    """Everything the user's ZETA remembers, as one readable JSON file."""
    with opened(path) as db:
        data = {
            "facts": [{"text": t, "created": c, "automatic": bool(a)} for t, c, a in
                      db.execute("SELECT text, created, auto FROM facts ORDER BY created")],
            "conversation": [{"t": t, "role": r, "content": c} for t, r, c in
                             db.execute("SELECT t, role, content FROM turns ORDER BY id")],
            "corrections": [{"request": s, "action": c, "arguments": json.loads(a or "{}"), "created": t}
                            for s, c, a, t in db.execute(
                                "SELECT said, capability, arguments, created FROM corrections ORDER BY created")],
            "knowledge": [{"title": a, "url": b, "retrieved": c, "origin": d, "text": e}
                          for a, b, c, d, e in db.execute(
                              "SELECT title, url, retrieved, origin, body FROM knowledge "
                              "WHERE origin != 'reference' ORDER BY added")],
        }
    try:
        fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        return True
    except OSError:
        return False


def stats(path: Path | None = None) -> dict:
    """Sizes for Settings and the tests."""
    with opened(path) as db:
        count = {name: db.execute("SELECT count(*) FROM %s" % name).fetchone()[0]
                 for name in ("turns", "facts", "knowledge", "corrections")}
    p = Path(path or DB_FILE)
    count["bytes"] = sum(Path(str(p) + s).stat().st_size for s in ("", "-wal")
                         if Path(str(p) + s).exists())
    return count
