# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA capabilities: archives.

  compress_item(item, format?)      «compress the projects folder», «zip
                                    photos»: NAME.zip (or .tar.gz, .7z) next
                                    to it, never over an existing file
  extract_archive(item, destination?)
                                    «extract photos.zip»: into a NEW folder
                                    next to the archive (or in the place
                                    said), so nothing is ever overwritten;
                                    an archive holding one folder gives just
                                    that folder
  list_archive(item?)               «what's in photos.zip?»; «what's in this
                                    zip?» means the newest archive in
                                    Downloads

The tools are the ones in the image, whichever is present: bsdtar
(libarchive-tools) first, then zip/unzip, then 7z (p7zip-full). bsdtar
refuses absolute paths and «..» in an archive by default. Like the other
file actions, only the home folder and external drives are touched, and
never a path listed in /etc/zeta/protected-paths. Undo moves what was
created to the Trash. Words: i18n-data/archives.json.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile

from i18n import ntr, tr
from i18n_data import load

from system import protected as _prot
from . import capabilities as C
from . import state as S
from .capabilities import Outcome, capabilities

_W = load("archives")
_COMPRESS = [re.compile(p) for p in _W["compress"]]
_EXTRACT = [re.compile(p) for p in _W["extract"]]
_LIST = [re.compile(p) for p in _W["list"]]
_LEAD = re.compile(_W["item_lead"])
_TAIL = re.compile(_W["item_tail"])
_INTO = re.compile(_W["into"])
_THIS = set(_W["this_archive"])
FORMATS = _W["formats"]

PROTECTED_LIST = _prot.LIST             # tests point it at a temporary list
SUFFIXES = (".tar.gz", ".tgz", ".tar.bz2", ".tbz2", ".tbz", ".tar.xz", ".txz", ".tar.zst", ".tzst", ".tar",
            ".zip", ".7z", ".rar", ".jar", ".cpio", ".iso", ".cab", ".xpi", ".apk", ".epub")
# tar and its compressed forms: GNU tar (always installed) opens them when
# bsdtar is missing; 7z would only strip the outer gzip/xz layer and leave
# "name.tar" instead of the files (the GitHub runner, 20 Dec)
TAR_SUFFIXES = SUFFIXES[:10]
LISTED = 25                      # lines of «what's in this zip?»
TIMEOUT = 900                    # seconds for a big folder
LATEST = "latest"                # the item «this zip»: the newest archive in Downloads


def _run(cmd, cwd=None, timeout=TIMEOUT):
    """(code, stdout, stderr) of a command, in a folder; never an exception."""
    try:
        r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout,
                           env=dict(os.environ, LC_ALL="C"))
        return r.returncode, r.stdout, r.stderr.strip()
    except FileNotFoundError:
        return 127, "", tr("{cmd} is not installed").format(cmd=cmd[0])
    except subprocess.TimeoutExpired:
        return 124, "", tr("timed out")
    except OSError as e:
        return 1, "", str(e)


RUN = _run                       # the tests replace it
WHICH = shutil.which


# ================================================================ by voice
def is_archive(name: str) -> bool:
    return str(name or "").lower().endswith(SUFFIXES)


def _item(text: str) -> str:
    text = " ".join((text or "").split()).strip(" ,")
    text = _TAIL.sub("", _LEAD.sub("", text, count=1))
    return text.strip(" ,«»\"'“”")


def _place(text: str):
    """(item, place) when the item ends with «into the Desktop» and the like."""
    m = _INTO.search(text)
    if m and S.norm(m.group("place")).strip() in C.PLACES:
        return text[:m.start()].strip(), m.group("place").strip()
    return text, ""


