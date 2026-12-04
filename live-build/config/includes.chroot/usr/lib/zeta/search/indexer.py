# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS: content index for the universal search.

Builds an SQLite FTS5 index of the text in the user's documents, so search
finds files by what they contain, not only by name:

  • plain text (.txt .md .csv .log …)      → read directly
  • PDF                                     → text extracted with pdftotext (poppler)
  • office documents (.docx .odt .ods .odp .pptx .xlsx)
                                            → their XML text (intelligence/reading.py)
  • images (.png .jpg .tiff .webp …)        → OCR with Tesseract (system language + English)

File names are already searched quickly by plocate: the CONTENT is indexed
here (with the name, the date and the size, for the filters of query.py).

Storage (schema 2): the table `files` holds one row per file (path, name,
family, extension, mtime, size, text cut to MAX_CONTENT_CHARS); `docs` is
an FTS5 index over `files` (external content, rowid = files.id) kept in step
by triggers. Updating or removing a file goes through its rowid: no table
scan, so the first build of a large home stays linear. Schema 1 (3.x: the
text stored in `docs` itself, plus `meta`) is converted in place on first
use; a database that cannot be read is rebuilt from scratch.

Privacy: ~/.cache/zeta is made 0700 and index.db 0600 (it holds the text of
the user's documents). Only the user's own folders are walked; caches,
temporary folders, hidden folders, .git, node_modules, other users' homes
and system folders are never indexed. The user can exclude more folders in
~/.config/zeta/search-exclude (one path per line, ~ allowed, # comments) or
by putting an empty file named .noindex inside a folder.

The index is incremental (a file is re-read only if it changed). Runs come
from the hourly user timer (zeta-index.service) and, on AC power, from the
watcher (search/watcher.py) that re-reads only the paths that changed. OCR
is capped per run so it does not use too much CPU. If a tool is missing,
that file type is skipped, without ever blocking indexing.
"""
from __future__ import annotations

import contextlib
import os
import re
import shutil
import sqlite3
import stat
import subprocess
import sys
import time
from pathlib import Path

from i18n_data import load

from . import query as Q

HOME = Path(os.path.expanduser("~"))
CACHE = HOME / ".cache" / "zeta"
DB = CACHE / "index.db"
LOCK = CACHE / "index.lock"
EXCLUDE_FILE = Path(os.environ.get("XDG_CONFIG_HOME") or HOME / ".config") / "zeta" / "search-exclude"
NOINDEX = ".noindex"
SCHEMA = 2

# XDG user folders to index (content): the real names are those in
# ~/.config/user-dirs.dirs, which change with the system language
_XDG_KEYS = ("XDG_DOCUMENTS_DIR", "XDG_DESKTOP_DIR", "XDG_DOWNLOAD_DIR",
             "XDG_PICTURES_DIR", "XDG_TEMPLATES_DIR", "XDG_PUBLICSHARE_DIR")


def _xdg_user_dirs() -> list:
    """The user folders declared in user-dirs.dirs (xdg-user-dirs format:
    XDG_DOCUMENTS_DIR="$HOME/<localized name>")."""
    config = Path(os.environ.get("XDG_CONFIG_HOME") or HOME / ".config")
    out = []
    try:
        with open(config / "user-dirs.dirs", encoding="utf-8", errors="replace") as f:
            for line in f:
                key, sep, value = line.strip().partition("=")
                if not sep or key not in _XDG_KEYS:
                    continue
                value = value.strip().strip('"')
                if value.startswith("$HOME"):
                    value = str(HOME) + value[len("$HOME"):]
                if value.startswith("/"):
                    out.append(Path(value))
    except OSError:
        pass
    return out


# folders to index (content): user data only: the XDG ones, then the default
# English names and the localized ones from i18n-data/indexer.json (if they
# exist; duplicates are skipped in roots())
ROOTS = [d for d in _xdg_user_dirs() if d != HOME]
ROOTS += [HOME / d for d in ("Documents", "Desktop", "Downloads", "Pictures",
                             "Templates", "Public",
                             *load("indexer")["user_folders"])]
# also index the top-level files in the home directory
ROOTS.append(HOME)

EXCLUDE_NAMES = {".git", "node_modules", "__pycache__", ".cache", ".local",
                 ".config", "snap", ".venv", "venv", ".npm", ".mozilla",
                 ".thumbnails", ".steam", ".rustup", ".cargo", "__MACOSX",
                 "lost+found", ".Trash", ".tox", ".mypy_cache", ".pytest_cache"}
# never indexed, whatever the user folders point to
SYSTEM_PREFIXES = ("/tmp", "/var/tmp", "/proc", "/sys", "/dev", "/run", "/var/cache",
                   "/var/lib", "/usr", "/etc", "/boot", "/root")

TEXT_EXT = {".txt", ".md", ".markdown", ".csv", ".tsv", ".log", ".conf", ".cfg",
            ".ini", ".json", ".yaml", ".yml", ".xml", ".html", ".htm", ".py",
            ".sh", ".c", ".h", ".cpp", ".js", ".ts", ".css", ".rst", ".tex"}
PDF_EXT = {".pdf"}
IMG_EXT = {".png", ".jpg", ".jpeg", ".tiff", ".tif", ".webp", ".bmp", ".gif"}
OFFICE_EXT = {".docx", ".odt", ".ods", ".odp", ".pptx", ".xlsx"}
CONTENT_EXT = TEXT_EXT | PDF_EXT | IMG_EXT | OFFICE_EXT

MAX_TEXT_BYTES = 2 * 1024 * 1024          # do not read huge text files
MAX_OFFICE_BYTES = 40 * 1024 * 1024       # office files are zip archives
MAX_IMG_BYTES = 8 * 1024 * 1024           # OCR only on reasonably sized images
MAX_CONTENT_CHARS = 60000                 # text stored per file
MAX_DEPTH = 8
OCR_BUDGET = 40                           # max images to OCR per run (on battery)
OCR_BUDGET_AC = 200                       # on AC power
COMMIT_EVERY = 200                        # changed files per transaction
COMMIT_SECONDS = 20.0

_CONTROL = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


# ------------------------------------------------------------------ scope
def load_exclusions(text: str | None = None, home: str | None = None, real: bool = True) -> list:
    """Absolute folders listed in the user's exclusion file (or in text),
    as real paths (the indexed folders are real paths too)."""
    home = home or str(HOME)
    if text is None:
        try:
            text = EXCLUDE_FILE.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return []
    out = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line == "~" or line.startswith("~/"):
            line = home + line[1:]
        elif not line.startswith("/"):
            line = os.path.join(home, line)
        out.append(os.path.realpath(line) if real else os.path.normpath(line))
    return out


def excluded_by_user(path: str, exclusions) -> bool:
    return any(path == e or path.startswith(e.rstrip("/") + "/") for e in exclusions)


def allowed_location(real: str, home_real: str) -> bool:
    """A real path that may be indexed: inside the user's home, or a
    folder of the user's outside the system tree; never another user's
    home, temporary folders or system folders."""
    if real == home_real or real.startswith(home_real.rstrip("/") + "/"):
        return True
    for p in SYSTEM_PREFIXES + ("/home",):
        if real == p or real.startswith(p + "/"):
            return False
    return True


def skip_dir_name(name: str) -> bool:
    return name.startswith(".") or name in EXCLUDE_NAMES or not _utf8(name)


def _utf8(name: str) -> bool:
    """Non-UTF-8 names (old zip files, Windows disks) become Python strings
    with «surrogates» that SQLite and GTK reject: they are skipped instead of
    stopping the whole indexing run."""
    try:
        name.encode("utf-8")
        return True
    except UnicodeEncodeError:
        return False


def roots() -> list:
    """(real path, top_only) of every folder to index, without duplicates."""
    out, seen = [], set()
    home_real = os.path.realpath(HOME)
    for root in ROOTS:
        real = os.path.realpath(root)
        if real in seen or not os.path.isdir(real) or not allowed_location(real, home_real):
            continue
        seen.add(real)
        out.append((real, real == home_real))
    return out


def _walk(top: str, top_only: bool, exclusions, depth0: int = 0):
    """(path, stat) of the indexable files under top. Directory symbolic
    links are not followed; a file link is taken only if it points inside
    the home. A folder with a .noindex file is skipped with everything in
    it."""
    home_real = os.path.realpath(HOME)
    stack = [(top, depth0)]
    while stack:
        d, depth = stack.pop()
        if excluded_by_user(d, exclusions):
            continue
        try:
            with os.scandir(d) as it:
                entries = list(it)
        except OSError:
            continue
        if any(e.name == NOINDEX for e in entries):
            continue
        for e in entries:
            name = e.name
            try:
                if e.is_dir(follow_symlinks=False):
                    if not top_only and depth < MAX_DEPTH and not skip_dir_name(name):
                        stack.append((e.path, depth + 1))
                    continue
                if name.startswith(".") or not _utf8(name):
                    continue
                if os.path.splitext(name)[1].lower() not in CONTENT_EXT:
                    continue
                if exclusions and excluded_by_user(e.path, exclusions):
                    continue
                if e.is_symlink():
                    real = os.path.realpath(e.path)
                    if not (real == home_real or real.startswith(home_real + "/")):
                        continue
                st = e.stat()
                if not stat.S_ISREG(st.st_mode):
                    continue
            except OSError:
                continue
            yield e.path, st


def root_of(path: str, exclusions=None):
    """(root, depth of the path's folder below it) when a single path
    (from the watcher) is inside an indexed folder and not excluded, with
    the same rules as the full walk; None otherwise."""
    if exclusions is None:
        exclusions = load_exclusions()
    path = os.path.normpath(path)
    if excluded_by_user(path, exclusions):
        return None
    for root, top_only in roots():
        base = root.rstrip("/")
        if not path.startswith(base + "/"):
            continue
        rel = path[len(base) + 1:].split("/")
        if top_only and len(rel) != 1:
            continue
        if len(rel) - 1 > MAX_DEPTH:
            continue
        if any(skip_dir_name(p) for p in rel[:-1]) or rel[-1].startswith("."):
            continue
        # a .noindex marker in the folder or in one of its parents up to the root
        d = os.path.dirname(path)
        while True:
            if os.path.exists(os.path.join(d, NOINDEX)):
                return None
            if len(d) <= len(base):
                break
            d = os.path.dirname(d)
        return root, len(rel) - 1
    return None


def indexable(path: str, exclusions=None) -> bool:
    return root_of(path, exclusions) is not None


# ------------------------------------------------------------------ power
def on_ac_power(sysfs: str = "/sys/class/power_supply") -> bool:
    """True on mains power or on a computer without a battery (like
    systemd's ConditionACPower). Peripheral batteries (mouse, headset:
    scope "Device") do not count."""
    def read(d, name):
        try:
            with open(os.path.join(d, name), encoding="ascii", errors="replace") as f:
                return f.read().strip()
        except OSError:
            return ""
    try:
        names = sorted(os.listdir(sysfs))
    except OSError:
        return True
    mains_seen = False
    statuses = []
    for n in names:
        d = os.path.join(sysfs, n)
        kind = read(d, "type")
        if read(d, "scope") == "Device":
            continue
        if kind in ("Mains", "USB", "USB_C", "USB_PD", "USB_PD_DRP", "BrickID"):
            if kind == "Mains":
                mains_seen = True
            if read(d, "online") == "1":
                return True
        elif kind == "Battery":
            statuses.append(read(d, "status"))
    if not statuses:
        return True
    if mains_seen:
        return False
    return any(s in ("Charging", "Full", "Not charging") for s in statuses)


# ------------------------------------------------------------------ database
def _private(path: Path, mode: int):
    try:
        if (os.stat(path).st_mode & 0o777) != mode:
            os.chmod(path, mode)
    except OSError:
        pass


_FILES_TABLE = (
    "CREATE TABLE IF NOT EXISTS files ("
    " id INTEGER PRIMARY KEY,"
    " path TEXT NOT NULL UNIQUE,"
    " name TEXT NOT NULL,"
    " kind TEXT NOT NULL DEFAULT '',"
    " ext TEXT NOT NULL DEFAULT '',"
    " mtime REAL NOT NULL DEFAULT 0,"
    " size INTEGER NOT NULL DEFAULT 0,"
    " content TEXT NOT NULL DEFAULT '')",
    "CREATE INDEX IF NOT EXISTS files_mtime ON files(mtime)",
)
_FTS_TABLE = (
    "CREATE VIRTUAL TABLE IF NOT EXISTS docs USING fts5("
    "name, content, content='files', content_rowid='id', tokenize='unicode61')",
)
_TRIGGERS = (
    "CREATE TRIGGER IF NOT EXISTS files_ai AFTER INSERT ON files BEGIN "
    "INSERT INTO docs(rowid, name, content) VALUES (new.id, new.name, new.content); END",
    "CREATE TRIGGER IF NOT EXISTS files_ad AFTER DELETE ON files BEGIN "
    "INSERT INTO docs(docs, rowid, name, content) VALUES ('delete', old.id, old.name, old.content); END",
    "CREATE TRIGGER IF NOT EXISTS files_au AFTER UPDATE OF name, content ON files BEGIN "
    "INSERT INTO docs(docs, rowid, name, content) VALUES ('delete', old.id, old.name, old.content); "
    "INSERT INTO docs(rowid, name, content) VALUES (new.id, new.name, new.content); END",
)


def _run(db: sqlite3.Connection, statements):
    # one by one, not executescript(): that would commit the open transaction
    for sql in statements:
        db.execute(sql)


def _migrate_v1(db: sqlite3.Connection):
    """Schema 1 (docs = FTS5 with path and the text, meta = mtime/size) to
    schema 2, keeping the text already read (OCR included). One full read
    of the old table, then the new index is built once."""
    _run(db, _FILES_TABLE)
    db.execute("INSERT OR IGNORE INTO files (path, name, mtime, size, content) "
               "SELECT d.path, d.name, m.mtime, m.size, coalesce(d.content, '') "
               "FROM docs d JOIN meta m ON m.path = d.path")
    for fid, path in db.execute("SELECT id, path FROM files").fetchall():
        db.execute("UPDATE files SET ext = ?, kind = ? WHERE id = ?",
                   (Q.extension(path), Q.kind_of(path), fid))
    db.execute("DROP TABLE docs")
    db.execute("DROP TABLE meta")
    _run(db, _FTS_TABLE)
    db.execute("INSERT INTO docs(docs) VALUES ('rebuild')")
    _run(db, _TRIGGERS)


def _open() -> sqlite3.Connection:
    CACHE.mkdir(parents=True, exist_ok=True, mode=0o700)
    _private(CACHE, 0o700)
    old = os.umask(0o077)                        # the file, and its journal, private
    try:
        db = sqlite3.connect(str(DB), timeout=15)
    finally:
        os.umask(old)
    _private(DB, 0o600)
    return db


def _drop_database():
    for suffix in ("", "-journal", "-wal", "-shm"):
        with contextlib.suppress(OSError):
            os.unlink(str(DB) + suffix)


def _connect() -> sqlite3.Connection:
    """The index, at the current schema. An old one is converted; one that
    cannot be read or converted is rebuilt from scratch (the next runs fill
    it again)."""
    for attempt in (1, 2):
        db = None
        try:
            db = _open()
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version == SCHEMA:
                return db
            tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            db.execute("BEGIN IMMEDIATE")
            if version == 0 and {"docs", "meta"} <= tables:
                _migrate_v1(db)
            elif version == 0 and not tables:
                _run(db, _FILES_TABLE + _FTS_TABLE + _TRIGGERS)
            else:
                raise sqlite3.DatabaseError("unknown index schema %s" % version)
            db.execute("PRAGMA user_version = %d" % SCHEMA)
            db.commit()
            return db
        except sqlite3.Error as e:
            if db is not None:
                with contextlib.suppress(sqlite3.Error):
                    db.close()
            if isinstance(e, sqlite3.OperationalError) and "locked" in str(e):
                raise                           # another run is converting it
            if attempt == 2:
                raise
            print("index: rebuilding the index (%s)" % e, file=sys.stderr)
            _drop_database()
    raise sqlite3.DatabaseError("index unavailable")


@contextlib.contextmanager
def run_lock(wait: bool = True):
    """One indexing run at a time (the hourly pass and the watcher).
    Yields False when wait is False and another run holds the lock."""
    import fcntl
    CACHE.mkdir(parents=True, exist_ok=True, mode=0o700)
    old = os.umask(0o077)
    try:
        f = open(LOCK, "a")
    finally:
        os.umask(old)
    try:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
        except OSError:
            yield False
            return
        yield True
    finally:
        f.close()


# ------------------------------------------------------------------ text
def _have(cmd: str) -> bool:
    return shutil.which(cmd) is not None


def _clean(text: str) -> str:
    """Stored text: no control characters (the search marks matches with
    \\x02/\\x03), cut to MAX_CONTENT_CHARS."""
    return _CONTROL.sub(" ", text or "")[:MAX_CONTENT_CHARS]


def office_text(path: str) -> str:
    """The text of a Word / LibreOffice / PowerPoint / Excel file, from its
    XML (intelligence/reading.py; nothing in the file is executed). Excel:
    the shared strings, one cell per line. Raises OSError if unreadable."""
    import zipfile
    from intelligence import reading
    if path.lower().endswith(".xlsx"):
        try:
            with zipfile.ZipFile(path) as z, z.open("xl/sharedStrings.xml") as f:
                xml = f.read(reading.MAX_FILE_BYTES).decode("utf-8", "replace")
        except (KeyError, zipfile.BadZipFile, RuntimeError) as e:
            raise OSError(str(e)) from None
        return reading.clean(reading._xml_text(xml.replace("</si>", "</si>\n")))
    try:
        return reading.file_text(path).text
    except reading.ReadError as e:
        raise OSError(str(e)) from None


class OcrBudgetSpent(Exception):
    """No OCR left for this run: the image is left for the next one."""


def _extract_text(path: Path, ext: str, size: int, ocr_left: list) -> str:
    try:
        if ext in TEXT_EXT:
            if size > MAX_TEXT_BYTES:
                return ""
            return path.read_text(errors="replace")
        if ext in PDF_EXT and _have("pdftotext"):
            out = subprocess.run(["pdftotext", "-q", "-l", "20", str(path), "-"],
                                 capture_output=True, text=True, timeout=30)
            return out.stdout
        if ext in OFFICE_EXT:
            if size > MAX_OFFICE_BYTES:
                return ""
            return office_text(str(path))
        if ext in IMG_EXT and _have("tesseract"):
            if size > MAX_IMG_BYTES:
                return ""
            if ocr_left[0] <= 0:
                raise OcrBudgetSpent()
            ocr_left[0] -= 1
            from system import ocr
            out = subprocess.run(["tesseract", str(path), "-", "-l", ocr.languages(), "--psm", "3"],
                                 capture_output=True, text=True, timeout=45)
            return out.stdout
    except (OSError, subprocess.SubprocessError, UnicodeError, ValueError):
        return ""
    return ""


class _Writer:
    """Adds, updates and removes files, committing in batches (a first
    build of thousands of files must not hold one huge transaction that
    blocks every search)."""

    def __init__(self, db):
        self.db = db
        self.pending = 0
        self.last = time.monotonic()

    def upsert(self, fid, path, st, content):
        name = os.path.basename(path)
        row = (name, Q.kind_of(path), Q.extension(path), st.st_mtime, st.st_size, _clean(content))
        if fid is None:
            self.db.execute("INSERT INTO files (name, kind, ext, mtime, size, content, path) "
                            "VALUES (?,?,?,?,?,?,?)", row + (path,))
        else:
            self.db.execute("UPDATE files SET name=?, kind=?, ext=?, mtime=?, size=?, content=? "
                            "WHERE id=?", row + (fid,))
        self._tick()

    def remove(self, fid):
        self.db.execute("DELETE FROM files WHERE id = ?", (fid,))
        self._tick()

    def _tick(self):
        self.pending += 1
        if self.pending >= COMMIT_EVERY or time.monotonic() - self.last > COMMIT_SECONDS:
            self.commit()

    def commit(self):
        self.db.commit()
        self.pending = 0
        self.last = time.monotonic()


def _index_one(writer, known_row, path, st, ocr_left) -> str:
    """'added', 'updated', 'same' or 'later' (OCR budget spent)."""
    if known_row and abs(known_row[1] - st.st_mtime) < 1 and known_row[2] == st.st_size:
        return "same"
    ext = os.path.splitext(path)[1].lower()
    try:
        content = _extract_text(Path(path), ext, st.st_size, ocr_left)
    except OcrBudgetSpent:
        return "later"
    try:
        writer.upsert(known_row[0] if known_row else None, path, st, content)
    except (sqlite3.IntegrityError, UnicodeError, ValueError) as e:
        # one odd file must not stop indexing of all the others
        print("index: skipping %r: %s" % (path, e), file=sys.stderr)
        return "same"
    return "updated" if known_row else "added"


def _ocr_budget() -> int:
    return OCR_BUDGET_AC if on_ac_power() else OCR_BUDGET


def reindex(full: bool = False) -> dict:
    """One pass over every indexed folder: new and changed files are read,
    vanished ones removed."""
    if full:
        _drop_database()
    db = _connect()
    writer = _Writer(db)
    known = {r[1]: (r[0], r[2], r[3]) for r in db.execute("SELECT id, path, mtime, size FROM files")}
    exclusions = load_exclusions()
    ocr_left = [_ocr_budget()]
    stats = {"added": 0, "updated": 0, "removed": 0}
    present = set()
    for root, top_only in roots():
        for path, st in _walk(root, top_only, exclusions):
            present.add(path)
            result = _index_one(writer, known.get(path), path, st, ocr_left)
            if result in stats:
                stats[result] += 1
    # remove files that disappeared (or are now excluded): by rowid
    for path, row in known.items():
        if path not in present:
            writer.remove(row[0])
            stats["removed"] += 1
    writer.commit()
    db.close()
    return stats


def reindex_paths(paths) -> dict:
    """Only the given paths (from the watcher): files are read again if
    they changed, folders (new or moved in) are walked, paths that no
    longer exist are removed with everything that was under them."""
    db = _connect()
    writer = _Writer(db)
    exclusions = load_exclusions()
    ocr_left = [_ocr_budget()]
    stats = {"added": 0, "updated": 0, "removed": 0}

    def row_of(p):
        return db.execute("SELECT id, mtime, size FROM files WHERE path = ?", (p,)).fetchone()

    def remove_tree(p):
        # the path itself and everything below it ("/" < "0" in byte order)
        rows = db.execute("SELECT id FROM files WHERE path = ? OR (path >= ? AND path < ?)",
                          (p, p + "/", p + "0")).fetchall()
        for (fid,) in rows:
            writer.remove(fid)
        stats["removed"] += len(rows)

    for p in sorted(set(os.path.normpath(x) for x in paths)):
        if not _utf8(p):
            continue
        try:
            st = os.stat(p)
        except OSError:
            remove_tree(p)
            continue
        if stat.S_ISDIR(st.st_mode):
            where = root_of(os.path.join(p, "x"), exclusions)
            if where is None:
                remove_tree(p)                    # excluded now, or a .noindex appeared
                continue
            depth = where[1]
            present = set()
            for path, fst in _walk(p, False, exclusions, depth):
                present.add(path)
                result = _index_one(writer, row_of(path), path, fst, ocr_left)
                if result in stats:
                    stats[result] += 1
            for fid, path in db.execute("SELECT id, path FROM files WHERE path >= ? AND path < ?",
                                        (p + "/", p + "0")).fetchall():
                if path not in present:
                    writer.remove(fid)
                    stats["removed"] += 1
            continue
        if not stat.S_ISREG(st.st_mode) or os.path.splitext(p)[1].lower() not in CONTENT_EXT:
            continue
        if not indexable(p, exclusions):
            remove_tree(p)
            continue
        result = _index_one(writer, row_of(p), p, st, ocr_left)
        if result in stats:
            stats[result] += 1
    writer.commit()
    db.close()
    return stats


# ------------------------------------------------------------------ search
def _fts_terms(words) -> str:
    """Every word as a prefix, quoted (no FTS5 operator can slip in)."""
    terms = []
    for w in words:
        w = w.replace('"', "")
        if w.strip():
            terms.append('"%s"*' % w)
    return " ".join(terms)


def _filter_sql(q: Q.Query, prefix: str = "f."):
    where, args = [], []
    if q.kinds or q.exts:
        exts = sorted(q.all_exts())
        if not exts:
            return None, None                     # folders only: not in this index
        where.append("%sext IN (%s)" % (prefix, ",".join("?" * len(exts))))
        args += exts
    if q.after is not None:
        where.append("%smtime >= ?" % prefix)
        args.append(q.after)
    if q.before is not None:
        where.append("%smtime < ?" % prefix)
        args.append(q.before)
    if q.min_size is not None:
        where.append("%ssize >= ?" % prefix)
        args.append(q.min_size)
    if q.max_size is not None:
        where.append("%ssize <= ?" % prefix)
        args.append(q.max_size)
    return where, args


def search(query, limit: int = 8) -> list[dict]:
    """Search the indexed content. query: the typed text (filter tokens
    allowed) or a query.Query. Returns [{path, name, kind, snippet,
    marked, mtime, size}]: snippet is plain text, marked has the matches
    between query.MARK_OPEN and query.MARK_CLOSE. With filters and no
    words: the most recently changed matching files."""
    q = query if isinstance(query, Q.Query) else Q.parse_query(query or "")
    if not DB.exists() or not (q.words() or q.has_filters()):
        return []
    try:
        db = sqlite3.connect("file:%s?mode=ro" % DB, uri=True, timeout=5)
    except sqlite3.Error:
        return []
    rows = []
    try:
        version = db.execute("PRAGMA user_version").fetchone()[0]
        terms = _fts_terms(q.words())
        if q.words() and not terms:
            cur = []                              # only quotes typed: nothing to look for
        elif version < SCHEMA:
            # not converted yet (the first run after an update does it)
            if terms and not q.has_filters():
                cur = db.execute(
                    "SELECT path, name, kind, snippet(docs, 3, char(2), char(3), '…', 8), 0, 0 "
                    "FROM docs WHERE docs MATCH ? ORDER BY rank LIMIT ?", (terms, limit))
            else:
                cur = []
        else:
            where, args = _filter_sql(q)
            if where is None:
                cur = []
            elif terms:
                sql = ("SELECT f.path, f.name, f.kind, "
                       "snippet(docs, 1, char(2), char(3), '…', 10), f.mtime, f.size "
                       "FROM docs JOIN files f ON f.id = docs.rowid WHERE docs MATCH ?")
                sql += "".join(" AND " + w for w in where) + " ORDER BY rank LIMIT ?"
                cur = db.execute(sql, [terms] + args + [limit])
            else:
                sql = "SELECT f.path, f.name, f.kind, '', f.mtime, f.size FROM files f"
                if where:
                    sql += " WHERE " + " AND ".join(where)
                sql += " ORDER BY f.mtime DESC LIMIT ?"
                cur = db.execute(sql, args + [limit])
        for path, name, kind, snip, mtime, size in cur:
            marked = (snip or "").strip().replace("\n", " ")
            rows.append({"path": path, "name": name, "kind": kind,
                         "snippet": Q.strip_marks(marked), "marked": marked,
                         "mtime": mtime, "size": size})
    except sqlite3.Error:
        pass
    db.close()
    return rows
