# SPDX-License-Identifier: GPL-3.0-or-later
"""Tidying a folder (5.0): «tidy up my Downloads».

ZETA never moves anything on the first request. It builds a PLAN, says it
(how many files go where, a few names as examples, what it leaves alone),
keeps it for PLAN_WINDOW seconds and carries it out only when the user
answers «yes» (agent/cap_tidy.py). Three kinds of plan:

  "all"         the files at the top of the folder go into subfolders by
                kind (documents, pictures, videos, music, archives,
                installers), named in the user's language (an existing
                subfolder with the name of any language is used again);
                photos go into a subfolder per month (YYYY-MM, from the
                camera's date when the photo has one, else the file's date);
                duplicates go to the Trash
  "duplicates"  only the duplicates (same size and same SHA-256): the copy
                goes to the Trash, the original stays (the name without
                a copy mark such as «(1)» or «- copy», else the oldest)
  "photos"      the photos (only those older than OLD_DAYS for «the old
                photos») go into the Pictures folder, one subfolder per month
  "content"     as "all", and the documents go one step further, into a
                subfolder of their topic (bills, bank, health...), read from
                their text (the content index's copy, else their first
                pages) with the topic words of tidy.json; photos taken near a
                city get its name after the month («2024-08 Paris»), from
                their GPS position and the cities of the time zone database
                (offline). A document whose topic is unclear is not guessed.

suggest_name() proposes a name for one file from its content: the topic,
the title line and the date of a document's first page, or the date, the
caption and the place of a photo. Nothing is renamed here.

Never touched: subfolders and what is in them, hidden files, symbolic links,
partial downloads (.part, .crdownload... and the finished-looking name next
to them), files changed in the last RECENT_SECONDS, files open in an app
(/proc/*/fd of the user's processes, LibreOffice's lock files), files a
launcher or the Dock points to (an AppImage in the menu), paths listed in
/etc/zeta/protected-paths, anything outside the home folder. Nothing is
ever deleted: duplicates go to the Trash through the caller's trash function
(`gio trash`). A name already taken gets « (2)», « (3)»...; an identical
file already there makes the new one a duplicate.

Running a plan checks every file again (still there, same size and date,
not open now) and writes a RECORD (~/.local/share/zeta/tidy/<id>.json,
private) of where each file went and what went to the Trash: the journal
entry's Undo reads it and puts everything back, with the checks of move_item's
undo (agent/cap_undo.py), item by item.

Pure where possible: the world (/proc, the clock, the Trash) is passed in.
Words: i18n-data/tidy.json.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import sqlite3
import time
import uuid
from datetime import datetime

from i18n import ntr, tr
from i18n_data import load

from .agent.state import fold

_D = load("tidy")
KINDS = ("documents", "images", "videos", "music", "archives", "installers")
EXTENSIONS = {ext: kind for kind, exts in _D["extensions"].items() for ext in exts}
PHOTO_EXTENSIONS = frozenset(_D["photo_extensions"])
PARTIAL_EXTENSIONS = frozenset(_D["partial_extensions"])
_COPY_MARK = re.compile(_D["copy_mark"])
_TAR = re.compile(r"(\.tar\.(?:gz|bz2|xz|zst|lz|lzma|z))$", re.I)
TOPICS = {k: dict(v, words=re.compile(v["words"])) for k, v in _D["topics"].items()}

HOME = os.path.expanduser("~")
_CACHE = os.environ.get("XDG_CACHE_HOME") or os.path.join(HOME, ".cache")
_DATA = os.environ.get("XDG_DATA_HOME") or os.path.join(HOME, ".local", "share")
PLAN_FILE = os.path.join(_CACHE, "zeta", "tidy-plan.json")
RECORD_DIR = os.path.join(_DATA, "zeta", "tidy")
from system import protected as _prot  # noqa: E402
PROTECTED_LIST = _prot.LIST             # tests point it at a temporary list
PROC = "/proc"
MOUNTINFO = "/proc/self/mountinfo"
# network and FUSE file systems: tidy never moves or trashes files on them
REMOTE_FS = frozenset(("nfs", "nfs4", "cifs", "smb3", "smbfs", "sshfs", "davfs", "9p", "afs",
                       "ceph", "glusterfs", "ncpfs", "fuse"))

PLAN_WINDOW = 300            # seconds a plan waits for «yes»
RECENT_SECONDS = 120         # a file changed this recently may still be written
OLD_DAYS = 30                # «the old photos»: not taken in the last month
MAX_FILES = 2000             # moves in one plan; the rest next time
HASH_BUDGET = 2 << 30        # bytes read at most to compare duplicates
KEEP_RECORDS = 20            # undo records kept
EXAMPLES = 3

# «by content»
TOPIC_CHARS = 6000           # of a document's text, what its topic is read from
TOPIC_MIN_SCORE = 2          # fewer topic words than this: the topic is not guessed
TOPIC_WORD_CAP = 5           # one word said fifty times is still one topic hint
TITLE_WEIGHT = 3             # a topic word in the file's name counts this much
READ_FILES = 40              # documents read from disk per plan (not in the content index)
READ_BYTES = 20 << 20        # a larger document is not read for its topic
READ_PAGES = 2               # of a PDF that is not in the content index
ZONE_TAB = "/usr/share/zoneinfo/zone1970.tab"
PLACE_KM = 60                # a photo this close to a city is "in" that city
NAME_WORDS = 6               # words of a title or caption kept in a suggested name
NAME_CHARS = 80


# ================================================================ names and kinds
def split_name(name: str) -> tuple[str, str]:
    """(base, extension) with «.tar.gz» kept whole."""
    m = _TAR.search(name)
    if m and m.start() > 0:
        return name[:m.start()], m.group(1)
    base, ext = os.path.splitext(name)
    return base, ext


def extension(name: str) -> str:
    return os.path.splitext(name)[1][1:].lower()


def kind_of(name: str) -> str | None:
    return EXTENSIONS.get(extension(name))


def is_photo(name: str) -> bool:
    return extension(name) in PHOTO_EXTENSIONS


def unique_name(folder: str, name: str, taken=()) -> str:
    """The path for `name` in `folder`: «name (2).ext», «name (3).ext»...
    when the name is already there (on disk or in `taken`)."""
    base, ext = split_name(name)
    dest, n = os.path.join(folder, name), 2
    while os.path.lexists(dest) or dest in taken:
        dest = os.path.join(folder, "%s (%d)%s" % (base, n, ext))
        n += 1
    return dest


def is_copy_name(name: str) -> bool:
    return bool(_COPY_MARK.search(split_name(name)[0]))


def _named_folder(folder: str, names: dict, lang: str, subdirs) -> str:
    """The subfolder of `folder` with one of these names: an existing one in
    any language (any case), else a new one in the user's language."""
    known = {n.lower() for n in names.values()}
    for d in sorted(subdirs):
        if d.lower() in known:
            return os.path.join(folder, d)
    return os.path.join(folder, names.get(lang) or names["en"])


