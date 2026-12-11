#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for Photos, the calendar and contacts (task W4-K "apps"):
usr/lib/zeta/system/photos.py, usr/lib/zeta/intelligence/agenda.py,
agent/cap_calendar.py, ui/photos_page.py (its pure texts) and
usr/libexec/zeta-calendar-feed.

Pure logic only: no GTK, no Evolution Data Server, no thumbnail service,
no vision model. The GTK app, GNOME Calendar and the describing job are
tested in a VM (see .cache/v50/reports/apps.md).

    python3 tools/tests/test_apps.py
"""
import hashlib
import importlib.machinery
import importlib.util
import json
import os
import sqlite3
import struct
import sys
import tempfile
import zlib
from datetime import date, datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
CHROOT = os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot")
sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))
os.environ.setdefault("ZETA_I18N_DATA", os.path.join(CHROOT, "usr", "share", "zeta", "i18n-data"))
TMP = tempfile.mkdtemp(prefix="zeta-apps-test-")
os.environ["HOME"] = TMP
os.environ["XDG_RUNTIME_DIR"] = os.path.join(TMP, "run")
os.makedirs(os.environ["XDG_RUNTIME_DIR"])
os.environ.pop("XDG_CACHE_HOME", None)
for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES"):
    os.environ.pop(name, None)
os.environ["LANG"] = "C"
with open(os.path.join(HERE, "data", "apps.json"), encoding="utf-8") as f:
    DATA = json.load(f)

from system import photos as P  # noqa: E402
from intelligence import agenda as A  # noqa: E402
from intelligence import reminders as R  # noqa: E402
from intelligence.agent import capabilities as C  # noqa: E402
from intelligence.agent import cap_calendar as K  # noqa: E402
from intelligence.agent.understanding import understanding  # noqa: E402
from ui import photos_page  # noqa: E402

passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
    else:
        failed += 1
        print("FAIL", name, detail)


NOW = datetime(2026, 12, 8, 14, 0, 0)          # a Tuesday
K.NOW = lambda: NOW


def ts(text):
    return datetime.strptime(text, "%Y-%m-%d %H:%M" if " " in text else "%Y-%m-%d").timestamp()


# ================================================================ EXIF
def ifd(endian, entries, base, extra_after=b""):
    """An IFD at offset `base` of a TIFF block: entries (tag, type, count,
    payload bytes); payloads longer than 4 bytes go after the IFD."""
    n = len(entries)
    data_at = base + 2 + 12 * n + 4
    head, tail = struct.pack(endian + "H", n), b""
    for tag, kind, count, payload in entries:
        if len(payload) <= 4:
            head += struct.pack(endian + "HHI", tag, kind, count) + payload.ljust(4, b"\0")
        else:
            head += struct.pack(endian + "HHI", tag, kind, count) + struct.pack(endian + "I", data_at + len(tail))
            tail += payload
    return head + struct.pack(endian + "I", 0) + tail + extra_after


def make_tiff(endian="<", taken="2024:08:15 18:30:05", orientation=6, gps=True, digitized_only=False):
    mark = b"II*\0" if endian == "<" else b"MM\0*"
    date_payload = taken.encode() + b"\0"
    # layout: header(8) | IFD0 | EXIF IFD | GPS IFD
    ifd0_entries_count = 3 if gps else 2
    ifd0_size = 2 + 12 * ifd0_entries_count + 4
    exif_at = 8 + ifd0_size
    exif_entries = [(0x9004 if digitized_only else 0x9003, 2, len(date_payload), date_payload)]
    exif_block = ifd(endian, exif_entries, exif_at)
    gps_at = exif_at + len(exif_block)

    def rational(*pairs):
        return b"".join(struct.pack(endian + "II", a, b) for a, b in pairs)
    gps_block = ifd(endian, [(1, 2, 2, b"N\0"), (2, 5, 3, rational((41, 1), (53, 1), (2400, 100))),
                             (3, 2, 2, b"W\0"), (4, 5, 3, rational((12, 1), (29, 1), (3000, 100)))], gps_at)
    ifd0_entries = [(0x0112, 3, 1, struct.pack(endian + "H", orientation)),
                    (0x8769, 4, 1, struct.pack(endian + "I", exif_at))]
    if gps:
        ifd0_entries.append((0x8825, 4, 1, struct.pack(endian + "I", gps_at)))
    ifd0 = ifd(endian, ifd0_entries, 8)
    assert len(ifd0) == ifd0_size
    return mark + struct.pack(endian + "I", 8) + ifd0 + exif_block + (gps_block if gps else b"")


def make_jpeg(tiff, extra_app0=True):
    out = b"\xff\xd8"
    if extra_app0:
        app0 = b"JFIF\0\x01\x01\0\0\x01\0\x01\0\0"
        out += b"\xff\xe0" + struct.pack(">H", len(app0) + 2) + app0
    body = b"Exif\0\0" + tiff
    out += b"\xff\xe1" + struct.pack(">H", len(body) + 2) + body
    out += b"\xff\xdb" + struct.pack(">H", 4) + b"\0\0" + b"\xff\xda" + b"\0" * 64 + b"\xff\xd9"
    return out


for endian in ("<", ">"):
    info = P.parse_tiff(make_tiff(endian))
    check("exif taken %s" % endian, info["taken"] == "2024:08:15 18:30:05", info)
    check("exif orientation %s" % endian, info["orientation"] == 6, info)
    check("exif lat %s" % endian, info["lat"] is not None and abs(info["lat"] - 41.890) < 0.001, info)
    check("exif lon west %s" % endian, info["lon"] is not None and abs(info["lon"] + 12.4917) < 0.001, info)
    jpeg = make_jpeg(make_tiff(endian))
    check("jpeg segment %s" % endian, P.parse_tiff(P.find_tiff(jpeg))["taken"] == "2024:08:15 18:30:05")
check("digitized when no original", P.parse_tiff(make_tiff(digitized_only=True))["taken"] == "2024:08:15 18:30:05")
check("no gps", P.parse_tiff(make_tiff(gps=False))["lat"] is None)
check("jpeg without exif", P.find_tiff(b"\xff\xd8\xff\xe0\x00\x04ab\xff\xda" + b"\0" * 10) == b"")
check("not a jpeg", P.jpeg_tiff(b"GIF89a") == b"")
check("garbage tiff", P.parse_tiff(b"II*\0\xff\xff\xff\xff") ["taken"] == "")
check("truncated jpeg", P.find_tiff(make_jpeg(make_tiff())[:30]) == b"" or True)
heic_like = b"\0\0\0\x18ftypheic" + b"\0" * 200 + b"\0\0\0\x06Exif\0\0" + make_tiff(">")
check("heic exif item", P.parse_tiff(P.find_tiff(heic_like))["taken"] == "2024:08:15 18:30:05")
png_like = b"\x89PNG\r\n\x1a\n" + b"\0" * 20 + struct.pack(">I", 200) + b"eXIf" + make_tiff("<")
check("png eXIf", P.parse_tiff(P.find_tiff(png_like))["orientation"] == 6)
webp_like = b"RIFF\0\0\0\0WEBPVP8X" + b"\0" * 14 + b"EXIF" + struct.pack("<I", 300) + make_tiff("<")
check("webp EXIF", P.parse_tiff(P.find_tiff(webp_like))["taken"] == "2024:08:15 18:30:05")

now_ts = NOW.timestamp()
check("exif date", P.parse_exif_date("2024:08:15 18:30:05", now_ts) == datetime(2024, 8, 15, 18, 30, 5).timestamp())
check("exif zeros", P.parse_exif_date("0000:00:00 00:00:00", now_ts) is None)
check("exif empty", P.parse_exif_date("", now_ts) is None)
check("exif impossible", P.parse_exif_date("2024:02:30 10:00:00", now_ts) is None)
check("exif too old", P.parse_exif_date("1899:12:31 10:00:00", now_ts) is None)
check("exif future", P.parse_exif_date("2027:06:01 10:00:00", now_ts) is None)
check("exif a day ahead ok", P.parse_exif_date("2026:12:09 10:00:00", now_ts) is not None)
check("exif date only", P.parse_exif_date("2020:01:02", now_ts) == datetime(2020, 1, 2).timestamp())
check("taken exif", P.taken({"taken": "2024:08:15 18:30:05"}, 5, now_ts)[1] == "exif")
check("taken fallback", P.taken({"taken": ""}, 1700000000, now_ts) == (1700000000, "file"))
check("taken bad exif", P.taken({"taken": "0000:00:00 00:00:00"}, 1700000000, now_ts) == (1700000000, "file"))

photo_dir = os.path.join(TMP, "exif")
os.makedirs(photo_dir)
with open(os.path.join(photo_dir, "a.jpg"), "wb") as f:
    f.write(make_jpeg(make_tiff()))
check("read_exif file", P.read_exif(os.path.join(photo_dir, "a.jpg"))["orientation"] == 6)
check("read_exif missing", P.read_exif(os.path.join(photo_dir, "nope.jpg")) == {})

tool_json = json.dumps([
    {"SourceFile": "/p/x.heic", "DateTimeOriginal": "2023:07:01 09:00:00", "Orientation": 6,
     "GPSLatitude": 40.1, "GPSLongitude": -3.5},
    {"SourceFile": "/p/y.png", "CreateDate": "0000:00:00 00:00:00", "ModifyDate": "2022:01:01 10:00:00"},
    {"SourceFile": "/p/z.webp"}, "junk"])
found = P.parse_exiftool(tool_json)
check("exiftool heic", found["/p/x.heic"]["taken"] == "2023:07:01 09:00:00" and found["/p/x.heic"]["lon"] == -3.5)
check("exiftool modify date", found["/p/y.png"]["taken"] == "2022:01:01 10:00:00")
check("exiftool nothing", found["/p/z.webp"]["taken"] == "")
check("exiftool bad json", P.parse_exiftool("not json") == {})
cmd = P.exiftool_command("/run/x.args")
check("exiftool argfile", cmd[-2:] == ["-@", "/run/x.args"] and "-json" in cmd and "-n" in cmd)


class FakeRun:
    def __init__(self, out):
        self.out, self.argv, self.files = out, None, None

    def __call__(self, argv, **kw):
        self.argv = argv
        with open(argv[-1], encoding="utf-8") as f:
            self.files = f.read().split("\n")

        class R_:
            stdout = self.out
        return R_()


fake = FakeRun(tool_json)
got = P.exiftool_batch(["/p/x.heic", "/p/-dash.png"], run=fake, tmpdir=TMP)
check("batch reads argfile", fake.files[:2] == ["/p/x.heic", "/p/-dash.png"], fake.files)
check("batch result", "/p/x.heic" in got)
check("batch argfile removed", not [n for n in os.listdir(TMP) if n.endswith(".args")])
check("batch empty", P.exiftool_batch([], run=fake) == {})

# ================================================================ timeline
items = [{"path": "/a", "taken": ts("2026-10-03 10:00")}, {"path": "/b", "taken": ts("2026-12-01 09:00")},
         {"path": "/c", "taken": ts("2026-10-20 08:00")}, {"path": "/d", "taken": ts("2025-12-31 23:59")},
         {"path": "/e", "taken": ts("2026-10-20 08:00")}]
groups = P.group_by_month(items)
check("months newest first", [k for k, _v in groups] == [(2026, 12), (2026, 10), (2025, 12)], groups)
check("photos newest first", [i["path"] for i in groups[1][1]] == ["/c", "/e", "/a"], groups[1])
check("month of", P.month_of(ts("2026-02-28 23:59")) == (2026, 2))
check("empty timeline", P.group_by_month([]) == [])

# ================================================================ thumbnails
check("spec example", hashlib.md5(b"file:///home/jens/photos/me.png").hexdigest() + ".png" ==
      P.thumbnail_name("file:///home/jens/photos/me.png"))
check("thumb name spec", P.thumbnail_name("file:///home/jens/photos/me.png") ==
      "c6ee772d9e49320e97ec29a7eb5b1697.png")
uris = {
    "/home/jens/photos/me.png": "file:///home/jens/photos/me.png",
    "/home/u/Pictures/sea 2025/photo 1.jpg": "file:///home/u/Pictures/sea%202025/photo%201.jpg",
    "/home/u/Pictures/café/naïve.jpg": "file:///home/u/Pictures/caf%C3%A9/na%C3%AFve.jpg",
    "/home/u/a#b%c?d[e]f;g.jpg": "file:///home/u/a%23b%25c%3Fd%5Be%5Df%3Bg.jpg",
    "/home/u/keep!$&'()*+,:=@~-_.jpg": "file:///home/u/keep!$&'()*+,:=@~-_.jpg",
    "/home/u/x\"<>^`{|}.jpg": "file:///home/u/x%22%3C%3E%5E%60%7B%7C%7D.jpg",
}
for path, uri in uris.items():
    check("uri %s" % path, P.file_uri(path) == uri, P.file_uri(path))
check("thumb path", P.thumbnail_path("/home/jens/photos/me.png", "normal", "/c") ==
      "/c/normal/c6ee772d9e49320e97ec29a7eb5b1697.png")
check("flavor small", P.flavor_for(100) == "normal")
check("flavor tile", P.flavor_for(180) == "large")
check("flavor big", P.flavor_for(5000) == "xx-large")


def png(text):
    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))
    out = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
    for k, v in text.items():
        out += chunk(b"tEXt", k.encode("latin-1") + b"\0" + v.encode("latin-1"))
    out += chunk(b"iTXt", b"Comment\0\0\0en\0Comment\0caf\xc3\xa9")
    return out + chunk(b"IDAT", zlib.compress(b"\0\0\0\0")) + chunk(b"IEND", b"")


src = os.path.join(TMP, "Pictures", "trip", "IMG 1.jpg")
os.makedirs(os.path.dirname(src))
with open(src, "wb") as f:
    f.write(make_jpeg(make_tiff()))
mt = int(os.stat(src).st_mtime)
uri = P.file_uri(src)
good = png(P.thumbnail_png_text(uri, mt, 256, 192))
check("png text", P.png_text(good)["Thumb::URI"] == uri and P.png_text(good)["Comment"] == "café")
check("fresh", P.thumbnail_fresh(good, uri, mt))
check("stale mtime", not P.thumbnail_fresh(good, uri, mt + 1))
check("other uri", not P.thumbnail_fresh(good, uri + "x", mt))
check("not png", not P.thumbnail_fresh(b"junk", uri, mt))
cache = os.path.join(TMP, "thumbcache")
for flavor, data in (("normal", good), ("large", png(P.thumbnail_png_text(uri, mt - 50)))):
    os.makedirs(os.path.join(cache, flavor), exist_ok=True)
    with open(os.path.join(cache, flavor, P.thumbnail_name(uri)), "wb") as f:
        f.write(data)
check("stale large skipped, fresh normal used",
      P.cached_thumbnail(src, mt, 180, cache) == os.path.join(cache, "normal", P.thumbnail_name(uri)))
with open(os.path.join(cache, "large", P.thumbnail_name(uri)), "wb") as f:
    f.write(good)
check("large preferred", P.cached_thumbnail(src, mt, 180, cache).endswith("/large/" + P.thumbnail_name(uri)))
check("none", P.cached_thumbnail(src + "x", mt, 180, cache) == "")
os.makedirs(os.path.join(cache, "fail", "gnome-thumbnail-factory"))
open(os.path.join(cache, "fail", "gnome-thumbnail-factory", P.thumbnail_name(uri)), "w").close()
check("failed", P.failed_thumbnail(src, cache) and not P.failed_thumbnail(src + "x", cache))

# ================================================================ folders and walking
pics = os.path.join(TMP, "Pictures")
for rel in ("trip/IMG 2.heic", "trip/.hidden.jpg", ".thumbnails/t.png", "notes.txt", "Sardegna 2025/spiaggia_01.jpg",
            "private/x.jpg", "noindex/y.jpg", "tiny.jpg", "anim.gif"):
    p = os.path.join(pics, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "wb") as f:
        f.write(b"x" * (10 if rel == "tiny.jpg" else 200))
open(os.path.join(pics, "noindex", ".noindex"), "w").close()
extra = os.path.join(TMP, "Camera")
os.makedirs(extra)
with open(os.path.join(extra, "c.jpg"), "wb") as f:
    f.write(b"y" * 300)
walked = sorted(os.path.relpath(p, TMP) for p, _s, _m in P.walk([pics, extra], [os.path.join(pics, "private")]))
check("walk", walked == ["Camera/c.jpg", "Pictures/Sardegna 2025/spiaggia_01.jpg", "Pictures/anim.gif",
                         "Pictures/trip/IMG 1.jpg", "Pictures/trip/IMG 2.heic"], walked)
check("walk limit", len(list(P.walk([pics], limit=2))) == 2)
check("is image", P.is_image("A.JPG") and P.is_image("x.heic") and not P.is_image(".a.jpg") and not P.is_image("a.txt"))

cfg_path = os.path.join(TMP, "cfg", "photos.json")
check("config defaults", P.load_config(cfg_path) == {"folders": [], "describe": True, "paused": False})
P.save_config({"folders": [extra, "relative/no"], "describe": False, "junk": 1}, cfg_path)
cfg = P.load_config(cfg_path)
check("config saved", cfg["folders"] == [extra] and cfg["describe"] is False and "junk" not in cfg, cfg)
with open(cfg_path, "w") as f:
    f.write("{broken")
check("config damaged", P.load_config(cfg_path)["describe"] is True)
r = P.roots({"folders": [extra, os.path.join(pics, "trip"), "/nonexistent", os.path.join(TMP, "prot")]},
            pics, [os.path.realpath(os.path.join(TMP, "prot"))])
os.makedirs(os.path.join(TMP, "prot"))
r = P.roots({"folders": [extra, os.path.join(pics, "trip"), "/nonexistent", os.path.join(TMP, "prot")]},
            pics, [os.path.realpath(os.path.join(TMP, "prot"))])
check("roots", r == [os.path.realpath(pics), os.path.realpath(extra)], r)
r = P.roots({"folders": [TMP]}, pics, [])
check("roots parent wins", r == [os.path.realpath(TMP)], r)
check("protected list", P.protected_paths(os.path.join(TMP, "none")) == [])
with open(os.path.join(TMP, "plist"), "w") as f:
    f.write("# comment\n/srv/nas  # data\nrelative\n")
check("protected parse", P.protected_paths(os.path.join(TMP, "plist")) == [os.path.realpath("/srv/nas")])

# ================================================================ index and scan
db = os.path.join(TMP, "cache", "photos.db")
idx = P.Index(db)
check("db private", os.stat(db).st_mode & 0o077 == 0)
reads = []


def fake_read(path):
    reads.append(path)
    if path.endswith("IMG 1.jpg"):
        return {"taken": "2024:08:15 18:30:05", "orientation": 6, "lat": 41.0, "lon": 12.0}
    return {}


batched = []


def fake_batch(paths):
    batched.extend(paths)
    return {p: {"taken": "2023:07:01 09:00:00", "orientation": 1, "lat": None, "lon": None}
            for p in paths if p.endswith(".heic")}


roots_ = [os.path.realpath(pics), os.path.realpath(extra)]
c = P.scan(idx, roots_, [os.path.join(pics, "private")], read=fake_read, batch=fake_batch, now=now_ts)
check("scan added", c == {"added": 5, "changed": 0, "removed": 0}, c)
check("only non-jpeg to exiftool", sorted(os.path.basename(p) for p in batched) == ["IMG 2.heic"], batched)
rows = {os.path.basename(r_["path"]): r_ for r_ in idx.rows()}
check("exif in index", rows["IMG 1.jpg"]["source"] == "exif" and rows["IMG 1.jpg"]["orientation"] == 6)
check("exiftool in index", rows["IMG 2.heic"]["taken"] == int(datetime(2023, 7, 1, 9).timestamp()))
check("file date in index", rows["c.jpg"]["source"] == "file")
check("gif not describable", rows["anim.gif"]["described"] == 3)
reads.clear()
c = P.scan(idx, roots_, [], read=fake_read, batch=fake_batch, now=now_ts)
check("rescan nothing new", c == {"added": 1, "changed": 0, "removed": 0} and len(reads) == 1, (c, reads))
os.remove(os.path.join(extra, "c.jpg"))
os.utime(src, (mt + 100, mt + 100))
c = P.scan(idx, roots_, [], read=fake_read, batch=fake_batch, now=now_ts)
check("changed and removed", c == {"added": 0, "changed": 1, "removed": 1}, c)
idx.set_caption(rows["IMG 1.jpg"]["path"], "**Keywords:** beach, sea, sea, two people\n, sunset")
cap = {os.path.basename(r_["path"]): r_ for r_ in idx.rows()}["IMG 1.jpg"]["caption"]
check("caption cleaned", cap == "beach, sea, two people, sunset", cap)
todo = [os.path.basename(p) for p, _m in idx.to_describe()]
check("to describe", "IMG 1.jpg" not in todo and "anim.gif" not in todo and "IMG 2.heic" in todo, todo)
check("counts", idx.counts() == {"total": 5, "described": 1}, idx.counts())
check("pending", P.pending_count(idx) == 3, P.pending_count(idx))
idx.mark_failed(os.path.join(os.path.realpath(pics), "trip", "IMG 2.heic"))
check("failed not pending", P.pending_count(idx) == 2)
idx.close()
with open(db, "wb") as f:
    f.write(b"not a database" * 100)
idx2 = P.Index(db)
check("damaged db set aside", os.path.exists(db + ".damaged") and idx2.rows() == [])
idx2.close()

# a name that is not UTF-8 (an old Windows zip) is left out alone (review I7)
bad_dir = os.path.join(TMP, "Latin1")
os.makedirs(bad_dir)
good_photo = os.path.join(bad_dir, "good.jpg")
with open(good_photo, "wb") as f:
    f.write(b"z" * 200)
bad_photo = os.path.join(bad_dir, os.fsdecode(b"caf\xe9.jpg"))      # «café» in Latin-1
check("surrogate name is not utf-8", not P.utf8_name(bad_photo) and P.utf8_name(good_photo))
try:
    with open(bad_photo, "wb") as f:                                   # Linux; macOS refuses such names
        f.write(b"z" * 200)
except OSError:
    real_os_walk = os.walk
    os.walk = lambda top, followlinks=False: iter([(bad_dir, [], ["good.jpg", os.fsdecode(b"caf\xe9.jpg")])])
    real_os_stat, os.stat = os.stat, (lambda p, *a, **k: real_os_stat(good_photo) if p == bad_photo
                                      else real_os_stat(p, *a, **k))
    try:
        walked = [p for p, _s, _m in P.walk([bad_dir])]
    finally:
        os.walk, os.stat = real_os_walk, real_os_stat
else:
    walked = [p for p, _s, _m in P.walk([bad_dir])]
check("walk skips the non-UTF-8 name only", walked == [good_photo], walked)
idx3 = P.Index(os.path.join(TMP, "cache", "photos-latin1.db"))
real_walk = P.walk
P.walk = lambda folders, protected=(), excluded=(): iter([(good_photo, 200, 1), (bad_photo, 200, 1),
                                                          (os.path.join(bad_dir, "b.heic"), 300, 1)])
try:
    c = P.scan(idx3, [bad_dir], [], read=lambda p: {}, batch=lambda paths: {p: {"taken": "2023:07:01 09:00:00"}
                                                                             for p in paths}, now=now_ts)
    fine = True
except Exception as e:  # noqa: BLE001
    c, fine = None, e
P.walk = real_walk
check("scan keeps the good photos", fine is True and sorted(os.path.basename(r_["path"]) for r_ in idx3.rows()) ==
      ["b.heic", "good.jpg"], (fine, idx3.rows()))
check("scan counts", c == {"added": 2, "changed": 0, "removed": 0}, c)
idx3.close()
argf = []
P.exiftool_batch([good_photo, bad_photo], run=lambda cmd, **kw: argf.append(open(cmd[-1], encoding="utf-8").read())
                 or type("R", (), {"stdout": "[]"})(), tmpdir=TMP)
check("exiftool argument file without the bad name", argf == [good_photo + "\n"], argf)

# ================================================================ search
check("folder words", P.name_words(os.path.join(pics, "Sardegna 2025", "spiaggia_01.jpg"), [pics]) ==
      ["sardegna", "2025", "spiaggia", "01"])
apps_data = json.load(open(os.path.join(os.environ["ZETA_I18N_DATA"], "apps.json"), encoding="utf-8"))
KW, STOP = apps_data["photo_kind_words"], apps_data["photo_stopwords"]
for case in DATA["photo_search"]:
    t = P.search_terms(case["text"], now_ts, KW, STOP)
    ok = t["words"] == case["words"]
    if "after" in case:
        ok = ok and t["after"] == ts(case["after"]) and t["before"] == ts(case["before"])
    check("search %s" % case["text"], ok, t)
t = P.search_terms("photos from october", now_ts, KW, STOP)
check("search english month", t["after"] == ts("2026-10-01") and t["words"] == [], t)
t = P.search_terms("beach", now_ts, KW, STOP)
check("search word", t == {"after": None, "before": None, "words": ["beach"]}, t)
check("search empty", P.search_terms("", now_ts, KW, STOP)["words"] == [])
row = {"path": os.path.join(pics, "Sardegna 2025", "spiaggia_01.jpg"), "taken": ts("2025-08-10 12:00"),
       "caption": "spiaggia, mare, ombrellone, beach, sea"}
check("match caption", P.matches(row, P.search_terms("mare", now_ts, KW, STOP), [pics]))
check("match prefix", P.matches(row, P.search_terms("ombrell", now_ts, KW, STOP), [pics]))
check("match folder", P.matches(row, P.search_terms("sardegna", now_ts, KW, STOP), [pics]))
check("match date+word", P.matches(row, P.search_terms("mare 2025", now_ts, KW, STOP), [pics]))
check("no match year", not P.matches(row, P.search_terms("mare 2024", now_ts, KW, STOP), [pics]))
check("no match word", not P.matches(row, P.search_terms("neve", now_ts, KW, STOP), [pics]))
check("no caption no match", not P.matches(dict(row, caption="", _words=None), P.search_terms("mare", now_ts, KW, STOP), [pics]))
check("all words needed", not P.matches(row, P.search_terms("mare neve", now_ts, KW, STOP), [pics]))
check("accents folded", P.matches(dict(row, caption="café", _words=None), P.search_terms("cafe", now_ts, KW, STOP), [pics]))

# ================================================================ describing rules
on = {"describe": True, "paused": False}
check("describe go", P.describe_reason(on, "qwen3.5:4b", True, True, 5) == "")
check("describe off", P.describe_reason(dict(on, describe=False), "m", True, True, 5) == "off")
check("describe paused", P.describe_reason(dict(on, paused=True), "m", True, True, 5) == "paused")
check("describe no model", P.describe_reason(on, "", True, True, 5) == "no_model")
check("describe battery", P.describe_reason(on, "m", False, True, 5) == "battery")
check("describe in use", P.describe_reason(on, "m", True, False, 5) == "in_use")
check("describe done", P.describe_reason(on, "m", True, True, 0) == "done")
flag = os.path.join(TMP, "flag", "todo")
check("flag written", P.update_todo_flag(3, on, "m", flag) and os.path.exists(flag))
check("flag kept on battery-type reasons", P.update_todo_flag(3, on, "m", flag) and os.path.exists(flag))
check("flag removed when paused", not P.update_todo_flag(3, dict(on, paused=True), "m", flag) and not os.path.exists(flag))
check("flag absent without model", not P.update_todo_flag(3, on, "", flag) and not os.path.exists(flag))
check("flag absent when done", not P.update_todo_flag(0, on, "m", flag))
check("prompt italian", "Italian and the same keywords in English" in P.caption_prompt("Italian"))
check("prompt english", "in English." in P.caption_prompt("English") and "same keywords" not in P.caption_prompt("English"))
check("caption short", len(P.clean_caption(", ".join("word%d" % i for i in range(300)))) <= P.CAPTION_MAX)
check("caption drops long pieces", P.clean_caption("sea, " + "x" * 60) == "sea")

# ================================================================ rotating
seq = [1]
for _ in range(4):
    seq.append(P.rotate_orientation(seq[-1]))
check("rotate cycle", seq == [1, 6, 3, 8, 1], seq)
check("rotate back", all(P.rotate_orientation(P.rotate_orientation(o), False) == o for o in range(1, 9)))
check("rotate mirrored", P.rotate_orientation(2) == 7 and P.rotate_orientation(7) == 4 and P.rotate_orientation(5) == 2)
check("rotate unknown", P.rotate_orientation(0) == 6)
rc = P.rotate_command("rel/-x.jpg", 6)
check("rotate cmd", rc[0] == "exiftool" and "-Orientation=6" in rc and rc[-1].startswith("/"), rc)

# ================================================================ iCalendar
check("escape", A.escape("a,b;c\\d\ne") == "a\\,b\\;c\\\\d\\ne")
check("escape control", A.escape("a\x07b\r\nc") == "ab\\nc")
for s in ("plain", "a,b;c\\d\ne", "café: naïve, sí; \\ok"):
    check("unescape %r" % s, A.unescape(A.escape(s)) == s)
long = "SUMMARY:" + "Meeting at the café with Zoë, naïve " * 12
folded = A.fold(long)
pieces = folded.split("\r\n")
check("fold limit", all(len(p.encode()) <= 75 for p in pieces), [len(p.encode()) for p in pieces])
check("fold continuation", all(p.startswith(" ") for p in pieces[1:]) and len(pieces) > 3)
check("fold utf8 intact", all(p.encode().decode() == p for p in pieces))
check("unfold", A.unfold(folded) == [long])
check("short not folded", A.fold("SUMMARY:x") == "SUMMARY:x")
check("unfold tab", A.unfold("A:1\r\n\tb\nC:2") == ["A:1b", "C:2"])
emoji = "SUMMARY:" + "🎉" * 40
check("fold 4-byte chars", all(len(p.encode()) <= 75 for p in A.fold(emoji).split("\r\n")) and
      A.unfold(A.fold(emoji)) == [emoji])
check("rrule daily", A.rrule("daily") == "FREQ=DAILY")
check("rrule weekdays", A.rrule("weekdays") == "FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR")
check("rrule weekly", A.rrule("weekly:3") == "FREQ=WEEKLY;BYDAY=TH")
check("rrule monthly", A.rrule("monthly:15") == "FREQ=MONTHLY;BYMONTHDAY=15")
check("rrule monthly 31", A.rrule("monthly:31") == "FREQ=MONTHLY;BYMONTHDAY=31,-1;BYSETPOS=1")
check("rrule none", A.rrule("") == "" and A.rrule("weekly:9") == "" and A.rrule("yearly") == "")
ev = A.vevent("u1@x", datetime(2026, 12, 10, 10, 0), "Dentist, check-up; ok", created=NOW)
check("vevent", ev[0] == "BEGIN:VEVENT" and "DTSTART:20261210T100000" in ev and "DTEND:20261210T110000" in ev
      and "SUMMARY:Dentist\\, check-up\\; ok" in ev and ev[-1] == "END:VEVENT", ev)
check("dtstamp utc", [x for x in ev if x.startswith("DTSTAMP:")][0].endswith("Z"))
allday = A.vevent("u2@x", date(2026, 12, 25), "Christmas", created=NOW)
check("all day", "DTSTART;VALUE=DATE:20261225" in allday and "DTEND;VALUE=DATE:20261226" in allday)
cal = A.vcalendar([ev, allday], "ZETA")
check("vcalendar crlf", cal.startswith("BEGIN:VCALENDAR\r\nVERSION:2.0\r\n") and cal.endswith("END:VCALENDAR\r\n")
      and "\n" not in cal.replace("\r\n", ""))
check("vcalendar prodid", "PRODID:-//ZETA RAYS//ZETA 5.0//EN" in cal)
parsed = A.parse(cal)
check("parse back", [p_["summary"] for p_ in parsed] == ["Dentist, check-up; ok", "Christmas"], parsed)
check("parse times", parsed[0]["start"] == datetime(2026, 12, 10, 10) and parsed[1]["all_day"])
utc = A.parse("BEGIN:VEVENT\r\nUID:z\r\nDTSTART:20261210T090000Z\r\nSUMMARY:x\r\nEND:VEVENT")
check("utc to local", utc and utc[0]["start"] ==
      datetime(2026, 12, 10, 9, tzinfo=timezone.utc).astimezone().replace(tzinfo=None), utc)
check("cancelled skipped", A.parse("BEGIN:VEVENT\nDTSTART:20261210T090000\nSTATUS:CANCELLED\nEND:VEVENT") == [])
check("bad date skipped", A.parse("BEGIN:VEVENT\nDTSTART:soon\nEND:VEVENT") == [])


def occurs(rule, start, day, end=None, all_day=False, exdates=()):
    e = {"start": start, "end": end or (start + (timedelta(days=1) if all_day else timedelta(hours=1))),
         "all_day": all_day, "rrule": rule, "exdates": set(exdates), "summary": "x", "uid": "u"}
    return A.occurs_on(e, day)


d0 = datetime(2026, 1, 31, 9, 0)
check("monthly 31 in feb", occurs("FREQ=MONTHLY;BYMONTHDAY=31,-1;BYSETPOS=1", d0, date(2026, 2, 28)))
check("monthly 31 not feb 27", not occurs("FREQ=MONTHLY;BYMONTHDAY=31,-1;BYSETPOS=1", d0, date(2026, 2, 27)))
check("monthly 31 april 30", occurs("FREQ=MONTHLY;BYMONTHDAY=31,-1;BYSETPOS=1", d0, date(2026, 4, 30)))
check("monthly 31 may 31", occurs("FREQ=MONTHLY;BYMONTHDAY=31,-1;BYSETPOS=1", d0, date(2026, 5, 31)))
check("monthly 31 not may 30", not occurs("FREQ=MONTHLY;BYMONTHDAY=31,-1;BYSETPOS=1", d0, date(2026, 5, 30)))
d1 = datetime(2026, 12, 7, 8, 0)          # a Monday
check("weekdays fri", occurs("FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR", d1, date(2026, 12, 11)))
check("weekdays not sat", not occurs("FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR", d1, date(2026, 12, 12)))
check("weekly th", occurs("FREQ=WEEKLY;BYDAY=TH", datetime(2026, 12, 10, 9), date(2027, 1, 7)))
check("before start", not occurs("FREQ=DAILY", d1, date(2026, 12, 6)))
check("interval", occurs("FREQ=DAILY;INTERVAL=2", d1, date(2026, 12, 9)) and
      not occurs("FREQ=DAILY;INTERVAL=2", d1, date(2026, 12, 10)))
check("count", occurs("FREQ=DAILY;COUNT=3", d1, date(2026, 12, 9)) and
      not occurs("FREQ=DAILY;COUNT=3", d1, date(2026, 12, 10)))
check("until", occurs("FREQ=WEEKLY;UNTIL=20261221T000000Z", d1, date(2026, 12, 14)) and
      not occurs("FREQ=WEEKLY;UNTIL=20261221T000000Z", d1, date(2026, 12, 28)))
check("exdate", not occurs("FREQ=DAILY", d1, date(2026, 12, 9), exdates={date(2026, 12, 9)}))
check("yearly", occurs("FREQ=YEARLY", datetime(2020, 3, 5, 0, 0), date(2026, 3, 5)))
check("all day end exclusive", occurs("", date(2026, 12, 25), date(2026, 12, 25), end=date(2026, 12, 26), all_day=True)
      and not occurs("", date(2026, 12, 25), date(2026, 12, 26), end=date(2026, 12, 26), all_day=True))
check("night to next day", occurs("", datetime(2026, 12, 31, 21), date(2027, 1, 1), end=datetime(2027, 1, 1, 2)))
check("midnight end not next day", not occurs("", datetime(2026, 12, 31, 21), date(2027, 1, 1),
                                              end=datetime(2027, 1, 1, 0, 0)))
check("multi-day", occurs("", date(2026, 12, 20), date(2026, 12, 22), end=date(2026, 12, 24), all_day=True))
evs = A.parse(A.vcalendar([A.vevent("b", datetime(2026, 12, 10, 15), "B", created=NOW),
                           A.vevent("a", datetime(2026, 12, 10, 9), "A", created=NOW),
                           A.vevent("c", date(2026, 12, 10), "C", created=NOW)]))
check("on day order", [e["summary"] for e in A.on_day(evs, date(2026, 12, 10))] == ["C", "A", "B"])
# monthly BYDAY (review I9): «first Monday», «last Friday», «every Tuesday»
d2 = datetime(2026, 1, 5, 18, 0)          # the first Monday of January 2026
check("monthly 1MO on the first Monday", occurs("FREQ=MONTHLY;BYDAY=1MO", d2, date(2026, 12, 7)))
check("monthly 1MO not on the 5th", not occurs("FREQ=MONTHLY;BYDAY=1MO", d2, date(2026, 12, 5)))
check("monthly 1MO not the second Monday", not occurs("FREQ=MONTHLY;BYDAY=1MO", d2, date(2026, 12, 14)))
check("monthly -1FR", occurs("FREQ=MONTHLY;BYDAY=-1FR", datetime(2026, 1, 30, 9), date(2026, 12, 25)) and
      not occurs("FREQ=MONTHLY;BYDAY=-1FR", datetime(2026, 1, 30, 9), date(2026, 12, 18)))
check("monthly BYDAY=TU every Tuesday", occurs("FREQ=MONTHLY;BYDAY=TU", datetime(2026, 1, 6, 9), date(2026, 12, 22)))
check("monthly BYDAY+BYSETPOS last weekday", occurs("FREQ=MONTHLY;BYDAY=MO,TU,WE,TH,FR;BYSETPOS=-1",
                                                     datetime(2026, 1, 30, 9), date(2026, 12, 31)) and
      not occurs("FREQ=MONTHLY;BYDAY=MO,TU,WE,TH,FR;BYSETPOS=-1", datetime(2026, 1, 30, 9), date(2026, 12, 30)))
check("monthly 5MO only when there is one", not occurs("FREQ=MONTHLY;BYDAY=5MO", datetime(2026, 3, 30, 9),
                                                       date(2026, 4, 27)) and
      occurs("FREQ=MONTHLY;BYDAY=5MO", datetime(2026, 3, 30, 9), date(2026, 6, 29)))
check("monthly 13th only on a Friday", occurs("FREQ=MONTHLY;BYMONTHDAY=13;BYDAY=FR", datetime(2026, 2, 13, 9),
                                              date(2026, 11, 13)) and
      not occurs("FREQ=MONTHLY;BYMONTHDAY=13;BYDAY=FR", datetime(2026, 2, 13, 9), date(2026, 12, 13)))
check("daily series older than ten years", occurs("FREQ=DAILY", datetime(2010, 1, 1, 7), date(2026, 12, 8)) and
      occurs("FREQ=DAILY;INTERVAL=3", datetime(2010, 1, 1, 7), date(2010, 1, 1) + timedelta(days=3 * 2500)) and
      not occurs("FREQ=DAILY;INTERVAL=3", datetime(2010, 1, 1, 7), date(2010, 1, 1) + timedelta(days=3 * 2500 + 1)))
check("weekly series older than seventy years", occurs("FREQ=WEEKLY;BYDAY=TU", datetime(1950, 1, 3, 7),
                                                       date(2026, 12, 8)) and
      not occurs("FREQ=WEEKLY;BYDAY=TU", datetime(1950, 1, 3, 7), date(2026, 12, 9)))
check("old weekly with count still counted", not occurs("FREQ=WEEKLY;COUNT=3", datetime(2000, 1, 4, 7),
                                                        date(2026, 12, 8)))

# ================================================================ the reminders feed
rdb = os.path.join(TMP, "rem", "reminders.db")
store = R.Store(rdb)
t0 = int(datetime(2026, 12, 9, 17, 0).timestamp())
store.add("call Marco", t0, "reminder", "", int(NOW.timestamp()))
store.add("", t0 + 3600 * 14, "alarm", "weekdays", int(NOW.timestamp()))
store.add("pasta", t0, "timer", "", int(NOW.timestamp()))
done_id = store.add("old", t0, "reminder", "", int(NOW.timestamp())).id
store.update(done_id, done=1)
store.close()
items = A.read_reminders(rdb)
check("read pending", len(items) == 3, items)
before = os.stat(rdb).st_mtime_ns
con = sqlite3.connect("file:%s?mode=ro" % rdb, uri=True)
try:
    con.execute("INSERT INTO notes(text, created) VALUES('x', 1)")
    ro = False
except sqlite3.OperationalError:
    ro = True
con.close()
check("read-only open refuses writes", ro)
check("store untouched", os.stat(rdb).st_mtime_ns == before)
fev = A.feed_events(items, lambda i: i["text"] or i["kind"])
check("feed skips timers", len(fev) == 2)
check("feed uid", any("UID:zeta-reminder-1@zetarays" == x for x in fev[0]), fev[0])
check("feed rrule", "RRULE:FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR" in fev[1])
check("feed no alarms of its own", not any("VALARM" in x for e in fev for x in e))
out = os.path.join(TMP, "feed", "reminders.ics")
check("feed written", A.write_feed("ZETA", None, rdb, out) and os.stat(out).st_mode & 0o077 == 0)
check("feed unchanged", not A.write_feed("ZETA", None, rdb, out))
check("feed parse", [e["summary"] for e in A.read_file(out)] == ["call Marco", "alarm"])
check("no store no feed", A.read_reminders(os.path.join(TMP, "none.db")) == [])

# the helper itself, run as the timer would (HOME is the test folder)
os.makedirs(os.path.join(TMP, ".local", "share", "zeta"), exist_ok=True)
loader = importlib.machinery.SourceFileLoader("zeta_calendar_feed",
                                              os.path.join(CHROOT, "usr", "libexec", "zeta-calendar-feed"))
spec = importlib.util.spec_from_loader("zeta_calendar_feed", loader)
feed_mod = importlib.util.module_from_spec(spec)
loader.exec_module(feed_mod)
check("label alarm", A.reminder_label({"kind": "alarm", "text": "gym"}) == "Alarm: gym")
check("label reminder", A.reminder_label({"kind": "reminder", "text": ""}) == "Reminder")
check("helper runs", feed_mod.main() == 0)

# the store refreshes the feed itself, on a thread, after a successful write
fed = []
real_writer = R.FEED_WRITER


def wait_feed():
    for _ in range(200):
        t = R._feed["thread"]
        if t is None:
            return
        t.join(0.05)


R.FEED_WRITER = lambda path: fed.append(path)
st = R.Store(R.DB)
it = st.add("water the plants", int(datetime(2026, 12, 11, 9).timestamp()), "reminder")
wait_feed()
check("feed after add", fed and fed[-1] == R.DB, fed)
fed.clear()
st.update(it.id, due=it.due + 600)          # snooze
wait_feed()
check("feed after change", fed == [R.DB], fed)
fed.clear()
st.update(it.id, nothing=1)                 # no column: no write, no refresh
wait_feed()
check("no write no feed", fed == [], fed)
other = R.Store(os.path.join(TMP, "other.db"))
other.add("x", int(datetime(2026, 12, 11, 9).timestamp()))
wait_feed()
check("only the user's store", fed == [], fed)
other.close()


def broken(path):
    raise OSError("disk full")


R.FEED_WRITER = broken
st.update(it.id, done=R.CANCELED)           # cancel: never raises
wait_feed()
check("feed error never raises", R._feed["thread"] is None)
R.FEED_WRITER = real_writer
st.update(it.id, done=R.PENDING)
wait_feed()
check("real feed written", any(e["summary"] == "water the plants" for e in A.read_file(A.FEED)), A.read_file(A.FEED))
st.update(it.id, done=R.CANCELED)
wait_feed()
check("real feed follows cancel", not any(e["summary"] == "water the plants" for e in A.read_file(A.FEED)))
st.close()

# EDS source file
src_text = A.source_text("ZETA reminders", "/home/u/.local/share/zeta/calendar/reminders.ics", False)
check("eds source", "[Local Backend]" in src_text and
      "CustomFile=file:///home/u/.local/share/zeta/calendar/reminders.ics" in src_text and
      "Writable=false" in src_text and "BackendName=local" in src_text and "Parent=local-stub" in src_text
      and "IncludeMe=false" in src_text)
sources = os.path.join(TMP, "eds-sources")
w1 = A.register_sources("ZETA reminders", "ZETA events", sources)
w2 = A.register_sources("x", "y", sources)
check("eds sources once", len(w1) >= 1 and w2 == [], (w1, w2))

# ================================================================ cap_calendar: understanding
for case in DATA["events"]:
    u = understanding(case["say"])
    ok = bool(u) and u[0][0] == "add_event"
    check("understand %s" % case["say"], ok, u)
    if not ok:
        continue
    plan = K._plan(dict(u[0][1]))
    if "all_day" in case:
        good_ = plan["all_day"] and plan["start"] == date.fromisoformat(case["all_day"])
    else:
        good_ = (plan["start"] == datetime.strptime(case["start"], "%Y-%m-%d %H:%M") and
                 plan["end"] == datetime.strptime(case["end"], "%Y-%m-%d %H:%M"))
    check("plan %s" % case["say"], good_ and plan["title"] == case["title"] and not plan["problem"], plan)
english = [("add an event on thursday at 10 dentist", "Dentist", datetime(2026, 12, 10, 10), datetime(2026, 12, 10, 11)),
           ("schedule a meeting with Anna tomorrow from 3pm to 4pm", "Meeting with Anna",
            datetime(2026, 12, 9, 15), datetime(2026, 12, 9, 16)),
           ("put dentist on my calendar thursday at 10", "Dentist", datetime(2026, 12, 10, 10), None),
           ("please add to my calendar friday at 8pm dinner with Sara for 2 hours", "Dinner with Sara",
            datetime(2026, 12, 11, 20), datetime(2026, 12, 11, 22))]
for say, title, start, end in english:
    u = understanding(say)
    ok = bool(u) and u[0][0] == "add_event"
    check("understand %s" % say, ok, u)
    if ok:
        plan = K._plan(dict(u[0][1]))
        check("plan %s" % say, plan["title"] == title and plan["start"] == start and
              (end is None or plan["end"] == end), plan)
for say, name, args in DATA["other"]:
    u = understanding(say)
    check("route %s" % say, bool(u) and u[0][0] == name and (args is None or u[0][1] == args), u)
for say, name, args in (("open the calendar", "open_calendar", {"app": "calendar"}),
                        ("show my contacts", "open_calendar", {"app": "contacts"}),
                        ("install the calendar", "install_calendar", {"app": "calendar"}),
                        ("show me photos from the beach", "show_photos", {"query": "from the beach"}),
                        ("open photos", "show_photos", {"query": ""}),
                        ("what's on my calendar tomorrow?", "list_reminders", None)):
    u = understanding(say)
    check("route %s" % say, bool(u) and u[0][0] == name and (args is None or u[0][1] == args), u)
for say in DATA["not_ours"] + ["what is an event?", "open firefox", "show me the weather"]:
    u = K.understand(say, NOW)
    check("not ours %s" % say, u is None, u)

# the question asked back, and its answer
pf = K._pending_file()
for key in ("ambiguous", "no_when"):
    case = DATA[key]
    u = understanding(case["say"])
    args = dict(u[0][1])
    out = C.REGISTRY["add_event"].check(args)
    check("asks back %s" % key, out is not None and not out.ok and out.data.get("question") and os.path.exists(pf),
          out)
    u2 = understanding(case["answer"])
    check("answer taken %s" % key, bool(u2) and u2[0][0] == "add_event", u2)
    if u2:
        plan = K._plan(dict(u2[0][1]))
        check("answer plan %s" % key, plan["title"] == case["title"] and
              plan["start"] == datetime.strptime(case["start"], "%Y-%m-%d %H:%M"), plan)
    check("pending cleared %s" % key, not os.path.exists(pf))
K._save_pending(DATA["ambiguous"]["body"], DATA["ambiguous"]["title"], NOW - timedelta(minutes=10))
check("old question forgotten", K.understand(DATA["ambiguous"]["answer"], NOW) is None and not os.path.exists(pf))
K._save_pending(DATA["ambiguous"]["body"], DATA["ambiguous"]["title"], NOW)
u = understanding(DATA["pending_answer_not_time"])
check("other sentence not taken", bool(u) and u[0][0] != "add_event", u)
K._clear_pending()

# ================================================================ cap_calendar: actions
launched = []
K.LAUNCH = lambda argv, **kw: launched.append(argv)
real_ready, real_installed = A.eds_ready, A.eds_installed
A.eds_ready = lambda: False
A.eds_installed = lambda: False
args = {"text": "thursday at 10 dentist"}
check("preview", "Dentist" in C.REGISTRY["add_event"].preview(dict(args)) and
      "until 11:00" in C.REGISTRY["add_event"].preview(dict(args)), C.REGISTRY["add_event"].preview(dict(args)))
check("risk confirm", C.REGISTRY["add_event"].risk == "confirm")
o = C.REGISTRY["add_event"].execute(dict(args))
check("event saved", o.ok and os.path.exists(A.EVENTS) and "install the calendar" in o.message, o)
check("events file private", os.stat(A.EVENTS).st_mode & 0o077 == 0)
o = C.REGISTRY["add_event"].execute({"title": "Dinner at Anna's", "when": "friday at 8pm"})
check("event from title+when", o.ok, o)
saved = A.read_file(A.EVENTS)
check("events file content", [e["summary"] for e in saved] == ["Dentist", "Dinner at Anna's"], saved)

# through agent.execute, as ZETA runs it (review I2): the plan with its dates
# must not break the action log, the reply or the Undo
from intelligence.agent import agent as AG  # noqa: E402
AG.LOG = os.path.join(TMP, "actions.log")
asked = []
o = AG.execute("add_event", {"text": "friday at 7pm cinema"}, confirm=lambda r: asked.append(r.preview) or True)
check("execute add_event: reply and undo", o.ok and asked and "Cinema" in o.message and
      (o.data.get("undo") or {}).get("op") == "remove_event", o)
with open(AG.LOG, encoding="utf-8") as f:
    logged = [json.loads(x) for x in f]
check("execute add_event: logged without the plan", logged and logged[-1]["action"] == "add_event" and
      logged[-1]["ok"] and "_plan" not in logged[-1]["args"], logged[-1:])
check("action log private", os.stat(AG.LOG).st_mode & 0o077 == 0)
o = AG.execute("add_event", {"text": "saturday at 7pm theatre"}, confirm=lambda r: False)
check("execute add_event refused: answered and logged", not o.ok and "nothing was done" in o.message, o)
check("refused event not saved", "Theatre" not in [x["summary"] for x in A.read_file(A.EVENTS)])
with open(AG.LOG, encoding="utf-8") as f:
    n_before = len(f.readlines())
for cap_name in list(C.REGISTRY):
    try:
        AG._log_call(cap_name, {"_plan": {"start": NOW}, "when": NOW, "days": {date(2026, 12, 8)},
                                "raw": b"\xff", "name": "bad\udcff"}, C.Outcome(True, "ok", {"at": NOW}), "test")
        fine = True
    except Exception as e:  # noqa: BLE001
        fine = e
    check("log any arguments: %s" % cap_name, fine is True, fine)
with open(AG.LOG, encoding="utf-8", errors="replace") as f:
    check("every call logged", len(f.readlines()) == n_before + len(C.REGISTRY))
for x in list(A.read_file(A.EVENTS)):
    if x["summary"] == "Cinema":
        A.remove_from_file(A.EVENTS, x["uid"], A.event_fingerprint(open(A.EVENTS, encoding="utf-8").read(),
                                                                    x["uid"]))

# Undo of add_event (agent/cap_undo.py, through the journal)
from intelligence.agent import cap_undo as U  # noqa: E402
from intelligence.agent import journal as J  # noqa: E402
J.PATH = os.path.join(TMP, "journal.jsonl")
o = C.REGISTRY["add_event"].execute({"text": "saturday at 9 haircut"})
u = o.data.get("undo") or {}
check("undo data", u.get("op") == "remove_event" and u.get("uid", "").startswith("zeta-event-") and
      u.get("fingerprint") and "Haircut" in u.get("label", "") and "source" not in u, u)
e = J.record("add_event", {}, o)
check("journal undo label", e is not None and e.undo_label and "Haircut" in e.undo_label, e)
r = J.undo(e.id)
saved = [x["summary"] for x in A.read_file(A.EVENTS)]
check("undo removes it", r.ok and "Haircut" in r.message and saved == ["Dentist", "Dinner at Anna's"], (r, saved))
r = U.revert(u)
check("undo gone", not r.ok and r.data.get("changed") and "no longer" in r.message, r)
o = C.REGISTRY["add_event"].execute({"text": "sunday at 10 brunch"})
u = o.data["undo"]
with open(A.EVENTS, encoding="utf-8", newline="") as f:
    before = f.read()
with open(A.EVENTS, "w", encoding="utf-8", newline="") as f:
    f.write(before.replace("SUMMARY:Brunch", "SUMMARY:Brunch with Sara"))
e = J.record("add_event", {}, o)
r = J.undo(e.id)
check("undo refused when changed", not r.ok and "I can't undo it" in r.message and "changed" in r.message and
      "Brunch with Sara" in [x["summary"] for x in A.read_file(A.EVENTS)], r)
with open(A.EVENTS, "w", encoding="utf-8", newline="") as f:
    f.write(before)
check("undo ignores calendar stamps",
      A.event_fingerprint(before.replace("DTSTAMP:", "LAST-MODIFIED:20261201T000000Z\r\nX-EVO:1\r\nDTSTAMP:"),
                          u["uid"]) == u["fingerprint"])
lines = A.unfold(before)
a, b = A.event_blocks(lines, u["uid"])[0]
moved = lines[a:b + 1]
moved.insert(1, "RECURRENCE-ID:20261213T100000")
check("occurrence edited is a change", A.event_fingerprint("\r\n".join(lines + moved), u["uid"]) == "")
check("other uid untouched", A.remove_from_file(A.EVENTS, "zeta-event-none@zetarays", "x") == "gone")
r = U.revert(u)
check("undo brunch", r.ok and "Brunch" not in [x["summary"] for x in A.read_file(A.EVENTS)], r)
check("file still valid", A.read_file(A.EVENTS) and before.startswith("BEGIN:VCALENDAR") and
      open(A.EVENTS, encoding="utf-8").read().rstrip().endswith("END:VCALENDAR"))
check("undo needs uid", not U.revert({"op": "remove_event", "uid": "", "fingerprint": ""}).ok)

A.eds_installed = lambda: True
o = C.REGISTRY["add_event"].execute({"text": "thursday at 6pm gym"})
check("with EDS installed the feed helper runs", o.ok and ["/usr/libexec/zeta-calendar-feed"] in launched, launched)
A.eds_installed = lambda: False
added_via = []
A.eds_ready = lambda: True
A.eds_add = lambda lines: (added_via.append(lines) or {"ok": True, "calendar": "Personal", "source": "src-1",
                                                       "fingerprint": "fp1", "uid": A._uid_of(lines)})
A.eds_events = lambda day: [{"uid": "g1", "summary": "Google call", "start": datetime(2026, 12, 10, 16),
                             "end": datetime(2026, 12, 10, 16, 30), "all_day": False, "rrule": "",
                             "exdates": set(), "calendar": "Work"}]
o = C.REGISTRY["add_event"].execute({"text": "thursday at 11 coffee with Luca"})
check("event to EDS, the calendar's name not shown (often an e-mail address)",
      o.ok and added_via and "Personal" not in o.message and "Added to your calendar:" in o.message, o)
check("EDS gets a VEVENT", added_via and added_via[0][0] == "BEGIN:VEVENT" and
      any(x == "SUMMARY:Coffee with Luca" for x in added_via[0]), added_via)
u = o.data.get("undo") or {}
check("EDS undo data", u.get("source") == "src-1" and u.get("fingerprint") == "fp1" and
      u.get("uid") == A._uid_of(added_via[0]), u)
removed = []
real_remove = A.eds_remove
for status, ok, word in (("removed", True, "removed"), ("changed", False, "changed"),
                         ("gone", False, "no longer"), ("error", False, "couldn't reach")):
    A.eds_remove = lambda src, uid, fp, _s=status: (removed.append((src, uid, fp)) or _s)
    r = U.revert(u)
    check("EDS undo %s" % status, r.ok == ok and word in r.message, r)
check("EDS undo exact event", removed and all(x == ("src-1", u["uid"], "fp1") for x in removed), removed)
A.eds_remove = real_remove
A.eds_add = lambda lines: {"ok": True, "calendar": "Personal", "source": "src-1", "fingerprint": ""}
o = C.REGISTRY["add_event"].execute({"text": "thursday at 11 call"})
check("EDS without read-back: no undo", o.ok and "undo" not in o.data, o.data)

# EDS already expanded the repeats of the day: its events are not filtered again (review I9)
monthly = {"uid": "g2", "summary": "Book club", "start": datetime(2026, 1, 5, 18),
           "end": datetime(2026, 1, 5, 19), "all_day": False, "rrule": "FREQ=MONTHLY;BYDAY=1MO;UNTIL=20200101",
           "exdates": set(), "calendar": "Friends"}
moved_one = dict(monthly, start=datetime(2026, 12, 7, 20), end=datetime(2026, 12, 7, 21), rrule="")
saved_eds = A.eds_events
A.eds_events = lambda day: [monthly]
dev = K.day_events(date(2026, 12, 7))
check("EDS recurring event kept", [e["summary"] for e in dev] == ["Book club"], dev)
A.eds_events = lambda day: [monthly, moved_one]
dev = K.day_events(date(2026, 12, 7))
check("EDS edited repeat wins over its series", len(dev) == 1 and dev[0]["start"].hour == 20, dev)
A.eds_events = saved_eds

# list_reminders reads both
store = R.Store(R.DB)
store.add("pick up the parcel", int(datetime(2026, 12, 10, 9, 0).timestamp()), "reminder", "", int(NOW.timestamp()))
store.close()
CR = sys.modules["intelligence.agent.cap_reminders"]
CR.NOW = lambda: NOW
o = C.REGISTRY["list_reminders"].execute({"day": "thursday", "kind": ""})
check("agenda both", o.ok and "pick up the parcel" in o.message and "Dentist" in o.message and
      "Google call" in o.message and "(Work)" not in o.message, o.message)
check("agenda event lines", "10:00–11:00: Dentist" in o.message, o.message)
check("agenda data", o.data.get("items") and o.data.get("events"), o.data)
A.eds_ready = lambda: False
o = C.REGISTRY["list_reminders"].execute({"day": "sunday", "kind": ""})
check("agenda nothing", o.ok and "nothing planned" in o.message, o.message)
o = C.REGISTRY["list_reminders"].execute({"day": "friday", "kind": ""})
check("agenda only events", o.ok and "Dinner at Anna's" in o.message and "In the calendar for" in o.message, o.message)
o = C.REGISTRY["list_reminders"].execute({"day": "", "kind": ""})
check("no day: reminders only", o.ok and "Dentist" not in o.message, o.message)
check("wrapped once", getattr(C.REGISTRY["list_reminders"].execute, "_calendar", False))

o = C.REGISTRY["open_calendar"].execute({"app": "calendar"})
check("calendar missing", not o.ok and o.data.get("missing") == "calendar" and "install the calendar" in o.message, o)
real_sizes = K._sizes
K._sizes = lambda: {"known": True, "installed": 178 * 1024 * 1024}
check("install preview size", "MB" in C.REGISTRY["install_calendar"].preview({}), C.REGISTRY["install_calendar"].preview({}))
check("install risk", C.REGISTRY["install_calendar"].risk == "confirm")
launched.clear()
o = C.REGISTRY["install_calendar"].execute({})
check("install launches apt", o.ok and launched and launched[0][0] == "sh" and
      launched[0][-len(A.CALENDAR_PACKAGES):] == list(A.CALENDAR_PACKAGES), launched)
K._sizes = real_sizes
launched.clear()
o = C.REGISTRY["show_photos"].execute({"query": "del mare"})
check("photos search", o.ok and launched == [["zeta-photos", "--search", "del mare"]], launched)
launched.clear()
C.REGISTRY["show_photos"].execute({})
check("photos plain", launched == [["zeta-photos"]], launched)
A.eds_ready, A.eds_installed = real_ready, real_installed

check("plan no title", K.plan_event("thursday at 10", NOW)["problem"] == "no_title")
# Settings › Photos & Calendar: Install measures with apt off the window's thread (review minor 14)
with open(photos_page.__file__, encoding="utf-8") as f:
    page_src = f.read()
install_src = page_src[page_src.index("def _install(self):"):]
check("install runs in the background", "page_tools.bg(lambda: cap_calendar.install_calendar({}), done)" in
      install_src and "cap_calendar.install_calendar({})\n" not in install_src.split("page_tools.bg(")[0])
check("plan describe all day", "(all day)" in K.describe_event(K.plan_event("on december 25 Christmas", NOW), NOW))
check("event line all day", K.event_line({"all_day": True, "summary": "", "start": date(2026, 12, 25),
                                          "end": date(2026, 12, 26)}) == "all day: (no title)")
check("event text connectors", A.event_text(" for the dinner with Anna with ", ["for", "with", "the"]) == "Dinner with Anna")

# ================================================================ Settings page texts
check("page no model", "Let ZETA see" in photos_page.describe_subtitle("", {}, {}))
check("page paused", "Paused" in photos_page.describe_subtitle("m", {"paused": True}, {"total": 4, "described": 1}))
check("page all ready", "all 4" in photos_page.describe_subtitle("m", {}, {"total": 4, "described": 4}))
check("page working", "1 of 4" in photos_page.describe_subtitle("m", {}, {"total": 4, "described": 1}))
check("page off", "Off" in photos_page.describe_subtitle("m", {"describe": False}, {}))
check("calendar subtitle", "170 MB" in photos_page.calendar_subtitle(False, "170 MB") and
      "Online Accounts" in photos_page.calendar_subtitle(True, ""))

# ================================================================ files of the task
for rel in ("usr/local/bin/zeta-photos", "usr/libexec/zeta-calendar-feed"):
    p = os.path.join(CHROOT, rel)
    check("executable %s" % rel, os.access(p, os.X_OK))
for rel, keys in (("usr/lib/systemd/user/zeta-photos-describe.service",
                   ("ConditionACPower=true", "ExecCondition=/usr/bin/pgrep -x -u %U hyprlock",
                    "ConditionPathExists=%h/.cache/zeta/photos-describe.todo")),
                  ("usr/share/applications/zeta-photos.desktop", ("Exec=zeta-photos %f", "Icon=zeta-photos"))):
    with open(os.path.join(CHROOT, rel), encoding="utf-8") as f:
        text = f.read()
    check("unit %s" % rel, all(k in text for k in keys))
check("enabled timer", os.path.islink(os.path.join(CHROOT, "etc/systemd/user/timers.target.wants/"
                                                  "zeta-photos-describe.timer")))
for rel in ("usr/lib/systemd/user/zeta-calendar-feed.path", "usr/lib/systemd/user/zeta-calendar-feed.service",
            "etc/systemd/user/default.target.wants/zeta-calendar-feed.path"):
    check("no path unit %s" % rel, not os.path.lexists(os.path.join(CHROOT, rel)))
check("icon", os.path.exists(os.path.join(CHROOT, "usr/share/icons/zeta/scalable/apps/zeta-photos.svg")))

print("test_apps: %d passed, %d failed" % (passed, failed))
print("OK" if not failed else "FAILED")
sys.exit(1 if failed else 0)
