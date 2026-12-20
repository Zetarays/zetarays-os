#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tidying a folder (usr/lib/zeta/intelligence/tidy.py,
agent/cap_tidy.py, i18n-data/tidy.json):

  - names: kinds, « (2)» names (also «.tar.gz»), copy marks, partial
    downloads, the subfolder names (an existing one in another language is
    used again);
  - the camera's date of a JPEG (EXIF written here) and the file's date;
  - the plan on a temporary tree: kinds, photos by month, duplicates by size
    and hash (the original kept), an identical file already in place,
    and everything left alone: hidden files, links, subfolders, partial
    downloads, files open in an app (a fake /proc) or in LibreOffice,
    files just changed, files a launcher points to, protected paths, other
    kinds; the folders that are refused (home, outside, hidden, protected);
  - the modes «duplicates» and «old photos»;
  - running it: name clashes at run time, files changed after the plan,
    the original of a duplicate gone, the Trash (fake `gio trash`);
  - the Undo: round trip (files back, duplicates back from the Trash, the
    folders it made removed only when empty) and refusal when files changed;
  - the phrases (Italian and English) and the capabilities with the journal:
    plan, «yes», one entry with one Undo, «no», a stale plan, guest mode,
    the folder open in the file manager. Never a permanent delete;
  - 6.0, by content: the topic of a document (its words, its name, ties
    not guessed), the content index's text or the file within a budget,
    documents into topic folders and photos by month and city (the time
    zone database's cities, the home town left out), the name suggested
    for one file, «rename it» with its Undo, «no», the file in front,
    protected files and guest mode.

    python3 tools/tests/test_tidy.py
"""
import json
import os
import struct
import sys
import tempfile
import time
from urllib.parse import quote

# Not under /tmp: ZETA never remembers paths in /tmp, /var/tmp or /dev/shm
# (temporary folders), so a home there would hide every folder of the test.
# Linux puts tempfile's folders in /tmp; the test folder is used instead.
_BASE = (None if not os.path.realpath(tempfile.gettempdir()).startswith(("/tmp", "/var/tmp", "/dev/shm"))
       else os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.realpath(tempfile.mkdtemp(prefix="zeta-tidy-test-", dir=_BASE))
HOME = os.path.join(ROOT, "home", "u")
os.makedirs(HOME)
os.environ["HOME"] = HOME
os.environ["XDG_CONFIG_HOME"] = os.path.join(HOME, ".config")
os.environ["XDG_DATA_HOME"] = os.path.join(HOME, ".local", "share")
os.environ["XDG_CACHE_HOME"] = os.path.join(HOME, ".cache")
os.environ["XDG_RUNTIME_DIR"] = os.path.join(ROOT, "run")
os.makedirs(os.environ["XDG_RUNTIME_DIR"], mode=0o700)
for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES"):
    os.environ.pop(name, None)
os.environ["LANG"] = "C"

HERE = os.path.dirname(os.path.abspath(__file__))
CHROOT = os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot")
sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))
os.environ.setdefault("ZETA_I18N_DATA", os.path.join(CHROOT, "usr", "share", "zeta", "i18n-data"))

from intelligence import tidy as T  # noqa: E402
from intelligence import guest  # noqa: E402
from intelligence.agent import agent, cap_tidy, cap_undo as U, capabilities as C, journal as J  # noqa: E402
from intelligence.agent import state as S  # noqa: E402
from intelligence.agent.understanding import understanding  # noqa: E402

with open(os.path.join(HERE, "data", "tidy.json"), encoding="utf-8") as _f:
    DATA = json.load(_f)


def folder_name(kind, lang):
    """The subfolder a tidy makes for `kind` in an empty folder."""
    return T.kind_folder("", kind, lang, ())


IT = {k: folder_name(k, "it") for k in T.KINDS}       # the subfolders a tidy makes in Italian
passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
    else:
        failed += 1
        print("FAIL", name, detail)


OLD = time.time() - 40 * 86400            # 40 days ago: past «just changed» and «old»


def write(path, data=b"x", when=OLD):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data if isinstance(data, bytes) else data.encode())
    os.utime(path, (when, when))
    return path


def jpeg_with_date(stamp=b"2019:07:14 10:00:00"):
    """A tiny JPEG with an EXIF DateTimeOriginal (little-endian TIFF)."""
    tiff = b"II*\x00" + struct.pack("<I", 8)
    tiff += struct.pack("<H", 1) + struct.pack("<HHII", 0x8769, 4, 1, 26) + struct.pack("<I", 0)
    tiff += struct.pack("<H", 1) + struct.pack("<HHII", 0x9003, 2, 20, 44) + struct.pack("<I", 0)
    tiff += stamp + b"\x00"
    app1 = b"Exif\x00\x00" + tiff
    return b"\xff\xd8" + b"\xff\xe1" + struct.pack(">H", len(app1) + 2) + app1 + b"\xff\xd9"


def tree():
    """Every user file under the home folder, the Trash's files included
    (relative paths); ZETA's own logs, journal, plans and records and the
    Trash's notes are left out."""
    out = set()
    for d, _dirs, files in os.walk(HOME):
        for n in files:
            rel = os.path.relpath(os.path.join(d, n), HOME)
            if not rel.startswith((".local/share/zeta/", ".cache/", ".local/share/Trash/info/")):
                out.add(rel)
    return out


# ------------------------------------------------------------------ the fake world
DL = os.path.join(HOME, "Downloads")
DESK = os.path.join(HOME, "Desktop")
DOCS = os.path.join(HOME, "Documents")
PICS = os.path.join(HOME, "Pictures")
for d in (DL, DESK, DOCS, PICS, os.path.join(HOME, "Music"), os.path.join(HOME, "Videos")):
    os.makedirs(d, exist_ok=True)
C._XDG.update({"DOWNLOAD": DL, "DESKTOP": DESK, "DOCUMENTS": DOCS, "PICTURES": PICS,
               "MUSIC": os.path.join(HOME, "Music"), "VIDEOS": os.path.join(HOME, "Videos")})
TRASH = os.path.join(os.environ["XDG_DATA_HOME"], "Trash")
PROTECTED = os.path.join(ROOT, "protected-paths")
with open(PROTECTED, "w") as f:
    f.write("# test\n%s\n" % os.path.join(HOME, "Secret"))
T.PROTECTED_LIST = U.PROTECTED_LIST = PROTECTED
PROC = os.path.join(ROOT, "proc")
T.PROC = PROC
WINDOWS = []
S.windows = lambda: list(WINDOWS)


class World:
    trash_works = True
    calls = []


W = World()


def fake_trash(path):
    if not W.trash_works:
        return 1, "", "Trashing on system internal mounts is not supported"
    os.makedirs(os.path.join(TRASH, "files"), exist_ok=True)
    os.makedirs(os.path.join(TRASH, "info"), exist_ok=True)
    name, n = os.path.basename(path), 1
    while os.path.lexists(os.path.join(TRASH, "files", name)):
        n += 1
        name = "%s.%d" % (os.path.basename(path), n)
    with open(os.path.join(TRASH, "info", name + ".trashinfo"), "w") as f:
        f.write("[Trash Info]\nPath=%s\nDeletionDate=%s\n" % (quote(path), time.strftime("%Y-%m-%dT%H:%M:%S")))
    os.rename(path, os.path.join(TRASH, "files", name))
    return 0, "", ""


def fake_run(cmd, timeout=10, input_=None, c_locale=False):
    W.calls.append(list(cmd))
    if cmd[:2] == ["gio", "trash"]:
        return fake_trash(cmd[-1])
    return 127, "", "%s is not faked" % cmd[0]


S.run = fake_run
U.RUN = fake_run
cap_tidy.RUN = fake_run


def fake_open(*paths):
    """A fake /proc where one of our processes holds `paths` open."""
    import shutil
    shutil.rmtree(PROC, ignore_errors=True)
    fd = os.path.join(PROC, "4242", "fd")
    os.makedirs(fd)
    os.makedirs(os.path.join(PROC, "self"))
    for i, p in enumerate(paths):
        os.symlink(p, os.path.join(fd, str(10 + i)))


def reset(folder):
    import shutil
    shutil.rmtree(folder, ignore_errors=True)
    os.makedirs(folder)


# ================================================================== names and kinds
check("kind pdf", T.kind_of("Invoice.PDF") == "documents")
check("kind tar.gz", T.kind_of("src.tar.gz") == "archives")
check("kind appimage", T.kind_of("App-x86_64.AppImage") == "installers")
check("kind deb/exe", T.kind_of("a.deb") == T.kind_of("setup.exe") == "installers")
check("kind mp3/mkv", (T.kind_of("song.mp3"), T.kind_of("film.mkv")) == ("music", "videos"))
check("kind unknown", T.kind_of("notes") is None and T.kind_of("script.py") is None)
check("photo jpg, not png", T.is_photo("IMG_1.JPG") and not T.is_photo("screen.png"))
check("split tar.gz", T.split_name("src.tar.gz") == ("src", ".tar.gz"))
check("split plain", T.split_name("a.b.pdf") == ("a.b", ".pdf"))
check("split dotless", T.split_name("README") == ("README", ""))
reset(os.path.join(ROOT, "names"))
N = os.path.join(ROOT, "names")
write(os.path.join(N, "cv.pdf"))
write(os.path.join(N, "cv (2).pdf"))
write(os.path.join(N, "src.tar.gz"))
check("clash gets (3)", T.unique_name(N, "cv.pdf") == os.path.join(N, "cv (3).pdf"))
check("free name kept", T.unique_name(N, "new.pdf") == os.path.join(N, "new.pdf"))
check("clash tar.gz", T.unique_name(N, "src.tar.gz") == os.path.join(N, "src (2).tar.gz"))
check("clash with planned names", T.unique_name(N, "x.pdf", {os.path.join(N, "x.pdf")}) ==
      os.path.join(N, "x (2).pdf"))
for n in DATA["copy_names"]:
    check("copy mark: " + n, T.is_copy_name(n.lower()))
for n in DATA["not_copy_names"]:
    check("not a copy: " + n, not T.is_copy_name(n))
names = {"film.mkv.part", "film.mkv", "doc.pdf.crdownload", "big.iso", "x.!ut"}
check("partial .part", T.is_partial("film.mkv.part", names))
check("placeholder next to .part", T.is_partial("film.mkv", names))
check("crdownload", T.is_partial("doc.pdf.crdownload", names))
check("utorrent", T.is_partial("x.!ut", names))
check("finished file", not T.is_partial("big.iso", names))
check("launcher: plain path", T.referenced(os.path.join(HOME, "A b.AppImage"), "Exec=%s/A\\ b.AppImage" % HOME, HOME))
check("launcher: ~ form", T.referenced(os.path.join(HOME, "Apps", "x.AppImage"), "Exec=~/Apps/x.AppImage", HOME))
check("launcher: $HOME form", T.referenced(os.path.join(HOME, "x.AppImage"), 'Exec="$HOME/x.AppImage"', HOME))
check("launcher: other file", not T.referenced(os.path.join(HOME, "y.AppImage"), "Exec=~/x.AppImage", HOME))
check("libreoffice lock", T.lock_open("cv.odt", {".~lock.cv.odt#", "cv.odt"}))
check("folder name it", folder_name("documents", "it") == IT["documents"] != "Documents")
check("folder name en / unknown lang", folder_name("images", "en") == folder_name("images", "xx") == "Pictures")
check("an existing folder in another language is reused",
      T.kind_folder("/d", "documents", "en", [IT["documents"].upper()]) == "/d/" + IT["documents"].upper())
check("existing subfolder in other language reused",
      T.kind_folder("/f", "documents", "it", ["documents", "Zeta"]) == "/f/documents")
check("new subfolder in the user's language", T.kind_folder("/f", "music", "it", ["Other"]) == "/f/" + IT["music"])

# ================================================================== dates
P = write(os.path.join(ROOT, "exif", "IMG_0001.jpg"), jpeg_with_date())
check("exif date", T.exif_date(P) == (2019, 7))
check("photo month from exif", T.photo_month(P, OLD)[0] == "2019-07")
P2 = write(os.path.join(ROOT, "exif", "plain.jpg"), b"\xff\xd8\xff\xd9")
check("no exif", T.exif_date(P2) is None)
check("photo month from file date", T.photo_month(P2, OLD)[0] == time.strftime("%Y-%m", time.localtime(OLD)))
P3 = write(os.path.join(ROOT, "exif", "bad.jpg"), b"\xff\xd8\xff\xe1\x00\x10Exif\x00\x00MM\x00*\x00\x00\xff\xff")
check("broken exif is no date", T.exif_date(P3) is None)
P4 = write(os.path.join(ROOT, "exif", "notjpeg.jpg"), b"hello")
check("not a jpeg", T.exif_date(P4) is None)

# ================================================================== folders refused
check("home refused", T.folder_problem(HOME, HOME) == "home")
check("outside refused", T.folder_problem(ROOT, HOME) == "outside")
check("system folder refused", T.folder_problem("/usr", HOME) == "outside")
os.makedirs(os.path.join(HOME, ".config", "x"), exist_ok=True)
check("hidden refused", T.folder_problem(os.path.join(HOME, ".config", "x"), HOME) == "hidden")
os.makedirs(os.path.join(HOME, "Secret", "in"), exist_ok=True)
check("protected refused", T.folder_problem(os.path.join(HOME, "Secret", "in"), HOME, T.protected_roots()) ==
      "protected")
check("missing", T.folder_problem(os.path.join(HOME, "Nope"), HOME) == "missing")
check("downloads fine", T.folder_problem(DL, HOME, T.protected_roots()) is None)
os.symlink(ROOT, os.path.join(HOME, "escape"))
check("link to outside refused", T.folder_problem(os.path.join(HOME, "escape"), HOME) == "outside")


# ================================================================== the plan
def fill_downloads():
    reset(DL)
    write(os.path.join(DL, "invoice.pdf"), b"invoice-1")
    write(os.path.join(DL, "invoice (1).pdf"), b"invoice-1")            # a copy: to the Trash
    write(os.path.join(DL, "cv.docx"), b"cv")
    write(os.path.join(DL, "IMG_0001.jpg"), jpeg_with_date())            # photo, July 2019
    write(os.path.join(DL, "screen.png"), b"png")                         # picture, not by month
    write(os.path.join(DL, "song.mp3"), b"mp3")
    write(os.path.join(DL, "film.mkv"), b"mkv")
    write(os.path.join(DL, "src.tar.gz"), b"tgz")
    write(os.path.join(DL, "tool.deb"), b"deb")
    write(os.path.join(DL, "App.AppImage"), b"appimage")                  # in the menu: stays
    write(os.path.join(DL, "notes"), b"plain")                            # other kind: stays
    write(os.path.join(DL, ".hidden.pdf"), b"hidden")
    write(os.path.join(DL, "big.iso.part"), b"partial")
    write(os.path.join(DL, "big.iso"), b"")                               # its placeholder
    write(os.path.join(DL, "open.pdf"), b"open")                          # held by a process
    write(os.path.join(DL, "report.odt"), b"lo")
    write(os.path.join(DL, ".~lock.report.odt#"), b"lock")                # open in LibreOffice
    write(os.path.join(DL, "fresh.pdf"), b"fresh", when=time.time())      # just downloaded
    write(os.path.join(DL, "Project", "inside.pdf"), b"inside")          # inside a subfolder
    os.symlink(os.path.join(DL, "invoice.pdf"), os.path.join(DL, "link.pdf"))
    write(os.path.join(DL, "Documents", "old.pdf"), b"older")             # existing kind folder (English)
    write(os.path.join(DL, "Documents", "cv.docx"), b"another cv")        # same name, other content
    write(os.path.join(DL, "song2.mp3"), b"mp3-same")
    write(os.path.join(DL, IT["music"], "song2.mp3"), b"mp3-same")           # identical, already in place
    apps = os.path.join(HOME, ".local", "share", "applications")
    os.makedirs(apps, exist_ok=True)
    with open(os.path.join(apps, "app.desktop"), "w") as f:
        f.write("[Desktop Entry]\nExec=%s %%U\n" % os.path.join(DL, "App.AppImage"))
    fake_open(os.path.join(DL, "open.pdf"))


fill_downloads()
XDG = {"documents": DOCS, "images": PICS, "videos": os.path.join(HOME, "Videos"),
       "music": os.path.join(HOME, "Music")}
plan = T.build_plan(DL, "all", lang="it", xdg=XDG, opened=T.open_paths(uid=os.getuid()),
                    refs=T.reference_text(HOME), roots=T.protected_roots())
moves = {os.path.relpath(m["from"], DL): os.path.relpath(m["to"], DL) for m in plan["moves"]}
trash = {os.path.relpath(t["path"], DL): t for t in plan["trash"]}
check("fake /proc read", os.path.join(DL, "open.pdf") in T.open_paths(uid=os.getuid()))
check("pdf into the existing Documents", moves.get("invoice.pdf") == "Documents/invoice.pdf", moves)
check("clash gets (2)", moves.get("cv.docx") == "Documents/cv (2).docx", moves)
check("photo by month (exif)", moves.get("IMG_0001.jpg") == IT["images"] + "/2019-07/IMG_0001.jpg", moves)
check("png not by month", moves.get("screen.png") == IT["images"] + "/screen.png", moves)
check("music", moves.get("song.mp3") == IT["music"] + "/song.mp3", moves)
check("video", moves.get("film.mkv") == IT["videos"] + "/film.mkv", moves)
check("archive", moves.get("src.tar.gz") == IT["archives"] + "/src.tar.gz", moves)
check("installer", moves.get("tool.deb") == IT["installers"] + "/tool.deb", moves)
check("copy to the Trash, original kept", "invoice (1).pdf" in trash and
      trash["invoice (1).pdf"]["keep"] == os.path.join(DL, "invoice.pdf") and "invoice (1).pdf" not in moves)
check("identical file already in place -> Trash", "song2.mp3" in trash and trash["song2.mp3"]["why"] == "already"
      and "song2.mp3" not in moves)
for left in ("App.AppImage", "notes", ".hidden.pdf", "big.iso.part", "big.iso", "open.pdf", "report.odt",
             "fresh.pdf", "link.pdf", "Project/inside.pdf", "Project", "Documents/old.pdf",
             ".~lock.report.odt#"):
    check("left alone: " + left, left not in moves and left not in trash)
sk = plan["skipped"]
check("skipped counts", (sk["open"], sk["partial"], sk["recent"], sk["linked"], sk["links"]) == (2, 2, 1, 1, 1), sk)
check("hidden counted", sk["hidden"] == 2, sk)
check("other kind stays", plan["stay"] == 1, plan["stay"])
check("nothing moved by planning", os.path.isfile(os.path.join(DL, "invoice.pdf")) and
      not os.path.exists(os.path.join(DL, IT["images"])))
text = T.describe(plan, HOME)
check("plan text: head", text.startswith("Here is my plan for ~/Downloads (nothing has been moved yet):"), text)
check("plan text: kinds", "- 2 files into Documents (for example cv.docx, invoice.pdf)" in text, text)
check("plan text: photos by month", "- 1 photo into %s, by month: 2019-07 (1)" % IT["images"] in text, text)
check("plan text: duplicates", "- 2 duplicates to the Trash (invoice (1).pdf, same as invoice.pdf;" in text, text)
check("plan text: open files", "I'm leaving out 2 files that are open in an app." in text, text)
check("plan text: partial", "2 downloads still in progress" in text, text)
check("plan text: launcher", "1 file used by a launcher or by the Dock" in text, text)
check("plan text: question", text.endswith("Shall I go ahead? Say “yes” or “no”. Everything can be undone "
                                           "with one “undo”."), text)
check("log line has no names", "invoice" not in T.summary(plan) and "moves" in T.summary(plan))

# a protected file inside the folder
write(os.path.join(DL, "x.pdf"))
T.PROTECTED_LIST = os.path.join(ROOT, "protected-2")
with open(T.PROTECTED_LIST, "w") as f:
    f.write(os.path.join(DL, "x.pdf") + "\n")
p2 = T.build_plan(DL, "all", lang="it", xdg=XDG, roots=T.protected_roots())
check("protected file left alone", all(m["from"] != os.path.join(DL, "x.pdf") for m in p2["moves"]) and
      p2["skipped"]["protected"] == 1)
os.remove(os.path.join(DL, "x.pdf"))
T.PROTECTED_LIST = PROTECTED

# documents already in Documents stay; photos there go by month
reset(os.path.join(HOME, "Documents"))
write(os.path.join(DOCS, "a.pdf"))
write(os.path.join(DOCS, "IMG_1.jpg"), jpeg_with_date(b"2024:02:03 08:00:00"))
p3 = T.build_plan(DOCS, "all", lang="en", xdg=XDG)
m3 = {os.path.relpath(m["from"], DOCS): os.path.relpath(m["to"], DOCS) for m in p3["moves"]}
check("documents stay in Documents", "a.pdf" not in m3 and p3["stay"] == 1, m3)
check("photo in Documents -> Pictures subfolder by month", m3.get("IMG_1.jpg") == "Pictures/2024-02/IMG_1.jpg", m3)
reset(PICS)
write(os.path.join(PICS, "IMG_2.jpg"), jpeg_with_date(b"2023:11:30 08:00:00"))
write(os.path.join(PICS, "draw.png"))
p4 = T.build_plan(PICS, "all", lang="en", xdg=XDG)
m4 = {os.path.relpath(m["from"], PICS): os.path.relpath(m["to"], PICS) for m in p4["moves"]}
check("photos in Pictures by month in place", m4 == {"IMG_2.jpg": "2023-11/IMG_2.jpg"}, m4)

# mode duplicates
pd = T.build_plan(DL, "duplicates", lang="it", xdg=XDG)
check("duplicates mode: no moves", pd["moves"] == [] and len(pd["trash"]) == 1 and
      pd["trash"][0]["path"].endswith("invoice (1).pdf"), pd["trash"])
reset(os.path.join(ROOT, "nodup"))
os.makedirs(os.path.join(HOME, "Clean"), exist_ok=True)
write(os.path.join(HOME, "Clean", "a.txt"), b"a")
write(os.path.join(HOME, "Clean", "b.txt"), b"b")                       # same size, other content
write(os.path.join(HOME, "Clean", "e1.txt"), b"")
write(os.path.join(HOME, "Clean", "e2.txt"), b"")                       # empty files are not duplicates
pn = T.build_plan(os.path.join(HOME, "Clean"), "duplicates")
check("same size, other content: not duplicates", pn["trash"] == [])
check("no duplicates text", T.describe(pn, HOME) == "I found no duplicates in ~/Clean.", T.describe(pn, HOME))
three = os.path.join(HOME, "Three")
write(os.path.join(three, DATA["copy_of_photo"]), b"same", when=OLD - 100)
write(os.path.join(three, "z.jpg"), b"same", when=OLD)
write(os.path.join(three, "y.jpg"), b"same", when=OLD - 50)
p5 = T.build_plan(three, "duplicates")
check("keeper: the name without a copy mark, then the oldest",
      {os.path.basename(t["path"]) for t in p5["trash"]} == {DATA["copy_of_photo"], "z.jpg"} and
      all(t["keep"].endswith("/y.jpg") for t in p5["trash"]), p5["trash"])
budget = T._Hasher(budget=3)
check("hash budget: big files not compared", T.duplicate_groups(
    [{"name": "a", "path": os.path.join(three, "z.jpg"), "size": 4, "mtime_ns": 1},
     {"name": "b", "path": os.path.join(three, "y.jpg"), "size": 4, "mtime_ns": 2}], budget) == [] and
      budget.skipped == 2)

# mode photos: the old ones only, into Pictures by month
reset(DESK)
write(os.path.join(DESK, "IMG_old.jpg"), jpeg_with_date(b"2020:05:01 12:00:00"), when=time.time() - 5 * 86400)
write(os.path.join(DESK, "IMG_new.jpg"), b"\xff\xd8\xff\xd9", when=time.time() - 5 * 86400)
write(os.path.join(DESK, "IMG_aged.heic"), b"heic", when=OLD)
write(os.path.join(DESK, "draw.png"), b"png", when=OLD)
write(os.path.join(DESK, "a.pdf"), b"pdf", when=OLD)
pp = T.build_plan(DESK, "photos", lang="en", xdg=XDG, old_days=T.OLD_DAYS)
mp = {os.path.basename(m["from"]): os.path.relpath(m["to"], HOME) for m in pp["moves"]}
check("old photos: camera date decides", mp.get("IMG_old.jpg") == "Pictures/2020-05/IMG_old.jpg", mp)
check("old photos: file date when no camera date", mp.get("IMG_aged.heic") ==
      "Pictures/%s/IMG_aged.heic" % time.strftime("%Y-%m", time.localtime(OLD)), mp)
check("recent photo stays, png and pdf stay", set(mp) == {"IMG_old.jpg", "IMG_aged.heic"}, mp)
check("photos text", "- 2 photos into ~/Pictures, by month:" in T.describe(pp, HOME), T.describe(pp, HOME))
pa = T.build_plan(DESK, "photos", lang="en", xdg=XDG, old_days=0)
check("all photos when «old» is not said", len(pa["moves"]) == 3)
check("photos without a Pictures folder", T.build_plan(DESK, "photos", xdg={})["moves"] == [])

# photos already in their month folder (~/Pictures/2024-05): never «duplicates of
# themselves», never renamed in place, also when the hash budget is used up
MONTH = os.path.join(PICS, "2024-05")
reset(MONTH)
write(os.path.join(MONTH, "IMG_a.jpg"), jpeg_with_date(b"2024:05:03 09:00:00"))
write(os.path.join(MONTH, "IMG_b.jpg"), jpeg_with_date(b"2024:05:04 09:00:00") + b"b")
for mode in ("photos", "all"):
    pm2 = T.build_plan(MONTH, mode, lang="en", xdg=XDG, old_days=0)
    check("month folder (%s): nothing to the Trash" % mode, pm2["trash"] == [], pm2["trash"])
    check("month folder (%s): nothing renamed in place" % mode,
          not any(os.path.dirname(m["to"]) == MONTH for m in pm2["moves"]), pm2["moves"])
saved_hasher = T._Hasher
T._Hasher = lambda: saved_hasher(budget=1)
pm3 = T.build_plan(MONTH, "photos", lang="en", xdg=XDG, old_days=0)
T._Hasher = saved_hasher
check("month folder, budget used: nothing moved or trashed", pm3["moves"] == [] and pm3["trash"] == [],
      (pm3["moves"], pm3["trash"]))
check("month folder: the photos stay", pm3["stay"] == 2, pm3["stay"])
same = {"path": os.path.join(MONTH, "IMG_a.jpg"), "keep": os.path.join(MONTH, "IMG_a.jpg"), "why": "already"}
st_a = os.stat(same["path"])
same.update(size=st_a.st_size, mtime_ns=st_a.st_mtime_ns, keep_size=st_a.st_size, keep_mtime_ns=st_a.st_mtime_ns)
asked = []
rs = T.run({"folder": MONTH, "moves": [], "trash": [same]}, trash=lambda p: asked.append(p) or False, home=HOME)
check("run: a file is never trashed as its own copy", asked == [] and rs["trashed"] == [] and
      os.path.isfile(same["path"]), (asked, rs))

# a lot of files: the first MAX_FILES now
many = os.path.join(HOME, "Many")
for i in range(7):
    write(os.path.join(many, "f%d.pdf" % i), b"%d" % i)
saved_max, T.MAX_FILES = T.MAX_FILES, 5
pm = T.build_plan(many, "all")
T.MAX_FILES = saved_max
check("max files", len(pm["moves"]) == 5 and pm["more"] == 2)

# ================================================================== run and undo (module level)
fill_downloads()
before = tree()
plan = T.build_plan(DL, "all", lang="it", xdg=XDG, opened=T.open_paths(uid=os.getuid()),
                    refs=T.reference_text(HOME), roots=T.protected_roots())
# after the plan: someone takes a planned name, and one file changes
write(os.path.join(DL, IT["archives"], "src.tar.gz"), b"other tgz")
write(os.path.join(DL, "film.mkv"), b"changed!")
W.calls.clear()


def trash(path):
    rc, _o, _e = fake_run(["gio", "trash", "--", path])
    return rc == 0 and not os.path.lexists(path)


rec = T.run(plan, trash=trash, find_trashed=U.find_trashed, roots=T.protected_roots(), home=HOME)
moved = {os.path.relpath(m["from"], DL): os.path.relpath(m["to"], DL) for m in rec["moved"]}
check("run: moved", moved.get("invoice.pdf") == "Documents/invoice.pdf" and
      os.path.isfile(os.path.join(DL, "Documents", "invoice.pdf")), moved)
check("run: clash at run time gets (2)", moved.get("src.tar.gz") == IT["archives"] + "/src (2).tar.gz" and
      os.path.isfile(os.path.join(DL, IT["archives"], "src.tar.gz")), moved)
check("run: changed file left", "film.mkv" not in moved and os.path.isfile(os.path.join(DL, "film.mkv")) and
      rec["changed"] == 1, rec["changed"])
check("run: photo folder made", os.path.isfile(os.path.join(DL, IT["images"], "2019-07", "IMG_0001.jpg")))
check("run: made folders recorded", os.path.join(DL, IT["images"]) in rec["dirs"] and
      os.path.join(DL, IT["images"], "2019-07") in rec["dirs"] and os.path.join(DL, "Documents") not in rec["dirs"])
check("run: duplicates trashed", len(rec["trashed"]) == 2 and all(t["trash_file"] for t in rec["trashed"]))
check("run: only gio trash", W.calls and all(c[:2] == ["gio", "trash"] for c in W.calls))
after = tree()
check("run: no file lost", len(after) == len(before) + 1, (len(before), len(after)))
ok, said = T.describe_run(rec, HOME)
check("run text", ok and said.startswith("I tidied ~/Downloads: 7 files moved, 2 duplicates moved to the Trash.")
      and "1 file changed after the plan: I left it as it is." in said and said.endswith(
          "Say “undo” to put everything back as it was."), said)

# undo: one moved file was moved away by hand, one old name was taken again
os.rename(os.path.join(DL, IT["music"], "song.mp3"), os.path.join(HOME, "song.mp3"))
ok, said = T.undo(rec, move_back=U._op_move_back, restore=U._op_restore, home=HOME)
check("undo: files back", ok and os.path.isfile(os.path.join(DL, "invoice.pdf")) and
      os.path.isfile(os.path.join(DL, "IMG_0001.jpg")) and os.path.isfile(os.path.join(DL, "src.tar.gz")), said)
check("undo: duplicates back from the Trash", os.path.isfile(os.path.join(DL, "invoice (1).pdf")) and
      os.path.isfile(os.path.join(DL, "song2.mp3")) and not os.listdir(os.path.join(TRASH, "info")), said)
check("undo: made folders removed", not os.path.exists(os.path.join(DL, IT["images"])) and
      not os.path.exists(os.path.join(DL, IT["installers"])))
check("undo: folders that were there stay", os.path.isdir(os.path.join(DL, "Documents")) and
      os.path.isdir(os.path.join(DL, IT["music"])))
check("undo: a made folder with something new in it stays", os.path.isdir(os.path.join(DL, IT["archives"])))
check("undo: the file moved by hand is named and left", "song.mp3" in said and
      os.path.isfile(os.path.join(HOME, "song.mp3")) and "1 item had changed after the tidy" in said, said)
check("undo text", said.startswith("Undone in ~/Downloads: 6 files back in their place, 2 duplicates back from "
                                   "the Trash."), said)

# undo refused when nothing can go back
reset(os.path.join(HOME, "R"))
R = os.path.join(HOME, "R")
write(os.path.join(R, "a.pdf"), b"a")
pr = T.build_plan(R, "all", lang="en")
rr = T.run(pr, trash=trash, home=HOME)
check("run R", len(rr["moved"]) == 1)
write(os.path.join(R, "a.pdf"), b"new file with the old name")
ok, said = T.undo(rr, move_back=U._op_move_back, restore=U._op_restore, home=HOME)
check("undo refused: old name taken", not ok and said == "I can't undo it: there's already something called "
      "a.pdf in its old place.", said)
os.remove(os.path.join(R, "Documents", "a.pdf"))
os.remove(os.path.join(R, "a.pdf"))

# undo refused when another file now has the moved file's name (review minor 8)
write(os.path.join(R, "b.pdf"), b"b")
rb = T.run(T.build_plan(R, "all", lang="en"), trash=trash, home=HOME)
check("run R b", [os.path.basename(m["to"]) for m in rb["moved"]] == ["b.pdf"] and "size" in rb["moved"][0])
os.remove(os.path.join(R, "Documents", "b.pdf"))
write(os.path.join(R, "Documents", "b.pdf"), b"a later, different file", when=time.time() - 3600)
ok, said = T.undo(rb, move_back=U._op_move_back, restore=U._op_restore, home=HOME)
check("undo refused: a different file under the moved name", not ok and "b.pdf was changed after that" in said and
      os.path.isfile(os.path.join(R, "Documents", "b.pdf")) and not os.path.exists(os.path.join(R, "b.pdf")), said)
old_rec = {"moved": [{k: v for k, v in rb["moved"][0].items() if k in ("from", "to")}], "folder": R}
ok, said = T.undo(old_rec, move_back=U._op_move_back, restore=U._op_restore, home=HOME)
check("undo of an old record without stamps still works", ok and os.path.isfile(os.path.join(R, "b.pdf")), said)

# a cross-device move that fails leaves no stray copy (review minor 7)
import errno as _errno  # noqa: E402
import shutil as _shutil  # noqa: E402
X = os.path.join(HOME, "X")
reset(X)
xs = write(os.path.join(X, "c.pdf"), b"c" * 100)
real_rename, real_copy2, real_remove = os.rename, _shutil.copy2, os.remove


def exdev(a, b):
    raise OSError(_errno.EXDEV, "cross-device")


def half_copy(a, b):
    with open(b, "wb") as f:
        f.write(b"c" * 10)
    raise OSError(_errno.ENOSPC, "no space")


def no_remove(p):
    if p == xs:
        raise OSError(_errno.EACCES, "denied")
    real_remove(p)


os.rename, _shutil.copy2 = exdev, half_copy
moved_ok = T._move(xs, os.path.join(X, "d1.pdf"))
os.rename, _shutil.copy2 = real_rename, real_copy2
check("failed copy: no partial file", not moved_ok and not os.path.exists(os.path.join(X, "d1.pdf")) and
      os.path.isfile(xs))
os.rename, os.remove = exdev, no_remove
moved_ok = T._move(xs, os.path.join(X, "d2.pdf"))
os.rename, os.remove = real_rename, real_remove
check("source not removable: no second copy", not moved_ok and not os.path.exists(os.path.join(X, "d2.pdf")) and
      os.path.isfile(xs))

# network and FUSE mounts are refused (review minor 6)
MI = os.path.join(ROOT, "mountinfo")
with open(MI, "w") as f:
    f.write("22 1 8:1 / / rw,relatime shared:1 - ext4 /dev/sda1 rw\n"
            "40 22 0:50 / %s/NAS rw,relatime shared:5 - cifs //nas/share rw\n"
            "41 22 0:51 / %s/My\\040Cloud rw - fuse.rclone remote: rw\n"
            "42 22 8:17 / %s/Disk rw - fuseblk /dev/sdb1 rw\n"
            "43 22 0:52 / %s/Pictures/Phone rw - nfs4 nas:/photos rw\n" % (HOME, HOME, HOME, HOME))
check("remote roots", T.remote_roots(MI) == [HOME + "/NAS", HOME + "/My Cloud", HOME + "/Pictures/Phone"],
      T.remote_roots(MI))
check("no mountinfo: nothing remote", T.remote_roots(os.path.join(ROOT, "nope")) == [])
for d in ("NAS/in", "My Cloud", "Disk"):
    os.makedirs(os.path.join(HOME, d), exist_ok=True)
check("network folder refused", T.folder_problem(os.path.join(HOME, "NAS", "in"), HOME,
                                                 remote=T.remote_roots(MI)) == "network")
check("fuse folder refused", T.folder_problem(os.path.join(HOME, "My Cloud"), HOME,
                                              remote=T.remote_roots(MI)) == "network")
check("fuseblk (local disk) allowed", T.folder_problem(os.path.join(HOME, "Disk"), HOME,
                                                       remote=T.remote_roots(MI)) is None)
check("network text", "network" in T.folder_problem_text("network"))
saved_mi, T.MOUNTINFO = T.MOUNTINFO, MI
check("network folder refused (mountinfo read)", T.folder_problem(os.path.join(HOME, "NAS", "in"), HOME) == "network")
reset(DESK)
write(os.path.join(DESK, "IMG_n.jpg"), jpeg_with_date(b"2021:03:01 12:00:00"))
pn = T.build_plan(DESK, "photos", lang="en", xdg={"images": os.path.join(HOME, "NAS")}, old_days=0)
check("photos never moved onto a network mount", pn["moves"] == [] and pn["skipped"]["protected"] == 1, pn)
T.MOUNTINFO = saved_mi
ok, said = T.undo(rr, move_back=U._op_move_back, restore=U._op_restore, home=HOME)
check("undo refused: file gone", not ok and "a.pdf is no longer where I put it" in said, said)

# the Trash refuses: the duplicate stays
reset(os.path.join(HOME, "D"))
D = os.path.join(HOME, "D")
write(os.path.join(D, "a.txt"), b"same")
write(os.path.join(D, "a (1).txt"), b"same")
pdd = T.build_plan(D, "duplicates")
W.trash_works = False
rd = T.run(pdd, trash=trash, home=HOME)
W.trash_works = True
check("trash refused: file stays", rd["trash_failed"] == 1 and os.path.isfile(os.path.join(D, "a (1).txt")))
# the original went away after the plan: the copy is not trashed
os.remove(os.path.join(D, "a.txt"))
rd = T.run(pdd, trash=trash, home=HOME)
check("original gone: copy kept", rd["trashed"] == [] and rd["changed"] == 1 and
      os.path.isfile(os.path.join(D, "a (1).txt")))
ok, said = T.describe_run(rd, HOME)
check("nothing done text", not ok and said == "Nothing was moved: the files changed after the plan.", said)

# a file opened after the plan is left
reset(os.path.join(HOME, "O"))
O = os.path.join(HOME, "O")
write(os.path.join(O, "a.pdf"))
po = T.build_plan(O, "all")
ro = T.run(po, trash=trash, opened={os.path.join(O, "a.pdf")}, home=HOME)
check("opened after the plan: left", ro["moved"] == [] and ro["changed"] == 1)

# the plan file and the record
T.save_plan(plan)
check("plan file private", os.stat(T.PLAN_FILE).st_mode & 0o777 == 0o600)
check("plan pending", T.pending_plan()["id"] == plan["id"])
check("plan expires", T.pending_plan(now=plan["made"] + T.PLAN_WINDOW + 1) is None)
check("plan from the future refused", T.pending_plan(now=plan["made"] - 10) is None)
T.drop_plan()
check("plan dropped", T.pending_plan() is None)
rid = T.save_record(dict(rec, id="abc123"))
check("record saved private", T.load_record("abc123")["folder"] == DL and
      os.stat(os.path.join(T.RECORD_DIR, "abc123.json")).st_mode & 0o777 == 0o600)
check("record id checked", T.load_record("../../etc/passwd") is None and T.load_record("") is None)
for i in range(T.KEEP_RECORDS + 3):
    T.save_record({"id": "%012x" % (0xa00 + i), "folder": DL, "moved": [], "trashed": [], "dirs": []})
check("records capped", len(os.listdir(T.RECORD_DIR)) == T.KEEP_RECORDS)

# ================================================================== phrases
for said, want in DATA["phrases"]:
    got = understanding(said)
    check("phrase: " + said, got == [("tidy_folder", want)], got)
for said in DATA["not"]:
    got = understanding(said)
    check("not a tidy: " + said, not got or got[0][0] not in ("tidy_folder", "tidy_run", "tidy_cancel"), got)
check("bare «undo» is still undo without a plan", understanding(DATA["bare_undo"]) == [("undo_last", {})])
check("model words", agent._plausible("tidy_folder", DATA["model_yes"]) and
      agent._plausible("tidy_folder", "find duplicates") and not agent._plausible("tidy_run", DATA["model_run"]) and
      not agent._plausible("tidy_undo", "undo the tidy"))

# ================================================================== the capabilities, with the journal
fill_downloads()
before = tree()
es = agent.execute("tidy_folder", {"folder": "downloads"})
check("cap plan ok", es.ok and es.message.startswith("Here is my plan for ~/Downloads"), es.message)
check("plan read-only: no journal entry", J.recent(5) == [])
check("plan read-only: nothing moved", tree() == before)
check("plan saved", T.pending_plan() is not None)
check("log is content-free", "invoice" not in es.data["log"])
for said in DATA["yes"]:
    check("yes: " + said, understanding(said) == [("tidy_run", {})], understanding(said))
for said in DATA["no"]:
    check("no: " + said, understanding(said) == [("tidy_cancel", {})], understanding(said))
W.calls.clear()
es = agent.execute("tidy_run", {})
check("cap run ok", es.ok and es.message.startswith("I tidied ~/Downloads: 8 files moved, 2 duplicates"), es.message)
check("plan used once", T.pending_plan() is None and understanding(DATA["yes"][0]) != [("tidy_run", {})])
entries = J.recent(5)
check("ONE journal entry with ONE undo", len(entries) == 1 and entries[0].capability == "tidy_run" and
      entries[0].undo_label == "Put ~/Downloads back as it was", entries)
check("journal undo data small", entries and entries[0].undo == {
    "capability": "tidy_undo", "arguments": {"record": entries[0].undo["arguments"]["record"]},
    "label": "Put ~/Downloads back as it was"}, entries and entries[0].undo)
check("nothing deleted", all(c[:2] == ["gio", "trash"] for c in W.calls))
r = J.undo(entries[0].id)
check("journal undo ok", r.ok and r.message.startswith("Undone in ~/Downloads: 8 files back in their place, "
                                                       "2 duplicates back from the Trash."), r.message)
check("back as before", tree() == before, sorted(tree() ^ before))
check("entry marked undone", J.get(entries[0].id).undone and J.latest_undoable() is None)
check("record removed after undo", not os.path.exists(os.path.join(T.RECORD_DIR,
                                                                   entries[0].undo["arguments"]["record"] + ".json")))

# «undo» right after a tidy
agent.execute("tidy_folder", {"folder": "downloads"})
agent.execute("tidy_run", {})
check("tidied again", not os.path.exists(os.path.join(DL, "invoice.pdf")))
check("«undo» undoes the tidy", understanding(DATA["bare_undo"]) == [("undo_last", {})])
r = agent.execute("undo_last", {})
check("undo_last puts it back", r.ok and os.path.isfile(os.path.join(DL, "invoice.pdf")), r.message)

# refusal through the journal when everything changed
agent.execute("tidy_folder", {"folder": "downloads", "what": "duplicates"})
es = agent.execute("tidy_run", {})
check("duplicates run", es.ok and "1 duplicate moved to the Trash" in es.message, es.message)
e = J.recent(1)[0]
write(os.path.join(DL, "invoice (1).pdf"), b"a new file with that name")
r = J.undo(e.id)
check("undo refused by the journal", not r.ok and r.message == "I can't undo it: there's already something called "
      "invoice (1).pdf in its old place.", r.message)
check("refused entry still undoable", not J.get(e.id).undone)
os.remove(os.path.join(DL, "invoice (1).pdf"))
check("then it works", J.undo(e.id).ok and os.path.isfile(os.path.join(DL, "invoice (1).pdf")))

# «no» drops the plan
agent.execute("tidy_folder", {"folder": "downloads"})
es = agent.execute("tidy_cancel", {})
check("no: nothing done", es.ok and es.message == "OK, I left everything as it was." and T.pending_plan() is None)
es = agent.execute("tidy_run", {})
check("run without a plan", not es.ok and es.message == "There's no plan waiting: ask me again to tidy a folder.")

# a plan goes stale when something else is done after it
agent.execute("tidy_folder", {"folder": "downloads"})
plan_made = T.pending_plan()["made"]
J.record("set_volume", {}, C.Outcome(True, "Volume 30%."))
with open(J.PATH, encoding="utf-8") as f:
    lines = f.read().splitlines()
last = json.loads(lines[-1])
last["time"] = plan_made + 1
lines[-1] = json.dumps(last)
with open(J.PATH, "w", encoding="utf-8") as f:
    f.write("\n".join(lines) + "\n")
check("stale after another action", understanding(DATA["yes"][0]) != [("tidy_run", {})])
es = agent.execute("tidy_run", {})
check("stale plan not run", not es.ok and os.path.isfile(os.path.join(DL, "invoice.pdf")))
T.drop_plan()

# nothing to do: no plan kept
reset(os.path.join(HOME, "Empty"))
es = agent.execute("tidy_folder", {"folder": os.path.join(HOME, "Empty")})
check("empty folder", es.ok and es.message == "~/Empty is already tidy: I found nothing to move." and
      T.pending_plan() is None, es.message)

# folders refused by the capability
for said, want in ((HOME, "I don't tidy the whole home folder"), ("/usr", "I only tidy folders inside"),
                   (os.path.join(HOME, "Secret"), "That folder is protected"),
                   ("Nowhere-at-all", "I can't find the folder “Nowhere-at-all”.")):
    es = agent.execute("tidy_folder", {"folder": said})
    check("refused: " + said, not es.ok and es.message.startswith(want), es.message)

# the folder open in the file manager
proj = os.path.join(HOME, "Projects")
write(os.path.join(proj, "a.pdf"))
WINDOWS[:] = [{"class": "firefox", "title": "Mozilla Firefox", "focusHistoryID": 0, "address": "0x1"},
              {"class": "Thunar", "title": "Projects - Thunar", "focusHistoryID": 1, "address": "0x2"}]
es = agent.execute("tidy_folder", {"folder": "this"})
check("this folder = the one open in Files", es.ok and "~/Projects" in es.message, es.message)
WINDOWS[:] = []
es = agent.execute("tidy_folder", {"folder": "this"})
check("this folder without Files", not es.ok and es.message.startswith("Which folder?"), es.message)
T.drop_plan()

# a whole conversation through the Assistant (no model): plan, «yes», «undo»
import types  # noqa: E402
from intelligence.assistant import Assistant  # noqa: E402


class FakeProvider:
    cancel_token = None
    config = types.SimpleNamespace(system="", context=4096)

    def available(self):
        return False


fill_downloads()
before = tree()
a = Assistant(provider=FakeProvider())
reply = a.respond(DATA["phrases"][0][0])
check("assistant: plan said", reply.startswith("Here is my plan for ~/Downloads") and tree() == before, reply)
reply = a.respond(DATA["yes"][0])
check("assistant: «yes» runs it", reply.startswith("I tidied ~/Downloads") and
      not os.path.exists(os.path.join(DL, "invoice.pdf")), reply)
reply = a.respond(DATA["bare_undo"])
check("assistant: «undo» puts it back", reply.startswith("Undone in ~/Downloads") and tree() == before, reply)
reply = a.respond(DATA["phrases"][0][0])
reply = a.respond(DATA["no"][0])
check("assistant: «no» drops it", reply == "OK, I left everything as it was." and tree() == before, reply)
reply = a.respond(DATA["yes"][0])
check("assistant: a later «yes» does nothing here", not reply.startswith("I tidied") and tree() == before, reply)

# guest mode refuses everything
fill_downloads()
agent.execute("tidy_folder", {"folder": "downloads"})
guest.start()
for name, args in (("tidy_folder", {"folder": "downloads"}), ("tidy_run", {}), ("tidy_cancel", {}),
                   ("tidy_undo", {"record": "abc123"})):
    es = agent.execute(name, args)
    check("guest refuses " + name, not es.ok and es.message.startswith("I'm in guest mode"), es.message)
check("guest: nothing moved", os.path.isfile(os.path.join(DL, "invoice.pdf")))
guest.stop()
from intelligence.agent import cap_privacy  # noqa: E402
check("listed as guarded", {"tidy_folder", "tidy_run", "tidy_cancel", "tidy_undo"} <= set(cap_privacy.guarded()))
T.drop_plan()

# the undo of a record that is gone
es = agent.execute("tidy_undo", {"record": "ffffffffffff"})
check("record gone", not es.ok and es.message == "I can't undo it: the list of what I moved is gone.", es.message)

# ================================================================== by content (6.0)
check("topic: an Italian bill", T.topic_of(DATA["bill_text"]) == "bills", T.topic_of(DATA["bill_text"]))
check("topic: a bank statement", T.topic_of(DATA["bank_text"]) == "bank", T.topic_of(DATA["bank_text"]))
check("topic: a recipe has none", T.topic_of(DATA["recipe_text"]) is None)
check("topic: one word is not enough", T.topic_of("see the attached invoice") is None)
check("topic: the file name counts", T.topic_of("", "invoice_march.pdf") == "bills")
check("topic: a tie is not guessed", T.topic_of("invoice receipt bank iban") is None, T.topic_of("invoice receipt bank iban"))
check("topic folder: an existing one in another language is used",
      T.topic_folder(DOCS, "bank", "en", [DATA["bank_folder_it"]]) == os.path.join(DOCS, DATA["bank_folder_it"]))
check("topic folder: else in the user's language", T.topic_folder(DOCS, "bank", "en", []) == os.path.join(DOCS, "Bank"))

ZONES = "# comment\nIT\t+4154+01229\tEurope/Rome\nFR\t+4852+00220\tEurope/Paris\n" \
        "AR\t-3436-05827\tAmerica/Argentina/Buenos_Aires\nXX\tbad\tNowhere/Bad\n"
CITIES = T.parse_zone_tab(ZONES)
check("zone tab: cities and positions", [c[0] for c in CITIES] == ["Rome", "Paris", "Buenos Aires"] and
      abs(CITIES[0][1] - 41.9) < 0.01 and abs(CITIES[2][2] + 58.45) < 0.01, CITIES)
check("distance Rome-Milan about 477 km", 470 < T.distance_km(41.9, 12.48, 45.46, 9.19) < 485)
check("near Paris", T.nearest_city(48.85, 2.35, CITIES) == "Paris")
check("far from every city", T.nearest_city(45.46, 9.19, CITIES) is None)
GPS = {}
where = T.PhotoPlace(CITIES, home=(41.89, 12.5), read=lambda p: GPS.get(p, {}))
GPS.update({"a.jpg": {"lat": 48.86, "lon": 2.34}, "b.jpg": {"lat": 41.9, "lon": 12.49}, "c.jpg": {}})
check("photo place: Paris", where("a.jpg") == "Paris")
check("photo place: home needs no name", where("b.jpg") is None)
check("photo place: no position", where("c.jpg") is None)
check("photo place: no cities, no reading", T.PhotoPlace([], read=lambda p: 1 / 0)("a.jpg") is None)

# the content index's copy is used when it is up to date, else the file (within a budget)
import sqlite3  # noqa: E402
INDEX = os.path.join(ROOT, "index.db")
db = sqlite3.connect(INDEX)
db.execute("CREATE TABLE files (id INTEGER PRIMARY KEY, path TEXT UNIQUE, mtime REAL, content TEXT)")
db.executemany("INSERT INTO files (path, mtime, content) VALUES (?, ?, ?)",
               [("/x/indexed.pdf", 100.0, "from the index"), ("/x/stale.pdf", 50.0, "old text")])
db.commit()
db.close()
READS = []
reader = T.DocumentText(INDEX, budget=1, read=lambda p: READS.append(p) or "from the file")
check("indexed text used", reader("/x/indexed.pdf", 100.4) == "from the index" and not READS)
check("stale index: the file is read", reader("/x/stale.pdf", 99.0) == "from the file" and READS == ["/x/stale.pdf"])
check("budget spent: nothing more read", reader("/x/other.pdf", 1.0) == "" and len(READS) == 1)
reader.close()
check("no index: the file", T.DocumentText(os.path.join(ROOT, "none.db"), read=lambda p: "t")("/x/a.txt", 1.0) == "t")
check("a huge document is not read", T.DocumentText(os.path.join(ROOT, "none.db"), read=lambda p: "t")(
    "/x/a.pdf", 1.0, T.READ_BYTES + 1) == "")

TEXTS = {}


def by_text(path, mtime, size):
    return TEXTS.get(os.path.basename(path), "")


reset(DL)
write(os.path.join(DL, "scan1.pdf"), b"pdf-1")
write(os.path.join(DL, "scan2.pdf"), b"pdf-2")
write(os.path.join(DL, "recipe.txt"), b"recipe")
write(os.path.join(DL, "IMG_0001.jpg"), jpeg_with_date())
write(os.path.join(DL, "IMG_0002.jpg"), jpeg_with_date(b"2019:07:15 10:00:00"))
write(os.path.join(DL, "song.mp3"), b"mp3")
TEXTS.update({"scan1.pdf": DATA["bill_text"], "scan2.pdf": DATA["bank_text"], "recipe.txt": DATA["recipe_text"]})
places = {os.path.join(DL, "IMG_0002.jpg"): "Paris"}
plan = T.build_plan(DL, "content", now=time.time(), lang="en", xdg={"documents": DOCS, "images": PICS},
                    read_text=by_text, place=places.get)
moves = {os.path.basename(m["from"]): os.path.relpath(m["to"], DL) for m in plan["moves"]}
check("content: a bill into Documents/Bills and Invoices",
      moves.get("scan1.pdf") == os.path.join("Documents", "Bills and Invoices", "scan1.pdf"), moves)
check("content: a bank statement into Documents/Bank", moves.get("scan2.pdf") == os.path.join("Documents", "Bank", "scan2.pdf"))
check("content: no topic, into Documents as usual", moves.get("recipe.txt") == os.path.join("Documents", "recipe.txt"))
check("content: a photo by month", moves.get("IMG_0001.jpg") == os.path.join("Pictures", "2019-07", "IMG_0001.jpg"))
check("content: a photo by month and place",
      moves.get("IMG_0002.jpg") == os.path.join("Pictures", "2019-07 Paris", "IMG_0002.jpg"), moves)
check("content: other kinds as usual", moves.get("song.mp3") == os.path.join("Music", "song.mp3"))
check("content: the topic is in the move", [m.get("topic") for m in plan["moves"] if m["from"].endswith("scan1.pdf")] == ["bills"])
said = T.describe(plan, HOME)
check("content: the plan names the topic folders", "into Bank" in said and "into Bills and Invoices" in said and
      "2019-07 Paris (1)" in said, said)
check("content: nothing moved yet", os.path.isfile(os.path.join(DL, "scan1.pdf")))
plan = T.build_plan(DL, "all", now=time.time(), lang="en", xdg={"documents": DOCS, "images": PICS},
                    read_text=by_text, place=places.get)
check("«all» never reads the content", all("topic" not in m and "Paris" not in m["to"] for m in plan["moves"]))

reset(DOCS)
write(os.path.join(DOCS, "scan1.pdf"), b"pdf-1")
write(os.path.join(DOCS, "recipe.txt"), b"recipe")
write(os.path.join(DOCS, "statement.pdf"), b"pdf-3")
write(os.path.join(DOCS, DATA["bank_folder_it"], "old.pdf"), b"old")
TEXTS["statement.pdf"] = DATA["bank_text"]
plan = T.build_plan(DOCS, "content", now=time.time(), lang="en", xdg={"documents": DOCS, "images": PICS},
                    read_text=by_text, place=places.get)
moves = {os.path.basename(m["from"]): os.path.relpath(m["to"], DOCS) for m in plan["moves"]}
check("in Documents: by topic, inside Documents", moves.get("scan1.pdf") == os.path.join("Bills and Invoices", "scan1.pdf"), moves)
check("in Documents: the existing Italian topic folder is used",
      moves.get("statement.pdf") == os.path.join(DATA["bank_folder_it"], "statement.pdf"), moves)
check("in Documents: no topic, it stays", "recipe.txt" not in moves and plan["stay"] == 1)
check("subfolders are not touched", os.path.isfile(os.path.join(DOCS, DATA["bank_folder_it"], "old.pdf")) and
      all("old.pdf" not in m["from"] for m in plan["moves"]))

# a name from the content
from datetime import datetime  # noqa: E402
NOW = datetime(2024, 6, 1).timestamp()
check("date: dd/mm/yyyy", T.text_date("del 15/03/2024", NOW) == "2024-03-15")
check("date: mm/dd/yyyy when only that can be", T.text_date("on 03/15/2024", NOW) == "2024-03-15")
check("date: ISO first in the text wins", T.text_date("2024-01-02 then 15/03/2024", NOW) == "2024-01-02")
check("date: never in the future", T.text_date("due 01/01/2030", NOW) is None)
check("date: impossible dates skipped", T.text_date("31/02/2024 and 1.2.2024", NOW) == "2024-02-01")
check("title: the first line that reads as one", T.title_line("12345\n\n  Contratto di locazione  \nart. 1") ==
      "Contratto di locazione")
check("title: all capitals made readable", T.title_line("ACME POWER LTD") == "Acme power ltd")
check("clean name: no slashes or quotes", T.clean_name('a/b: "c"?') == "A b c")
check("clean name: at most NAME_CHARS", len(T.clean_name("word " * 40)) <= T.NAME_CHARS)
got = T.document_name(DATA["bill_text"], ".pdf", "it", NOW)
check("document name: label, title, date", got == "%s %s.pdf" % (DATA["bill_label_it"], DATA["bill_name_it_tail"]), got)
check("document name: in English", T.document_name(DATA["bill_text"], ".pdf", "en", NOW) ==
      DATA["bill_name_en"] + ".pdf")
check("document name: the label is not repeated", T.document_name("INVOICE 12\npaid", ".pdf", "en", NOW) ==
      "Invoice 12.pdf", T.document_name("INVOICE 12\npaid", ".pdf", "en", NOW))
check("document name: nothing readable", T.document_name("1234 5678\n----", ".pdf", "en", NOW) is None)
check("photo name", T.photo_name("A dog running on the beach.", "2024-08-15", "Paris", ".jpg") ==
      "2024-08-15 Paris A dog running on the beach.jpg")
check("photo name: no caption, no place", T.photo_name("", "2024-08-15", "", ".jpg") is None)

for said, want in DATA["content_phrases"]:
    got = understanding(said)
    check("by content: " + said, got == [("tidy_folder", want)], got)
for said, want in DATA["suggest_phrases"]:
    got = understanding(said)
    check("suggest: " + said, got == [("suggest_name", want)], got)

# the capability, «rename it», and the Undo
T.drop_plan()
BILL = write(os.path.join(DOCS, "scan0001.txt"), DATA["bill_text"])
es = agent.execute("suggest_name", {"item": BILL})
NEW_NAME = DATA["bill_name_en"] + ".txt"
check("suggest: the name, nothing renamed", es.ok and "“%s”" % NEW_NAME in es.message and
      os.path.isfile(BILL), es.message)
check("suggest: a read-only action, no journal entry", J.recent(1) == [] or J.recent(1)[0].capability != "suggest_name")
check("suggest: the log keeps no content", "Enel" not in es.data["log"])
from intelligence import store  # noqa: E402
store.save_turn("suggest a name", es.message)      # what the assistant saves after the answer
for said in DATA["rename_yes"]:
    got = understanding(said)
    check("rename yes: " + said, got == [("rename_item", {"item": BILL, "new_name": NEW_NAME})], got)
es = agent.execute(*understanding(DATA["rename_yes"][0])[0])
NEW = os.path.join(DOCS, NEW_NAME)
check("renamed", es.ok and os.path.isfile(NEW) and not os.path.exists(BILL), es.message)
check("the rename has its Undo", J.recent(1)[0].capability == "rename_item" and J.recent(1)[0].undo_label)
check("once renamed, «rename it» is not the old suggestion again", understanding("rename it") != [("rename_item", {
    "item": BILL, "new_name": NEW_NAME})])
r = agent.execute("undo_last", {})
check("undo puts the old name back", r.ok and os.path.isfile(BILL) and not os.path.exists(NEW), r.message)
cap_tidy._suggested["at"] -= cap_tidy.SUGGESTION_SECONDS + 1
check("an old suggestion is not «rename it»", understanding("rename it") != [("rename_item", {
    "item": BILL, "new_name": NEW_NAME})])
agent.execute("suggest_name", {"item": BILL})
fill_downloads()
agent.execute("tidy_folder", {"folder": "downloads"})
check("a newer tidy plan takes «yes»", understanding(DATA["yes"][0]) == [("tidy_run", {})])
es = agent.execute("suggest_name", {"item": BILL})
store.save_turn("suggest a name", es.message)
check("a newer suggestion takes «yes» and drops the plan", understanding(DATA["yes"][0])[0][0] == "rename_item" and
      T.pending_plan() is None)
store.save_turn("tell me a story", "Once upon a time... Shall I tell another one?")
got = understanding(DATA["yes"][0])
check("F3: «yes» to another question asked in between renames nothing", not got or got[0][0] != "rename_item", got)
check("F3: «rename it» still takes the name", understanding(DATA["rename_yes"][0])[0][0] == "rename_item")
agent.execute("suggest_name", {"item": BILL})
check("«no» drops the suggested name", understanding(DATA["no"][0]) == [("tidy_cancel", {})])
agent.execute("tidy_cancel", {})
check("then «yes» renames nothing", not understanding(DATA["yes"][0]) or understanding(DATA["yes"][0])[0][0] != "rename_item")

# «this file»: the document open in the window in front
from intelligence import resume  # noqa: E402
os.makedirs(os.path.dirname(resume.XBEL), exist_ok=True)
with open(resume.XBEL, "w", encoding="utf-8") as f:
    f.write('<?xml version="1.0"?><xbel version="1.0" xmlns:bookmark="http://www.freedesktop.org/standards/'
            'desktop-bookmarks"><bookmark href="file://%s" added="%s" modified="%s" visited="%s"/></xbel>'
            % (quote(BILL), *[time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())] * 3))