def kind_folder(folder: str, kind: str, lang: str, subdirs) -> str:
    return _named_folder(folder, _D["folders"][kind], lang, subdirs)


def topic_folder(folder: str, topic: str, lang: str, subdirs) -> str:
    return _named_folder(folder, TOPICS[topic]["names"], lang, subdirs)


# ================================================================ topics and places
def topic_of(text: str, name: str = "") -> str | None:
    """The topic of a document (a key of TOPICS) from its text and its file
    name, or None when no topic is clearly ahead of the others."""
    body = fold((text or "")[:TOPIC_CHARS])
    title = fold(split_name(name)[0].replace("_", " ").replace("-", " "))
    scores = []
    for key, t in TOPICS.items():
        score = min(len(t["words"].findall(body)), TOPIC_WORD_CAP) + TITLE_WEIGHT * len(t["words"].findall(title))
        if score:
            scores.append((score, key))
    scores.sort(reverse=True)
    if not scores or scores[0][0] < TOPIC_MIN_SCORE:
        return None
    if len(scores) > 1 and scores[1][0] == scores[0][0]:
        return None                              # a tie: better left where it is
    return scores[0][1]


def _tab_degrees(text: str, degree_digits: int) -> float | None:
    """«+4154» -> 41.9, «+012229» -> 12.37 (zone1970.tab: ±DDMM[SS], ±DDDMM[SS])."""
    sign, digits = text[0], text[1:]
    if sign not in "+-" or not digits.isdigit() or len(digits) not in (degree_digits + 2, degree_digits + 4):
        return None
    d, m = int(digits[:degree_digits]), int(digits[degree_digits:degree_digits + 2])
    s = int(digits[degree_digits + 2:] or 0)
    value = d + m / 60 + s / 3600
    return -value if sign == "-" else value


def parse_zone_tab(text: str) -> list[tuple[str, float, float]]:
    """[(city, latitude, longitude)] of the time zone database's main cities
    («Europe/Rome» -> «Rome», «America/Argentina/Buenos_Aires» -> «Buenos Aires»)."""
    out = []
    for line in (text or "").splitlines():
        parts = line.split("\t")
        if len(parts) < 3 or line.startswith("#"):
            continue
        m = re.fullmatch(r"([+-]\d+)([+-]\d+)", parts[1])
        if not m:
            continue
        lat, lon = _tab_degrees(m.group(1), 2), _tab_degrees(m.group(2), 3)
        if lat is not None and lon is not None:
            out.append((parts[2].rsplit("/", 1)[-1].replace("_", " "), lat, lon))
    return out


def zone_cities(path: str | None = None) -> list[tuple[str, float, float]]:
    try:
        with open(path or ZONE_TAB, encoding="utf-8") as f:
            return parse_zone_tab(f.read())
    except OSError:
        return []


