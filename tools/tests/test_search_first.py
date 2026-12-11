#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for the first build of the content index (search/indexer.py and
search/progress.py) in a temporary home: the order in which files are read
(Documents, Desktop, Downloads, the rest, images last), the state file the
search panel shows as progress (written at most once a second, complete at
the end, an interrupted build is continued), searching while the build
runs, the page of a PDF result, older indexes given their pages, and the
protected paths of the computer (never walked, never watched).
No tesseract or pdftotext needed: the text extraction is replaced here.

    python3 tools/tests/test_search_first.py
"""
import json
import os
import shutil
import sqlite3
import sys
import tempfile

ROOT = os.path.realpath(tempfile.mkdtemp(prefix="zeta-first-test-"))
HOME = os.path.join(ROOT, "home", "u")
os.makedirs(HOME)
os.environ["HOME"] = HOME
os.environ["XDG_CONFIG_HOME"] = os.path.join(HOME, ".config")
os.environ["PATH"] = "/nonexistent"
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot",
                                "usr", "lib", "zeta"))
# the folders of this user, with names of their own (user-dirs.dirs wins
# over the default names)
os.makedirs(os.path.join(HOME, ".config"))
with open(os.path.join(HOME, ".config", "user-dirs.dirs"), "w") as f:
    f.write('XDG_DESKTOP_DIR="$HOME/Desk"\nXDG_DOWNLOAD_DIR="$HOME/Incoming"\n'
            'XDG_PICTURES_DIR="$HOME/Shots"\nXDG_DOCUMENTS_DIR="$HOME/Papers"\n')
from search import indexer as I  # noqa: E402
from search import progress as P  # noqa: E402
from search import watcher as W  # noqa: E402

passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
    else:
        failed += 1
        print("FAIL", name, detail)


def write(rel, text="x"):
    p = os.path.join(HOME, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        f.write(text)
    return p


def rel(path):
    return os.path.relpath(path, HOME)


I.PROTECTED_LIST = os.path.join(ROOT, "protected-paths")
with open(I.PROTECTED_LIST, "w") as f:
    f.write("# data folders of this computer\n%s   # the media library\n\nnot/absolute\n"
            % os.path.join(HOME, "Papers", "nas"))

write("Shots/holiday.txt", "walrus in the pictures folder")
write("Shots/photo.png", "png")
write("Incoming/setup.txt", "walrus downloaded")
write("Incoming/scan.jpg", "jpg")
write("Desk/todo.md", "walrus on the desktop")
write("Papers/report.txt", "walrus in the documents")
write("Papers/sub/deep.txt", "walrus deep in the documents")
write("Papers/figure.png", "png")
write("Papers/contract.pdf", "%PDF")
write("Papers/nas/movie-notes.txt", "walrus in a protected folder")
write("top.txt", "walrus at the top of home")

PDF_TEXT = "first page about a walrus\fsecond page about a narwhal\fthird page: okapi\f"
read_order = []
during = {}
real_extract = I._extract_text


def fake_extract(path, ext, size, ocr_left):
    read_order.append(rel(str(path)))
    if len(read_order) == 4:
        # in the middle of the first build: what the panel and ZETA see
        during["status"] = I.status()
        during["state"] = P.read(str(I.STATE))
        during["found"] = sorted(rel(r["path"]) for r in I.search("walrus", limit=50))
    if ext == ".pdf":
        return PDF_TEXT
    return real_extract(path, ext, size, ocr_left)


I._extract_text = fake_extract

# ---- order of the roots and of the work
roots = [rel(r) for r, _top in I.ordered_roots()]
check("roots: documents, desktop, downloads, the rest, home last",
      roots == ["Papers", "Desk", "Incoming", "Shots", "."], roots)
check("roots() itself is unchanged", sorted(r for r, _t in I.roots()) == sorted(r for r, _t in I.ordered_roots()))
order = I.work_order([("/h/Pictures/a.png", 3, 1), ("/h/Downloads/b.txt", 2, 1), ("/h/Documents/c.JPG", 0, 1),
                      ("/h/Documents/d.pdf", 0, 1), ("/h/Desktop/e.md", 1, 1), ("/h/Documents/f.txt", 0, 1)])
check("work order: documents by folder, images last",
      [o[0].rsplit("/", 1)[1] for o in order] == ["d.pdf", "f.txt", "e.md", "b.txt", "c.JPG", "a.png"], order)
files = [("/h/a.png", 0, 10), ("/h/b.png", 0, 10), ("/h/c.png", 0, 10), ("/h/huge.png", 0, I.MAX_IMG_BYTES + 1),
         ("/h/d.txt", 0, 10)]
check("planned total: no OCR, everything is read", I.planned_total(files, 1, False) == 5)
check("planned total: OCR allowance", I.planned_total(files, 1, True) == 3, I.planned_total(files, 1, True))
check("planned total: allowance larger than the images", I.planned_total(files, 99, True) == 5)

# ---- the first build
check("no index yet", I.status() == {"exists": False, "building": False, "done": 0, "total": 0}, I.status())
stats = I.reindex()
check("first build adds every file", stats["added"] == 10, stats)
docs = [p for p in read_order if not p.endswith((".png", ".jpg"))]
images = [p for p in read_order if p.endswith((".png", ".jpg"))]
check("images are read last", read_order == docs + images and len(images) == 3, read_order)
folders = [p.split("/")[0] for p in docs]
check("documents: Documents, Desktop, Downloads, then the rest",
      [f for i, f in enumerate(folders) if i == 0 or folders[i - 1] != f]
      == ["Papers", "Desk", "Incoming", "Shots", "top.txt"], docs)
check("images follow the same folder order", [p.split("/")[0] for p in images] == ["Papers", "Incoming", "Shots"],
      images)
check("protected folder never read", not any("nas" in p for p in read_order), read_order)
check("protected folder not in the index", I.search("protected") == [])

# ---- the state file, during and after
check("during: building", during["status"]["building"] and during["status"]["exists"], during.get("status"))
check("during: counts (the state is at most a second old)",
      during["status"]["total"] == 10 and 0 <= during["status"]["done"] <= 3, during["status"])
check("during: state file", during["state"]["phase"] == "first" and during["state"]["running"] is True
      and during["state"]["pid"] == os.getpid(), during["state"])
check("during: search does not fail", isinstance(during["found"], list))
state = P.read(str(I.STATE))
check("after: complete", state["complete"] is True and state["running"] is False
      and state["done"] == state["total"] == 10, state)
check("after: status", I.status() == {"exists": True, "building": False, "done": 10, "total": 10}, I.status())
check("state file private", (os.stat(I.STATE).st_mode & 0o777) == 0o600, oct(os.stat(I.STATE).st_mode))
check("no temporary file left", [n for n in os.listdir(I.CACHE) if n.endswith(".tmp")] == [])

# ---- a later pass is not a first build: the state is left alone
before = open(I.STATE).read()
write("Papers/later.txt", "a pelican arrives later")
stats = I.reindex()
check("incremental pass", stats == {"added": 1, "updated": 0, "removed": 0}, stats)
check("state untouched by a normal pass", open(I.STATE).read() == before)

# ---- searching while the first build runs finds what was already read
I.FIRST_COMMIT_EVERY = 1
P.MIN_INTERVAL = 0.0                          # every step written: exact numbers below
read_order.clear()
during.clear()
stats = I.reindex(full=True)
check("full rebuild is a first build again", stats["added"] == 11 and P.read(str(I.STATE))["complete"], stats)
check("results while indexing", during["found"] and set(during["found"]) <= set(read_order[:4]), during)
check("progress while rebuilding", during["status"]["building"] and during["status"]["done"] == 3, during["status"])
I.FIRST_COMMIT_EVERY = 50
P.MIN_INTERVAL = 1.0

# ---- an interrupted first build is continued, with its progress
with open(I.STATE, "w") as f:
    json.dump({"version": 1, "phase": "first", "running": True, "done": 2, "total": 11,
               "pid": 2 ** 22 + 12345, "updated": P.time.time()}, f)
check("interrupted: not building (its process is gone)", not I.status()["building"])
check("interrupted: unfinished", P.unfinished(P.read(str(I.STATE))))
stats = I.reindex()
state = P.read(str(I.STATE))
check("interrupted: completed by the next pass", state["complete"] is True and not state["running"], state)

# ---- page of a PDF result
r = I.search("narwhal")
check("pdf found", [rel(x["path"]) for x in r] == ["Papers/contract.pdf"], r)
check("page of the match", r and r[0]["page"] == 2, r)
check("page 1", I.search("first walrus page")[0]["page"] == 1)
check("page 3", I.search("okapi")[0]["page"] == 3)
check("no page for other files", I.search("pelican")[0]["page"] is None)
check("result keys", set(I.search("pelican")[0]) == {"path", "name", "kind", "snippet", "marked", "mtime",
                                                    "size", "page"})
check("form feeds are not stored", "\f" not in I.search("narwhal")[0]["snippet"])
check("page_breaks", I.page_breaks("ab\fcd\f") == [2, 5] and I.page_breaks("") == [] and I.page_breaks(None) == [])
check("page_breaks stops at the stored part", I.page_breaks("x" * I.MAX_CONTENT_CHARS + "\f") == [])
check("page_of", [I.page_of(o, [2, 5]) for o in (0, 1, 3, 4, 6)] == [1, 1, 2, 2, 3])
check("page_of without breaks", I.page_of(10, []) == 1)

# ---- an index made before 5.0 (no pages) gets them, a few PDFs per run, on AC power only
db = sqlite3.connect(str(I.DB))
db.execute("DROP TRIGGER files_pd")
db.execute("DROP TABLE pages")
db.commit()
db.close()
check("older index: searched, no page", I.search("narwhal")[0]["page"] is None)
real_have, real_ac = I._have, I.on_ac_power
I._have = lambda cmd: cmd == "pdftotext"
I.on_ac_power = lambda *a: False
I.reindex()
check("older index: nothing extra on battery", I.search("narwhal")[0]["page"] is None)
I.on_ac_power = lambda *a: True
read_order.clear()
stats = I.reindex()
check("older index: pages added", I.search("narwhal")[0]["page"] == 2, stats)
check("older index: only the PDF read again", read_order == ["Papers/contract.pdf"], read_order)
read_order.clear()
I.reindex()
check("older index: once is enough", read_order == [], read_order)
I._have, I.on_ac_power = real_have, real_ac
os.unlink(os.path.join(HOME, "Papers", "contract.pdf"))
I.reindex()
db = sqlite3.connect(str(I.DB))
check("pages row removed with its file", db.execute("SELECT count(*) FROM pages").fetchone()[0] == 0)
db.close()

# ---- protected paths
check("protected list read", I.protected_paths() == [os.path.join(os.path.realpath(HOME), "Papers", "nas")],
      I.protected_paths())
check("no list, nothing protected", I.protected_paths(os.path.join(ROOT, "none")) == [])
check("protected paths among the exclusions", os.path.join(os.path.realpath(HOME), "Papers", "nas")
      in I.load_exclusions())
check("exclusions from a text have no protected paths", I.load_exclusions("~/A", "/home/u", real=False) == ["/home/u/A"])
check("protected path not indexable", not I.indexable(os.path.join(HOME, "Papers", "nas", "x.txt"))
      and I.indexable(os.path.join(HOME, "Papers", "x.txt")))
check("watcher path under a protected folder ignored",
      I.reindex_paths([os.path.join(HOME, "Papers", "nas", "movie-notes.txt")])["added"] == 0)
recursive, top, skip, _count = W.watch_plan()
check("protected folder not watched", os.path.join(os.path.realpath(HOME), "Papers", "nas") in skip, skip)
with open(I.PROTECTED_LIST, "w") as f:
    f.write(os.path.join(HOME, "Papers") + "\n")
recursive, top, skip, _count = W.watch_plan()
check("protected root not watched at all", os.path.join(os.path.realpath(HOME), "Papers") not in recursive,
      recursive)
stats = I.reindex()
check("newly protected root leaves the index", I.search("walrus documents") == [] and stats["removed"] >= 3, stats)
check("the files themselves are untouched", os.path.exists(os.path.join(HOME, "Papers", "report.txt")))

# ---- progress: throttling and reading
clock = [0.0]
path = os.path.join(ROOT, "state.json")
t = P.Tracker(100, path, clock=lambda: clock[0], wall=lambda: 1000.0 + clock[0])
check("tracker: first state written at once", t.writes == 1 and P.read(path)["done"] == 0)
for _ in range(50):
    t.advance()
check("tracker: no write within the same second", t.writes == 1 and P.read(path)["done"] == 0, t.writes)
clock[0] = 1.0
t.advance()
check("tracker: one write after a second", t.writes == 2 and P.read(path)["done"] == 51, P.read(path))
for step in range(1, 301):                    # 3 seconds of work, a file every 10 ms
    clock[0] = 1.0 + step / 100
    t.advance()
check("tracker: at most one write a second", t.writes == 5, t.writes)
t.finish()
state = P.read(path)
check("tracker: the end is always written", t.writes == 6 and state["complete"] and state["done"] == 351
      and state["total"] == 351 and state["finished"] == 1004.0, state)
check("counts", P.counts({"done": 5, "total": 3}) == (5, 5) and P.counts({"done": "x"}) is None
      and P.counts(None) is None and P.counts({"done": 2, "total": 9}) == (2, 9))
run = {"phase": "first", "running": True, "pid": 77, "updated": 1000.0}
check("building: alive and fresh", P.building(run, now=1010.0, alive=lambda pid: pid == 77))
check("building: process gone", not P.building(run, now=1010.0, alive=lambda pid: False))
check("building: silent for too long", not P.building(run, now=1000.0 + P.STALE_SECONDS + 1, alive=lambda pid: True))
check("building: finished", not P.building(dict(run, running=False), now=1010.0, alive=lambda pid: True))
check("building: no state", not P.building(None) and not P.building({}))
check("building: this process is alive", P.building(dict(run, pid=os.getpid(), updated=P.time.time())))
check("building: odd pid", not P.building(dict(run, pid="x", updated=P.time.time())))
check("unfinished", P.unfinished(run) and not P.unfinished(dict(run, complete=True)) and not P.unfinished(None))
with open(path, "w") as f:
    f.write("{half a file")
check("read: damaged file", P.read(path) is None and P.read(os.path.join(ROOT, "missing.json")) is None)
with open(path, "w") as f:
    f.write("[1, 2]")
check("read: not a state", P.read(path) is None)
t = P.Tracker(3, os.path.join(ROOT, "no-such-folder", "state.json"))
t.advance()
t.finish()
check("tracker: an unwritable state never stops the indexer", t.writes == 0)

shutil.rmtree(ROOT, ignore_errors=True)
print("%d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
