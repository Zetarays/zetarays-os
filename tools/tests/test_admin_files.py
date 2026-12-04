#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for the administrator file operations helper
(usr/libexec/zeta-admin-copy), run as a normal user on temporary folders:
setuid stripped after a copy, protected folders refused, a move of /usr
refused, the replaced item put back when the copy fails, the administrator
trash (delete, restore, purge), links in the folder chain refused,
chmod and mkdir argument checks.

    python3 tools/tests/test_admin_files.py
"""
import importlib.machinery
import importlib.util
import json
import os
import shutil
import stat
import sys
import tempfile

sys.dont_write_bytecode = True

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot")
sys.path.insert(0, os.path.join(ROOT, "usr", "lib", "zeta"))
HELPER = os.path.join(ROOT, "usr", "libexec", "zeta-admin-copy")
loader = importlib.machinery.SourceFileLoader("zeta_admin_copy", HELPER)
spec = importlib.util.spec_from_loader("zeta_admin_copy", loader)
H = importlib.util.module_from_spec(spec)
loader.exec_module(H)

passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
    else:
        failed += 1
        print("FAIL", name, detail)


# Off Linux (no /proc/self/fd, BSD cp) the copy itself is done in Python;
# everything around it (checks, set-aside, put back, trash) is the real code.
if not os.path.isdir("/proc/self/fd"):
    import fcntl

    def _fd_path(fd, name=""):
        p = fcntl.fcntl(fd, fcntl.F_GETPATH, b"\0" * 1024).rstrip(b"\0").decode()
        return p + ("/" + name if name else "")

    def _copy_item(src_fd, src_name, dst_fd, dst_name, archive=False):
        src, dst = _fd_path(src_fd, src_name), _fd_path(dst_fd, dst_name)
        try:
            if os.path.isdir(src) and not os.path.islink(src):
                shutil.copytree(src, dst, symlinks=True)
            else:
                shutil.copy2(src, dst, follow_symlinks=False)
        except OSError as e:
            return False, str(e)
        return True, ""
    H.fd_path = _fd_path
    H.copy_item = _copy_item


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


base = os.path.realpath(tempfile.mkdtemp(prefix="zeta-admin-"))
H.TRASH_DIR = os.path.join(base, "trash")
H.PROTECTED_LIST = os.path.join(base, "protected-paths")
write(H.PROTECTED_LIST, "# test\n%s/nas   # NAS\n" % base)

# --- argument handling --------------------------------------------------
for argv, lang in ((["x", "--lang=it", "copy"], "it"), (["x", "copy", "--lang=de_DE", "skip"], "de_DE"),
                   (["x", "copy", "--lang=../../etc", "skip"], None)):
    os.environ.pop("LANGUAGE", None)
    H._take_lang(argv)
    check("lang %r" % argv, os.environ.get("LANGUAGE") == lang and not any(a.startswith("--lang") for a in argv))
for argv in ([], ["copy"], ["copy", "replace", "/tmp", "/x"], ["move", "bogus", "/tmp", "--", "/x"],
             ["delete", "--", "/x"], ["delete", "everything", "--", "/x"], ["restore", "x"],
             ["mkdir", "/tmp"], ["chmod", "4755", "--", "/x"], ["chmod", "777", "--", "/x"],
             ["chmod", "75", "--", "/x"], ["chmod", "u+x", "--", "/x"], ["purge", "now"], ["rm", "-rf", "/"]):
    code, _data = H.run(argv)
    check("refused %r" % argv, code == 2, code)

# --- setuid / world-writable stripped after a copy ------------------------
top = os.path.join(base, "copied")
os.makedirs(os.path.join(top, "sub"))
write(os.path.join(top, "tool"), "#!/bin/sh\n")
os.chmod(os.path.join(top, "tool"), 0o4757)
os.chmod(os.path.join(top, "sub"), 0o777)
os.symlink("tool", os.path.join(top, "link"))
H.safe_modes(top)
check("setuid stripped", stat.S_IMODE(os.lstat(os.path.join(top, "tool")).st_mode) == 0o755,
      oct(os.lstat(os.path.join(top, "tool")).st_mode))
check("world-write stripped", stat.S_IMODE(os.lstat(os.path.join(top, "sub")).st_mode) == 0o775)

# --- protected folders, system folders, mounts --------------------------
nas = os.path.join(base, "nas")
write(os.path.join(nas, "movie.mkv"), "data")
check("protected: inside", H.cannot_change(os.path.join(nas, "movie.mkv"), deleting=True) is not None)
check("protected: holder", H.cannot_change(base, deleting=True) is not None)
check("protected: replace", H.cannot_replace(nas) is not None)
check("protected: move", H.cannot_move_from(os.path.join(nas, "movie.mkv"), os.path.join(nas, "movie.mkv")))
code, data = H.do_delete("trash", [os.path.join(nas, "movie.mkv")])
check("protected: delete refused", code == 1 and not data["done"] and os.path.exists(os.path.join(nas, "movie.mkv")))
for path in ("/", "/usr", "/usr/bin/ls", "/etc/passwd", "/home", "/usr/local", "/usr/local/bin",
             "/usr/local/bin/zeta-session", "/usr/local/share/zeta/x", "/proc/1", "/var/lib/zeta/admin-trash",
             "/boot/vmlinuz"):
    check("system refused %s" % path, H.cannot_change(path, deleting=True) is not None)
for path in ("/usr/local/bin/mytool", "/opt/app", "/var/www/site"):
    check("allowed %s" % path, H.cannot_change(path) is None, H.cannot_change(path))
check("home folder kept", H.cannot_change(os.path.expanduser("~"), deleting=True) is not None
      or os.path.expanduser("~") in ("/", "/root"))

# --- a move never takes its originals from system folders -----------------
dest = os.path.join(base, "opt")
os.makedirs(dest)
calls = []
real_copy = H.copy_item


def counting_copy(*a, **k):
    calls.append(a)
    return real_copy(*a, **k)


H.copy_item = counting_copy
for src in ("/usr", "/usr/share", "/etc/hostname", "/var/lib", "/boot"):
    code, data = H.do_copy("move", "skip", dest, [src])
    check("move of %s refused" % src, code == 1 and data["errors"] and not data["done"], data)
check("nothing copied for refused moves", not calls, calls)

# --- replace: the replaced item comes back when the copy fails ------------
write(os.path.join(dest, "a.txt"), "old")
write(os.path.join(base, "home", "a.txt"), "new")


def failing_copy(src_fd, src_name, dst_fd, dst_name, archive=False):
    fd = os.open(dst_name, os.O_WRONLY | os.O_CREAT, 0o644, dir_fd=dst_fd)   # partial copy
    os.write(fd, b"ne")
    os.close(fd)
    return False, "No space left on device"


H.copy_item = failing_copy
code, data = H.do_copy("copy", "replace", dest, [os.path.join(base, "home", "a.txt")])
check("replace failure reported", code == 1 and data["errors"], data)
check("replaced item restored", read(os.path.join(dest, "a.txt")) == "old")
check("no set-aside left", not [n for n in os.listdir(dest) if "zeta-replaced" in n], os.listdir(dest))

H.copy_item = real_copy
code, data = H.do_copy("copy", "replace", dest, [os.path.join(base, "home", "a.txt")])
check("replace works", code == 0 and read(os.path.join(dest, "a.txt")) == "new", data)
check("no set-aside after success", not [n for n in os.listdir(dest) if "zeta-replaced" in n])
code, data = H.do_copy("copy", "keep-both", dest, [os.path.join(base, "home", "a.txt")])
check("keep both", code == 0 and data["done"] == ["a (2).txt"], data)

# move: copy, then the original is removed through its open folder
write(os.path.join(base, "home", "move-me", "f"), "x")
code, data = H.do_copy("move", "skip", dest, [os.path.join(base, "home", "move-me")])
check("move works", code == 0 and os.path.exists(os.path.join(dest, "move-me", "f"))
      and not os.path.exists(os.path.join(base, "home", "move-me")), data)

# --- links in the folder chain -------------------------------------------
os.makedirs(os.path.join(base, "realdir"))
os.symlink(os.path.join(base, "realdir"), os.path.join(base, "linkdir"))
try:
    os.close(H.open_dir(os.path.join(base, "linkdir")))
    check("open_dir refuses a link", False)
except OSError:
    check("open_dir refuses a link", True)
write(os.path.join(base, "realdir", "keep"), "k")
os.symlink(os.path.join(base, "realdir"), os.path.join(base, "home", "dirlink"))
fd = H.open_dir(os.path.join(base, "home"))
H.remove_at(fd, "dirlink")
os.close(fd)
check("remove_at removes the link only", os.path.exists(os.path.join(base, "realdir", "keep"))
      and not os.path.lexists(os.path.join(base, "home", "dirlink")))

# --- administrator trash: delete, restore, purge --------------------------
app = os.path.join(base, "opt", "app")
write(os.path.join(app, "bin", "run"), "#!/bin/sh\n")
code, data = H.do_delete("trash", [app])
check("delete to trash", code == 0 and data["done"] == ["app"] and not os.path.exists(app), data)
entry = data["trash"][0] if data.get("trash") else {}
day = os.path.join(H.TRASH_DIR, os.listdir(H.TRASH_DIR)[0]) if os.path.isdir(H.TRASH_DIR) else ""
check("trash is private", stat.S_IMODE(os.stat(H.TRASH_DIR).st_mode) == 0o700)
check("restore list", day and app in read(os.path.join(day, "restore.list")))
info = json.load(open(os.path.join(day, entry.get("id", "?"), "info.json")))
check("info", info["path"] == app and info["kind"] == "folder", info)
code, data = H.do_restore([entry.get("id", "")])
check("restore", code == 0 and read(os.path.join(app, "bin", "run")) == "#!/bin/sh\n"
      and data["restored"] == [entry.get("id")], data)
check("empty day removed", not os.listdir(H.TRASH_DIR), os.listdir(H.TRASH_DIR))

code, data = H.do_delete("trash", [app])
eid = data["trash"][0]["id"]
os.makedirs(app)                                        # something new took its place
code, data = H.do_restore([eid])
check("restore never overwrites", code == 1 and data["errors"] and not os.listdir(app), data)
code, data = H.do_restore(["20200101-000000-1-0", "../../etc"])
check("restore unknown ids", code == 1 and len(data["errors"]) == 2
      and data["gone"] == ["20200101-000000-1-0"], data)

code, data = H.do_purge(now=H.time.time() + 6 * 86400)
check("purge keeps recent", data["removed"] == 0 and os.listdir(H.TRASH_DIR), data)
code, data = H.do_purge(now=H.time.time() + 8 * 86400)
check("purge removes old", data["removed"] == 1 and not os.listdir(H.TRASH_DIR), data)

# --- new folder, permissions ---------------------------------------------
for name, ok in (("New", True), ("", False), (".", False), ("..", False), ("a/b", False), ("x" * 256, False)):
    check("folder name %r" % name[:10], H.valid_name(name) == ok)
code, data = H.do_mkdir(dest, "New Folder")
check("mkdir", code == 0 and os.path.isdir(os.path.join(dest, "New Folder")), data)
code, data = H.do_mkdir(dest, "New Folder")
check("mkdir existing", code == 1, data)
check("mkdir refuses /proc", H.do_mkdir("/proc", "x")[0] != 0)
check("chmod file loses setuid", H.new_mode(0o4755, 0o750, False) == 0o750)
check("chmod folder keeps setgid+sticky", H.new_mode(0o3775, 0o750, True) == 0o3750)
if hasattr(os, "O_PATH"):
    target = os.path.join(dest, "a.txt")
    code, data = H.do_chmod("640", [target])
    check("chmod", code == 0 and stat.S_IMODE(os.stat(target).st_mode) == 0o640
          and data["modes"][0]["new"] == "640", data)
    os.symlink(target, os.path.join(dest, "a-link"))
    code, data = H.do_chmod("600", [os.path.join(dest, "a-link")])
    check("chmod refuses links", code == 1 and stat.S_IMODE(os.stat(target).st_mode) == 0o640, data)

# --- login: the new right-click actions reach a home folder of 3.5 ----------
PASTE = os.path.join(ROOT, "usr", "local", "bin", "zeta-admin-paste")
ploader = importlib.machinery.SourceFileLoader("zeta_admin_paste", PASTE)
P = importlib.util.module_from_spec(importlib.util.spec_from_loader("zeta_admin_paste", ploader))
ploader.exec_module(P)
skel = os.path.join(ROOT, "etc", "skel", ".config", "Thunar")
fresh = read(os.path.join(skel, "uca.xml"))
old = fresh
for uid in P.NEW_ACTIONS:
    old = P.re.sub(r"<action>(?:(?!</action>).)*<unique-id>%s</unique-id>.*?</action>\n" % uid, "", old, flags=P.re.S)
check("old uca without the new actions", all(u not in old for u in P.NEW_ACTIONS))
home = os.path.join(base, "user")
write(os.path.join(home, ".config/Thunar/uca.xml"), old.replace("Folder Color", "Renamed Submenu"))
P.setup_thunar(home=home, skel=skel)
got = read(os.path.join(home, ".config/Thunar/uca.xml"))
check("actions added in order", got == fresh.replace("Folder Color", "Renamed Submenu"))
os.remove(os.path.join(home, ".config/Thunar/uca.xml"))
write(os.path.join(home, ".config/Thunar/uca.xml"), old)
P.setup_thunar(home=home, skel=skel)
check("added once only (stamp)", read(os.path.join(home, ".config/Thunar/uca.xml")) == old)
check("symbolic mode", P.symbolic(0o750) == "rwxr-x--- (750)")
entries = [{"id": "a", "path": "/opt/x", "time": P.time.time()},
           {"id": "b", "path": "/opt/y", "time": P.time.time() - 8 * 86400}, {"bad": 1}]
P.USER_LIST = os.path.join(home, "admin-trash.json")
P.save_user_list(entries)
check("user list keeps 7 days", [e["id"] for e in P.load_user_list()] == ["a"])
check("user list private", stat.S_IMODE(os.stat(P.USER_LIST).st_mode) == 0o600)

shutil.rmtree(base, ignore_errors=True)
print("%d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