def distance_km(lat1, lon1, lat2, lon2) -> float:
    """Great-circle distance (haversine, the Earth as a sphere of 6371 km)."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 2 * 6371 * math.asin(min(1.0, math.sqrt(a)))


def nearest_city(lat, lon, cities, within: float = PLACE_KM) -> str | None:
    best = None
    for name, clat, clon in cities:
        d = distance_km(lat, lon, clat, clon)
        if d <= within and (best is None or d < best[0]):
            best = (d, name)
    return best[1] if best else None


class PhotoPlace:
    """The city a photo was taken in, from its GPS position (photos.read_exif),
    or None: no position, no city near it, or the city of `home` (the saved
    town, places.json: photos taken at home need no place in their folder)."""

    def __init__(self, cities, home=None, read=None):
        self.cities = cities
        self.home = nearest_city(home[0], home[1], cities) if home and cities else None
        if read is None:
            from system.photos import read_exif as read
        self.read = read

    def __call__(self, path: str) -> str | None:
        info = self.read(path) if self.cities else {}
        lat, lon = (info or {}).get("lat"), (info or {}).get("lon")
        if lat is None or lon is None:
            return None
        city = nearest_city(lat, lon, self.cities)
        return city if city != self.home else None


class DocumentText:
    """The text of a document for its topic: the content index's copy when
    it is up to date (nothing read again), else its first pages
    (intelligence/reading.py), at most READ_FILES files per plan."""

    def __init__(self, index_db: str | None = None, budget: int = READ_FILES, read=None):
        self.budget = budget
        self.read = read or self._read_file
        self.db = None
        if index_db is None:
            from search.indexer import DB as index_db
        try:
            if os.path.exists(str(index_db)):
                self.db = sqlite3.connect("file:%s?mode=ro" % index_db, uri=True, timeout=5)
        except sqlite3.Error:
            self.db = None

    @staticmethod
    def _read_file(path: str) -> str:
        from . import reading
        try:
            return reading.file_text(path, pages=READ_PAGES).text
        except reading.ReadError:
            return ""

    def _indexed(self, path: str, mtime: float) -> str | None:
        if self.db is None:
            return None
        try:
            row = self.db.execute("SELECT content, mtime FROM files WHERE path = ?", (path,)).fetchone()
        except sqlite3.Error:
            return None
        if row and abs((row[1] or 0) - mtime) < 1.0:
            return (row[0] or "")[:TOPIC_CHARS]
        return None

    def __call__(self, path: str, mtime: float, size: int = 0) -> str:
        text = self._indexed(path, mtime)
        if text is not None:
            return text
        if self.budget <= 0 or size > READ_BYTES:
            return ""
        self.budget -= 1
        return (self.read(path) or "")[:TOPIC_CHARS]

    def close(self):
        if self.db is not None:
            self.db.close()
            self.db = None


# ================================================================ a name from the content
_DATE_ISO = re.compile(r"\b((?:19|20)\d\d)-(\d\d)-(\d\d)\b")
_DATE_DMY = re.compile(r"\b(\d{1,2})[/.-](\d{1,2})[/.-]((?:19|20)\d\d)\b")
_NOT_IN_NAME = re.compile(r"[\x00-\x1f\x7f/\\:*?\"<>|]+")


def text_date(text: str, now: float | None = None) -> str | None:
    """The first date written in a text as «YYYY-MM-DD»: 2024-03-15,
    15/03/2024, 15.3.2024, and 03/15/2024 when only the second number can
    be the day. Never a date in the future."""
    limit = datetime.fromtimestamp(time.time() if now is None else now)
    found = []
    for m in _DATE_ISO.finditer(text or ""):
        found.append((m.start(), int(m.group(1)), int(m.group(2)), int(m.group(3))))
    for m in _DATE_DMY.finditer(text or ""):
        d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if mo > 12 >= d:
            d, mo = mo, d                         # 03/15/2024
        found.append((m.start(), y, mo, d))
    for _at, y, mo, d in sorted(found):
        try:
            when = datetime(y, mo, d)
        except ValueError:
            continue
        if when <= limit:
            return when.strftime("%Y-%m-%d")
    return None


def title_line(text: str) -> str:
    """The first line of a text that reads as a title: some letters, mostly
    words, not too long; its first NAME_WORDS words."""
    for line in (text or "").splitlines()[:40]:
        line = " ".join(line.split())
        letters = sum(c.isalpha() for c in line)
        if letters < 3 or len(line) > 90 or letters < 0.6 * len(line.replace(" ", "")):
            continue
        if line.isupper():
            line = line.capitalize()             # «INVOICE NO. 12» -> «Invoice no. 12»
        return " ".join(line.split()[:NAME_WORDS])
    return ""


def clean_name(text: str) -> str:
    """Words usable in a file name: no slashes, quotes or control characters,
    no dot or space at the ends, at most NAME_CHARS characters."""
    t = " ".join(_NOT_IN_NAME.sub(" ", text or "").split()).strip(" .")
    if len(t) > NAME_CHARS:
        t = t[:NAME_CHARS].rsplit(" ", 1)[0].strip(" .")
    return t[:1].upper() + t[1:]


def _join_name(parts, ext: str) -> str | None:
    words = []
    for p in parts:
        p = clean_name(p)
        if p and fold(p) not in fold(" ".join(words)):
            words.append(p)
    name = clean_name(" ".join(words))
    return name + ext if name else None


def document_name(text: str, ext: str, lang: str, now: float | None = None) -> str | None:
    """«Invoice Acme power 2024-03-15.pdf»: the topic's label, the title
    line and the date of a document's first page; None when its text says
    nothing usable."""
    topic = topic_of(text)
    title, date = title_line(text), text_date(text, now)
    if not (title or date):
        return None
    label = ""
    if topic:
        names = TOPICS[topic]["label"]
        label = names.get(lang) or names["en"]
        if fold(label) in fold(title):
            label = ""                           # «Invoice n. 12» already says it
    return _join_name([label, title, date or ""], ext)


def photo_name(caption: str, taken: str, place: str, ext: str) -> str | None:
    """«2024-08-15 Paris a dog running on the beach.jpg»: the day it was
    taken, the city and the first words of the caption the vision model
    wrote; None without a caption and a place."""
    words = " ".join((caption or "").strip(" .").split()[:NAME_WORDS + 2])
    if not (words or place):
        return None
    return _join_name([taken or "", place or "", words], ext)


def is_partial(name: str, names) -> bool:
    """A download not finished: its own extension, or the empty name a
    browser makes next to «name.part» / «name.crdownload»."""
    low = name.lower()
    if extension(low) in PARTIAL_EXTENSIONS or low.endswith((".!ut", ".!qb")):
        return True
    return any((name + "." + p) in names for p in PARTIAL_EXTENSIONS)


def lock_open(name: str, names) -> bool:
    """LibreOffice keeps «.~lock.NAME#» next to a document it has open."""
    return (".~lock.%s#" % name) in names


# ================================================================ dates
def exif_date(path: str) -> tuple[int, int] | None:
    """(year, month) the photo was taken, as Photos reads it (system/photos.py):
    DateTimeOriginal, else DateTimeDigitized, else DateTime, the first that
    is a real date and not in the future; None when there is none."""
    from system import photos
    taken = photos.parse_exif_date(photos.read_exif(path).get("taken", ""))
    if taken is None:
        return None
    when = datetime.fromtimestamp(taken)
    return when.year, when.month


def photo_month(path: str, mtime: float) -> tuple[str, float]:
    """("YYYY-MM", when it was taken as epoch seconds): the camera's date,
    else the file's."""
    d = exif_date(path) if extension(path) in ("jpg", "jpeg") else None
    if d:
        when = datetime(d[0], d[1], 1).timestamp()
        return "%04d-%02d" % d, when
    return datetime.fromtimestamp(mtime).strftime("%Y-%m"), mtime


