# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS Photos: the logic behind the "Photos" app (zeta-photos).

No GTK here, so everything can be tested on a build machine
(tools/tests/test_photos.py):

  - which folders hold the photos (Pictures and the folders the user added,
    never a protected path, never a hidden or excluded folder);
  - the date a photo was taken: EXIF DateTimeOriginal read by a small
    reader of our own (JPEG, TIFF, and the EXIF block of HEIC, PNG and WebP
    when it is near the start of the file), then exiftool in one batch for
    the files it could not read (libimage-exiftool-perl is in the image),
    then the modification time of the file;
  - the timeline by month;
  - the thumbnails of the freedesktop cache (~/.cache/thumbnails), the same
    the file manager uses: md5 of the file URI, PNG with Thumb::URI and
    Thumb::MTime, so a stale one is never shown;
  - the index (~/.cache/zeta/photos.db, 0600): path, size, modification
    time, date taken and where it came from, orientation, GPS position and
    the caption written by the optional vision model;
  - the search: dates and months in words (the same reading as the search
    panel, search/natural.py), words of the folder and file names, and the
    caption words when the vision model described the photo;
  - when describing may run: only with the vision model installed, on AC
    power, with the screen locked (the user is away), not paused.

Nothing runs in the background: the app reads the folders when it is
opened, and the describing job (zeta-photos --describe) is started by a
systemd user timer whose conditions (ConditionACPower, the screen locked,
the "to do" flag) are checked by systemd before any Python starts.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import struct
import subprocess
import time
import unicodedata
from datetime import datetime
from urllib.parse import quote

HOME = os.path.expanduser("~")
CONFIG = os.path.join(HOME, ".config", "zeta", "photos.json")
DB = os.path.join(HOME, ".cache", "zeta", "photos.db")
TODO_FLAG = os.path.join(HOME, ".cache", "zeta", "photos-describe.todo")
THUMB_CACHE = os.path.join(os.environ.get("XDG_CACHE_HOME") or os.path.join(HOME, ".cache"), "thumbnails")
PROTECTED_LIST = "/etc/zeta/protected-paths"

IMAGE_EXTS = frozenset("jpg jpeg jpe png webp heic heif avif tif tiff gif bmp".split())
# what the vision model may look at (GdkPixbuf reads them; HEIC through heif-gdk-pixbuf)
DESCRIBABLE_EXTS = frozenset("jpg jpeg jpe png webp heic heif avif tif tiff bmp".split())
HEAD_BYTES = 256 * 1024           # EXIF is in the first 64 KB of a JPEG, almost always
SEARCH_BYTES = 1024 * 1024        # how far an EXIF block is looked for in HEIC, PNG, WebP
MAX_FILES = 200_000               # a safety net for a folder full of generated images
MIN_YEAR = 1900
FUTURE_SLACK = 2 * 86400          # a camera clock a little ahead is still believed
CAPTION_MAX = 400

THUMB_SIZES = {"normal": 128, "large": 256, "x-large": 512, "xx-large": 1024}

# GLib's g_filename_to_uri() keeps these characters of a path as they are
# (the table of gconvert.c for paths); everything else is %XX, upper case.
URI_SAFE = "/!$&'()*+,:=@"


# ================================================================ settings
DEFAULTS = {"folders": [], "describe": True, "paused": False}


def load_config(path: str | None = None) -> dict:
    """The user's choices; a missing or damaged file gives the defaults,
    and keys a newer version adds are filled in."""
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
    out["folders"] = [f for f in out["folders"] if isinstance(f, str) and f.startswith("/")]
    return out


def save_config(cfg: dict, path: str | None = None) -> None:
    path = path or CONFIG
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({k: cfg.get(k, v) for k, v in DEFAULTS.items()}, f, indent=2)
    os.replace(tmp, path)


def pictures_folder() -> str:
    """The user's Pictures folder (its name follows the language)."""
    try:
        import gi
        gi.require_version("GLib", "2.0")
        from gi.repository import GLib
        d = GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_PICTURES)
        if d and os.path.normpath(d) != os.path.normpath(HOME):
            return d
    except (ImportError, ValueError):
        pass
    return os.path.join(HOME, "Pictures")


