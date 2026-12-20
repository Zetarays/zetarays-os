#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for archives (agent/cap_archives.py, 5.1): compress a folder,
extract an archive into a NEW folder (never over anything), list an
archive, «this zip» = the newest archive in Downloads, protected paths
refused, Undo = the Trash entry of what was created.

The real bsdtar, zip and unzip are used when this computer has them (they
are in the image); otherwise only the commands are checked. HOME is a
temporary folder.

    python3 tools/tests/test_a1_archives.py
"""
import os
import shutil
import sys
import tempfile
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
CHROOT = os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot")
sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))
os.environ.setdefault("ZETA_I18N_DATA", os.path.join(CHROOT, "usr", "share", "zeta", "i18n-data"))
TMP = os.path.realpath(tempfile.mkdtemp(prefix="zeta-a1-archives-test-"))
os.environ["HOME"] = TMP
for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LC_TIME"):
    os.environ.pop(name, None)
os.environ["LANG"] = "C"

from intelligence.agent import capabilities as C  # noqa: E402
from intelligence.agent import cap_archives as AR  # noqa: E402
from intelligence.agent import state as S  # noqa: E402

passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
    else:
        failed += 1
        print("FAIL", name, detail)


S.HOME = TMP
PROTECTED = os.path.join(TMP, "protected-paths")
NAS = os.path.join(TMP, "NAS")
with open(PROTECTED, "w") as f:
    f.write("# test\n%s\n" % NAS)
AR.PROTECTED_LIST = PROTECTED
DOWNLOADS = os.path.join(TMP, "Downloads")
PROJECTS = os.path.join(TMP, "Documents", "projects")
for rel, text in (("a.txt", "alpha"), ("sub/b.txt", "beta")):
    p = os.path.join(PROJECTS, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w") as f:
        f.write(text)
os.makedirs(DOWNLOADS)
os.makedirs(os.path.join(NAS, "movies"))
PLACES = {"downloads": DOWNLOADS, "desktop": os.path.join(TMP, "Desktop")}
os.makedirs(PLACES["desktop"])


def fake_folder_of(place):
    p = PLACES.get(S.norm(place or ""))
    return p or (place if os.path.isabs(place or "") and os.path.isdir(place) else None)


def fake_single(name, location=None, folders_only=False):
    for root, dirs, files in os.walk(TMP):
        for n in dirs + files:
            if n == name:
                return os.path.join(root, n), None
    return None, C.Outcome(False, "I can't find “%s”." % name)


# commands, whatever is installed
with mock.patch.object(AR, "WHICH", lambda n: "/usr/bin/" + n):
    cmds = AR.compress_commands("/home/u/projects", "/home/u/projects.zip")
    check("compress: bsdtar first, relative names", cmds[0] == (["bsdtar", "-a", "-cf", "/home/u/projects.zip",
                                                                 "-C", "/home/u", "projects"], "/home/u"), str(cmds))
    check("compress: zip second", cmds[1][0][:4] == ["zip", "-r", "-q", "-y"], str(cmds))
    cmds = AR.compress_commands("/home/u/-odd", "/home/u/-odd.zip")
    check("a name starting with a dash is never an option", cmds[0][0][-1] == "./-odd", str(cmds[0]))
    ex = AR.extract_commands("/home/u/p.zip", "/home/u/.zeta-extract-x")
    check("extract: bsdtar, unzip -n, 7z", [c[0] for c in ex] == ["bsdtar", "unzip", "7z"] and "-n" in ex[1], str(ex))
    with mock.patch.object(AR, "WHICH", lambda p: None if p == "bsdtar" else "/usr/bin/" + p):
        ex = AR.extract_commands("/home/u/b.tar.gz", "/home/u/.zeta-extract-x")
        check("extract without bsdtar: GNU tar before 7z for a .tar.gz", [c[0] for c in ex] == ["tar", "7z"], str(ex))
        ls = AR.list_commands("/home/u/b.tar.xz")
        check("list without bsdtar: GNU tar before 7z", [c[0] for c in ls] == ["tar", "7z"], str(ls))
        check("a zip never goes to tar", "tar" not in [c[0] for c in AR.extract_commands("/home/u/p.zip", "/x")])
    check("list: 7z names", AR.names_of(["7z"], "Path = a/b.txt\nSize = 3\nPath = c\n") == ["a/b.txt", "c"])

check("archive names", AR.is_archive("x.tar.gz") and AR.is_archive("X.ZIP") and not AR.is_archive("x.txt"))
check("stem", AR._stem("/d/photos.tar.gz") == "photos" and AR._stem("/d/a.zip") == "a")

with mock.patch.object(C, "folder_of", fake_folder_of), mock.patch.object(C, "_single_item", fake_single):
    # protected places and the whole home folder are refused
    es = AR.compress_item({"item": "movies"})
    check("protected folder refused", not es.ok and "protected" in es.message, es.message)
    es = AR.compress_item({"item": TMP})
    check("the whole home refused", not es.ok, es.message)
    es = AR.list_archive({"item": "latest"})
    check("no archive in Downloads: told", not es.ok and "Downloads" in es.message, es.message)

    if shutil.which("bsdtar") or shutil.which("zip"):
        es = AR.compress_item({"item": "projects"})
        zipped = os.path.join(TMP, "Documents", "projects.zip")
        check("compressed next to it", es.ok and os.path.isfile(zipped) and es.data["path"] == zipped, es.message)
        u = es.data.get("undo") or {}
        check("Undo trashes the archive", u.get("op") == "trash" and u.get("path") == zipped and u.get("kind") == "file",
              str(u))
        es = AR.compress_item({"item": "projects"})
        check("never over an existing archive", es.ok and es.data["path"].endswith("projects (2).zip"), es.message)
        os.rename(zipped, os.path.join(DOWNLOADS, "projects.zip"))
        os.remove(es.data["path"])

        es = AR.list_archive({"item": "latest"})
        check("«this zip»: the newest in Downloads", es.ok and "projects.zip" in es.message and
              "projects/a.txt" in es.message and "2 files" in es.message, es.message)

        # one folder inside: extracted as that folder, next to the archive
        es = AR.extract_archive({"item": "projects.zip"})
        out = os.path.join(DOWNLOADS, "projects")
        check("extracted, one folder: no folder in a folder", es.ok and es.data["path"] == out and
              open(os.path.join(out, "sub", "b.txt")).read() == "beta", es.message)
        check("no temporary folder left", not [n for n in os.listdir(DOWNLOADS) if n.startswith(".zeta-extract")])
        u = es.data.get("undo") or {}
        check("Undo trashes the folder", u.get("op") == "trash" and u.get("kind") == "folder" and u.get("count") == 2,
              str(u))
        es = AR.extract_archive({"item": "projects.zip"})
        check("again: a new name, nothing overwritten", es.ok and es.data["path"] == out + " (2)", es.message)
        es = AR.extract_archive({"item": "projects.zip", "destination": "desktop"})
        check("into the place said", es.ok and es.data["path"] == os.path.join(PLACES["desktop"], "projects"),
              es.message)
        es = AR.extract_archive({"item": "projects.zip", "destination": NAS})
        check("never into a protected place", not es.ok and "protected" in es.message, es.message)

        # several things inside: a folder named after the archive
        loose = os.path.join(TMP, "loose")
        os.makedirs(loose)
        for n in ("x.txt", "y.txt"):
            with open(os.path.join(loose, n), "w") as f:
                f.write(n)
        bundle = os.path.join(DOWNLOADS, "bundle.tar.gz")
        rc, _o, e = AR._run(["bsdtar", "-czf", bundle, "-C", loose, "x.txt", "y.txt"]) if shutil.which("bsdtar") \
            else AR._run(["tar", "-czf", bundle, "-C", loose, "x.txt", "y.txt"])
        es = AR.extract_archive({"item": "bundle.tar.gz"})
        check("several items: a folder named after the archive", es.ok and
              sorted(os.listdir(os.path.join(DOWNLOADS, "bundle"))) == ["x.txt", "y.txt"], es.message)

        # a broken archive: nothing left behind
        bad = os.path.join(DOWNLOADS, "broken.zip")
        with open(bad, "wb") as f:
            f.write(b"PK\x03\x04 not really")
        before = sorted(os.listdir(DOWNLOADS))
        es = AR.extract_archive({"item": "broken.zip"})
        check("broken archive: failure told", not es.ok and "broken.zip" in es.message, es.message)
        check("broken archive: nothing left", sorted(os.listdir(DOWNLOADS)) == before, str(os.listdir(DOWNLOADS)))
        es = AR.extract_archive({"item": "a.txt"})
        check("not an archive", not es.ok and "isn't an archive" in es.message, es.message)
    else:
        print("note: no bsdtar/zip here, the real archive steps were skipped")

print("OK a1 archives: %d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