# ================================================================ the world
def open_paths(proc: str | None = None, uid: int | None = None) -> set:
    """Real paths of the files the user's processes have open now."""
    proc = proc or PROC
    uid = os.getuid() if uid is None else uid
    out = set()
    try:
        pids = [p for p in os.listdir(proc) if p.isdigit()]
    except OSError:
        return out
    for pid in pids:
        base = os.path.join(proc, pid)
        try:
            if os.stat(base).st_uid != uid:
                continue
            fds = os.listdir(os.path.join(base, "fd"))
        except OSError:
            continue
        for fd in fds:
            try:
                target = os.readlink(os.path.join(base, "fd", fd))
            except OSError:
                continue
            if target.startswith("/"):
                out.add(target[:-len(" (deleted)")] if target.endswith(" (deleted)") else target)
    return out


def reference_text(home: str = HOME, limit: int = 4 << 20) -> str:
    """The launchers (menu entries, autostart, Desktop) and the Dock: a file
    they point to (an AppImage added to the menu) must not move."""
    files = []
    for top, depth in ((os.path.join(home, ".local", "share", "applications"), 3),
                       (os.path.join(home, ".config", "autostart"), 0)):
        for dirpath, dirs, names in os.walk(top):
            if dirpath[len(top):].count(os.sep) >= depth:
                dirs[:] = []
            files += [os.path.join(dirpath, n) for n in names if n.endswith(".desktop")]
    for d in _xdg_desktops(home):
        try:
            files += [os.path.join(d, n) for n in os.listdir(d) if n.endswith(".desktop")]
        except OSError:
            pass
    files.append(os.path.join(home, ".config", "zeta", "dock.json"))
    chunks, size = [], 0
    for p in files:
        try:
            with open(p, encoding="utf-8", errors="replace") as f:
                text = f.read(65536)
        except OSError:
            continue
        chunks.append(text)
        size += len(text)
        if size > limit:
            break
    return "\n".join(chunks)


def _xdg_desktops(home):
    out = [os.path.join(home, "Desktop")]
    try:
        with open(os.path.join(home, ".config", "user-dirs.dirs"), encoding="utf-8") as f:
            for ln in f:
                m = re.match(r'\s*XDG_DESKTOP_DIR="(.+)"', ln)
                if m:
                    out.append(m.group(1).replace("$HOME", home))
    except OSError:
        pass
    return out


def referenced(path: str, text: str, home: str = HOME) -> bool:
    """`path` is named in the launchers' text: as it is, with escaped
    spaces, as a file:// address, or starting with ~ or $HOME."""
    if not text:
        return False
    from urllib.parse import quote
    forms = {path}
    h = os.path.realpath(home).rstrip("/")
    if path.startswith(h + "/"):
        forms |= {"~" + path[len(h):], "$HOME" + path[len(h):], "${HOME}" + path[len(h):]}
    forms |= {f.replace(" ", "\\ ") for f in forms} | {f.replace(" ", "\\s") for f in forms} | {quote(path)}
    return any(v in text for v in forms)


def protected_roots(listfile: str | None = None) -> list[str]:
    return _prot.roots(listfile or PROTECTED_LIST)


def is_protected(path: str, roots) -> bool:
    return _prot.inside(path, roots)


def remote_roots(mountinfo: str | None = None) -> list[str]:
    """The mount points of network and FUSE file systems (fuseblk, a local
    disk through FUSE, is not one)."""
    out = []
    try:
        with open(mountinfo or MOUNTINFO, encoding="utf-8", errors="surrogateescape") as f:
            for ln in f:
                left, sep, right = ln.partition(" - ")
                fields, rest = left.split(), right.split()
                if not sep or len(fields) < 5 or not rest:
                    continue
                fstype = rest[0]
                if fstype in REMOTE_FS or fstype.startswith("fuse."):
                    point = re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), fields[4])
                    out.append(point.rstrip("/") or "/")
    except OSError:
        pass
    return out


def inside_home(path: str, home: str = HOME) -> bool:
    real, h = os.path.realpath(path), os.path.realpath(home)
    return real.startswith(h.rstrip("/") + "/")


def folder_problem(folder: str, home: str = HOME, roots=(), remote=None) -> str | None:
    """Why this folder cannot be tidied: "missing", "outside", "home",
    "hidden", "protected", "network" (a network or FUSE mount; `remote` is
    remote_roots(), read when None); None when it can."""
    if not folder or not os.path.isdir(folder):
        return "missing"
    real, h = os.path.realpath(folder), os.path.realpath(home)
    if real == h:
        return "home"
    if not inside_home(real, h):
        return "outside"
    if any(part.startswith(".") for part in os.path.relpath(real, h).split(os.sep)):
        return "hidden"
    if is_protected(real, roots):
        return "protected"
    if is_protected(real, remote_roots() if remote is None else remote):
        return "network"
    return None


def folder_problem_text(problem: str, folder: str = "") -> str:
    if problem == "home":
        return tr("I don't tidy the whole home folder: tell me a folder inside it, like Downloads or the Desktop.")
    if problem == "outside":
        return tr("I only tidy folders inside your home folder.")
    if problem == "hidden":
        return tr("I don't touch hidden folders.")
    if problem == "protected":
        return tr("That folder is protected: I don't touch it.")
    if problem == "network":
        return tr("That folder is on a network or shared drive: I only tidy folders on this computer.")
    return tr("I can't find the folder “{folder}”.").format(folder=folder)


# ================================================================ duplicates
def file_hash(path: str) -> str | None:
    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
    except OSError:
        return None
    return h.hexdigest()


