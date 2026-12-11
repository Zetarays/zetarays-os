# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS: search by meaning (5.0, optional).

The content index (indexer.py) finds a file by the words it contains. A
person often remembers what a document is about, not its words: "contratto
dell'affitto" must find the file that says "locazione", "car insurance"
the policy that says "polizza RC auto". With the optional embedding model
(granite-embedding:278m, multilingual, 0.56 GB, Settings › AI) every
document of the index also gets a few vectors that describe its meaning,
and a search combines both: the files found by the words and the files
found by the meaning, in one ranking (fuse()).

Preparing the documents (run_job, /usr/libexec/zeta-semantic) is slow work
and runs only when nobody is using the computer, with the rules of the
photo describing job (system/photos.py): a systemd user timer whose service
starts only on AC power, only while the screen is locked and only when the
flag file ~/.cache/zeta/semantic.todo says there is something to do; the
job checks again every few seconds and stops as soon as the user comes
back, the charger is pulled, the switch in Settings pauses it or guest mode
begins. It is incremental: only files that changed since their vectors
were made are read again. Nothing runs when idle otherwise: no resident
process, no polling.

What is read: only the text already stored in the content index, so the
folders the user excluded, the ones with a .noindex file and the protected
paths of the computer (/etc/zeta/protected-paths) are never read here
either; the exclusions are applied again at every run in case the index is
older than the list. Only document-like files are prepared (text, PDF,
office documents, and images whose OCR text is long enough), at most
MAX_CHUNKS pieces of about CHUNK_CHARS characters per file.

Storage: ~/.cache/zeta/semantic.db next to index.db (folder 0700, file
0600), one int8 vector per piece with its scale (768 bytes + 4), the piece
itself is NOT stored again: its offsets point into the text of index.db.
The model name and the digest of its file are stored too: another model
means the vectors are made again.

