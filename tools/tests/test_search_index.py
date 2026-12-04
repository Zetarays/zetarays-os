#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for usr/lib/zeta/search/indexer.py and watcher.py in a temporary
home: first build, updates and removals by rowid, filters, highlighted
snippets, private file modes, exclusions (.noindex, the user's list,
hidden folders, links out of the home), the conversion of a 3.x index
(schema 1), a damaged index, the AC power check and the watcher's helpers.
Needs Python's sqlite3 with FTS5 (Debian 13, macOS); no tesseract or
pdftotext (those file types are simply not read here).

    python3 tools/tests/test_search_index.py
"""
import os
import re
import shutil
import sqlite3
import stat
import sys
import tempfile
import time
import zipfile

ROOT = os.path.realpath(tempfile.mkdtemp(prefix="zeta-index-test-"))
HOME = os.path.join(ROOT, "home", "u")
os.makedirs(HOME)
os.environ["HOME"] = HOME
os.environ["XDG_CONFIG_HOME"] = os.path.join(HOME, ".config")
os.environ["PATH"] = "/nonexistent"           # no tesseract/pdftotext: deterministic
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot",
                                "usr", "lib", "zeta"))
from search import indexer as I  # noqa: E402
from search import query as Q  # noqa: E402
from search import watcher as W  # noqa: E402

passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
    else:
        failed += 1
        print("FAIL", name, detail)


def write(rel, text, mtime=None):
    p = os.path.join(HOME, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        f.write(text)
    if mtime:
        os.utime(p, (mtime, mtime))
    return p


def paths(results):
    return sorted(os.path.relpath(r["path"], HOME) for r in results)


DOCS = os.path.join(HOME, "Documents")
old_time = time.mktime((2025, 3, 10, 12, 0, 0, 0, 0, -1))
write("Documents/invoice.txt", "Payment of the <March> invoice & tax")
write("Documents/notes.md", "zebra notes about the invoice", mtime=old_time)
write("Documents/big.csv", "invoice," * 200000)                        # ~1.6 MB
write("Documents/.hidden.txt", "invoice hidden")
write("Documents/.git/x.txt", "invoice in git")
write("Documents/node_modules/y.txt", "invoice in node modules")
write("Documents/private/.noindex", "")
write("Documents/private/secret.txt", "invoice private")
write("Documents/Skip/z.txt", "invoice excluded by the user")
write("Projects/deep.txt", "invoice outside the indexed folders")
write("top.txt", "invoice at the top of home")
write("Documents/ctl.txt", "a\x02b\x03c invoice")
os.makedirs(os.path.join(ROOT, "home", "other"))
with open(os.path.join(ROOT, "home", "other", "theirs.txt"), "w") as f:
    f.write("invoice of another user")
os.symlink(os.path.join(ROOT, "home", "other", "theirs.txt"), os.path.join(DOCS, "link.txt"))
with zipfile.ZipFile(os.path.join(DOCS, "letter.docx"), "w") as z:
    z.writestr("word/document.xml", "<w:document><w:body><w:p><w:r><w:t>Quarterly "
               "giraffe report</w:t></w:r></w:p></w:body></w:document>")
with zipfile.ZipFile(os.path.join(DOCS, "sheet.xlsx"), "w") as z:
    z.writestr("xl/sharedStrings.xml", "<sst><si><t>Okapi</t></si><si><t>budget</t></si></sst>")
os.makedirs(os.path.join(HOME, ".config", "zeta"))
with open(os.path.join(HOME, ".config", "zeta", "search-exclude"), "w") as f:
    f.write("# mine\n~/Documents/Skip\n")

# ---- first build
stats = I.reindex()
found = paths(I.search("invoice", limit=50))
check("first build adds", stats["added"] >= 5, stats)
check("indexed files", found == ["Documents/big.csv", "Documents/ctl.txt", "Documents/invoice.txt",
                                 "Documents/notes.md", "top.txt"], found)
check("excel cells as words", paths(I.search("okapi budget")) == ["Documents/sheet.xlsx"])
check("office text through reading.py", paths(I.search("giraffe")) == ["Documents/letter.docx"])
check("dir private", stat.S_IMODE(os.stat(I.CACHE).st_mode) == 0o700, oct(os.stat(I.CACHE).st_mode))
check("db private", stat.S_IMODE(os.stat(I.DB).st_mode) == 0o600, oct(os.stat(I.DB).st_mode))
db = sqlite3.connect(str(I.DB))
check("schema 2", db.execute("PRAGMA user_version").fetchone()[0] == I.SCHEMA)
content = db.execute("SELECT content FROM files WHERE name='ctl.txt'").fetchone()[0]
check("control characters removed", "\x02" not in content and "\x03" not in content, repr(content))
check("content capped", max(len(r[0]) for r in db.execute("SELECT content FROM files")) <= I.MAX_CONTENT_CHARS)
db.close()

r = [x for x in I.search("invoice", limit=50) if x["name"] == "invoice.txt"][0]
check("snippet marked", Q.MARK_OPEN + "invoice" + Q.MARK_CLOSE in r["marked"], r)
check("snippet plain", "invoice" in r["snippet"] and Q.MARK_OPEN not in r["snippet"])
check("markup escaped", "&lt;March&gt;" in Q.highlight_markup(r["marked"])
      and "<b>invoice</b>" in Q.highlight_markup(r["marked"]), Q.highlight_markup(r["marked"]))
check("prefix match", "Documents/notes.md" in paths(I.search("zeb")))
check("quotes harmless", I.search('"invoice') != [] and I.search('"') == [])
check("FTS operators are plain words", I.search("invoice NEAR") == [] and I.search("AND") == [])

# ---- filters
check("type filter", paths(I.search("invoice type:md")) == ["Documents/notes.md"])
check("kind filter", paths(I.search("giraffe kind:document")) == ["Documents/letter.docx"])
check("kind image excludes text", I.search("invoice kind:image") == [])
check("date filter before", paths(I.search("invoice before:2026")) == ["Documents/notes.md"])
check("date filter after", "Documents/notes.md" not in paths(I.search("invoice after:2026", 50)))
check("size filter", paths(I.search("invoice size:>1M")) == ["Documents/big.csv"])
check("filters without words: newest first",
      paths(I.search("type:md")) == ["Documents/notes.md"])
check("folders only: none in the content index", I.search("invoice kind:folder") == [])
check("search string with Query", paths(I.search(Q.parse_query("zebra"))) == ["Documents/notes.md"])

# ---- incremental: unchanged, changed, removed
stats = I.reindex()
check("nothing changed", stats == {"added": 0, "updated": 0, "removed": 0}, stats)
write("Documents/invoice.txt", "now about a pelican")
os.utime(os.path.join(DOCS, "invoice.txt"), (time.time() + 5, time.time() + 5))
os.unlink(os.path.join(DOCS, "notes.md"))
stats = I.reindex()
check("update and removal", stats == {"added": 0, "updated": 1, "removed": 1}, stats)
check("updated text searchable", paths(I.search("pelican")) == ["Documents/invoice.txt"])
check("old text gone", "Documents/invoice.txt" not in paths(I.search("payment")))
check("removed gone", I.search("zebra") == [])

# ---- watcher path updates
p_new = write("Documents/new/sub/fresh.txt", "hippo text")
stats = I.reindex_paths([os.path.join(DOCS, "new")])
check("new folder walked", paths(I.search("hippo")) == ["Documents/new/sub/fresh.txt"], stats)
write("Documents/one.txt", "walrus")
I.reindex_paths([os.path.join(DOCS, "one.txt")])
check("one new file", paths(I.search("walrus")) == ["Documents/one.txt"])
shutil.rmtree(os.path.join(DOCS, "new"))
stats = I.reindex_paths([os.path.join(DOCS, "new")])
check("deleted folder removed", I.search("hippo") == [] and stats["removed"] == 1, stats)
check("excluded path ignored", I.reindex_paths([os.path.join(DOCS, "Skip", "z.txt")])["added"] == 0)
check("noindex path ignored", I.reindex_paths([os.path.join(DOCS, "private", "secret.txt")])["added"] == 0)
check("hidden path ignored", I.reindex_paths([os.path.join(DOCS, ".git", "x.txt")])["added"] == 0)
check("deep home path ignored", I.reindex_paths([os.path.join(HOME, "Projects", "deep.txt")])["added"] == 0)
write("Documents/one/.noindex", "")
check("indexable", I.indexable(os.path.join(DOCS, "a.txt")) and not I.indexable(os.path.join(DOCS, "one", "a.txt"))
      and not I.indexable(os.path.join(HOME, "x", "a.txt")) and I.indexable(os.path.join(HOME, "a.txt")))
open(os.path.join(DOCS, "private", ".noindex"), "w").close()
with open(os.path.join(HOME, ".config", "zeta", "search-exclude"), "a") as f:
    f.write("Documents/one.txt\n")
I.reindex()
check("newly excluded file removed", I.search("walrus") == [])

# ---- exclusion helpers
ex = I.load_exclusions("# c\n\n~/A\nB/C\n/abs/D/\n~\n", "/home/u", real=False)
check("load exclusions", ex == ["/home/u/A", "/home/u/B/C", "/abs/D", "/home/u"], ex)
check("excluded_by_user", I.excluded_by_user("/home/u/A/x", ["/home/u/A"])
      and not I.excluded_by_user("/home/u/AB", ["/home/u/A"]))
check("allowed location", I.allowed_location("/home/u/Docs", "/home/u")
      and not I.allowed_location("/home/v/Docs", "/home/u")
      and not I.allowed_location("/tmp/x", "/home/u")
      and I.allowed_location("/data/u/Docs", "/home/u"))

# ---- run lock
with I.run_lock() as a:
    with I.run_lock(wait=False) as b:
        check("lock exclusive", a is True and b is False, (a, b))

# ---- schema 1 (3.x) conversion
I._drop_database()
db = sqlite3.connect(str(I.DB))
db.execute("CREATE VIRTUAL TABLE docs USING fts5(path UNINDEXED, name, kind UNINDEXED, content, "
           "tokenize='unicode61')")
db.execute("CREATE TABLE meta (path TEXT PRIMARY KEY, mtime REAL, size INTEGER)")
old_path = os.path.join(DOCS, "scan.png")
shutil.copy(os.path.join(DOCS, "ctl.txt"), old_path)
st = os.stat(old_path)
db.execute("INSERT INTO docs VALUES (?,?,?,?)", (old_path, "scan.png", "image", "ocr text of a flamingo"))
db.execute("INSERT INTO meta VALUES (?,?,?)", (old_path, st.st_mtime, st.st_size))
db.commit()
db.close()
os.chmod(I.DB, 0o644)
check("old index still searched before conversion", paths(I.search("flamingo")) == ["Documents/scan.png"])
stats = I.reindex()
check("converted, OCR text kept", paths(I.search("flamingo")) == ["Documents/scan.png"], stats)
db = sqlite3.connect(str(I.DB))
check("converted schema", db.execute("PRAGMA user_version").fetchone()[0] == I.SCHEMA
      and db.execute("SELECT kind, ext FROM files WHERE name='scan.png'").fetchone() == ("image", "png"))
check("no old tables", {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
      .isdisjoint({"meta", "docs_v1"}))
db.close()
check("converted db private", stat.S_IMODE(os.stat(I.DB).st_mode) == 0o600)

# ---- damaged index
with open(I.DB, "wb") as f:
    f.write(b"this is not a database at all" * 100)
check("damaged: search returns nothing", I.search("pelican") == [])
I.reindex()
check("damaged: rebuilt", paths(I.search("pelican")) == ["Documents/invoice.txt"])
I.reindex(full=True)
check("full rebuild", paths(I.search("pelican")) == ["Documents/invoice.txt"])

# ---- AC power
def supplies(spec):
    d = tempfile.mkdtemp(dir=ROOT)
    for name, attrs in spec.items():
        os.makedirs(os.path.join(d, name))
        for k, v in attrs.items():
            with open(os.path.join(d, name, k), "w") as f:
                f.write(v + "\n")
    return d


check("desktop: no battery", I.on_ac_power(supplies({})))
check("missing sysfs", I.on_ac_power(os.path.join(ROOT, "none")))
check("laptop plugged", I.on_ac_power(supplies({"AC": {"type": "Mains", "online": "1"},
                                                "BAT0": {"type": "Battery", "status": "Charging"}})))
check("laptop on battery", not I.on_ac_power(supplies({"AC": {"type": "Mains", "online": "0"},
                                                       "BAT0": {"type": "Battery", "status": "Discharging"}})))
check("usb-c charger", I.on_ac_power(supplies({"ucsi": {"type": "USB", "online": "1"},
                                               "AC": {"type": "Mains", "online": "0"},
                                               "BAT0": {"type": "Battery", "status": "Discharging"}})))
check("mouse battery ignored", I.on_ac_power(supplies({"hid": {"type": "Battery", "scope": "Device",
                                                               "status": "Discharging"}})))
check("battery only, discharging", not I.on_ac_power(supplies({"BAT0": {"type": "Battery",
                                                                        "status": "Discharging"}})))
check("battery only, full", I.on_ac_power(supplies({"BAT0": {"type": "Battery", "status": "Full"}})))

# ---- watcher helpers
check("parse event", W.parse_event("CLOSE_WRITE,CLOSE\t/h/a b.txt") == ({"CLOSE_WRITE", "CLOSE"}, "/h/a b.txt"))
check("parse bad event", W.parse_event("garbage") is None)
rx = re.compile(W.exclude_regex())
check("exclude regex hidden", rx.search("/home/u/Documents/.git/x") and rx.search("/home/u/Documents/.x"))
check("exclude regex names", rx.search("/home/u/Documents/p/node_modules/a")
      and rx.search("/home/u/Documents/lost+found"))
check("exclude regex keeps normal", not rx.search("/home/u/Documents/my.notes/a.txt")
      and not rx.search("/home/john.doe/Documents/a.txt"))
write("Documents/proj/node_modules/m.txt", "x")
write("Documents/proj/src/a.txt", "x")
recursive, top, skip, count = W.watch_plan()
check("watch roots", recursive == [os.path.realpath(DOCS)] and top == [os.path.realpath(HOME)],
      (recursive, top))
rel = sorted(os.path.relpath(s, os.path.realpath(HOME)) for s in skip)
check("watch skips", {"Documents/.git", "Documents/node_modules", "Documents/private", "Documents/Skip",
                      "Documents/proj/node_modules", "Documents/one"} <= set(rel), rel)
check("watch counts folders", count >= 4, count)

shutil.rmtree(ROOT, ignore_errors=True)
print("%d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