class _Hasher:
    """SHA-256 of files, each read once, within a byte budget."""

    def __init__(self, budget=HASH_BUDGET):
        self.budget, self.cache, self.skipped = budget, {}, 0

    def __call__(self, path, size):
        if path in self.cache:
            return self.cache[path]
        if size > self.budget:
            self.skipped += 1
            return None
        self.budget -= size
        self.cache[path] = file_hash(path)
        return self.cache[path]


def _keeper_order(f):
    """The original first: a name without a copy mark, then the oldest,
    then the shortest name."""
    return (is_copy_name(f["name"]), f["mtime_ns"], len(f["name"]), f["name"])


def duplicate_groups(files, hasher) -> list[tuple[dict, list[dict]]]:
    """[(the file kept, [its copies])] among `files` (same size, same hash)."""
    by_size = {}
    for f in files:
        if f["size"] > 0:
            by_size.setdefault(f["size"], []).append(f)
    out = []
    for size in sorted(by_size):
        same = by_size[size]
        if len(same) < 2:
            continue
        by_hash = {}
        for f in same:
            h = hasher(f["path"], size)
            if h:
                by_hash.setdefault(h, []).append(f)
        for group in by_hash.values():
            if len(group) > 1:
                group = sorted(group, key=_keeper_order)
                out.append((group[0], group[1:]))
    return out


# ================================================================ the plan
def _stamp(st) -> dict:
    return {"size": st.st_size, "mtime_ns": st.st_mtime_ns}


def scan(folder: str, now: float, opened=frozenset(), refs: str = "", roots=()):
    """(files that may move, subfolder names, skipped counts). Only the top of
    the folder: what is inside subfolders is the user's own order."""
    skipped = {"hidden": 0, "partial": 0, "open": 0, "recent": 0, "linked": 0, "links": 0,
               "protected": 0}
    try:
        names = sorted(os.listdir(folder))
    except OSError:
        return [], [], skipped
    name_set = set(names)
    files, subdirs = [], []
    for name in names:
        path = os.path.join(folder, name)
        if name.startswith("."):
            skipped["hidden"] += 1
            continue
        try:
            st = os.lstat(path)
        except OSError:
            continue
        if os.path.islink(path):
            skipped["links"] += 1
            continue
        if os.path.isdir(path):
            subdirs.append(name)
            continue
        if not os.path.isfile(path):
            continue
        if is_partial(name, name_set):
            skipped["partial"] += 1
        elif path in opened or os.path.realpath(path) in opened or lock_open(name, name_set):
            skipped["open"] += 1
        elif now - st.st_mtime < RECENT_SECONDS:
            skipped["recent"] += 1
        elif is_protected(path, roots):
            skipped["protected"] += 1
        elif referenced(path, refs):
            skipped["linked"] += 1
        else:
            files.append(dict(name=name, path=path, mtime=st.st_mtime, **_stamp(st)))
    return files, subdirs, skipped


def _identical(a_path, a_size, b_path, hasher) -> bool:
    try:
        st = os.stat(b_path)
    except OSError:
        return False
    if not os.path.isfile(b_path) or st.st_size != a_size or a_size == 0:
        return False
    ha = hasher(a_path, a_size)
    return bool(ha) and ha == hasher(b_path, st.st_size)


def build_plan(folder: str, mode: str = "all", *, now: float | None = None, lang: str = "en",
               xdg: dict | None = None, opened=frozenset(), refs: str = "", roots=(),
               old_days: int = 0, home: str = HOME, read_text=None, place=None) -> dict:
    """The plan for `folder`: {"id", "folder", "mode", "made", "moves": [{"from",
    "to", "kind", "month"?, "topic"?, "size", "mtime_ns"}], "trash": [{"path", "keep",
    "why", "size", "mtime_ns", "keep_size", "keep_mtime_ns"}], "skipped": {...},
    "stay": n, "more": n, "dest": folder of the photos (mode "photos")}.
    `xdg` maps a kind to the user's own folder for it (documents ->
    ~/Documents, images -> ~/Pictures). Mode "content" only: `read_text(path,
    mtime, size)` gives a document's text (DocumentText), `place(path)` the
    city of a photo (PhotoPlace). Raises nothing."""
    now = time.time() if now is None else now
    xdg = {k: os.path.realpath(v) for k, v in (xdg or {}).items() if v}
    folder = os.path.realpath(folder)
    files, subdirs, skipped = scan(folder, now, opened, refs, roots)
    hasher = _Hasher()
    remote = remote_roots()
    plan = {"id": uuid.uuid4().hex[:12], "folder": folder, "mode": mode, "made": now,
            "moves": [], "trash": [], "skipped": skipped, "stay": 0, "more": 0}
    copies = set()
    if mode in ("all", "duplicates"):
        for keep, dups in duplicate_groups(files, hasher):
            for d in dups:
                copies.add(d["path"])
                plan["trash"].append({"path": d["path"], "keep": keep["path"], "why": "twin",
                                      "size": d["size"], "mtime_ns": d["mtime_ns"],
                                      "keep_size": keep["size"], "keep_mtime_ns": keep["mtime_ns"]})
    if mode == "photos":
        dest_root = xdg.get("images")
        plan["dest"] = dest_root or ""
        if not dest_root:
            return plan
    taken = set()
    by_content = mode == "content"
    listed = {}                                  # folder -> its subfolder names, read once

    def subfolders(path):
        if path not in listed:
            try:
                listed[path] = [d for d in os.listdir(path) if os.path.isdir(os.path.join(path, d))]
            except OSError:
                listed[path] = []
        return listed[path]

    for f in files:
        if f["path"] in copies or mode == "duplicates":
            continue
        kind = kind_of(f["name"])
        month = topic = None
        if mode == "photos":
            if kind != "images" or not is_photo(f["name"]):
                continue
            month, when = photo_month(f["path"], f["mtime"])
            if old_days and now - when < old_days * 86400:
                continue
            dest_dir = os.path.join(plan["dest"], month)
        else:
            if kind is None:
                plan["stay"] += 1
                continue
            photo = kind == "images" and is_photo(f["name"])
            if by_content and kind == "documents" and read_text is not None:
                topic = topic_of(read_text(f["path"], f["mtime"], f["size"]), f["name"])
            if xdg.get(kind) == folder:
                if not (photo or topic):    # already in its own folder (documents in Documents)
                    plan["stay"] += 1
                    continue
                dest_dir = folder
            else:
                dest_dir = kind_folder(folder, kind, lang, subdirs)
            if topic:
                dest_dir = topic_folder(dest_dir, topic, lang, subfolders(dest_dir))
            if photo:
                month = photo_month(f["path"], f["mtime"])[0]
                city = place(f["path"]) if by_content and place is not None else None
                if city:
                    month += " " + city
                dest_dir = os.path.join(dest_dir, month)
        if is_protected(dest_dir, roots) or not inside_home(dest_dir, home) or is_protected(dest_dir, remote):
            skipped["protected"] += 1
            continue
        if os.path.realpath(os.path.dirname(f["path"])) == os.path.realpath(dest_dir):
            plan["stay"] += 1                   # already in its month folder: never its own copy
            continue
        if len(plan["moves"]) >= MAX_FILES:
            plan["more"] += 1
            continue
        same_name = os.path.join(dest_dir, f["name"])
        if os.path.lexists(same_name) and _identical(f["path"], f["size"], same_name, hasher):
            st = os.stat(same_name)
            plan["trash"].append({"path": f["path"], "keep": same_name, "why": "already",
                                  "size": f["size"], "mtime_ns": f["mtime_ns"],
                                  "keep_size": st.st_size, "keep_mtime_ns": st.st_mtime_ns})
            continue
        dest = unique_name(dest_dir, f["name"], taken)
        taken.add(dest)
        move = {"from": f["path"], "to": dest, "kind": kind, "size": f["size"], "mtime_ns": f["mtime_ns"]}
        if month:
            move["month"] = month
        if topic:
            move["topic"] = topic
        plan["moves"].append(move)
    skipped["unchecked"] = hasher.skipped
    return plan