def protected_paths(listing: str | None = None) -> list:
    out = []
    try:
        with open(listing or PROTECTED_LIST, encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.split("#", 1)[0].strip()
                if line.startswith("/"):
                    out.append(os.path.realpath(line))
    except OSError:
        pass
    return out


def under(path: str, folders) -> bool:
    """Is `path` one of the folders or inside one (real paths compared)?"""
    path = os.path.realpath(path)
    for f in folders:
        f = os.path.realpath(f)
        if path == f or path.startswith(f.rstrip("/") + "/"):
            return True
    return False


def roots(cfg: dict, pictures: str, protected: list) -> list:
    """The folders to read: Pictures first, then the chosen ones; never a
    protected path, never the same folder twice, never a folder inside
    another one already listed."""
    out = []
    for f in [pictures] + list(cfg.get("folders") or []):
        if not f or not os.path.isdir(f):
            continue
        real = os.path.realpath(f)
        if under(real, protected):
            continue
        if any(under(real, [r]) for r in out):
            continue
        out = [r for r in out if not under(r, [real])]
        out.append(real)
    return out


# ================================================================ walking
def is_image(name: str) -> bool:
    return name.rpartition(".")[2].lower() in IMAGE_EXTS and not name.startswith(".")


def skip_folder(name: str) -> bool:
    """Hidden folders (.thumbnails, .git, .cache...) and the "@eaDir" of
    some NAS drives are never read."""
    return name.startswith(".") or name in ("@eaDir", "__MACOSX", "node_modules")


def utf8_name(path: str) -> bool:
    """A name the index can keep: a file name that is not valid UTF-8 (an
    old Windows zip) arrives with surrogates and is left out, alone."""
    try:
        path.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def walk(folders, protected=(), excluded=(), limit: int = MAX_FILES):
    """(path, size, mtime) of every photo under the folders. A folder that
    holds a ".noindex" file is left out, like in the search."""
    seen = 0
    stop = [os.path.realpath(p) for p in list(protected) + list(excluded)]
    for top in folders:
        for here, dirs, files in os.walk(top, followlinks=False):
            if under(here, stop) or ".noindex" in files:
                dirs[:] = []
                continue
            dirs[:] = sorted(d for d in dirs if not skip_folder(d))
            for name in files:
                if not is_image(name):
                    continue
                path = os.path.join(here, name)
                if not utf8_name(path):
                    continue
                try:
                    st = os.stat(path)
                except OSError:
                    continue
                if st.st_size < 64:
                    continue
                yield path, st.st_size, int(st.st_mtime)
                seen += 1
                if seen >= limit:
                    return


# ================================================================ EXIF
TAG_DATETIME = 0x0132
TAG_ORIENTATION = 0x0112
TAG_EXIF_IFD = 0x8769
TAG_GPS_IFD = 0x8825
TAG_ORIGINAL = 0x9003
TAG_DIGITIZED = 0x9004
_TYPE_SIZE = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 7: 1, 9: 4, 10: 8}


def _ifd(tiff: bytes, offset: int, endian: str) -> dict:
    """{tag: value} of one IFD: strings, numbers, rationals as floats,
    tuples when there are several."""
    out = {}
    if offset <= 0 or offset + 2 > len(tiff):
        return out
    (count,) = struct.unpack_from(endian + "H", tiff, offset)
    if count > 512:
        return out
    for i in range(count):
        pos = offset + 2 + 12 * i
        if pos + 12 > len(tiff):
            break
        tag, kind, n, raw = struct.unpack_from(endian + "HHI4s", tiff, pos)
        size = _TYPE_SIZE.get(kind)
        if size is None or n > 4096:
            continue
        total = size * n
        if total <= 4:
            data = raw[:total]
        else:
            (where,) = struct.unpack(endian + "I", raw)
            if where + total > len(tiff):
                continue
            data = tiff[where:where + total]
        try:
            if kind == 2:
                value = data.split(b"\0", 1)[0].decode("ascii", "replace").strip()
            elif kind == 3:
                value = struct.unpack(endian + "%dH" % n, data)
            elif kind in (4, 9):
                value = struct.unpack(endian + "%d%s" % (n, "I" if kind == 4 else "i"), data)
            elif kind in (5, 10):
                nums = struct.unpack(endian + "%d%s" % (2 * n, "I" if kind == 5 else "i"), data)
                value = tuple(nums[j] / nums[j + 1] if nums[j + 1] else 0.0 for j in range(0, 2 * n, 2))
            else:
                value = data
        except struct.error:
            continue
        if isinstance(value, tuple) and len(value) == 1:
            value = value[0]
        out[tag] = value
    return out