def understand(t: str):
    """(capability, arguments) for these sentences; None otherwise. `t` as
    understanding.py gives it (lowercase, no accents)."""
    t = " ".join((t or "").replace("’", "'").split()).strip(" .,:;!?")
    if not t:
        return None
    for rx in _LIST:
        m = rx.fullmatch(t)
        if m:
            raw = m.group("item").strip()
            if raw in _THIS:
                return "list_archive", {"item": LATEST}
            item = _item(raw)
            if is_archive(item):
                return "list_archive", {"item": item}
    for rx in _EXTRACT:
        m = rx.fullmatch(t)
        if m:
            raw, place = _place(m.group("item").strip())
            if raw in _THIS:
                return "extract_archive", dict({"item": LATEST}, **({"destination": place} if place else {}))
            item = _item(raw)
            if item:
                return "extract_archive", dict({"item": item}, **({"destination": place} if place else {}))
    for rx in _COMPRESS:
        m = rx.fullmatch(t)
        if m:
            item = _item(m.group("item"))
            if item and not is_archive(item):
                fmt = m.groupdict().get("fmt")
                return "compress_item", dict({"item": item}, **({"format": FORMATS[fmt]} if fmt else {}))
    return None


# ================================================================ helpers
def _allowed(path: str) -> bool:
    """Inside the home folder or an external drive, and not protected."""
    return bool(path) and C._inside_home(path) and not _prot.protected(path, PROTECTED_LIST)


def _find(name: str, location=None, want_archive=False):
    """(path, None) or (None, Outcome) for the file or folder named."""
    if name == LATEST:
        folder = C.folder_of("downloads")
        newest = newest_archive(folder) if folder else None
        if not newest:
            return None, Outcome(False, tr("I can't find an archive in your Downloads folder. "
                                           "Tell me its name, for example “photos.zip”."))
        return newest, None
    if not want_archive and S.norm(name) in C.PLACES:
        place = C.folder_of(name)
        if place:
            return place, None
    return C._single_item(name, location)


def newest_archive(folder: str) -> str | None:
    best, when = None, -1.0
    try:
        entries = list(os.scandir(folder))
    except OSError:
        return None
    for e in entries:
        try:
            if e.is_file() and is_archive(e.name) and not e.name.startswith("."):
                t = e.stat().st_mtime
                if t > when:
                    best, when = e.path, t
        except OSError:
            continue
    return best


def _stem(path: str) -> str:
    name = os.path.basename(path.rstrip("/"))
    low = name.lower()
    for s in SUFFIXES:
        if low.endswith(s):
            return name[:-len(s)] or name
    return name


def _undo(path: str) -> dict | None:
    from . import cap_undo
    try:
        kind = "folder" if os.path.isdir(path) and not os.path.islink(path) else "file"
        return cap_undo._trash_entry(path, kind)
    except OSError:
        return None


# ================================================================ compress
def compress_commands(src: str, dest: str) -> list[tuple[list[str], str]]:
    """The commands that can make `dest` from `src`, best first, each with
    the folder it runs in."""
    parent, name = os.path.dirname(src.rstrip("/")), os.path.basename(src.rstrip("/"))
    arg = "./" + name if name.startswith("-") else name
    out = []
    if WHICH("bsdtar"):
        out.append((["bsdtar", "-a", "-cf", dest, "-C", parent, arg], parent))
    if dest.endswith(".zip") and WHICH("zip"):
        out.append((["zip", "-r", "-q", "-y", dest, arg], parent))
    if dest.endswith((".zip", ".7z")) and WHICH("7z"):
        out.append((["7z", "a", "-y", "-bd", dest, os.path.join(parent, name)], parent))
    if dest.endswith(".tar.gz") and WHICH("tar"):
        out.append((["tar", "-czf", dest, "-C", parent, arg], parent))
    return out


@capabilities("compress_item", "Compresses a folder or a file into an archive next to it (zip by default, "
                               "or tar.gz, 7z); never overwrites a file.",
              {"item": "the folder or file", "format": ".zip (default), .tar.gz or .7z",
               "location": "folder it is in (optional)"}, ["item"])
