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
use; a database that cannot be read is rebuilt from scratch. The side table
`pages` (5.0, same schema number: older code simply ignores it) keeps, for
each PDF, where its pages begin in the stored text, so a result can say
"page 3" without reading the PDF again.

First build (no index yet, or `zeta-index --full`): the files are read in
the order a person would expect to find them, Documents, Desktop and
Downloads first, then the other folders, images (OCR, slow) last; changes
are committed every couple of seconds so a search already finds what has
been read, and the progress goes to ~/.cache/zeta/index-state.json
(search/progress.py) for the search panel. status() tells other programs
whether the index exists and whether it is still being built.

Privacy: ~/.cache/zeta is made 0700 and index.db 0600 (it holds the text of
the user's documents). Only the user's own folders are walked; caches,
temporary folders, hidden folders, .git, node_modules, other users' homes
and system folders are never indexed, and neither is anything listed in
/etc/zeta/protected-paths (the data folders of a NAS or media server: not
walked, not watched). The user can exclude more folders in
~/.config/zeta/search-exclude (one path per line, ~ allowed, # comments) or
by putting an empty file named .noindex inside a folder.

The index is incremental (a file is re-read only if it changed). Runs come
from the first login of a user (zeta-index-first.service, only while there
is no index), from the hourly user timer (zeta-index.service) and, on AC
power, from the watcher (search/watcher.py) that re-reads only the paths
that changed. OCR is capped per run so it does not use too much CPU. If a
tool is missing, that file type is skipped, without ever blocking indexing.
"""
from __future__ import annotations

import bisect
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

from . import progress
from . import query as Q

HOME = Path(os.path.expanduser("~"))
CACHE = HOME / ".cache" / "zeta"
DB = CACHE / "index.db"
LOCK = CACHE / "index.lock"
STATE = CACHE / "index-state.json"          # progress of the first build (progress.py)
from system import protected as _prot  # noqa: E402
PROTECTED_LIST = _prot.LIST             # tests point it at a temporary list
EXCLUDE_FILE = Path(os.environ.get("XDG_CONFIG_HOME") or HOME / ".config") / "zeta" / "search-exclude"
NOINDEX = ".noindex"
SCHEMA = 2

# XDG user folders to index (content): the real names are those in
# ~/.config/user-dirs.dirs, which change with the system language
_XDG_KEYS = ("XDG_DOCUMENTS_DIR", "XDG_DESKTOP_DIR", "XDG_DOWNLOAD_DIR",
             "XDG_PICTURES_DIR", "XDG_TEMPLATES_DIR", "XDG_PUBLICSHARE_DIR")


def _xdg_dirs_by_key() -> dict:
    """{XDG key: folder} of the user folders declared in user-dirs.dirs
    (xdg-user-dirs format: XDG_DOCUMENTS_DIR="$HOME/<localized name>")."""
    config = Path(os.environ.get("XDG_CONFIG_HOME") or HOME / ".config")
    out = {}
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
                    out[key] = Path(value)
    except OSError:
        pass
    return out


def _xdg_user_dirs() -> list:
    """The user folders declared in user-dirs.dirs, in the order of the file."""
    return list(_xdg_dirs_by_key().values())


# folders to index (content): user data only: the XDG ones, then the default
# English names and the localized ones from i18n-data/indexer.json (if they
# exist; duplicates are skipped in roots())
ROOTS = [d for d in _xdg_user_dirs() if d != HOME]
ROOTS += [HOME / d for d in ("Documents", "Desktop", "Downloads", "Pictures",
                             "Templates", "Public",
                             *load("indexer")["user_folders"])]
# also index the top-level files in the home directory
ROOTS.append(HOME)

# read first, in this order: Documents, Desktop, Downloads (the folder of
# user-dirs.dirs, the English name and the localized one of each)
_FIRST = (("XDG_DOCUMENTS_DIR", "Documents"), ("XDG_DESKTOP_DIR", "Desktop"),
          ("XDG_DOWNLOAD_DIR", "Downloads"))
_FIRST_LOCAL = list(load("indexer").get("first_folders", ()))
FIRST_ROOTS = []
for _i, (_key, _name) in enumerate(_FIRST):
    _group = [_xdg_dirs_by_key().get(_key), HOME / _name,
              HOME / _FIRST_LOCAL[_i] if _i < len(_FIRST_LOCAL) else None]
    FIRST_ROOTS.append([d for d in _group if d is not None and d != HOME])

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
COMMIT_CHARS = 4 * 1000 * 1000            # text per transaction (it stays in SQLite's memory)
FIRST_COMMIT_EVERY = 50                   # first build: what was read is searchable at once
FIRST_COMMIT_SECONDS = 2.0
PAGE_BACKFILL = 200                       # PDFs of an older index given their pages, per run

_CONTROL = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


# ------------------------------------------------------------------ scope
def protected_paths(listing: str | None = None) -> list:
    """The real paths listed in /etc/zeta/protected-paths (one absolute
    path per line, # comments): data folders that nothing of ZETA RAYS may
    walk, watch or write. Empty when the list does not exist."""
    return _prot.roots(listing or PROTECTED_LIST)


def load_exclusions(text: str | None = None, home: str | None = None, real: bool = True) -> list:
    """Absolute folders listed in the user's exclusion file (or in text),
    as real paths (the indexed folders are real paths too). Read from the
    file, the list also holds the protected paths of the computer: they
    are excluded exactly like the user's own."""
    home = home or str(HOME)
    protected = []
    if text is None:
        protected = protected_paths()
        try:
            text = EXCLUDE_FILE.read_text(encoding="utf-8", errors="replace")
        except OSError:
            text = ""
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
    return out + [p for p in protected if p not in out]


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


def ordered_roots() -> list:
    """roots() in the order they are read: Documents, Desktop, Downloads,
    then the others as they come (the top of the home last)."""
    rank = {}
    for i, group in enumerate(FIRST_ROOTS):
        for folder in group:
            rank.setdefault(os.path.realpath(folder), i)
    return sorted(roots(), key=lambda r: rank.get(r[0], len(FIRST_ROOTS)))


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


# 5.0, not a new schema: where the pages of a PDF begin in files.content
# (character offsets of the form feeds, comma separated; '' = none known).
# Created on the next indexing run of an existing index; a reader that does
# not find it just has no page numbers.
_PAGES_TABLE = (
    "CREATE TABLE IF NOT EXISTS pages (id INTEGER PRIMARY KEY, breaks TEXT NOT NULL DEFAULT '')",
    "CREATE TRIGGER IF NOT EXISTS files_pd AFTER DELETE ON files BEGIN "
    "DELETE FROM pages WHERE id = old.id; END",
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


def _writer_db() -> sqlite3.Connection:
    """The index opened for an indexing run: current schema, the pages
    table, and enough page cache that a batch of documents does not spill
    to the file before its commit (a spill locks out every search)."""
    db = _connect()
    try:
        db.execute("PRAGMA cache_size = -16000")
        _run(db, _PAGES_TABLE)
        db.commit()
    except sqlite3.Error:
        db.close()
        raise
    return db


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


def page_breaks(text: str) -> list:
    """Where the pages of a PDF begin in its text (pdftotext ends every
    page with a form feed): the offsets of the form feeds inside the part
    that is stored. _clean() turns each of them into one space, so the
    offsets stay valid in files.content."""
    out, at = [], (text or "").find("\f")
    while 0 <= at < MAX_CONTENT_CHARS:
        out.append(at)
        at = text.find("\f", at + 1)
    return out


def page_of(offset: int, breaks) -> int:
    """The page (from 1) of the character at offset, given the offsets
    where the pages end."""
    return bisect.bisect_right(list(breaks), offset) + 1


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

    def __init__(self, db, quick: bool = False):
        self.db = db
        self.pending = 0
        self.chars = 0
        self.last = time.monotonic()
        # quick (a first build): small batches, so a search during the
        # build already finds the files read a moment ago
        self.every = FIRST_COMMIT_EVERY if quick else COMMIT_EVERY
        self.seconds = FIRST_COMMIT_SECONDS if quick else COMMIT_SECONDS

    def upsert(self, fid, path, st, content, pages=None):
        """pages: the page offsets of a PDF (page_breaks), None for the
        other files."""
        name = os.path.basename(path)
        text = _clean(content)
        row = (name, Q.kind_of(path), Q.extension(path), st.st_mtime, st.st_size, text)
        if fid is None:
            fid = self.db.execute("INSERT INTO files (name, kind, ext, mtime, size, content, path) "
                                  "VALUES (?,?,?,?,?,?,?)", row + (path,)).lastrowid
        else:
            self.db.execute("UPDATE files SET name=?, kind=?, ext=?, mtime=?, size=?, content=? "
                            "WHERE id=?", row + (fid,))
        if pages is not None:
            self.set_pages(fid, pages, tick=False)
        self._tick(len(text))

    def set_pages(self, fid, pages, tick: bool = True):
        self.db.execute("INSERT OR REPLACE INTO pages (id, breaks) VALUES (?, ?)",
                        (fid, ",".join(str(int(p)) for p in pages)))
        if tick:
            self._tick()

    def remove(self, fid):
        self.db.execute("DELETE FROM files WHERE id = ?", (fid,))
        self._tick()

    def _tick(self, chars: int = 0):
        self.pending += 1
        self.chars += chars
        if (self.pending >= self.every or self.chars >= COMMIT_CHARS
                or time.monotonic() - self.last > self.seconds):
            self.commit()

    def commit(self):
        self.db.commit()
        self.pending = 0
        self.chars = 0
        self.last = time.monotonic()


def _unchanged(known_row, st) -> bool:
    """known_row: (id, mtime, size) of the file in the index, or None."""
    return bool(known_row) and abs(known_row[1] - st.st_mtime) < 1 and known_row[2] == st.st_size


def _index_one(writer, known_row, path, st, ocr_left) -> str:
    """'added', 'updated', 'same' or 'later' (OCR budget spent)."""
    if _unchanged(known_row, st):
        return "same"
    ext = os.path.splitext(path)[1].lower()
    try:
        content = _extract_text(Path(path), ext, st.st_size, ocr_left)
    except OcrBudgetSpent:
        return "later"
    try:
        writer.upsert(known_row[0] if known_row else None, path, st, content,
                      page_breaks(content) if ext in PDF_EXT else None)
    except (sqlite3.IntegrityError, UnicodeError, ValueError) as e:
        # one odd file must not stop indexing of all the others
        print("index: skipping %r: %s" % (path, e), file=sys.stderr)
        return "same"
    return "updated" if known_row else "added"


def _ocr_budget() -> int:
    return OCR_BUDGET_AC if on_ac_power() else OCR_BUDGET


def work_order(files) -> list:
    """The order in which changed files are read. files: (path, root rank,
    size) as the walk found them, the rank being the place of the file's
    folder in ordered_roots(). Documents come first, folder by folder
    (Documents, Desktop, Downloads, the others), images last: they need
    OCR, the slow part, and a person looks for words in documents first.
    Inside a folder the order of the walk is kept."""
    def is_image(path):
        return os.path.splitext(path)[1].lower() in IMG_EXT
    return sorted(files, key=lambda f: (is_image(f[0]), f[1]))


def planned_total(files, ocr_budget: int, ocr: bool) -> int:
    """How many of the files in work_order() this run will really read:
    all of them, less the images that wait for a later run because the OCR
    allowance of this one is spent."""
    if not ocr:
        return len(files)
    images = sum(1 for path, _rank, size in files
                 if os.path.splitext(path)[1].lower() in IMG_EXT and size <= MAX_IMG_BYTES)
    return len(files) - max(0, images - max(0, ocr_budget))


def _backfill_pages(db, writer, known, present, ocr_left) -> int:
    """PDFs indexed before 5.0 have no page offsets: a few per run are
    read again (on AC power only) so their results can show the page. The
    text in the index is replaced only by text that was really read."""
    if not _have("pdftotext") or not on_ac_power():
        return 0
    rows = db.execute("SELECT f.id, f.path FROM files f WHERE f.ext = 'pdf' AND NOT EXISTS "
                      "(SELECT 1 FROM pages p WHERE p.id = f.id) LIMIT ?", (PAGE_BACKFILL,)).fetchall()
    done = 0
    for fid, path in rows:
        if path not in present:
            continue
        try:
            st = os.stat(path)
        except OSError:
            continue
        text = _extract_text(Path(path), ".pdf", st.st_size, ocr_left)
        if text.strip() and _unchanged(known.get(path), st):
            writer.upsert(fid, path, st, text, page_breaks(text))
        else:
            writer.set_pages(fid, [])             # nothing to read: do not try again
        done += 1
    return done


def reindex(full: bool = False, report: dict = None) -> dict:
    """One pass over every indexed folder: new and changed files are read,
    vanished ones removed. The first pass of a user (no index yet, a full
    rebuild, or a first build that was interrupted) also reports its
    progress in the state file and commits in small batches.
    report, when given, receives "pending": True when work was left for a
    later pass (images over the OCR allowance, PDFs still to read again)."""
    if full:
        _drop_database()
    first = not DB.exists() or progress.unfinished(progress.read(str(STATE)))
    db = _writer_db()
    writer = _Writer(db, quick=first)
    known = {r[1]: (r[0], r[2], r[3]) for r in db.execute("SELECT id, path, mtime, size FROM files")}
    exclusions = load_exclusions()
    ocr_left = [_ocr_budget()]
    stats = {"added": 0, "updated": 0, "removed": 0}
    present = set()
    changed = []
    pending = False
    for rank, (root, top_only) in enumerate(ordered_roots()):
        for path, st in _walk(root, top_only, exclusions):
            present.add(path)
            if not _unchanged(known.get(path), st):
                changed.append((path, rank, st.st_size))
    changed = work_order(changed)
    tracker = None
    if first:
        tracker = progress.Tracker(planned_total(changed, ocr_left[0], _have("tesseract")),
                                   str(STATE))
    for path, _rank, _size in changed:
        try:
            st = os.stat(path)                    # the walk may be minutes old by now
        except OSError:
            present.discard(path)
            continue
        result = _index_one(writer, known.get(path), path, st, ocr_left)
        if result in stats:
            stats[result] += 1
        elif result == "later":
            pending = True
        if tracker is not None and result != "later":
            tracker.advance()
    # remove files that disappeared (or are now excluded): by rowid
    for path, row in known.items():
        if path not in present:
            writer.remove(row[0])
            stats["removed"] += 1
    if not first and _backfill_pages(db, writer, known, present, ocr_left) >= PAGE_BACKFILL:
        pending = True                            # more old PDFs wait for the next pass
    writer.commit()
    db.close()
    if tracker is not None:
        tracker.finish()
    if report is not None:
        report["pending"] = pending or first
    return stats


def status() -> dict:
    """What other programs may ask about the index without opening it:
    {"exists": there is an index, "building": its first build is running
    right now, "done"/"total": files read so far and files to read (0 when
    no first build ever ran)}."""
    state = progress.read(str(STATE))
    done, total = progress.counts(state) or (0, 0)
    return {"exists": DB.exists(), "building": progress.building(state),
            "done": done, "total": total}


def reindex_paths(paths) -> dict:
    """Only the given paths (from the watcher): files are read again if
    they changed, folders (new or moved in) are walked, paths that no
    longer exist are removed with everything that was under them."""
    db = _writer_db()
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


def _snippet_page(db, fid, raw_snippet):
    """The page of a PDF where the snippet is, from the stored offsets;
    None when they are not known. The snippet is a verbatim piece of the
    stored text: it is located there (in SQLite, the text does not come
    out) and the first highlighted word decides the page."""
    row = db.execute("SELECT breaks FROM pages WHERE id = ?", (fid,)).fetchone()
    if not row or not row[0]:
        return None
    piece = next((p for p in (raw_snippet or "").split("…") if Q.MARK_OPEN in p), "")
    plain = Q.strip_marks(piece)
    if not plain.strip():
        return None
    at = db.execute("SELECT instr(content, ?) FROM files WHERE id = ?", (plain, fid)).fetchone()
    if not at or not at[0]:
        return None
    offset = at[0] - 1 + piece.index(Q.MARK_OPEN)
    return page_of(offset, [int(b) for b in row[0].split(",")])


def search(query, limit: int = 8) -> list[dict]:
    """Search the indexed content. query: the typed text (filter tokens
    allowed) or a query.Query. Returns [{path, name, kind, snippet,
    marked, mtime, size, page}]: snippet is plain text, marked has the
    matches between query.MARK_OPEN and query.MARK_CLOSE, page is the page
    of a PDF where the snippet is (None when unknown and for the other
    files). With filters and no words: the most recently changed matching
    files."""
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
                    "SELECT path, name, kind, snippet(docs, 3, char(2), char(3), '…', 8), 0, 0, 0 "
                    "FROM docs WHERE docs MATCH ? ORDER BY rank LIMIT ?", (terms, limit))
            else:
                cur = []
        else:
            where, args = _filter_sql(q)
            if where is None:
                cur = []
            elif terms:
                sql = ("SELECT f.path, f.name, f.kind, "
                       "snippet(docs, 1, char(2), char(3), '…', 10), f.mtime, f.size, f.id "
                       "FROM docs JOIN files f ON f.id = docs.rowid WHERE docs MATCH ?")
                sql += "".join(" AND " + w for w in where) + " ORDER BY rank LIMIT ?"
                cur = db.execute(sql, [terms] + args + [limit])
            else:
                sql = "SELECT f.path, f.name, f.kind, '', f.mtime, f.size, f.id FROM files f"
                if where:
                    sql += " WHERE " + " AND ".join(where)
                sql += " ORDER BY f.mtime DESC LIMIT ?"
                cur = db.execute(sql, args + [limit])
        found = list(cur)
        for path, name, kind, snip, mtime, size, fid in found:
            marked = (snip or "").strip().replace("\n", " ")
            page = None
            if fid and snip and path.lower().endswith(".pdf"):
                try:
                    page = _snippet_page(db, fid, snip)
                except (sqlite3.Error, ValueError):
                    page = None                   # an index without the pages table yet
            rows.append({"path": path, "name": name, "kind": kind,
                         "snippet": Q.strip_marks(marked), "marked": marked,
                         "mtime": mtime, "size": size, "page": page})
    except sqlite3.Error:
        pass
    db.close()
    return rows