def parse_tiff(tiff: bytes) -> dict:
    """{"taken": "YYYY:MM:DD HH:MM:SS" or "", "orientation": 1-8,
    "lat": float|None, "lon": float|None} from a TIFF/EXIF block."""
    info = {"taken": "", "orientation": 1, "lat": None, "lon": None}
    if len(tiff) < 8 or tiff[:4] not in (b"II*\0", b"MM\0*"):
        return info
    endian = "<" if tiff[:2] == b"II" else ">"
    (first,) = struct.unpack_from(endian + "I", tiff, 4)
    ifd0 = _ifd(tiff, first, endian)
    exif = _ifd(tiff, ifd0.get(TAG_EXIF_IFD, 0), endian) if isinstance(ifd0.get(TAG_EXIF_IFD), int) else {}
    for value in (exif.get(TAG_ORIGINAL), exif.get(TAG_DIGITIZED), ifd0.get(TAG_DATETIME)):
        if isinstance(value, str) and parse_exif_date(value) is not None:
            info["taken"] = value
            break
    o = ifd0.get(TAG_ORIENTATION)
    if isinstance(o, int) and 1 <= o <= 8:
        info["orientation"] = o
    if isinstance(ifd0.get(TAG_GPS_IFD), int):
        gps = _ifd(tiff, ifd0[TAG_GPS_IFD], endian)
        info["lat"] = _degrees(gps.get(2), gps.get(1), "S")
        info["lon"] = _degrees(gps.get(4), gps.get(3), "W")
    return info


def _degrees(value, ref, negative: str):
    if not isinstance(value, tuple) or len(value) != 3:
        return None
    d = value[0] + value[1] / 60.0 + value[2] / 3600.0
    if isinstance(ref, str) and ref.upper().startswith(negative):
        d = -d
    return round(d, 6) if -180.0 <= d <= 180.0 and d != 0.0 else None


def jpeg_tiff(data: bytes) -> bytes:
    """The TIFF block of the EXIF segment of a JPEG, b"" when there is none."""
    if data[:2] != b"\xff\xd8":
        return b""
    i, n = 2, len(data)
    while i + 4 <= n:
        if data[i] != 0xFF:
            return b""
        marker = data[i + 1]
        if marker == 0xFF:                       # fill byte
            i += 1
            continue
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
            i += 2
            continue
        if marker in (0xDA, 0xD9):               # start of the image data, end
            return b""
        (length,) = struct.unpack_from(">H", data, i + 2)
        if length < 2:
            return b""
        body = data[i + 4:i + 2 + length]
        if marker == 0xE1 and body[:6] == b"Exif\0\0":
            return body[6:]
        i += 2 + length
    return b""


_TIFF_IN_BOX = re.compile(rb"(?:Exif\0\0|eXIf|EXIF....)(II\*\0|MM\0\*)", re.S)


def find_tiff(data: bytes) -> bytes:
    """The EXIF block of any photo: the JPEG segments, else the "Exif"
    item of HEIC/AVIF, the eXIf chunk of PNG or the EXIF chunk of WebP when
    they are in the bytes read."""
    if data[:2] == b"\xff\xd8":
        return jpeg_tiff(data)
    if data[:4] in (b"II*\0", b"MM\0*"):
        return data
    m = _TIFF_IN_BOX.search(data)
    return data[m.start(1):] if m else b""