def compress_item(args):
    src, err = _find(str(args.get("item") or ""), args.get("location"))
    if err:
        return err
    src = src.rstrip("/") or src
    if not _allowed(src) or os.path.realpath(src) in (os.path.realpath(S.HOME), "/"):
        return Outcome(False, tr("I only compress things inside your home folder or on external drives "
                                 "(not the whole home folder, and not protected places)."))
    suffix = str(args.get("format") or ".zip").strip().lower()
    suffix = suffix if suffix in FORMATS.values() else ".zip"
    parent = os.path.dirname(src)
    dest = C._unique_name(parent, os.path.basename(src) + suffix)
    if not _allowed(dest):
        return Outcome(False, tr("I can't write the archive there: that place is protected."))
    commands = compress_commands(src, dest)
    if not commands:
        return Outcome(False, tr("No archive tool is installed (bsdtar, zip or 7z)."))
    error = ""
    for cmd, cwd in commands:
        rc, _out, error = RUN(cmd, cwd=cwd)
        if rc == 0 and os.path.isfile(dest) and os.path.getsize(dest) > 0:
            break
        try:
            if os.path.isfile(dest):
                os.remove(dest)          # a broken archive this action made just now
        except OSError:
            pass
    else:
        return Outcome(False, tr("I couldn't compress {name}: {error}").format(
            name=os.path.basename(src), error=(error or tr("error"))[:160]))
    size = os.path.getsize(dest)
    data = {"path": dest}
    u = _undo(dest)
    if u:
        data["undo"] = u
    return Outcome(True, tr("I compressed {name} into {path} ({size}).").format(
        name=os.path.basename(src), path=C._short(dest), size=_size(size)), data)