# ================================================================ telling the plan
def short(path: str, home: str = HOME) -> str:
    h = os.path.realpath(home).rstrip("/")
    return "~" + path[len(h):] if path == h or path.startswith(h + "/") else path


def _clip(name: str, most: int = 40) -> str:
    return name if len(name) <= most else name[:most - 1].rstrip() + "…"


def _examples(names) -> str:
    return ", ".join(_clip(n) for n in names[:EXAMPLES])


def _notes(plan) -> list[str]:
    s, out = plan.get("skipped") or {}, []
    if s.get("open"):
        out.append(ntr("I'm leaving out {n} file that is open in an app.",
                       "I'm leaving out {n} files that are open in an app.", s["open"]).format(n=s["open"]))
    if s.get("partial"):
        out.append(ntr("I'm leaving out {n} download still in progress.",
                       "I'm leaving out {n} downloads still in progress.", s["partial"]).format(n=s["partial"]))
    if s.get("recent"):
        out.append(ntr("I'm leaving out {n} file changed in the last two minutes.",
                       "I'm leaving out {n} files changed in the last two minutes.", s["recent"]).format(n=s["recent"]))
    if s.get("linked"):
        out.append(ntr("I'm leaving out {n} file used by a launcher or by the Dock.",
                       "I'm leaving out {n} files used by a launcher or by the Dock.", s["linked"]).format(n=s["linked"]))
    if s.get("protected"):
        out.append(ntr("I'm leaving out {n} protected file.",
                       "I'm leaving out {n} protected files.", s["protected"]).format(n=s["protected"]))
    if s.get("unchecked"):
        out.append(ntr("{n} very large file was not compared with the others.",
                       "{n} very large files were not compared with the others.", s["unchecked"]).format(n=s["unchecked"]))
    if plan.get("stay"):
        out.append(ntr("{n} other file stays where it is.", "{n} other files stay where they are.",
                       plan["stay"]).format(n=plan["stay"]))
    if plan.get("more"):
        out.append(tr("There are more files: I'll tidy the first {n} now, the rest next time.").format(
            n=MAX_FILES))
    return out


def _groups(plan):
    """[(destination folder, [moves])] in a stable order: by kind, then by
    folder; photos of the same kind folder together."""
    groups = {}
    for m in plan["moves"]:
        top = os.path.dirname(m["to"])
        if m.get("month"):
            top = os.path.dirname(top)
        groups.setdefault((KINDS.index(m["kind"]) if m["kind"] in KINDS else 99, top, bool(m.get("month"))),
                          []).append(m)
    return [(k[1], k[2], v) for k, v in sorted(groups.items())]


def describe(plan, home: str = HOME) -> str:
    """The plan as ZETA says it: counts, examples, what is left alone, and
    the question."""
    folder = short(plan["folder"], home)
    lines = []
    for top, photos, moves in _groups(plan):
        where = short(top, home) if plan["mode"] == "photos" else os.path.basename(top) or short(top, home)
        if photos:
            months = {}
            for m in moves:
                months[m["month"]] = months.get(m["month"], 0) + 1
            listing = ", ".join("%s (%d)" % kv for kv in sorted(months.items())[:4])
            if len(months) > 4:
                listing += ", …"
            lines.append(ntr("- {n} photo into {folder}, by month: {months}",
                             "- {n} photos into {folder}, by month: {months}", len(moves)).format(
                n=len(moves), folder=where, months=listing))
        else:
            lines.append(ntr("- {n} file into {folder} (for example {examples})",
                             "- {n} files into {folder} (for example {examples})", len(moves)).format(
                n=len(moves), folder=where, examples=_examples([os.path.basename(m["from"]) for m in moves])))
    if plan["trash"]:
        ex = [tr("{copy}, same as {original}").format(copy=_clip(os.path.basename(t["path"])),
                                                       original=_clip(short(t["keep"], home) if t["why"] == "already"
                                                                      else os.path.basename(t["keep"])))
              for t in plan["trash"][:2]]
        lines.append(ntr("- {n} duplicate to the Trash ({examples})", "- {n} duplicates to the Trash ({examples})",
                         len(plan["trash"])).format(n=len(plan["trash"]), examples="; ".join(ex)))
    notes = _notes(plan)
    if not lines:
        if plan["mode"] == "duplicates":
            head = tr("I found no duplicates in {folder}.").format(folder=folder)
        elif plan["mode"] == "photos":
            head = tr("I found no photos to move in {folder}.").format(folder=folder)
        else:
            head = tr("{folder} is already tidy: I found nothing to move.").format(folder=folder)
        return "\n".join([head] + notes)
    head = tr("Here is my plan for {folder} (nothing has been moved yet):").format(folder=folder)
    ask = tr("Shall I go ahead? Say “yes” or “no”. Everything can be undone with one “undo”.")
    return "\n".join([head] + lines + notes + [ask])