def parse_exif_date(text: str, now: float | None = None) -> float | None:
    """A Unix time from "2024:08:15 18:30:05" (EXIF, local time); None for
    the empty "0000:00:00 00:00:00", impossible dates, years before 1900
    and dates in the future."""
    m = re.match(r"\s*(\d{4})[:\-](\d{2})[:\-](\d{2})(?:[ T](\d{2}):(\d{2})(?::(\d{2}))?)?", text or "")
    if not m:
        return None
    y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    hh, mm, ss = (int(m.group(i) or 0) for i in (4, 5, 6))
    if y < MIN_YEAR:
        return None
    try:
        ts = datetime(y, mo, d, min(hh, 23), min(mm, 59), min(ss, 59)).timestamp()
    except (ValueError, OverflowError, OSError):
        return None
    if ts > (time.time() if now is None else now) + FUTURE_SLACK:
        return None
    return ts


def read_exif(path: str) -> dict:
    """parse_tiff() of the file, {} when no EXIF was found in its start."""
    try:
        with open(path, "rb") as f:
            head = f.read(HEAD_BYTES if path.lower().endswith((".jpg", ".jpeg", ".jpe")) else SEARCH_BYTES)
    except OSError:
        return {}
    tiff = find_tiff(head)
    return parse_tiff(tiff) if tiff else {}


def exiftool_command(argfile: str) -> list:
    """One exiftool run for many files: numbers as numbers, only the tags we
    use, file names from an argument file (no limit on their count, a name
    starting with "-" is never an option)."""
    return ["exiftool", "-json", "-n", "-fast2", "-q", "-q", "-charset", "filename=utf8",
            "-DateTimeOriginal", "-CreateDate", "-ModifyDate", "-Orientation",
            "-GPSLatitude", "-GPSLongitude", "-@", argfile]


def parse_exiftool(text: str) -> dict:
    """{path: info like parse_tiff()} from exiftool's JSON."""
    out = {}
    try:
        rows = json.loads(text or "[]")
    except ValueError:
        return out
    for r in rows if isinstance(rows, list) else []:
        if not isinstance(r, dict) or not isinstance(r.get("SourceFile"), str):
            continue
        info = {"taken": "", "orientation": 1, "lat": None, "lon": None}
        for key in ("DateTimeOriginal", "CreateDate", "ModifyDate"):
            v = r.get(key)
            if isinstance(v, str) and parse_exif_date(v) is not None:
                info["taken"] = v
                break
        o = r.get("Orientation")
        if isinstance(o, int) and 1 <= o <= 8:
            info["orientation"] = o
        for key, name in (("GPSLatitude", "lat"), ("GPSLongitude", "lon")):
            v = r.get(key)
            if isinstance(v, (int, float)) and v and -180 <= v <= 180:
                info[name] = round(float(v), 6)
        out[r["SourceFile"]] = info
    return out


def exiftool_batch(paths: list, run=subprocess.run, tmpdir: str | None = None) -> dict:
    """exiftool on the files our reader could not read; {} without exiftool."""
    if not paths:
        return {}
    import tempfile
    fd, argfile = tempfile.mkstemp(prefix="zeta-photos-", suffix=".args",
                                   dir=tmpdir or os.environ.get("XDG_RUNTIME_DIR") or None)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write("\n".join(p for p in paths if "\n" not in p and utf8_name(p)) + "\n")
        try:
            r = run(exiftool_command(argfile), capture_output=True, text=True, timeout=300)
        except (OSError, subprocess.SubprocessError):
            return {}
        return parse_exiftool(r.stdout)
    finally:
        try:
            os.unlink(argfile)
        except OSError:
            pass


def taken(info: dict, mtime: float, now: float | None = None) -> tuple[int, str]:
    """(the time the photo was taken, "exif" or "file")."""
    ts = parse_exif_date((info or {}).get("taken", ""), now)
    if ts is not None:
        return int(ts), "exif"
    return int(mtime), "file"


# ================================================================ the timeline
def month_of(ts: float) -> tuple[int, int]:
    d = datetime.fromtimestamp(ts)
    return d.year, d.month