A query is embedded on demand by Ollama (/api/embed, 127.0.0.1): the model
loads in about a second and, on 8 GB computers, leaves the memory right
after the answer. When the model is missing, the vectors are not made yet,
Ollama holds another model (it keeps one at a time) or memory is short,
the search silently uses the words alone. Nothing leaves the computer.
"""
from __future__ import annotations

import array
import contextlib
import json
import math
import os
import re
import sqlite3
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from . import indexer as I
from . import query as Q

MODEL = "granite-embedding:278m"
DOWNLOAD_GB = 0.56                 # the model file (563 MB)
LOADED_GB = 0.8                    # Ollama's runner with the model, measured: see docs/AI.md
FORMAT = 1                         # of semantic.db

DB = I.CACHE / "semantic.db"
TODO_FLAG = I.CACHE / "semantic.todo"
CONFIG = os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.join(str(I.HOME), ".config"),
                      "zeta", "semantic.json")
DEFAULTS = {"paused": False}

# what is prepared
DOC_EXT = {"txt", "md", "markdown", "rst", "tex", "html", "htm", "pdf",
           "docx", "odt", "odp", "pptx"}
IMG_EXT = {e.lstrip(".") for e in I.IMG_EXT}
MIN_CHARS = 80                     # a file with less text has nothing to say
MIN_OCR_CHARS = 200                # an image: only real text (a scanned letter, a receipt)
CHUNK_CHARS = 600                  # one piece: about 150 tokens
CHUNK_OVERLAP = 100
MIN_LETTERS = 40                   # a piece with fewer letters is not embedded
MAX_CHUNKS = 32                    # per file: the first ~16,000 characters
BATCH = 8                          # pieces per request to Ollama

# the job
JOB_THREADS = 2                    # light: the user may come back, the fan stays quiet
CHECK_SECONDS = 10.0               # how often the job looks whether it may go on
JOB_FREE_GB = 1.5                  # free memory needed to start (and to go on)
QUERY_FREE_GB = 1.5                # free memory needed to load the model for a query
                                   # (0.8 GB loaded + the 0.7 GB margin of the other checks)
QUERY_TIMEOUT = 8.0
JOB_TIMEOUT = 180.0

# the ranking
VECTOR_LIMIT = 12                  # files found by meaning considered for one query
MIN_SIMILARITY = 0.62              # below this a piece is not "about" the query (bench: docs/AI.md)
NEAR_BEST = 0.08                   # and it must be this close to the best piece found
RRF_K = 60                         # reciprocal rank fusion constant (Cormack et al. 2009)

_SENTENCE = re.compile(r"[.!?…;:](?=\s)|\n")


# ------------------------------------------------------------------ settings
def load_config(path: str | None = None) -> dict:
    """The user's choice (the pause switch); a missing or damaged file
    gives the defaults, keys of a newer version are ignored."""
    out = dict(DEFAULTS)
    try:
        with open(path or CONFIG, encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            for k, v in data.items():
                if k in DEFAULTS and isinstance(v, type(DEFAULTS[k])):
                    out[k] = v
    except (OSError, ValueError):
        pass
    return out


def save_config(cfg: dict, path: str | None = None) -> None:
    path = path or CONFIG
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({k: cfg.get(k, v) for k, v in DEFAULTS.items()}, f, indent=2)
    os.replace(tmp, path)


# ------------------------------------------------------------------ the model
def model_file(models_dir: str | None = None) -> str:
    """The model's file in Ollama's store ("" when not installed). Read
    from the manifest on disk: Ollama may be stopped."""
    from intelligence import engines
    return engines.gguf_path(MODEL, models_dir or engines.MODELS_DIR)


def installed() -> bool:
    try:
        return bool(model_file())
    except Exception:  # noqa: BLE001 - no AI part at all: not installed
        return False


def _digest(path: str) -> str:
    return os.path.basename(path or "").replace("sha256-", "")[:64]


# ------------------------------------------------------------------ pieces
def eligible(ext: str, length: int) -> bool:
    """A file of the index worth preparing: a document with some text, or
    an image whose OCR found a real text."""
    ext = (ext or "").lower()
    if ext in DOC_EXT:
        return length >= MIN_CHARS
    if ext in IMG_EXT:
        return length >= MIN_OCR_CHARS
    return False


def _letters(text: str) -> int:
    return sum(1 for c in text if c.isalpha())


def chunk_spans(text: str, size: int = CHUNK_CHARS, overlap: int = CHUNK_OVERLAP,
                limit: int = MAX_CHUNKS) -> list:
    """(start, end) of the pieces of a text: about `size` characters each,
    ended at a sentence (or at least a word) when one is in their second
    half, the next one starting `overlap` characters before the end at the
    beginning of a word. Pieces with fewer than MIN_LETTERS letters
    (tables of numbers, blank pages) are left out."""
    text = text or ""
    n = len(text)
    out = []
    start = len(text) - len(text.lstrip())
    while start < n and len(out) < limit:
        end = min(n, start + size)
        if end < n:
            zone = text[start + size // 2:end]
            ends = list(_SENTENCE.finditer(zone))
            if ends:
                end = start + size // 2 + ends[-1].end()
            else:
                space = zone.rfind(" ")
                if space > 0:
                    end = start + size // 2 + space
        piece = text[start:end]
        if _letters(piece) >= MIN_LETTERS:
            out.append((start, end))
        if end >= n:
            break
        nxt = max(end - overlap, start + 1)
        space = text.find(" ", nxt, end)
        nxt = space + 1 if space >= 0 else end
        while nxt < n and text[nxt].isspace():
            nxt += 1
        start = nxt
    return out


def title_of(name: str) -> str:
    """A file name as words: "contratto_locazione-2024.pdf" →
    "contratto locazione 2024"."""
    stem = name.rsplit(".", 1)[0] if "." in name[1:] else name
    return " ".join(re.sub(r"[_\-.+]+", " ", stem).split())


def piece_text(name: str, text: str, span) -> str:
    """What the model reads for one piece: the file's name as a title,
    then the piece on one line."""
    body = " ".join(text[span[0]:span[1]].split())
    title = title_of(name)
    return (title + "\n" + body) if title else body


# ------------------------------------------------------------------ vectors
def quantize(vec) -> tuple:
    """A vector as (int8 bytes, scale) after normalizing it to length 1:
    value ≈ byte × scale. Stored like this it takes a quarter of float32,
    and the order of the similarities barely moves (tested)."""
    norm = math.sqrt(sum(float(x) * float(x) for x in vec)) or 1.0
    unit = [float(x) / norm for x in vec]
    top = max((abs(x) for x in unit), default=0.0) or 1.0
    scale = top / 127.0
    q = array.array("b", (max(-127, min(127, int(round(x / scale)))) for x in unit))
    return q.tobytes(), scale


def dequantize(blob: bytes, scale: float) -> list:
    return [b * scale for b in array.array("b", blob)]


def cosine(a, b) -> float:
    dot = sum(float(x) * float(y) for x, y in zip(a, b))
    na = math.sqrt(sum(float(x) * float(x) for x in a)) or 1.0
    nb = math.sqrt(sum(float(y) * float(y) for y in b)) or 1.0
    return dot / (na * nb)


# ------------------------------------------------------------------ storage
_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS files (path TEXT PRIMARY KEY, mtime REAL NOT NULL,"
    " size INTEGER NOT NULL, chunks INTEGER NOT NULL DEFAULT 0)",
    "CREATE TABLE IF NOT EXISTS chunks (id INTEGER PRIMARY KEY, path TEXT NOT NULL,"
    " start INTEGER NOT NULL, end INTEGER NOT NULL, scale REAL NOT NULL, vec BLOB NOT NULL)",
    "CREATE INDEX IF NOT EXISTS chunks_path ON chunks(path)",
)


def _damaged(e: Exception) -> bool:
    """The file is not a database or is malformed (not: locked, busy, full)."""
    if getattr(e, "sqlite_errorcode", None) in (11, 26):      # SQLITE_CORRUPT, SQLITE_NOTADB
        return True
    text = str(e).lower()
    return "not a database" in text or "malformed" in text


class Store:
    """semantic.db: which files have vectors (with the mtime and size of
    the text they were made from) and the vectors of their pieces."""

    TIMEOUT = 15                     # seconds SQLite waits for another writer

    def __init__(self, path=None):
        self.path = str(path or DB)
        folder = os.path.dirname(self.path)
        os.makedirs(folder, mode=0o700, exist_ok=True)
        I._private(Path(folder), 0o700)
        self._open()
        for attempt in range(3):
            try:
                for sql in _SCHEMA:
                    self.db.execute(sql)
                self.db.commit()
                return
            except sqlite3.DatabaseError as e:
                if _damaged(e):
                    break
                # locked by another process, disk full...: the vectors are
                # kept; wait a little, and in the end give up without wiping
                if attempt == 2:
                    self.db.close()
                    raise
                time.sleep(0.5 * (attempt + 1))
        # a damaged file: start again (the vectors can be made again)
        self.db.close()
        for suffix in ("", "-journal", "-wal"):
            with contextlib.suppress(OSError):
                os.unlink(self.path + suffix)
        self._open()
        for sql in _SCHEMA:
            self.db.execute(sql)
        self.db.commit()

    def _open(self):
        old = os.umask(0o077)
        try:
            self.db = sqlite3.connect(self.path, timeout=self.TIMEOUT)
        finally:
            os.umask(old)
        I._private(Path(self.path), 0o600)

    def close(self):
        self.db.close()

    def meta(self) -> dict:
        return dict(self.db.execute("SELECT key, value FROM meta"))

    def adopt_model(self, name: str, digest: str) -> bool:
        """Make the store belong to this model; vectors of another model
        (or another format) are thrown away. True when they were."""
        m = self.meta()
        want = {"format": str(FORMAT), "model": name, "digest": digest}
        if all(m.get(k) == v for k, v in want.items()):
            return False
        wiped = bool(m)
        self.db.execute("DELETE FROM chunks")
        self.db.execute("DELETE FROM files")
        self.db.execute("DELETE FROM meta")
        self.db.executemany("INSERT INTO meta (key, value) VALUES (?, ?)", list(want.items()))
        self.db.commit()
        return wiped

    def known(self) -> dict:
        """{path: (mtime, size)} of the files already prepared."""
        return {p: (m, s) for p, m, s in self.db.execute("SELECT path, mtime, size FROM files")}

    def put(self, path: str, mtime: float, size: int, pieces) -> None:
        """The vectors of one file, replacing the old ones (one transaction).
        pieces: [(start, end, int8 bytes, scale)]."""
        with self.db:
            self.db.execute("DELETE FROM chunks WHERE path = ?", (path,))
            self.db.executemany("INSERT INTO chunks (path, start, end, scale, vec) VALUES (?,?,?,?,?)",
                                [(path, a, b, s, v) for a, b, v, s in pieces])
            self.db.execute("INSERT OR REPLACE INTO files (path, mtime, size, chunks) VALUES (?,?,?,?)",
                            (path, mtime, size, len(pieces)))

    def drop(self, paths) -> int:
        n = 0
        with self.db:
            for p in paths:
                self.db.execute("DELETE FROM chunks WHERE path = ?", (p,))
                n += self.db.execute("DELETE FROM files WHERE path = ?", (p,)).rowcount
        return n

    def counts(self) -> tuple:
        files = self.db.execute("SELECT count(*) FROM files WHERE chunks > 0").fetchone()[0]
        pieces = self.db.execute("SELECT count(*) FROM chunks").fetchone()[0]
        return files, pieces


def forget() -> None:
    """Delete every vector and the flag (the model was removed)."""
    for p in (str(DB), str(DB) + "-journal", str(DB) + "-wal", str(TODO_FLAG)):
        with contextlib.suppress(OSError):
            os.unlink(p)


# ------------------------------------------------------------------ what to do
def _index_ro():
    if not I.DB.exists():
        return None
    try:
        return sqlite3.connect("file:%s?mode=ro" % I.DB, uri=True, timeout=5)
    except sqlite3.Error:
        return None


def index_files(exclusions=None) -> dict:
    """{path: (mtime, size)} of the files of the content index worth
    preparing, the excluded and protected folders left out."""
    if exclusions is None:
        exclusions = I.load_exclusions()
    db = _index_ro()
    if db is None:
        return {}
    out = {}
    exts = sorted(DOC_EXT | IMG_EXT)
    # octet_length() reads the size from the record header, not the text
    # (SQLite 3.43+): the hourly check stays cheap with thousands of files
    sql = ("SELECT path, ext, mtime, size, %s(content) FROM files WHERE ext IN (%s)"
           % ("%s", ",".join("?" * len(exts))))
    try:
        try:
            rows = db.execute(sql % "octet_length", exts).fetchall()
        except sqlite3.OperationalError:
            rows = db.execute(sql % "length", exts).fetchall()
        for path, ext, mtime, size, length in rows:
            if eligible(ext, length or 0) and not I.excluded_by_user(path, exclusions):
                out[path] = (mtime, size)
    except sqlite3.Error:
        return {}
    finally:
        db.close()
    return out


def plan(index: dict, known: dict) -> tuple:
    """(paths to prepare, newest first; paths whose vectors must go).
    index and known: {path: (mtime, size)}."""
    todo = [p for p, ms in index.items() if known.get(p) != tuple(ms)]
    todo.sort(key=lambda p: (-index[p][0], p))
    gone = sorted(p for p in known if p not in index)
    return todo, gone


def pending_count() -> int:
    """How many files wait for their vectors (0 when there is no store
    and no index)."""
    if not DB.exists():
        return len(index_files())
    try:
        st = Store()
        try:
            todo, gone = plan(index_files(), st.known())
        finally:
            st.close()
    except sqlite3.Error:
        return 0
    return len(todo) + len(gone)


def progress() -> tuple:
    """(files prepared, files in the index worth preparing), for Settings."""
    total = len(index_files())
    if not DB.exists():
        return 0, total
    try:
        st = Store()
        try:
            done = st.counts()[0]
        finally:
            st.close()
    except sqlite3.Error:
        done = 0
    return min(done, total), total


def update_todo_flag(pending: int | None = None, cfg: dict | None = None, have_model: bool | None = None,
                     flag: str | None = None) -> bool:
    """The file the timer's condition looks at: present only when the
    model is installed, the job is not paused and some files wait. True
    when present."""
    flag = flag or str(TODO_FLAG)
    cfg = load_config() if cfg is None else cfg
    have_model = installed() if have_model is None else have_model
    want = bool(have_model) and not cfg.get("paused")
    if want:
        pending = pending_count() if pending is None else pending
        want = pending > 0
    try:
        if want:
            os.makedirs(os.path.dirname(flag), mode=0o700, exist_ok=True)
            with open(flag, "w") as f:
                f.write("%d\n" % pending)
        elif os.path.exists(flag):
            os.unlink(flag)
    except OSError:
        return False
    return want


# ------------------------------------------------------------------ when the job may run
def job_reason(cfg: dict, have_model: bool, on_ac: bool, locked: bool, guest: bool,
               pending: int = 1) -> str:
    """Why the job does not run now ("" = it may run): "paused" (the switch
    in Settings), "no_model", "guest" (guest mode: nothing of the owner's
    is read), "battery", "in_use" (the screen is not locked: the user is
    at the computer), "done" (nothing to prepare)."""
    if cfg.get("paused"):
        return "paused"
    if not have_model:
        return "no_model"
    if guest:
        return "guest"
    if not on_ac:
        return "battery"
    if not locked:
        return "in_use"
    if pending <= 0:
        return "done"
    return ""


def screen_locked() -> bool:
    try:
        return subprocess.run(["pgrep", "-x", "-u", str(os.getuid()), "hyprlock"],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              timeout=5).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def guest_mode() -> bool:
    try:
        from intelligence import guest
        return guest.active()
    except Exception:  # noqa: BLE001 - no guest module: not a guest
        return False


def live_reason(pending: int = 1) -> str:
    """job_reason() for this moment."""
    return job_reason(load_config(), installed(), I.on_ac_power(), screen_locked(), guest_mode(),
                      pending)


def _photos_running() -> bool:
    """The photo describing job holds the vision model (4 GB): one heavy
    job at a time."""
    try:
        return subprocess.run(["systemctl", "--user", "is-active", "--quiet",
                               "zeta-photos-describe.service"], timeout=5).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _free_gb() -> float:
    try:
        from intelligence import resources
        return resources.available_memory_gb()
    except Exception:  # noqa: BLE001
        return 99.0


# ------------------------------------------------------------------ the model through Ollama
class EmbedError(Exception):
    """The model could not give the vectors (Ollama down, model missing,
    a timeout): the caller goes on without them."""


def _base() -> str:
    from intelligence import ollama_manager
    return ollama_manager.BASE


def ollama_models() -> list:
    """Names of the models Ollama holds in memory now ([] if it is down)."""
    from intelligence.providers.base import local_urlopen
    try:
        with local_urlopen(_base() + "/api/ps", 2.0) as r:
            data = json.loads(r.read(1 << 20).decode("utf-8"))
        return [m.get("name", "") for m in data.get("models", []) if isinstance(m, dict)]
    except (OSError, ValueError):
        return []


def busy(loaded=None) -> bool:
    """Ollama keeps one model at a time: if it holds another one (the chat
    model, with the Ollama engine), loading ours would push it out and the
    next answer would wait for it to load again. Then: words only."""
    loaded = ollama_models() if loaded is None else loaded
    return any(n and n != MODEL for n in loaded)


class OllamaEmbedder:
    """The vectors of some texts from Ollama (/api/embed on 127.0.0.1)."""

    def __init__(self, keep_alive="0", threads: int = 0, timeout: float = QUERY_TIMEOUT):
        self.keep_alive = keep_alive
        self.threads = threads
        self.timeout = timeout

    def _post(self, body: dict) -> dict:
        import urllib.request
        from intelligence.providers.base import local_urlopen
        req = urllib.request.Request(_base() + "/api/embed", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"}, method="POST")
        try:
            with local_urlopen(req, self.timeout) as r:
                return json.loads(r.read(64 << 20).decode("utf-8"))
        except (OSError, ValueError) as e:
            raise EmbedError(str(e)) from None

    def embed(self, texts) -> list:
        body = {"model": MODEL, "input": list(texts), "truncate": True, "keep_alive": self.keep_alive}
        if self.threads:
            body["options"] = {"num_thread": int(self.threads)}
        data = self._post(body)
        vecs = data.get("embeddings")
        if not isinstance(vecs, list) or len(vecs) != len(body["input"]):
            raise EmbedError(str(data.get("error") or "no vectors"))
        return vecs

    def unload(self) -> None:
        """The model leaves the memory now (an empty request with keep_alive 0)."""
        with contextlib.suppress(EmbedError):
            self._post({"model": MODEL, "input": [], "keep_alive": 0})


def query_threads() -> int:
    """Threads for a query, always said: without num_thread Ollama takes
    every processor it sees, and where it may use fewer (a CPU limit) one
    short query took 1.2-2.4 s instead of 15 ms (measured, docs/AI.md)."""
    try:
        n = len(os.sched_getaffinity(0))
    except (AttributeError, OSError):
        n = os.cpu_count() or 2
    return max(1, min(4, n))


def query_keep_alive() -> str:
    """How long the model stays after a query: on 8 GB computers (and the
    low-power ones) it leaves at once; with more memory a few minutes, so
    that the next search does not load it again."""
    try:
        from intelligence import models
        profile = models.machine().profile
    except Exception:  # noqa: BLE001
        profile = "8gb"
    return "0" if profile in ("8gb", "low-power") else "5m"


# ------------------------------------------------------------------ the job
def run_job(embedder=None, reason=None, store_path=None, clock=time.monotonic, log=print) -> dict:
    """Prepare the files that changed since the last run, newest first.
    reason(): why to stop now ("" = go on), checked before the start and
    every CHECK_SECONDS. Returns {"prepared", "removed", "pieces",
    "seconds", "stopped": reason or ""}."""
    reason = reason or live_reason
    out = {"prepared": 0, "removed": 0, "pieces": 0, "seconds": 0.0, "stopped": ""}
    why = reason()
    if why:
        out["stopped"] = why
        return out
    t0 = clock()
    path = model_file()
    store = Store(store_path)
    own = embedder is None
    try:
        if store.adopt_model(MODEL, _digest(path)):
            log("vectors of another model removed")
        todo, gone = plan(index_files(), store.known())
        out["removed"] = store.drop(gone)
        if not todo:
            return out
        if own:
            if busy() or _photos_running():
                out["stopped"] = "busy"
                return out
            if _free_gb() < JOB_FREE_GB:
                out["stopped"] = "memory"
                return out
            embedder = OllamaEmbedder(keep_alive="2m", threads=JOB_THREADS, timeout=JOB_TIMEOUT)
        db = _index_ro()
        if db is None:
            return out
        last = clock()
        try:
            for p in todo:
                if clock() - last >= CHECK_SECONDS:
                    last = clock()
                    why = reason() or ("memory" if own and _free_gb() < JOB_FREE_GB - LOADED_GB else "")
                    if why:
                        out["stopped"] = why
                        break
                row = db.execute("SELECT name, mtime, size, content FROM files WHERE path = ?",
                                 (p,)).fetchone()
                if row is None:
                    continue
                name, mtime, size, content = row
                spans = chunk_spans(content or "")
                pieces = []
                for k in range(0, len(spans), BATCH):
                    part = spans[k:k + BATCH]
                    vecs = embedder.embed([piece_text(name, content, s) for s in part])
                    for (a, b), v in zip(part, vecs):
                        blob, scale = quantize(v)
                        pieces.append((a, b, blob, scale))
                store.put(p, mtime, size, pieces)
                out["prepared"] += 1
                out["pieces"] += len(pieces)
        except EmbedError as e:
            out["stopped"] = "model"
            log("stopped: %s" % e)
        finally:
            db.close()
    finally:
        store.close()
        if own and embedder is not None:
            embedder.unload()
        out["seconds"] = round(clock() - t0, 1)
    return out


# ------------------------------------------------------------------ the query
@dataclass
class Hit:
    """The best piece of a file for a query."""
    path: str
    start: int
    end: int
    similarity: float


def ready() -> bool:
    """Search by meaning can be tried now: the model is installed, some
    vectors exist, numpy is there and guest mode is off."""
    if guest_mode() or not DB.exists() or not installed():
        return False
    import importlib.util
    return importlib.util.find_spec("numpy") is not None


def _scan_best(db, q, floor: float, keep: int):
    """(rowids, similarities, cut) of the `keep` pieces most similar to
    `q` that reach `floor`, best first (ties by rowid); cut is True when
    more pieces reached the floor. Only rowid, scale and vector are read,
    in batches: memory follows the batch, not the size of the store."""
    import numpy as np
    dim = q.shape[0]
    ids = np.empty(0, dtype=np.int64)
    sims = np.empty(0, dtype=np.float32)
    cut = False
    cur = db.execute("SELECT rowid, scale, vec FROM chunks")
    while True:
        part = cur.fetchmany(4096)                 # at most 4096 × dim floats at once
        if not part:
            break
        part = [r for r in part if len(r[2]) == dim]
        if not part:
            continue
        m = np.frombuffer(b"".join(r[2] for r in part), dtype=np.int8).reshape(len(part), dim)
        scales = np.fromiter((r[1] for r in part), dtype=np.float32, count=len(part))
        s = (m.astype(np.float32) @ q) * scales
        good = s >= floor
        if not good.any():
            continue
        ids = np.concatenate([ids, np.fromiter((r[0] for r in part), dtype=np.int64, count=len(part))[good]])
        sims = np.concatenate([sims, s[good]])
        if len(ids) > keep:
            order = np.lexsort((ids, -sims))[:keep]
            ids, sims, cut = ids[order], sims[order], True
    order = np.lexsort((ids, -sims))
    return ids[order], sims[order], cut


def nearest(qvec, store_path=None, limit: int = VECTOR_LIMIT, floor: float = MIN_SIMILARITY,
            near: float = NEAR_BEST) -> list:
    """The files whose best piece is closest to the query vector: [Hit],
    best first; only pieces at least `floor` similar and within `near` of
    the best one. The resident search panel calls this: it keeps only the
    best pieces while reading, and reads the paths of those alone."""
    import numpy as np
    path = str(store_path or DB)
    try:
        db = sqlite3.connect("file:%s?mode=ro" % path, uri=True, timeout=5)
    except sqlite3.Error:
        return []
    try:
        q = np.asarray(qvec, dtype=np.float32)
        q /= (np.linalg.norm(q) or 1.0)
        db.execute("BEGIN")                        # one view of the store for both reads
        keep = max(1, limit) * MAX_CHUNKS          # enough pieces for `limit` different files
        while True:
            ids, sims, cut = _scan_best(db, q, floor, keep)
            where = {}
            for a in range(0, len(ids), 500):
                chunk = [int(i) for i in ids[a:a + 500]]
                where.update((r[0], r[1:]) for r in db.execute(
                    "SELECT rowid, path, start, end FROM chunks WHERE rowid IN (%s)" % ",".join("?" * len(chunk)),
                    chunk))
            best = {}
            for i, s in zip(ids.tolist(), sims.tolist()):
                if i not in where:
                    continue
                p, a, b = where[i]
                if p not in best:
                    best[p] = Hit(p, a, b, float(s))
                    if len(best) >= limit:
                        break
            if len(best) >= limit or not cut:
                break
            keep *= 4                              # an old store with more pieces per file
    except sqlite3.Error:
        return []
    finally:
        db.close()
    hits = list(best.values())
    return [h for h in hits if h.similarity >= hits[0].similarity - near] if hits else []


def vector_hits(text: str, limit: int = VECTOR_LIMIT, embedder=None, store_path=None) -> list:
    """[Hit] for a query, or [] whenever search by meaning cannot help
    right now (no model, no vectors, Ollama busy with another model, too
    little free memory, any error): the words alone answer then."""
    text = " ".join((text or "").split())
    if not text:
        return []
    if embedder is None:
        if not ready():
            return []
        loaded = ollama_models()
        if busy(loaded):
            return []
        if MODEL not in loaded and _free_gb() < QUERY_FREE_GB:
            return []
        embedder = OllamaEmbedder(keep_alive=query_keep_alive(), threads=query_threads())
    try:
        vec = embedder.embed([text])[0]
    except (EmbedError, IndexError):
        return []
    try:
        return nearest(vec, store_path, limit)
    except Exception:  # noqa: BLE001 - a damaged store finds nothing
        return []


def fuse(word_paths, hits, limit: int = 0, k: int = RRF_K) -> list:
    """The hybrid ranking: reciprocal rank fusion of the files found by the
    words (in their order) and the files found by meaning (best first).
    A file found both ways climbs; between equals the word result comes
    first (it holds the very words typed). Returns [(path, Hit or None)]."""
    score, word_rank, hit_of = {}, {}, {}
    for r, p in enumerate(dict.fromkeys(word_paths)):
        word_rank[p] = r
        score[p] = score.get(p, 0.0) + 1.0 / (k + r + 1)
    for r, h in enumerate(hits):
        if h.path in hit_of:
            continue
        hit_of[h.path] = (r, h)
        score[h.path] = score.get(h.path, 0.0) + 1.0 / (k + r + 1)
    big = 1 << 30
    order = sorted(score, key=lambda p: (-score[p], word_rank.get(p, big),
                                         hit_of.get(p, (big,))[0]))
    out = [(p, hit_of[p][1] if p in hit_of else None) for p in order]
    return out[:limit] if limit else out


def hybrid(text: str, word_paths, limit: int = 0, embedder=None, store_path=None):
    """fuse() of the words' results with the vector hits of text, or None
    when search by meaning gives nothing (the caller keeps its own order)."""
    hits = vector_hits(text, embedder=embedder, store_path=store_path)
    if not hits:
        return None
    return fuse(list(word_paths), hits, limit)


def piece(path: str, start: int, end: int) -> str:
    """The text of a piece, read from the content index (one line; "" when
    the file left the index)."""
    db = _index_ro()
    if db is None:
        return ""
    try:
        row = db.execute("SELECT substr(content, ?, ?) FROM files WHERE path = ?",
                         (start + 1, max(0, end - start), path)).fetchone()
    except sqlite3.Error:
        row = None
    finally:
        db.close()
    return " ".join((row[0] if row else "").split())


def related(text: str, word_paths, shown=(), limit: int = 4, embedder=None, store_path=None) -> list:
    """For the search panel: the files that the hybrid ranking adds to what
    the words found and the panel already shows, in that ranking:
    [{path, name, snippet, similarity}]. [] when search by meaning cannot
    help now."""
    fused = hybrid(text, word_paths, embedder=embedder, store_path=store_path)
    if not fused:
        return []
    shown = set(shown) | set(word_paths)
    out = []
    for path, hit in fused:
        if hit is None or path in shown:
            continue
        snippet = piece(path, hit.start, hit.end)
        if not snippet:
            continue                                 # gone from the index (excluded, deleted)
        out.append({"path": path, "name": os.path.basename(path), "snippet": snippet[:200],
                    "similarity": hit.similarity})
        if len(out) >= limit:
            break
    return out


def status() -> dict:
    """For `zeta-semantic --status` and Settings."""
    done, total = progress()
    return {"model": MODEL, "installed": installed(), "paused": load_config()["paused"],
            "prepared": done, "total": total, "todo_flag": TODO_FLAG.exists(),
            "store": str(DB) if DB.exists() else ""}


def search_words(text: str, limit: int = 8) -> list:
    """The word results the hybrid ranking starts from (the panel's own
    search): paths, best first."""
    try:
        return [r["path"] for r in I.search(Q.Query(text=text), limit=limit)]
    except Exception:  # noqa: BLE001
        return []