def _size(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return ("%d %s" % (n, unit)) if unit == "B" else ("%.1f %s" % (n, unit))
        n /= 1024.0
    return "%d B" % n


# ================================================================ extract
def extract_commands(archive: str, folder: str) -> list[list[str]]:
    out = []
    if WHICH("bsdtar"):
        out.append(["bsdtar", "-xf", archive, "-C", folder])
    if archive.lower().endswith(TAR_SUFFIXES) and WHICH("tar"):
        out.append(["tar", "-xf", archive, "-C", folder])
    if archive.lower().endswith(".zip") and WHICH("unzip"):
        out.append(["unzip", "-q", "-n", archive, "-d", folder])
    if WHICH("7z"):
        out.append(["7z", "x", "-y", "-bd", "-o" + folder, archive])
    return out


def _clear(folder: str) -> None:
    """Empty the temporary folder this action made (a failed extraction)."""
    shutil.rmtree(folder, ignore_errors=True)


@capabilities("extract_archive", "Extracts an archive (zip, tar, 7z, rar...) into a new folder next to it "
                                 "(or into a place the user says); never overwrites anything.",
              {"item": "the archive file", "destination": "where (optional: next to the archive)",
               "location": "folder the archive is in (optional)"}, ["item"])
def extract_archive(args):
    archive, err = _find(str(args.get("item") or ""), args.get("location"), want_archive=True)
    if err:
        return err
    if not os.path.isfile(archive) or not is_archive(archive):
        return Outcome(False, tr("{name} isn't an archive I can open (zip, tar, 7z, rar).").format(
            name=os.path.basename(archive)))
    if not _allowed(archive):
        return Outcome(False, tr("I only open archives inside your home folder or on external drives."))
    target = os.path.dirname(archive)
    if args.get("destination"):
        target = C.folder_of(str(args["destination"])) or ""
        if not target:
            return Outcome(False, tr("I can't find the folder “{folder}”.").format(folder=args["destination"]))
    if not _allowed(target):
        return Outcome(False, tr("I can't extract there: I only write to your home folder or to external "
                                 "drives, never to protected places."))
    commands = extract_commands(archive, "")
    if not commands:
        return Outcome(False, tr("No archive tool is installed (bsdtar, unzip or 7z)."))
    try:
        tmp = tempfile.mkdtemp(prefix=".zeta-extract-", dir=target)
    except OSError as e:
        return Outcome(False, tr("I can't write in {folder}: {error}").format(folder=C._short(target),
                                                                             error=e.strerror))
    error = ""
    for cmd in extract_commands(archive, tmp):
        rc, _out, error = RUN(cmd)
        try:
            names = os.listdir(tmp)
        except OSError:
            names = []
        if rc == 0 and names:
            break
        _clear(tmp)
        os.makedirs(tmp, mode=0o700, exist_ok=True)
    else:
        _clear(tmp)
        return Outcome(False, tr("I couldn't extract {name}: {error}").format(
            name=os.path.basename(archive), error=(error or tr("the archive is empty or damaged"))[:160]))
    try:
        if len(names) == 1:
            # one folder (or file) inside: just that, not a folder in a folder
            final = C._unique_name(target, names[0])
            os.rename(os.path.join(tmp, names[0]), final)
            os.rmdir(tmp)
        else:
            final = C._unique_name(target, _stem(archive))
            os.chmod(tmp, 0o755)
            os.rename(tmp, final)
    except OSError as e:
        _clear(tmp)
        return Outcome(False, tr("I couldn't extract {name}: {error}").format(
            name=os.path.basename(archive), error=e.strerror))
    count = _count(final)
    data = {"path": final}
    u = _undo(final)
    if u:
        data["undo"] = u
    return Outcome(True, ntr("I extracted {name} into {path} ({n} item).",
                             "I extracted {name} into {path} ({n} items).", count).format(
        name=os.path.basename(archive), path=C._short(final), n=count), data)


def _count(path: str) -> int:
    if not os.path.isdir(path) or os.path.islink(path):
        return 1
    n = 0
    for _d, dirs, files in os.walk(path):
        n += len(dirs) + len(files)
    return n


# ================================================================ list
def list_commands(archive: str) -> list[list[str]]:
    out = []
    if WHICH("bsdtar"):
        out.append(["bsdtar", "-tf", archive])
    if archive.lower().endswith(TAR_SUFFIXES) and WHICH("tar"):
        out.append(["tar", "-tf", archive])
    if archive.lower().endswith(".zip") and WHICH("unzip"):
        out.append(["unzip", "-Z1", archive])
    if WHICH("7z"):
        out.append(["7z", "l", "-ba", "-slt", archive])
    return out


def names_of(cmd: list[str], out: str) -> list[str]:
    """The entry names in a tool's listing."""
    if cmd[0] == "7z":
        return [line[7:] for line in out.splitlines() if line.startswith("Path = ")]
    return [line for line in out.splitlines() if line.strip()]


@capabilities("list_archive", "Says what an archive (zip, tar, 7z...) contains, without extracting it.",
              {"item": "the archive file", "location": "folder it is in (optional)"}, ["item"], risk="read")
def list_archive(args):
    archive, err = _find(str(args.get("item") or LATEST), args.get("location"), want_archive=True)
    if err:
        return err
    if not os.path.isfile(archive) or not is_archive(archive):
        return Outcome(False, tr("{name} isn't an archive I can open (zip, tar, 7z, rar).").format(
            name=os.path.basename(archive)))
    if _prot.protected(archive, PROTECTED_LIST):
        return Outcome(False, tr("That place is protected: I don't look inside it."))
    commands = list_commands(archive)
    if not commands:
        return Outcome(False, tr("No archive tool is installed (bsdtar, unzip or 7z)."))
    names, error = None, ""
    for cmd in commands:
        rc, out, error = RUN(cmd, timeout=60)
        if rc == 0:
            names = names_of(cmd, out)
            break
    if names is None:
        return Outcome(False, tr("I couldn't read {name}: {error}").format(
            name=os.path.basename(archive), error=(error or tr("error"))[:160]))
    files = [n for n in names if not n.endswith("/")]
    if not names:
        return Outcome(True, tr("{name} is empty.").format(name=os.path.basename(archive)), {"names": []})
    head = ntr("{name} ({path}) holds {n} file:", "{name} ({path}) holds {n} files:", len(files)).format(
        name=os.path.basename(archive), path=C._short(os.path.dirname(archive)), n=len(files))
    shown = (files or names)[:LISTED]
    lines = [head] + ["  " + n for n in shown]
    if len(files or names) > LISTED:
        lines.append(ntr("…and {n} more.", "…and {n} more.", len(files or names) - LISTED).format(
            n=len(files or names) - LISTED))
    lines.append(tr("To extract it, say “extract {name}”.").format(name=os.path.basename(archive)))
    return Outcome(True, "\n".join(lines), {"names": names[:200], "path": archive})