def group_by_month(items) -> list:
    """[((year, month), [items newest first])], newest month first. An item
    is anything with a "taken" key (dict) or attribute."""
    def get(i, key):
        return i[key] if isinstance(i, dict) else getattr(i, key)
    groups: dict = {}
    for i in items:
        groups.setdefault(month_of(get(i, "taken")), []).append(i)
    return [(key, sorted(groups[key], key=lambda i: (-get(i, "taken"), str(get(i, "path")))))
            for key in sorted(groups, reverse=True)]


# ================================================================ thumbnails
def file_uri(path: str) -> str:
    """file:// URI of an absolute path, escaped exactly like GLib does (the
    thumbnail cache is keyed by it)."""
    path = os.path.abspath(path)
    return "file://" + quote(path.encode("utf-8", "surrogateescape"), safe=URI_SAFE)


def thumbnail_name(uri: str) -> str:
    return hashlib.md5(uri.encode("utf-8")).hexdigest() + ".png"


def thumbnail_path(path: str, flavor: str = "large", cache: str | None = None) -> str:
    return os.path.join(cache or THUMB_CACHE, flavor, thumbnail_name(file_uri(path)))


def flavor_for(pixels: int) -> str:
    """The smallest cache size at least as big as the tile."""
    for name, size in sorted(THUMB_SIZES.items(), key=lambda kv: kv[1]):
        if size >= pixels:
            return name
    return "xx-large"


def png_text(data: bytes) -> dict:
    """The tEXt (and uncompressed iTXt) entries of a PNG."""
    out = {}
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        return out
    i = 8
    while i + 8 <= len(data):
        length, kind = struct.unpack_from(">I4s", data, i)
        body = data[i + 8:i + 8 + length]
        if kind == b"tEXt" and b"\0" in body:
            k, v = body.split(b"\0", 1)
            out[k.decode("latin-1")] = v.decode("latin-1")
        elif kind == b"iTXt" and b"\0" in body:
            k, rest = body.split(b"\0", 1)
            if len(rest) >= 2 and rest[0] == 0:            # not compressed
                parts = rest[2:].split(b"\0", 2)
                if len(parts) == 3:
                    out[k.decode("latin-1")] = parts[2].decode("utf-8", "replace")
        elif kind in (b"IDAT", b"IEND"):
            break
        i += 12 + length
    return out


def thumbnail_fresh(data: bytes, uri: str, mtime: float) -> bool:
    """A cached thumbnail is valid only for the same URI and modification
    time (the freedesktop rule)."""
    t = png_text(data)
    if t.get("Thumb::URI") != uri:
        return False
    try:
        return int(float(t.get("Thumb::MTime", "-1"))) == int(mtime)
    except ValueError:
        return False


def cached_thumbnail(path: str, mtime: float, pixels: int = 256, cache: str | None = None) -> str:
    """The path of a valid cached thumbnail at least `pixels` big (or the
    biggest smaller one), "" when there is none."""
    uri = file_uri(path)
    name = thumbnail_name(uri)
    wanted = flavor_for(pixels)
    order = [n for n, _s in sorted(THUMB_SIZES.items(), key=lambda kv: kv[1])]
    tries = order[order.index(wanted):] + list(reversed(order[:order.index(wanted)]))
    for flavor in tries:
        p = os.path.join(cache or THUMB_CACHE, flavor, name)
        try:
            with open(p, "rb") as f:
                head = f.read(16384)
        except OSError:
            continue
        if thumbnail_fresh(head, uri, mtime):
            return p
    return ""


def failed_thumbnail(path: str, cache: str | None = None) -> bool:
    """A thumbnailer already failed on this file (any application's fail
    folder): do not ask again."""
    base = os.path.join(cache or THUMB_CACHE, "fail")
    name = thumbnail_name(file_uri(path))
    try:
        return any(os.path.exists(os.path.join(base, d, name)) for d in os.listdir(base))
    except OSError:
        return False


def thumbnail_png_text(uri: str, mtime: float, width: int = 0, height: int = 0) -> dict:
    """The keys of a thumbnail we write ourselves (when the thumbnailer
    service is missing)."""
    out = {"Thumb::URI": uri, "Thumb::MTime": str(int(mtime)), "Software": "ZETA RAYS Photos"}
    if width and height:
        out["Thumb::Image::Width"] = str(width)
        out["Thumb::Image::Height"] = str(height)
    return out