def has_work(plan) -> bool:
    return bool(plan.get("moves") or plan.get("trash"))


def summary(plan) -> str:
    """A content-free line for the action log."""
    return "tidy plan (%s): %d moves, %d to the Trash" % (plan.get("mode"), len(plan.get("moves") or []),
                                                         len(plan.get("trash") or []))


# ================================================================ keeping the plan
def _write_private(path: str, data) -> None:
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    from system import atomic_file
    with atomic_file(path, 0o600) as f:
        json.dump(data, f, ensure_ascii=False)


def save_plan(plan, path: str | None = None) -> None:
    _write_private(path or PLAN_FILE, plan)


def drop_plan(path: str | None = None) -> None:
    try:
        os.remove(path or PLAN_FILE)
    except OSError:
        pass


def pending_plan(now: float | None = None, path: str | None = None, window: float = PLAN_WINDOW):
    """The plan waiting for «yes», when it is fresh; else None."""
    now = time.time() if now is None else now
    try:
        with open(path or PLAN_FILE, encoding="utf-8") as f:
            plan = json.load(f)
    except (OSError, ValueError):
        return None
    if not isinstance(plan, dict) or not isinstance(plan.get("made"), (int, float)):
        return None
    if not 0 <= now - plan["made"] <= window or not has_work(plan):
        return None
    return plan


# ================================================================ carrying it out
def _same(path, size, mtime_ns) -> bool:
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return os.path.isfile(path) and not os.path.islink(path) and st.st_size == size and st.st_mtime_ns == mtime_ns


def _one_file(a, b) -> bool:
    """True when `a` and `b` are the same file (or cannot be told apart)."""
    if os.path.realpath(a) == os.path.realpath(b):
        return True
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


def _move(src, dest) -> bool:
    """Moves a file without ever replacing another one."""
    if os.path.lexists(dest):
        return False
    try:
        os.rename(src, dest)
    except OSError as e:
        import errno
        if e.errno != errno.EXDEV:
            return False
        import shutil
        try:
            shutil.copy2(src, dest)
            os.remove(src)
        except OSError:
            if os.path.lexists(src):             # a partial or second copy is not left behind
                try:
                    os.remove(dest)
                except OSError:
                    pass
            return False
    return os.path.lexists(dest) and not os.path.lexists(src)


def run(plan, *, trash, find_trashed=None, opened=frozenset(), roots=(), home: str = HOME,
        now: float | None = None) -> dict:
    """Carries the plan out, checking every file again. `trash(path) -> bool`
    puts a file in the Trash (never a delete); `find_trashed(path)` ->
    (item in the Trash, its .trashinfo) for the Undo. Returns {"moved": [...],
    "trashed": [...], "dirs": [...], "changed": n, "trash_failed": n,
    "move_failed": n}: the record the Undo needs."""
    now = time.time() if now is None else now
    out = {"id": plan.get("id") or uuid.uuid4().hex[:12], "folder": plan["folder"], "time": now,
           "moved": [], "trashed": [], "dirs": [], "changed": 0, "trash_failed": 0, "move_failed": 0}
    where = {}                                   # old path -> new path, for the originals kept
    names = {}
    for m in plan.get("moves") or []:
        src = m["from"]
        folder = os.path.dirname(src)
        if folder not in names:
            try:
                names[folder] = set(os.listdir(folder))
            except OSError:
                names[folder] = set()
        name = os.path.basename(src)
        if not _same(src, m["size"], m["mtime_ns"]) or src in opened or os.path.realpath(src) in opened \
                or lock_open(name, names[folder]) or is_partial(name, names[folder]) \
                or not inside_home(src, home) or is_protected(src, roots):
            out["changed"] += 1
            continue
        dest_dir = os.path.dirname(m["to"])
        if not inside_home(dest_dir, home) or is_protected(dest_dir, roots):
            out["changed"] += 1
            continue
        made = _makedirs(dest_dir)
        if made is None:
            out["move_failed"] += 1
            continue
        out["dirs"] += made
        dest = m["to"] if not os.path.lexists(m["to"]) else unique_name(dest_dir, name)
        if not _move(src, dest):
            out["move_failed"] += 1
            continue
        where[src] = dest
        st = os.lstat(dest)
        out["moved"].append({"from": src, "to": dest, **_stamp(st)})
    for t in plan.get("trash") or []:
        path, keep = t["path"], where.get(t["keep"], t["keep"])
        # never the last copy: the original must still be there, unchanged,
        # and be another file
        if _one_file(path, keep) or not _same(path, t["size"], t["mtime_ns"]) \
                or not _same(keep, t["keep_size"], t["keep_mtime_ns"]) \
                or path in opened or os.path.realpath(path) in opened \
                or not inside_home(path, home) or is_protected(path, roots):
            out["changed"] += 1
            continue
        if not trash(path) or os.path.lexists(path):
            out["trash_failed"] += 1
            continue
        found = find_trashed(path) if find_trashed else None
        out["trashed"].append({"path": path, "trash_file": found[0] if found else "",
                               "trash_info": found[1] if found else ""})
    return out