WINDOWS[:] = [{"class": "org.gnome.TextEditor", "title": "scan0001.txt - Text Editor", "size": [800, 600],
               "workspace": {"id": 1}, "focusHistoryID": 0, "mapped": True}]
es = agent.execute("suggest_name", {"item": "this"})
check("this file: the one in the window in front", es.ok and "scan0001.txt" in es.message, es.message)
WINDOWS[:] = []
es = agent.execute("suggest_name", {"item": "this"})
check("this file: none in front, it asks", not es.ok and es.message.startswith("Which file?"), es.message)
cap_tidy._suggested["path"] = ""
os.makedirs(os.path.join(HOME, "Secret"), exist_ok=True)
SECRET = write(os.path.join(HOME, "Secret", "s.txt"), DATA["bill_text"])
es = agent.execute("suggest_name", {"item": SECRET})
check("a protected file is not read", not es.ok and "protected" in es.message, es.message)
guest.start()
es = agent.execute("suggest_name", {"item": BILL})
check("guest refuses suggest_name", not es.ok and es.message.startswith("I'm in guest mode"), es.message)
guest.stop()

# ================================================================== language data
d = json.load(open(os.path.join(os.environ["ZETA_I18N_DATA"], "tidy.json"), encoding="utf-8"))
check("every kind has folder names", all(set(d["folders"][k]) >= {"en", "it"} for k in T.KINDS))
check("every kind has extensions", set(d["extensions"]) == set(T.KINDS))
check("no extension in two kinds", sum(len(v) for v in d["extensions"].values()) == len(T.EXTENSIONS))
check("photos are images", set(d["photo_extensions"]) <= set(d["extensions"]["images"]))

import shutil  # noqa: E402
shutil.rmtree(ROOT, ignore_errors=True)
print("test_tidy: %d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