# ================================================================ words and search
def fold(text: str) -> str:
    text = unicodedata.normalize("NFKD", str(text or "").casefold().replace("’", "'"))
    return "".join(c for c in text if not unicodedata.combining(c))


def words_of(text: str) -> list:
    return [w for w in re.findall(r"[^\W_]+", fold(text)) if len(w) > 1 or w.isdigit()]


def name_words(path: str, roots_: list) -> list:
    """The words of the folders under the root and of the file name:
    "Pictures/Sardegna 2025/spiaggia_01.jpg" -> sardegna, 2025, spiaggia, 01."""
    rel = path
    for r in roots_:
        if under(path, [r]):
            rel = os.path.relpath(os.path.realpath(path), os.path.realpath(r))
            break
    stem = os.path.splitext(rel)[0]
    return words_of(stem.replace(os.sep, " "))


def search_terms(text: str, now: float | None = None, kind_words=(), stopwords=(), language=None) -> dict:
    """{"after", "before", "words"} of what the user typed or said: "october",
    "photos from last summer", "mare 2025", "beach". Dates come from the
    search panel's reading (search/natural.py, the words for "photos" put in
    front so a bare month counts); the words left must all be found."""
    try:
        from search import natural
    except ImportError:                                 # used outside /usr/lib/zeta
        natural = None
    text = " ".join((text or "").split())
    after = before = None
    rest = text
    if natural is not None and text:
        q = None
        lead = list(kind_words)[:1]
        for t in ([text] + [w + " " + text for w in lead]):
            q = natural.interpret(t, now=now, language=language)
            if q is not None:
                break
        if q is not None:
            after, before, rest = q.after, q.before, q.text
        else:
            year = re.fullmatch(r"(?:.*\s)?((?:19|20)\d\d)", text)
            if year and not re.search(r"\d", text[:year.start(1)]):
                y = int(year.group(1))
                after, before = datetime(y, 1, 1).timestamp(), datetime(y + 1, 1, 1).timestamp()
                rest = text[:year.start(1)]
    drop = {fold(w) for w in list(kind_words) + list(stopwords)}
    words = [w for w in words_of(rest) if w not in drop]
    return {"after": after, "before": before, "words": words}


def matches(row: dict, terms: dict, roots_: list) -> bool:
    """A photo matches when its date is in the period and every word is the
    beginning of a word of its folders, its name or its caption."""
    ts = row.get("taken") or 0
    if terms.get("after") is not None and ts < terms["after"]:
        return False
    if terms.get("before") is not None and ts >= terms["before"]:
        return False
    wanted = terms.get("words") or []
    if not wanted:
        return True
    have = row.get("_words")
    if have is None:                     # computed once per photo, not at every key press
        have = row["_words"] = name_words(row["path"], roots_) + words_of(row.get("caption") or "")
    return all(any(h.startswith(w) for h in have) for w in wanted)