def _makedirs(path):
    """Creates `path` and the folders above it that are missing; the list of
    those created (deepest last), None on failure."""
    missing, p = [], path
    while not os.path.isdir(p):
        if os.path.lexists(p):
            return None                          # a file with the folder's name
        missing.append(p)
        parent = os.path.dirname(p)
        if parent == p:
            return None
        p = parent
    created = []
    for d in reversed(missing):
        try:
            os.mkdir(d, 0o755)
        except FileExistsError:
            continue
        except OSError:
            return None
        created.append(d)
    return created


def describe_run(record, home: str = HOME) -> tuple[bool, str]:
    moved, trashed = len(record["moved"]), len(record["trashed"])
    folder = short(record["folder"], home)
    lines = []
    if moved or trashed:
        parts = []
        if moved:
            parts.append(ntr("{n} file moved", "{n} files moved", moved).format(n=moved))
        if trashed:
            parts.append(ntr("{n} duplicate moved to the Trash", "{n} duplicates moved to the Trash",
                             trashed).format(n=trashed))
        lines.append(tr("I tidied {folder}: {parts}.").format(folder=folder, parts=", ".join(parts)))
    else:
        lines.append(tr("Nothing was moved: the files changed after the plan."))
    if record["changed"] and (moved or trashed):
        lines.append(ntr("{n} file changed after the plan: I left it as it is.",
                         "{n} files changed after the plan: I left them as they are.",
                         record["changed"]).format(n=record["changed"]))
    if record["move_failed"]:
        lines.append(ntr("{n} file could not be moved and stays where it was.",
                         "{n} files could not be moved and stay where they were.",
                         record["move_failed"]).format(n=record["move_failed"]))
    if record["trash_failed"]:
        lines.append(ntr("{n} duplicate could not go to the Trash and stays where it was.",
                         "{n} duplicates could not go to the Trash and stay where they were.",
                         record["trash_failed"]).format(n=record["trash_failed"]))
    if moved or trashed:
        lines.append(tr("Say “undo” to put everything back as it was."))
    return bool(moved or trashed), "\n".join(lines)


# ================================================================ the record and the Undo
def _record_path(record_id: str, folder: str | None = None) -> str | None:
    if not re.fullmatch(r"[0-9a-f]{6,32}", record_id or ""):
        return None
    return os.path.join(folder or RECORD_DIR, record_id + ".json")


def save_record(record, folder: str | None = None) -> str:
    folder = folder or RECORD_DIR
    _write_private(_record_path(record["id"], folder), record)
    try:
        kept = sorted((os.path.getmtime(os.path.join(folder, n)), n) for n in os.listdir(folder)
                      if n.endswith(".json"))
        for _t, n in kept[:-KEEP_RECORDS]:
            os.remove(os.path.join(folder, n))   # ZETA's own old records, never a user file
    except OSError:
        pass
    return record["id"]


def load_record(record_id: str, folder: str | None = None):
    path = _record_path(record_id, folder)
    if not path:
        return None
    try:
        with open(path, encoding="utf-8") as f:
            r = json.load(f)
    except (OSError, ValueError):
        return None
    return r if isinstance(r, dict) and isinstance(r.get("moved"), list) else None


def undo(record, *, move_back, restore, home: str = HOME) -> tuple[bool, str]:
    """Puts back what a tidy did, item by item: `move_back(item)` and
    `restore(item)` are cap_undo's own inverses (the same checks as the undo
    of move_item and delete_item), returning an Outcome. What changed after
    the tidy is left where it is and named. Then the folders the tidy made
    are removed when empty (only those, only empty)."""
    back, left, reasons = 0, [], []
    for m in reversed(record.get("moved") or []):
        item = {"op": "move_back", "from": m["to"], "to": m["from"], "rename": False}
        if "size" in m and "mtime_ns" in m:     # older records have no stamp
            item.update(size=m["size"], mtime_ns=m["mtime_ns"])
        r = move_back(item)
        if r.ok:
            back += 1
        else:
            left.append(os.path.basename(m["to"]))
            reasons.append(r.message)
    restored = 0
    for t in record.get("trashed") or []:
        if not t.get("trash_file"):
            left.append(os.path.basename(t["path"]))
            reasons.append(tr("{name} is no longer in the Trash").format(name=os.path.basename(t["path"])))
            continue
        r = restore({"op": "restore", "path": t["path"], "trash_file": t["trash_file"],
                     "trash_info": t["trash_info"]})
        if r.ok:
            restored += 1
        else:
            left.append(os.path.basename(t["path"]))
            reasons.append(r.message)
    for d in sorted(record.get("dirs") or [], key=len, reverse=True):
        try:
            if inside_home(d, home) and not os.listdir(d):
                os.rmdir(d)
        except OSError:
            pass
    if not back and not restored:
        reason = reasons[0] if reasons else tr("there's nothing left to put back")
        return False, tr("I can't undo it: {reason}.").format(reason=reason)
    parts = []
    if back:
        parts.append(ntr("{n} file back in its place", "{n} files back in their place", back).format(n=back))
    if restored:
        parts.append(ntr("{n} duplicate back from the Trash", "{n} duplicates back from the Trash",
                         restored).format(n=restored))
    lines = [tr("Undone in {folder}: {parts}.").format(folder=short(record["folder"], home), parts=", ".join(parts))]
    if left:
        lines.append(ntr("{n} item had changed after the tidy and stays where it is: {examples}.",
                         "{n} items had changed after the tidy and stay where they are: {examples}.",
                         len(left)).format(n=len(left), examples=_examples(left)))
    return True, "\n".join(lines)
