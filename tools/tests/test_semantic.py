#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for search by meaning (search/semantic.py, 5.0) in a temporary home,
with a stand-in for the model (a bag of word families, so that the Italian words
for rent and lease can be made to mean the same): the pieces a text is cut into,
the int8 storage (format, permissions, model change, a damaged file), what
the job prepares and when it may run (AC power, screen locked, pause, guest
mode, the flag the timer looks at), protected and excluded folders never
read, the hybrid ranking, the search panel's extra rows, and the answers from
documents (intelligence/documents.py) with the vectors. numpy is needed for
the nearest-piece search (Debian: python3-numpy, already in the image).

    python3 tools/tests/test_semantic.py
"""
import array
import json
import math
import os
import re
import shutil
import sqlite3
import stat
import sys
import tempfile

ROOT = os.path.realpath(tempfile.mkdtemp(prefix="zeta-semantic-test-"))
HOME = os.path.join(ROOT, "home", "u")
os.makedirs(os.path.join(HOME, ".config"))
os.environ["HOME"] = HOME
os.environ["XDG_CONFIG_HOME"] = os.path.join(HOME, ".config")
os.environ["XDG_RUNTIME_DIR"] = os.path.join(ROOT, "run")
os.makedirs(os.environ["XDG_RUNTIME_DIR"], mode=0o700)
os.environ["PATH"] = "/nonexistent"
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.join(HERE, "..", "..")
CHROOT = os.path.join(REPO, "live-build", "config", "includes.chroot")
sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))

from search import indexer as I  # noqa: E402
from search import semantic as S  # noqa: E402

with open(os.path.join(HERE, "data", "semantic.json"), encoding="utf-8") as f:
    DATA = json.load(f)

passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
    else:
        failed += 1
        print("FAIL", name, detail)


def write(rel, text):
    p = os.path.join(HOME, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        f.write(text)
    return p


# ------------------------------------------------------------------ the stand-in model
FAMILIES = [tuple(f) for f in DATA["families"]]


class FakeModel:
    """A vector per text: one dimension per family of words (plus one per
    other word, hashed), so texts of the same family are close."""
    DIM = 32

    def __init__(self):
        self.seen = []
        self.calls = 0

    def vec(self, text):
        v = [0.0] * self.DIM
        for w in re.findall(r"\w+", text.lower()):
            for i, fam in enumerate(FAMILIES):
                if any(w.startswith(x) for x in fam):
                    v[i] += 3.0
                    break
            else:
                v[len(FAMILIES) + (sum(map(ord, w)) % (self.DIM - len(FAMILIES)))] += 0.3
        return v

    def embed(self, texts):
        self.calls += 1
        self.seen += list(texts)
        return [self.vec(t) for t in texts]

    def unload(self):
        pass


def piece_ok(text, spans):
    for a, b in spans:
        if not (0 <= a < b <= len(text)):
            return False
    return all(spans[i][0] < spans[i + 1][0] for i in range(len(spans) - 1))


# ------------------------------------------------------------------ chunking
sentence = DATA["sentence"]
long_text = sentence * 40
spans = S.chunk_spans(long_text)
check("chunks: several pieces", len(spans) >= 4, len(spans))
check("chunks: inside the text and in order", piece_ok(long_text, spans))
check("chunks: about CHUNK_CHARS each",
      all(S.CHUNK_CHARS // 2 <= b - a <= S.CHUNK_CHARS for a, b in spans[:-1]), [b - a for a, b in spans])
check("chunks: end at a sentence", all(long_text[b - 1] in ".!?…;:" or long_text[b - 1] == " "
                                        or b == len(long_text) for a, b in spans), [long_text[b - 3:b] for a, b in spans])
check("chunks: overlap with the previous piece", all(spans[i + 1][0] < spans[i][1] for i in range(len(spans) - 1)))
check("chunks: begin at a word", all(a == 0 or long_text[a - 1].isspace() for a, b in spans))
check("chunks: the whole text is covered", spans[0][0] == 0 and spans[-1][1] == len(long_text))
check("chunks: limit", len(S.chunk_spans(sentence * 400, limit=5)) == 5)
check("chunks: numbers only are skipped", S.chunk_spans("12 34 56 78 90 " * 50) == [])
check("chunks: empty", S.chunk_spans("") == [] and S.chunk_spans("   \n ") == [])
short = DATA["short"]
check("chunks: short text is one piece", S.chunk_spans(short) == [(0, len(short))])
words = (DATA["word"] * 300).strip()
sp = S.chunk_spans(words)
check("chunks: no sentence: cut at a word", all(words[b - 1] != " " and (b == len(words) or words[b] == " ")
                                                 for a, b in sp), sp[:3])
nospace = "x" * 2000
check("chunks: a text without spaces still ends", 1 <= len(S.chunk_spans(nospace)) <= S.MAX_CHUNKS)
check("title: words of the name", S.title_of("contratto_locazione-2024.pdf") == "contratto locazione 2024")
check("title: hidden-like name", S.title_of(".bashrc") == "bashrc")
check("piece text: title then one line",
      S.piece_text("note.txt", "a\n b\tc", (0, 7)) == "note\na b c")

# ------------------------------------------------------------------ eligibility
check("eligible: pdf with text", S.eligible("pdf", 500))
check("eligible: too little text", not S.eligible("txt", 20))
check("eligible: image needs a real OCR text", not S.eligible("png", 120) and S.eligible("jpg", 400))
check("eligible: code and spreadsheets are not", not S.eligible("py", 5000) and not S.eligible("csv", 5000)
      and not S.eligible("xlsx", 5000) and not S.eligible("json", 5000))

# ------------------------------------------------------------------ int8 vectors
def dequantize(blob, scale):
    return [b * scale for b in array.array("b", blob)]


def cosine(a, b):
    dot = sum(float(x) * float(y) for x, y in zip(a, b))
    na = math.sqrt(sum(float(x) * float(x) for x in a)) or 1.0
    nb = math.sqrt(sum(float(y) * float(y) for y in b)) or 1.0
    return dot / (na * nb)


v = [0.3, -1.2, 0.0, 2.5, 0.01, -0.7]
blob, scale = S.quantize(v)
check("int8: one byte per dimension", isinstance(blob, bytes) and len(blob) == len(v))
back = dequantize(blob, scale)
check("int8: direction kept", cosine(v, back) > 0.999, cosine(v, back))
check("int8: unit length", abs(sum(x * x for x in back) - 1.0) < 0.02)
check("int8: zero vector", S.quantize([0.0, 0.0])[0] == b"\x00\x00")
fm = FakeModel()
a, b, c = (fm.vec(t) for t in DATA["int8"])
qa, qb, qc = (dequantize(*S.quantize(x)) for x in (a, b, c))
check("int8: order of similarities kept",
      (cosine(a, b) > cosine(a, c)) == (cosine(qa, qb) > cosine(qa, qc)))

# ------------------------------------------------------------------ storage
store_path = os.path.join(ROOT, "t", "semantic.db")
st = S.Store(store_path)
check("store: file 0600", stat.S_IMODE(os.stat(store_path).st_mode) == 0o600)
check("store: folder 0700", stat.S_IMODE(os.stat(os.path.dirname(store_path)).st_mode) == 0o700)
check("store: a new store adopts the model without wiping", st.adopt_model("m", "d1") is False)
st.put("/x/a.txt", 10.0, 100, [(0, 50, blob, scale), (40, 90, blob, scale)])
st.put("/x/b.txt", 11.0, 200, [])
check("store: known", st.known() == {"/x/a.txt": (10.0, 100), "/x/b.txt": (11.0, 200)})
check("store: counts (files with pieces, pieces)", st.counts() == (1, 2))
st.put("/x/a.txt", 12.0, 101, [(0, 50, blob, scale)])
check("store: put replaces", st.counts() == (1, 1) and st.known()["/x/a.txt"] == (12.0, 101))
check("store: same model keeps", st.adopt_model("m", "d1") is False and st.counts() == (1, 1))
check("store: another model wipes", st.adopt_model("m", "d2") is True and st.counts() == (0, 0)
      and st.known() == {})
st.put("/x/a.txt", 12.0, 101, [(0, 50, blob, scale)])
check("store: drop", st.drop(["/x/a.txt", "/nope"]) == 1 and st.counts() == (0, 0))
st.close()
with open(store_path, "wb") as f:
    f.write(b"this is not a database" * 100)
os.chmod(store_path, 0o644)
st = S.Store(store_path)
check("store: a damaged file starts again", st.counts() == (0, 0))
check("store: the new file is private too", stat.S_IMODE(os.stat(store_path).st_mode) == 0o600)
st.put("/x/kept.txt", 1.0, 10, [(0, 50, blob, scale)])
st.close()
# «database is locked» (the job writing) never wipes the vectors (review minor 3)
holder = sqlite3.connect(store_path, isolation_level=None)
holder.execute("BEGIN EXCLUSIVE")
saved_timeout, S.Store.TIMEOUT = S.Store.TIMEOUT, 0.05
try:
    S.Store(store_path).close()
    locked = "opened"
except sqlite3.OperationalError as e:
    locked = str(e)
S.Store.TIMEOUT = saved_timeout
holder.execute("ROLLBACK")
holder.close()
check("store: locked is an error, not a wipe", "locked" in locked, locked)
st = S.Store(store_path)
check("store: vectors still there after the lock", st.counts() == (1, 1), st.counts())
st.close()
check("damaged: only corrupt or not a database", S._damaged(sqlite3.DatabaseError("file is not a database")) and
      S._damaged(sqlite3.DatabaseError("database disk image is malformed")) and
      not S._damaged(sqlite3.OperationalError("database is locked")) and
      not S._damaged(sqlite3.OperationalError("database or disk is full")))

# ------------------------------------------------------------------ plan
idx = {"/a": (5.0, 1), "/b": (9.0, 2), "/c": (7.0, 3)}
todo, gone = S.plan(idx, {"/a": (5.0, 1), "/c": (6.0, 3), "/old": (1.0, 1)})
check("plan: changed and new, newest first", todo == ["/b", "/c"], todo)
check("plan: vanished", gone == ["/old"])
check("plan: nothing to do", S.plan(idx, dict(idx)) == ([], []))

# ------------------------------------------------------------------ when the job runs
cfg = {"paused": False}
check("reason: may run", S.job_reason(cfg, True, True, True, False, 3) == "")
check("reason: paused first", S.job_reason({"paused": True}, True, True, True, False) == "paused")
check("reason: no model", S.job_reason(cfg, False, True, True, False) == "no_model")
check("reason: guest mode", S.job_reason(cfg, True, True, True, True) == "guest")
check("reason: battery", S.job_reason(cfg, True, False, True, False) == "battery")
check("reason: user at the computer", S.job_reason(cfg, True, True, False, False) == "in_use")
check("reason: nothing to do", S.job_reason(cfg, True, True, True, False, 0) == "done")
cfg_path = os.path.join(ROOT, "cfg", "semantic.json")
check("config: defaults without a file", S.load_config(cfg_path) == {"paused": False})
S.save_config({"paused": True}, cfg_path)
check("config: saved", S.load_config(cfg_path) == {"paused": True})
with open(cfg_path, "w") as f:
    f.write('{"paused": "yes", "future": 1}')
check("config: wrong types and new keys", S.load_config(cfg_path) == {"paused": False})
with open(cfg_path, "w") as f:
    f.write("{broken")
check("config: damaged file", S.load_config(cfg_path) == {"paused": False})
flag = os.path.join(ROOT, "flag", "semantic.todo")
check("flag: written when work waits", S.update_todo_flag(4, {"paused": False}, True, flag)
      and os.path.exists(flag))
check("flag: removed when paused", not S.update_todo_flag(4, {"paused": True}, True, flag)
      and not os.path.exists(flag))
S.update_todo_flag(4, {"paused": False}, True, flag)
check("flag: removed without the model", not S.update_todo_flag(4, {"paused": False}, False, flag)
      and not os.path.exists(flag))
S.update_todo_flag(4, {"paused": False}, True, flag)
check("flag: removed when done", not S.update_todo_flag(0, {"paused": False}, True, flag)
      and not os.path.exists(flag))

# the units: the conditions are systemd's, before any program of ZETA runs
unit = open(os.path.join(CHROOT, "usr/lib/systemd/user/zeta-semantic.service")).read()
timer = open(os.path.join(CHROOT, "usr/lib/systemd/user/zeta-semantic.timer")).read()
check("unit: never on battery", "ConditionACPower=true" in unit)
check("unit: only with the flag", "ConditionPathExists=%h/.cache/zeta/semantic.todo" in unit)
check("unit: only with the screen locked", "ExecCondition=/usr/bin/pgrep -x -u %U hyprlock" in unit)
check("unit: low priority", "Nice=19" in unit and "CPUSchedulingPolicy=idle" in unit
      and "IOSchedulingClass=idle" in unit)
check("unit: a oneshot, not a resident process", "Type=oneshot" in unit)
check("timer: no polling program", "OnUnitInactiveSec=20min" in timer and "OnCalendar" not in timer)
link = os.path.join(CHROOT, "etc/systemd/user/timers.target.wants/zeta-semantic.timer")
check("timer: enabled for every user", os.path.islink(link)
      and os.readlink(link) == "/usr/lib/systemd/user/zeta-semantic.timer")

# ------------------------------------------------------------------ the job on a real index
DOCS = {k: v * DATA["repeat"].get(k, 3) for k, v in DATA["docs"].items()}
for rel_path, text in DOCS.items():
    write(rel_path, text)
I.PROTECTED_LIST = os.path.join(ROOT, "protected-paths")
with open(I.PROTECTED_LIST, "w") as f:
    f.write(os.path.join(HOME, DATA["protected_folder"]) + "\n")
I.reindex()
os.makedirs(os.path.dirname(str(I.EXCLUDE_FILE)), exist_ok=True)
with open(I.EXCLUDE_FILE, "w") as f:
    f.write("~/%s\n" % DATA["excluded_folder"])   # excluded AFTER the index read it: the job must skip it

found = S.index_files()
names = sorted(os.path.basename(p) for p in found)
check("index files: documents only", names == DATA["expected_files"], names)

S.installed = lambda: True                      # the model's manifest is not on this computer
S.model_file = lambda models_dir=None: "/m/blobs/sha256-" + "ab" * 32
model = FakeModel()
calls = {"n": 0}
out = S.run_job(embedder=model, reason=lambda: "", log=lambda *_: None)
check("job: all prepared", out["prepared"] == 4 and out["stopped"] == "", out)
check("job: pieces", out["pieces"] >= 4, out)
seen = " ".join(model.seen)
check("job: excluded folder never read", DATA["excluded_marker"] not in seen)
check("job: protected folder never read", DATA["protected_marker"] not in seen)
check("job: code never read", DATA["code_marker"] not in seen)
check("job: the file name is the title", any(t.startswith(DATA["lease_title"]) for t in model.seen))
check("job: store private", stat.S_IMODE(os.stat(S.DB).st_mode) == 0o600)
blobs = sqlite3.connect(str(S.DB)).execute("SELECT vec, scale FROM chunks").fetchall()
check("job: int8 vectors of the model's size", all(len(b) == FakeModel.DIM and s > 0 for b, s in blobs))
text_cols = sqlite3.connect(str(S.DB)).execute("PRAGMA table_info(chunks)").fetchall()
check("job: the text is not stored again", [c[1] for c in text_cols] == ["id", "path", "start", "end", "scale", "vec"])
model.seen.clear()
out = S.run_job(embedder=model, reason=lambda: "", log=lambda *_: None)
check("job: incremental, nothing again", out["prepared"] == 0 and not model.seen, out)
write(DATA["sweet_file"], DATA["sweet_new"] * 3)
os.utime(os.path.join(HOME, DATA["sweet_file"]), (2e9, 2e9))
os.remove(os.path.join(HOME, "Documents/polizza_auto.txt"))
I.reindex()
out = S.run_job(embedder=model, reason=lambda: "", log=lambda *_: None)
check("job: only the changed file, the vanished one removed", out["prepared"] == 1 and out["removed"] == 1, out)
check("job: the new text was read", DATA["sweet_marker"] in " ".join(model.seen))

# stops when the user comes back: the reason is asked again every CHECK_SECONDS
write("Documents/polizza_auto.txt", DOCS["Documents/polizza_auto.txt"])
for rel_path, text in DATA["more_docs"].items():
    write(rel_path, text * 3)
I.reindex()
ticks = iter(range(0, 10000, 6))
answers = iter(["", "in_use"])
out = S.run_job(embedder=FakeModel(), reason=lambda: next(answers, "in_use"), clock=lambda: next(ticks),
                log=lambda *_: None)
check("job: stops when the user is back", out["stopped"] == "in_use" and 0 < out["prepared"] < 3, out)
out = S.run_job(embedder=FakeModel(), reason=lambda: "battery", log=lambda *_: None)
check("job: does not start on battery", out == dict(out, prepared=0, stopped="battery"))


class Broken(FakeModel):
    def embed(self, texts):
        raise S.EmbedError("down")


out = S.run_job(embedder=Broken(), reason=lambda: "", log=lambda *_: None)
check("job: model down: stops, nothing lost", out["stopped"] == "model" and out["prepared"] == 0, out)
out = S.run_job(embedder=model, reason=lambda: "", log=lambda *_: None)
check("job: continues later", out["prepared"] >= 1 and out["stopped"] == "", out)
check("pending: nothing left", S.pending_count() == 0)
check("progress: prepared of total", S.progress() == (6, 6), S.progress())

# model changed: the vectors are made again
S.model_file = lambda models_dir=None: "/m/blobs/sha256-" + "cd" * 32
check("pending: another model", S.pending_count() == 0)    # counted by the job, which wipes first
out = S.run_job(embedder=model, reason=lambda: "", log=lambda *_: None)
check("job: another model: all again", out["prepared"] == 6, out)

# guest mode: never
guest_flag = os.path.join(os.environ["XDG_RUNTIME_DIR"], "zeta", "guest")
os.makedirs(os.path.dirname(guest_flag), exist_ok=True)
open(guest_flag, "w").close()
check("guest: detected", S.guest_mode())
check("guest: search by meaning off", not S.ready())
os.remove(guest_flag)

# ------------------------------------------------------------------ the query
import importlib.util  # noqa: E402
HAVE_NP = importlib.util.find_spec("numpy") is not None
if not HAVE_NP:
    print("note: numpy missing here: the nearest-piece checks are skipped")

if HAVE_NP:
    hits = S.nearest(model.vec(DATA["lease_query"]), floor=0.3)
    check("nearest: the lease for the rent word", hits and os.path.basename(hits[0].path) == DATA["lease_file"],
          hits)
    check("nearest: one hit per file", len({h.path for h in hits}) == len(hits))
    check("nearest: offsets point into the index text",
          DATA["lease_marker"] in S.piece(hits[0].path, hits[0].start, hits[0].end).lower())
    check("nearest: unrelated query finds nothing above the floor",
          S.nearest(model.vec("zzz qqq"), floor=0.9) == [])
    check("nearest: near the best only", all(h.similarity >= hits[0].similarity - S.NEAR_BEST
                                            for h in S.nearest(model.vec(DATA["lease_query"]), floor=0.0)))
    check("nearest: dimension mismatch is ignored", S.nearest([1.0, 2.0], floor=-1) == [])
    vh = S.vector_hits(DATA["dentist_query"], embedder=model)
    check("vector hits: the dentist note", vh and os.path.basename(vh[0].path) == DATA["dentist_file"], vh)
    check("vector hits: model down = nothing", S.vector_hits(DATA["dentist_query"], embedder=Broken()) == [])
    check("vector hits: empty text", S.vector_hits("  ", embedder=model) == [])



def nearest_before(qvec, store_path, limit=S.VECTOR_LIMIT, floor=S.MIN_SIMILARITY, near=S.NEAR_BEST):
    """nearest() as it was before it read in batches (4.5/5.0): every row
    at once. The new one must give the same answers."""
    import numpy as np
    db = sqlite3.connect("file:%s?mode=ro" % store_path, uri=True, timeout=5)
    rows = db.execute("SELECT path, start, end, scale, vec FROM chunks").fetchall()
    db.close()
    if not rows:
        return []
    q = np.asarray(qvec, dtype=np.float32)
    q /= (np.linalg.norm(q) or 1.0)
    dim = q.shape[0]
    rows = [r for r in rows if len(r[4]) == dim]
    if not rows:
        return []
    scales = np.fromiter((r[3] for r in rows), dtype=np.float32, count=len(rows))
    m = np.frombuffer(b"".join(r[4] for r in rows), dtype=np.int8).reshape(len(rows), dim)
    sims = (m.astype(np.float32) @ q) * scales
    best = {}
    for i in np.argsort(-sims, kind="stable"):
        s = float(sims[i])
        if s < floor:
            break
        if rows[i][0] not in best:
            best[rows[i][0]] = S.Hit(rows[i][0], rows[i][1], rows[i][2], s)
            if len(best) >= limit:
                break
    hits = list(best.values())
    return [h for h in hits if h.similarity >= hits[0].similarity - near] if hits else []


if HAVE_NP:
    # a generated store: 20,000 pieces of 64 dimensions over 900 files (at most
    # MAX_CHUNKS each), plus duplicated pieces, an old file with more pieces
    # than MAX_CHUNKS and pieces of another dimension (review memory item 4)
    import numpy as np  # noqa: E402
    import random  # noqa: E402
    rnd = np.random.default_rng(7)
    random.seed(7)
    gen = os.path.join(ROOT, "gen", "semantic.db")
    gst = S.Store(gen)
    rows_in, made = [], 0
    for f in range(900):
        n = random.randint(1, S.MAX_CHUNKS)
        rows_in += [("/docs/f%03d.txt" % f, k * 500, k * 500 + 600, float(rnd.uniform(0.005, 0.02)),
                     rnd.integers(-127, 128, 64, dtype=np.int8).tobytes()) for k in range(n)]
    rows_in = rows_in[:19800]
    twin = rows_in[5]
    rows_in += [("/docs/twin%d.txt" % i, twin[1], twin[2], twin[3], twin[4]) for i in range(3)]
    base = rnd.integers(-127, 128, 64, dtype=np.int8)
    rows_in += [("/docs/old-store.txt", k * 10, k * 10 + 600, 0.02,
                 np.clip(base.astype(np.int16) + rnd.integers(-3, 4, 64), -127, 127).astype(np.int8).tobytes())
                for k in range(S.MAX_CHUNKS * 30)]
    rows_in += [("/docs/other-dim.txt", 0, 10, 0.02, b"\x01" * 32)]
    gst.db.executemany("INSERT INTO chunks (path, start, end, scale, vec) VALUES (?,?,?,?,?)", rows_in)
    gst.db.commit()
    gst.close()
    queries = [rnd.normal(size=64) for _ in range(6)] + [np.frombuffer(twin[4], dtype=np.int8).astype(float),
                                                         base.astype(float)]
    same = True
    for qi, qv in enumerate(queries):
        for floor in (-1.0, 0.0, 0.2, 0.5):
            for limit in (1, 5, S.VECTOR_LIMIT, 40):
                a = S.nearest(list(qv), gen, limit=limit, floor=floor, near=1.0)
                b = nearest_before(list(qv), gen, limit=limit, floor=floor, near=1.0)
                ok = [(h.path, h.start, h.end) for h in a] == [(h.path, h.start, h.end) for h in b] and \
                    all(abs(x.similarity - y.similarity) < 1e-5 for x, y in zip(a, b))
                if not ok:
                    same = False
                    print("  differs: query %d floor %s limit %d" % (qi, floor, limit), a[:3], b[:3])
    check("nearest in batches: same answers as reading every row", same)
    check("nearest: the old store with many pieces is still found",
          S.nearest(list(base.astype(float)), gen, limit=5, floor=0.0)[0].path == "/docs/old-store.txt")
    check("nearest: a missing store finds nothing", S.nearest([1.0] * 64, os.path.join(ROOT, "nope.db")) == [])

# ------------------------------------------------------------------ the hybrid ranking
H = S.Hit
fused = S.fuse(["/w1", "/w2", "/w3"], [H("/v1", 0, 1, 0.8), H("/w2", 0, 1, 0.7)])
order = [p for p, _h in fused]
check("fuse: found both ways climbs to the top", order[0] == "/w2", order)
check("fuse: a tie goes to the words", order.index("/w1") < order.index("/v1"), order)
check("fuse: every file once", sorted(order) == ["/v1", "/w1", "/w2", "/w3"])
check("fuse: the piece is kept", dict(fused)["/v1"].similarity == 0.8 and dict(fused)["/w1"] is None)
check("fuse: limit", len(S.fuse(["/a", "/b"], [H("/c", 0, 1, 0.9)], 2)) == 2)
check("fuse: words only stay in order", [p for p, _ in S.fuse(["/a", "/b", "/c"], [])] == ["/a", "/b", "/c"])
check("fuse: meaning only", [p for p, _ in S.fuse([], [H("/x", 0, 1, .9), H("/y", 0, 1, .8)])] == ["/x", "/y"])
check("fuse: duplicates", [p for p, _ in S.fuse(["/a", "/a"], [H("/b", 0, 1, .9), H("/b", 0, 1, .5)])]
      == ["/a", "/b"])
# a word result deep in its list and first by meaning beats a word-only one below it
order = [p for p, _ in S.fuse(["/a", "/b", "/c", "/d", "/e"], [H("/e", 0, 1, .9)])]
check("fuse: agreement wins over rank", order.index("/e") < order.index("/b"), order)

if HAVE_NP:
    real_hits = S.vector_hits
    S.vector_hits = lambda text, limit=S.VECTOR_LIMIT, embedder=None, store_path=None: \
        real_hits(text, limit, model, store_path)
    S.ready = lambda: True
    words = S.search_words(DATA["lease_query"])
    check("hybrid: the words alone find nothing", words == [], words)
    h = S.hybrid(DATA["lease_query"], words)
    check("hybrid: meaning finds the lease", h and os.path.basename(h[0][0]) == DATA["lease_file"], h)
    rel = S.related(DATA["lease_query"], [], shown=())
    check("panel: the lease as an extra row", rel and rel[0]["name"] == DATA["lease_file"]
          and DATA["lease_marker"] in rel[0]["snippet"].lower(), rel)
    lease = rel[0]["path"]
    check("panel: what is shown already is not repeated", all(r["path"] != lease for r in S.related(
        DATA["lease_query"], [], shown=[lease])))
    check("panel: word results are not repeated", all(r["path"] != lease for r in S.related(
        DATA["lease_query"], [lease])))
    # a file that left the index (now excluded) is never shown from old vectors
    with open(I.EXCLUDE_FILE, "a") as f:
        f.write("~/Documents/%s\n" % DATA["lease_file"])
    I.reindex()
    check("panel: excluded since: not shown", all(r["path"] != lease for r in S.related(DATA["lease_query"], [])))
    with open(I.EXCLUDE_FILE, "w") as f:
        f.write("~/%s\n" % DATA["excluded_folder"])
    I.reindex()
    S.run_job(embedder=model, reason=lambda: "", log=lambda *_: None)

    # ---------------------------------------------------------------- documents.py with the vectors
    try:
        from intelligence import documents as D
    except Exception as e:  # noqa: BLE001
        D = None
        print("note: documents.py not importable here (%s): its checks are skipped" % e)
    if D is not None:
        got = D.retrieve(DATA["ask_meaning"])
        check("documents: a question with no shared word gets the lease",
              got and os.path.basename(got[0].path) == DATA["lease_file"], got)
        check("documents: the passage is the matched piece", got and DATA["lease_marker"] in got[0].text.lower())
        got = D.retrieve(DATA["ask_words"])
        check("documents: a word question still answered by its words",
              got and got[0].path.endswith(DATA["sweet_file"]) and DATA["flour"] in got[0].text.lower(), got)
        hits = D.find(DATA["lease_query"])
        check("documents: find by meaning", hits and os.path.basename(hits[0].path) == DATA["lease_file"],
              hits)
        S.ready = lambda: False
        S.vector_hits = real_hits
        check("documents: without the model, words only (nothing here)", D.retrieve(
            DATA["ask_meaning"]) == [])
        check("documents: find without the model", D.find(DATA["lease_query"]) == [])

shutil.rmtree(ROOT, ignore_errors=True)
print("%d passed, %d failed" % (passed, failed))
if failed:
    sys.exit(1)
print("OK")