# ================================================================ the index
# described: 0 to do, 1 done, 2 the model failed on it, 3 not a picture the
# model can read (GIF)
_SCHEMA = """
CREATE TABLE IF NOT EXISTS photos(
    path TEXT PRIMARY KEY,
    size INTEGER NOT NULL,
    mtime INTEGER NOT NULL,
    taken INTEGER NOT NULL,
    source TEXT NOT NULL DEFAULT 'file',
    orientation INTEGER NOT NULL DEFAULT 1,
    lat REAL, lon REAL,
    caption TEXT NOT NULL DEFAULT '',
    described INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS photos_taken ON photos(taken);
CREATE TABLE IF NOT EXISTS state(key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""
_COLUMNS = ("path", "size", "mtime", "taken", "source", "orientation", "lat", "lon", "caption", "described")


class Index:
    def __init__(self, path: str | None = None):
        self.path = path or DB
        folder = os.path.dirname(self.path)
        os.makedirs(folder, mode=0o700, exist_ok=True)
        if not os.path.exists(self.path):
            os.close(os.open(self.path, os.O_CREAT | os.O_WRONLY, 0o600))
        try:
            self.db = sqlite3.connect(self.path, timeout=10, isolation_level=None, check_same_thread=False)
            self.db.executescript(_SCHEMA)
        except sqlite3.DatabaseError:
            os.replace(self.path, self.path + ".damaged")
            os.close(os.open(self.path, os.O_CREAT | os.O_WRONLY, 0o600))
            self.db = sqlite3.connect(self.path, timeout=10, isolation_level=None, check_same_thread=False)
            self.db.executescript(_SCHEMA)

    def close(self):
        self.db.close()

    def rows(self) -> list:
        return [dict(zip(_COLUMNS, r)) for r in
                self.db.execute("SELECT %s FROM photos ORDER BY taken DESC, path" % ", ".join(_COLUMNS))]

    def known(self) -> dict:
        return {p: (s, m) for p, s, m in self.db.execute("SELECT path, size, mtime FROM photos")}

    def put(self, path: str, size: int, mtime: int, info: dict, now: float | None = None) -> None:
        ts, source = taken(info, mtime, now)
        self.db.execute(
            "INSERT INTO photos(path, size, mtime, taken, source, orientation, lat, lon, described) "
            "VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(path) DO UPDATE SET size=excluded.size, "
            "mtime=excluded.mtime, taken=excluded.taken, source=excluded.source, "
            "orientation=excluded.orientation, lat=excluded.lat, lon=excluded.lon, "
            "caption='', described=excluded.described",
            (path, size, mtime, ts, source, int((info or {}).get("orientation") or 1),
             (info or {}).get("lat"), (info or {}).get("lon"),
             0 if path.rpartition(".")[2].lower() in DESCRIBABLE_EXTS else 3))

    def forget(self, paths) -> None:
        self.db.executemany("DELETE FROM photos WHERE path = ?", [(p,) for p in paths])

    def set_caption(self, path: str, caption: str) -> None:
        self.db.execute("UPDATE photos SET caption = ?, described = 1 WHERE path = ?",
                        (clean_caption(caption), path))

    def mark_failed(self, path: str) -> None:
        self.db.execute("UPDATE photos SET described = 2 WHERE path = ?", (path,))

    def to_describe(self, limit: int = 50) -> list:
        sql = "SELECT path, mtime FROM photos WHERE described = 0 ORDER BY taken DESC LIMIT ?"
        return list(self.db.execute(sql, (limit,)))

    def counts(self) -> dict:
        total, described = self.db.execute(
            "SELECT COUNT(*), COALESCE(SUM(described = 1), 0) FROM photos").fetchone()
        return {"total": total, "described": described}


def scan(index: Index, folders: list, protected=(), excluded=(), read=read_exif,
         batch=exiftool_batch, now: float | None = None, progress=None) -> dict:
    """Bring the index up to date with the folders: new and changed photos
    are read, photos that left are forgotten. {"added", "changed", "removed"}."""
    known = index.known()
    seen, todo = set(), []
    for path, size, mtime in walk(folders, protected, excluded):
        seen.add(path)
        old = known.get(path)
        if old is None or old != (size, mtime):
            todo.append((path, size, mtime, old is None))
    added = changed = 0
    late = []
    index.db.execute("BEGIN")
    try:
        for n, (path, size, mtime, new) in enumerate(todo):
            info = read(path)
            try:
                index.put(path, size, mtime, info, now)
            except (UnicodeError, ValueError, sqlite3.InterfaceError):
                continue                                   # one bad entry: only it is left out
            if not info.get("taken") and not path.lower().endswith((".jpg", ".jpeg", ".jpe", ".gif", ".bmp")):
                late.append((path, size, mtime))          # exiftool reads it better
            added += new
            changed += not new
            if progress and n % 200 == 199:
                progress(n + 1, len(todo))
        if late:
            found = batch([p for p, _s, _m in late])
            for path, size, mtime in late:
                if path in found:
                    try:
                        index.put(path, size, mtime, found[path], now)
                    except (UnicodeError, ValueError, sqlite3.InterfaceError):
                        pass
        gone = [p for p in known if p not in seen]
        index.forget(gone)
        index.db.execute("COMMIT")
    except BaseException:
        index.db.execute("ROLLBACK")
        raise
    return {"added": added, "changed": changed, "removed": len(gone)}


# ================================================================ describing (optional vision model)
def describe_reason(cfg: dict, model: str, on_ac: bool, locked: bool, pending: int) -> str:
    """Why the describing job does not run now ("" = it may run):
    "off" (switched off in the app or in Settings), "paused", "no_model"
    (the optional vision model is not installed), "battery", "in_use" (the
    screen is not locked: the user is at the computer), "done"."""
    if not cfg.get("describe", True):
        return "off"
    if cfg.get("paused"):
        return "paused"
    if not model:
        return "no_model"
    if not on_ac:
        return "battery"
    if not locked:
        return "in_use"
    if pending <= 0:
        return "done"
    return ""


def caption_prompt(language_name: str) -> str:
    """What the vision model is asked about a photo (English: small models
    follow English instructions better). The keywords come in the user's
    language and in English, so both kinds of search words find them."""
    lang = language_name or "English"
    both = "" if lang == "English" else " and the same keywords in English"
    return ("List 10 to 20 short keywords for this photo, separated by commas, nothing else: the place "
            "(beach, sea, mountain, snow, city, countryside, home, restaurant...), the main things, "
            "animals, how many people, the activity, the season and the time of day. Write them in "
            "%s%s. Do not guess names of people or places you cannot read." % (lang, both))


def clean_caption(text: str) -> str:
    """The model's keywords as a single short line: no markup, no
    "Keywords:" label, no repeated words."""
    text = re.sub(r"[*_#`\[\]<>]", " ", text or "")
    text = re.sub(r"^\s*\w+\s*:\s*", "", text.strip())
    seen, out = set(), []
    for piece in re.split(r"[,;\n]+", text):
        p = " ".join(piece.split()).strip(" .-")
        if p and fold(p) not in seen and len(p) <= 40:
            seen.add(fold(p))
            out.append(p)
    return ", ".join(out)[:CAPTION_MAX]


def update_todo_flag(index_counts_pending: int, cfg: dict, model: str, flag: str | None = None) -> bool:
    """The file the timer's condition looks at: present only when there is
    something to describe and describing is allowed. True when present."""
    flag = flag or TODO_FLAG
    want = index_counts_pending > 0 and cfg.get("describe", True) and not cfg.get("paused") and bool(model)
    try:
        if want:
            os.makedirs(os.path.dirname(flag), exist_ok=True)
            with open(flag, "w") as f:
                f.write("%d\n" % index_counts_pending)
        elif os.path.exists(flag):
            os.unlink(flag)
    except OSError:
        return False
    return want


def pending_count(index: Index) -> int:
    (n,) = index.db.execute("SELECT COUNT(*) FROM photos WHERE described = 0").fetchone()
    return n


# ================================================================ rotating
# EXIF orientation as (mirrored, degrees clockwise), mirror applied first
# (the meaning of the values, as exiftool describes them)
_ORIENT = {1: (False, 0), 2: (True, 0), 3: (False, 180), 4: (True, 180),
           5: (True, 270), 6: (False, 90), 7: (True, 90), 8: (False, 270)}
_ORIENT_BACK = {v: k for k, v in _ORIENT.items()}
ROTATABLE_EXTS = frozenset("jpg jpeg jpe tif tiff heic heif webp png".split())


def rotate_orientation(orientation: int, clockwise: bool = True) -> int:
    """The orientation value after turning the shown photo by 90 degrees."""
    mirrored, degrees = _ORIENT.get(orientation, (False, 0))
    return _ORIENT_BACK[(mirrored, (degrees + (90 if clockwise else 270)) % 360)]


def rotate_command(path: str, orientation: int) -> list:
    """exiftool writes only the Orientation tag: no pixel is recompressed,
    nothing is lost; the file keeps its other metadata. The path is
    absolute, so it never starts with "-"."""
    return ["exiftool", "-q", "-q", "-n", "-overwrite_original", "-Orientation=%d" % orientation,
            os.path.abspath(path)]
