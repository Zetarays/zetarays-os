#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for 6.0 "restore points you can use, and updates that check
themselves": going back from Settings (system/snapshots.restore,
/usr/libexec/zeta-snapshot-restore, zeta-snapshot restore), going back from
the live USB (system/restore_points.restore_onto), the quick check after
each package change (system/update_check.py, /usr/libexec/zeta-update-check,
the APT hook 81zeta-update-check, the units) and the self-test group "core".

Nothing of this computer is touched: HOME is a temporary folder, every
root-only path is redirected, Timeshift, pkexec, systemctl and notify-send
are recorded instead of run. What needs a real system is in
.cache/v60/reports/w2-d.md.

    python3 tools/tests/test_restore_update_check.py
"""
import datetime
import importlib.machinery
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import types
import xml.dom.minidom
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..", "..")
CHROOT = os.path.join(ROOT, "live-build", "config", "includes.chroot")
LIBEXEC = os.path.join(CHROOT, "usr", "libexec")
sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))
os.environ.setdefault("ZETA_I18N_DATA", os.path.join(CHROOT, "usr", "share", "zeta", "i18n-data"))
TMP = os.path.realpath(tempfile.mkdtemp(prefix="zeta-w2d-test-"))
os.environ["HOME"] = TMP
os.environ["XDG_STATE_HOME"] = os.path.join(TMP, ".local", "state")
for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "PKEXEC_UID"):
    os.environ.pop(name, None)
os.environ["LANG"] = "C"

from system import restore_points as R  # noqa: E402
from system import snapshots  # noqa: E402
from system import update_check as U  # noqa: E402

FAILED = []
NAME = "2026-12-17_09-30-00"


def check(name, cond, detail=""):
    if cond:
        print("ok   " + name)
    else:
        FAILED.append(name)
        print("FAIL " + name + ("  " + repr(detail) if detail else ""))


def load_script(name):
    """A /usr/libexec Python helper as a module (its main() is not run)."""
    path = os.path.join(LIBEXEC, name)
    loader = importlib.machinery.SourceFileLoader("helper_" + name.replace("-", "_"), path)
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def done(code=0, stdout="", stderr=""):
    return types.SimpleNamespace(returncode=code, stdout=stdout, stderr=stderr)


def exit_code(fn, *args):
    """(exit code, printed JSON or None) of a helper function that exits."""
    import contextlib
    import io
    out = io.StringIO()
    code = 0
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
        try:
            r = fn(*args)
            code = r if isinstance(r, int) else 0
        except SystemExit as e:
            code = e.code if isinstance(e.code, int) else 1
    lines = out.getvalue().strip().splitlines()
    try:
        return code, json.loads(lines[-1]) if lines else None
    except ValueError:
        return code, None


# ================================================================ Timeshift's command
def test_restore_command():
    argv = R.restore_command(NAME)
    check("command: the running system, boot loader left alone",
          argv == ["/usr/bin/timeshift", "--restore", "--snapshot", NAME, "--skip-grub", "--scripted", "--yes"],
          argv)
    argv = R.restore_command(NAME, snapshot_device="UUID=1234-abcd")
    check("command: the snapshot partition", argv[4:6] == ["--snapshot-device", "UUID=1234-abcd"], argv)
    argv = R.restore_command(NAME, target_device="/dev/mapper/luks-1", snapshot_device="/dev/mapper/luks-1",
                             grub_device="/dev/nvme0n1")
    check("command: onto another system, GRUB installed again",
          argv[4:10] == ["--target-device", "/dev/mapper/luks-1", "--snapshot-device", "/dev/mapper/luks-1",
                         "--grub-device", "/dev/nvme0n1"] and "--skip-grub" not in argv, argv)
    for bad in ({"name": "../etc"}, {"name": "2026-12-17"}, {"name": NAME + " --delete"},
                {"name": NAME, "target_device": "/dev/../etc/shadow"},
                {"name": NAME, "target_device": "sda2"}, {"name": NAME, "grub_device": "/dev/sda;reboot"},
                {"name": NAME, "snapshot_device": "UUID=x y"}):
        name = bad.pop("name")
        try:
            R.restore_command(name, **bad)
            check("command: refuses %r %r" % (name, bad), False)
        except ValueError:
            check("command: refuses %r %r" % (name, bad), True)


# ================================================================ exclusions
def test_protect_snapshot():
    folder = os.path.join(TMP, "snap", NAME)
    write(os.path.join(folder, "exclude.list"), "/root/**\n/home/**")
    paths = R.excluded_paths(["/srv/nas/media", "/data/photos"], [])
    check("protect: the usual mount places first", paths[:4] == list(R.ALWAYS_EXCLUDED), paths)
    check("protect: /srv covers what is under it", "/srv/nas/media" not in paths and "/data/photos" in paths)
    check("protect: list changed", R.protect_snapshot(folder, paths))
    lines = read(os.path.join(folder, "exclude.list")).splitlines()
    check("protect: old lines kept, new ones added",
          lines[:2] == ["/root/**", "/home/**"] and "/data/photos/***" in lines and "/srv/***" in lines, lines)
    check("protect: idempotent", not R.protect_snapshot(folder, paths))
    link_folder = os.path.join(TMP, "snap", "linked")
    os.makedirs(link_folder)
    os.symlink(os.path.join(folder, "exclude.list"), os.path.join(link_folder, "exclude.list"))
    check("protect: a link is never followed", not R.protect_snapshot(link_folder, ["/x"]))
    check("protect: no list, nothing written", not R.protect_snapshot(os.path.join(TMP, "none"), ["/x"]))
    write(os.path.join(TMP, "etc", "protected"), "/srv/nas\n# comment\nrelative\n  /data/x  \n")
    check("protected list: absolute paths only", R.read_protected(os.path.join(TMP, "etc", "protected"))
          == ["/srv/nas", "/data/x"])
    check("protected list: missing file", R.read_protected(os.path.join(TMP, "nothing")) == [])


# ================================================================ from the live USB
def fake_root():
    root = os.path.join(TMP, "installed")
    shutil.rmtree(root, ignore_errors=True)
    snap = os.path.join(root, "timeshift", "snapshots", NAME)
    write(os.path.join(snap, "info.json"), json.dumps({"created": "1797500000", "comments": snapshots.AUTO_COMMENT}))
    write(os.path.join(snap, "exclude.list"), "/root/**\n")
    write(os.path.join(root, "etc", "zeta", "protected-paths"), "/srv/nas/media\n/data/family\n")
    return root, snap


def test_restore_onto():
    root, snap = fake_root()
    found = R.listing_on(root)
    check("live: restore points of the installed system", [s["name"] for s in found] == [NAME]
          and found[0]["auto"], found)
    calls = []

    def fake_run(argv, **kw):
        calls.append((argv, kw))
        return done(0, "Restore completed")
    ok, detail = R.restore_onto(NAME, "/dev/sda2", root, run=fake_run)
    check("live: restored", ok and "Restore completed" in detail, detail)
    argv, kw = calls[0]
    check("live: target and snapshot device are the system partition, GRUB left alone",
          argv[:4] == ["/usr/bin/timeshift", "--restore", "--snapshot", NAME]
          and argv[argv.index("--target-device") + 1] == "/dev/sda2"
          and argv[argv.index("--snapshot-device") + 1] == "/dev/sda2" and "--skip-grub" in argv, argv)
    check("live: English output, no input, a timeout", kw["env"]["LC_ALL"] == "C.UTF-8"
          and kw["stdin"] == subprocess.DEVNULL and kw["timeout"] == R.RESTORE_TIMEOUT)
    lines = read(os.path.join(snap, "exclude.list")).splitlines()
    check("live: the system's protected folders and the mount places are kept out",
          "/data/family/***" in lines and "/srv/***" in lines and "/media/***" in lines, lines)
    calls.clear()
    ok, _d = R.restore_onto(NAME, "/dev/sda2", root, grub_device="/dev/sda", run=fake_run)
    check("live: GRUB on the disk given", ok and calls[0][0][calls[0][0].index("--grub-device") + 1] == "/dev/sda")
    ok, detail = R.restore_onto("2026-01-01_00-00-00", "/dev/sda2", root, run=lambda *a, **k: 1 / 0)
    check("live: a restore point that is not there", not ok and "no restore point" in detail, detail)
    ok, detail = R.restore_onto(NAME, "sda2", root, run=lambda *a, **k: 1 / 0)
    check("live: a bad device never reaches Timeshift", not ok and "not a device" in detail, detail)
    ok, detail = R.restore_onto(NAME, "/dev/sda2", root, run=lambda *a, **k: done(1, "", "Failed to mount"))
    check("live: Timeshift's failure is told", not ok and "Failed to mount" in detail, detail)

    def raising(*_a, **_k):
        raise subprocess.TimeoutExpired("timeshift", 1)
    ok, _d = R.restore_onto(NAME, "/dev/sda2", root, run=raising)
    check("live: a timeout is a failure, never an exception", not ok)
    write(os.path.join(root, "etc", "zeta", "protected-paths"), "/[odd]\n")
    ok, detail = R.restore_onto(NAME, "/dev/sda2", root, run=lambda *a, **k: 1 / 0)
    check("live: a protected folder that cannot be excluded stops the restore",
          not ok and "protected" in detail, detail)


# ================================================================ from Settings
def test_snapshots_restore():
    calls = []

    def fake(code, stdout=""):
        def run(argv, **kw):
            calls.append(argv)
            return done(code, stdout)
        return run
    with mock.patch.object(snapshots, "is_live", lambda: False), \
            mock.patch.object(snapshots.shutil, "which", lambda n: "/usr/bin/" + n), \
            mock.patch.object(snapshots.os, "access", lambda p, m: True):
        with mock.patch.object(snapshots.subprocess, "run", fake(0, '{"restored": "%s"}' % NAME)):
            ok, message = snapshots.restore(NAME)
        check("restore: pkexec with its own helper", calls[0][:2] == ["pkexec", snapshots.RESTORE_HELPER]
              and calls[0][2].startswith("--lang=") and calls[0][3] == NAME, calls)
        check("restore: says the computer restarts", ok and "restarting" in message, message)
        with mock.patch.object(snapshots.subprocess, "run", fake(126)):
            check("restore: password window closed", snapshots.restore(NAME) == (False, None))
        with mock.patch.object(snapshots.subprocess, "run", fake(1, '{"error": "Timeshift said no"}')):
            check("restore: the helper's error", snapshots.restore(NAME) == (False, "Timeshift said no"))
    with mock.patch.object(snapshots, "is_live", lambda: True):
        ok, message = snapshots.restore(NAME)
        check("restore: not on the live system", not ok and message)


def test_restore_helpers():
    W = load_script("zeta-snapshot-restore")
    with mock.patch.object(W.os, "geteuid", lambda: 1000):
        check("wrapper: only through pkexec", exit_code(W.main, [NAME])[0] == 2)
    execs = []
    with mock.patch.object(W.os, "geteuid", lambda: 0), \
            mock.patch.object(W.os, "execve", lambda path, argv, env: execs.append((path, argv, env))), \
            mock.patch.dict(os.environ, {"PKEXEC_UID": "1000"}):
        for bad in ([], ["../etc"], [NAME, "x"], ["--lang=it"], ["--lang=it;x", NAME], ["--delete", NAME]):
            check("wrapper: refuses %s" % bad, exit_code(W.main, bad)[0] == 2 and not execs)
        exit_code(W.main, ["--lang=it", NAME])
    check("wrapper: hands over to zeta-snapshot restore",
          execs and execs[0][0] == W.SNAPSHOT_HELPER
          and execs[0][1] == [W.SNAPSHOT_HELPER, "--lang=it", "restore", NAME], execs)
    check("wrapper: pkexec's mark removed (zeta-snapshot accepts it then)", execs and "PKEXEC_UID" not in execs[0][2])

    Z = load_script("zeta-snapshot")
    snapdir = os.path.join(TMP, "ts", "snapshots")
    write(os.path.join(snapdir, NAME, "info.json"), json.dumps({"comments": "x"}))
    ran = []

    def fake_run(argv, **kw):
        ran.append(argv)
        return done(0, "ok")
    common = [mock.patch.object(Z.os, "geteuid", lambda: 0), mock.patch.object(Z, "SNAPSHOT_DIR", snapdir),
              mock.patch.object(Z, "TIMESHIFT", sys.executable), mock.patch.object(Z, "exclude_protected", lambda: None),
              mock.patch.object(Z, "snapshot_device", lambda: "UUID=abcd-1234"),
              mock.patch.object(Z.os.path, "exists", lambda p: False if p == "/run/live/medium" else os.path.lexists(p)),
              mock.patch.object(Z.subprocess, "run", fake_run)]
    for p in common:
        p.start()
    try:
        with mock.patch.dict(os.environ, {"PKEXEC_UID": "1000"}):
            code, data = exit_code(Z.main, ["restore", NAME])
        check("snapshot: restore refused when pkexec started it directly", code == 2 and not ran, data)
        code, data = exit_code(Z.main, ["restore", "../x"])
        check("snapshot: restore refuses a bad name", code == 2 and not ran)
        code, data = exit_code(Z.main, ["restore", "2026-01-01_00-00-00"])
        check("snapshot: restore of a snapshot that is not there", code == 1 and data.get("error"), data)
        code, data = exit_code(Z.main, ["restore", NAME])
        check("snapshot: restored", code == 0 and data == {"restored": NAME}, (code, data))
        check("snapshot: Timeshift's restore of the running system, then a restart",
              ran[0] == R.restore_command(NAME, snapshot_device="UUID=abcd-1234")
              and ran[1] == ["systemctl", "--no-block", "reboot"] and len(ran) == 2, ran)
        ran.clear()
        with mock.patch.object(Z.subprocess, "run", lambda argv, **kw: (ran.append(argv), done(1, "", "boom"))[1]):
            code, data = exit_code(Z.main, ["restore", NAME])
        check("snapshot: a failed restore does not restart", code == 1 and len(ran) == 1 and "boom" in data["detail"],
              (ran, data))
    finally:
        for p in common:
            p.stop()
    policy = os.path.join(CHROOT, "usr", "share", "polkit-1", "actions", "org.zetarays.snapshot-restore.policy")
    dom = xml.dom.minidom.parse(policy)
    defaults = {n.tagName: n.firstChild.data for n in dom.getElementsByTagName("defaults")[0].childNodes
                if n.nodeType == n.ELEMENT_NODE}
    check("policy: the password every time (never kept)", set(defaults.values()) == {"auth_admin"}, defaults)
    check("policy: its own program", dom.getElementsByTagName("annotate")[0].firstChild.data
          == "/usr/libexec/zeta-snapshot-restore")
    for name in ("zeta-snapshot-restore", "zeta-update-check"):
        path = os.path.join(LIBEXEC, name)
        check("%s: executable, SPDX" % name, os.access(path, os.X_OK)
              and "SPDX-License-Identifier: GPL-3.0-or-later" in read(path).splitlines()[1])


# ================================================================ the check after an update
def test_pure_checks():
    check("audit: clean", U.audit_problems("\n  \n") == [])
    check("audit: half installed", U.audit_problems("The following packages are only half configured:\n foo\n")
          == ["The following packages are only half configured:", "foo"])
    names = ["vmlinuz-6.12.48+deb13-amd64", "initrd.img-6.12.48+deb13-amd64", "vmlinuz-6.12.57+deb13-amd64",
             "initrd.img-6.12.57+deb13-amd64", "config-6.12.57+deb13-amd64", "grub"]
    sizes = {n: 1000 for n in names}
    grub = "linux /boot/vmlinuz-6.12.57+deb13-amd64 root=UUID=x\nlinux /boot/vmlinuz-6.12.48+deb13-amd64\n"
    check("boot: two kernels, both ready", U.boot_problems(names, sizes, grub) == [])
    check("boot: an empty initramfs", U.boot_problems(names, dict(sizes, **{"initrd.img-6.12.57+deb13-amd64": 0}),
                                                      grub) == ["initrd.img-6.12.57+deb13-amd64"])
    fewer = [n for n in names if n != "initrd.img-6.12.48+deb13-amd64"]
    check("boot: a missing initramfs", U.boot_problems(fewer, {n: 1000 for n in fewer}, grub)
          == ["initrd.img-6.12.48+deb13-amd64"])
    check("boot: a kernel not in the menu", U.boot_problems(names, sizes, grub.splitlines()[0])
          == ["menu: 6.12.48+deb13-amd64"])
    check("boot: separate /boot partition (paths without /boot)",
          U.boot_problems(names, sizes, grub.replace("/boot/", "/")) == [])
    check("boot: no menu to read is not judged", U.boot_problems(names, sizes, None) == [])
    check("boot: no kernel at all", U.boot_problems(["grub", "efi"], {}, grub) == ["vmlinuz"])
    ldd = ("\tlinux-vdso.so.1 (0x0000)\n\tlibhyprutils.so.9 => not found\n"
           "undefined symbol: _ZN9Hyprutils4Math (/usr/bin/Hyprland)\n\tlibc.so.6 => /lib/libc.so.6 (0x1)\n")
    check("ldd: missing library and symbol", len(U.ldd_problems(ldd)) == 2 and "not found" in U.ldd_problems(ldd)[0])
    check("ldd: healthy", U.ldd_problems("\tlibc.so.6 => /lib/libc.so.6 (0x1)\n") == [])
    check("units: only the failed ones", U.failed_units(U.CORE_UNITS, "active\nfailed\nactive\ninactive\nactive\n")
          == ["NetworkManager.service"])
    check("units: no output", U.failed_units(U.CORE_UNITS, "") == [])


def test_checks_with_fakes():
    boot = os.path.join(TMP, "boot")
    write(os.path.join(boot, "vmlinuz-6.12.57"), "k")
    write(os.path.join(boot, "initrd.img-6.12.57"), "i")
    write(os.path.join(boot, "grub", "grub.cfg"), "linux /vmlinuz-6.12.57\n")
    check("boot check: ready", U.check_boot(boot, os.path.join(boot, "grub", "grub.cfg")) == (True, ""))
    os.remove(os.path.join(boot, "initrd.img-6.12.57"))
    check("boot check: initramfs gone", U.check_boot(boot, os.path.join(boot, "grub", "grub.cfg"))
          == (False, "initrd.img-6.12.57"))
    check("boot check: /boot unreadable", not U.check_boot(os.path.join(TMP, "nothing"))[0])
    seen = []

    def fake_run(cmd, timeout=6, check=False, stderr=False):
        seen.append((cmd, stderr))
        return "\tlibfoo.so.1 => not found\n" if cmd[-1] == "/usr/bin/waybar" else "\tlibc.so.6 => /lib/libc.so.6\n"
    with mock.patch.object(U, "run", fake_run), \
            mock.patch.object(U, "tool", lambda n: "sddm" if n == "sddm" else "/usr/bin/" + n):
        ok, detail = U.check_programs()
    check("programs: a library not found and a missing program",
          not ok and "waybar: libfoo.so.1 => not found" in detail and "sddm" in detail, detail)
    check("programs: ldd -r with its error output (undefined symbols go there)",
          all(cmd[:2] == ["ldd", "-r"] and stderr for cmd, stderr in seen), seen)
    with mock.patch.object(U, "run", lambda cmd, **kw: None):
        check("python: the probe failed", U.check_python() == (False, "python3, GTK 4, libadwaita"))
    with mock.patch.object(U, "run", lambda cmd, **kw: "" if kw.get("check") else 1 / 0):
        check("python: the probe loaded", U.check_python() == (True, ""))
    with mock.patch.object(U, "run", lambda cmd, **kw: "failed\n" + "active\n" * 4):
        check("services: the login screen failed", U.check_services() == (False, "sddm.service"))
    with mock.patch.dict(U.RUNNERS, {"packages": lambda: (True, ""), "boot": lambda: 1 / 0,
                                     "programs": lambda: (True, ""), "python": lambda: (True, ""),
                                     "services": lambda: (False, "sddm.service")}):
        got = U.failures()
        check("failures: a check that crashes counts as failed", [k for k, _d in got] == ["boot", "services"], got)
        slept = []
        waited = []
        got = U.confirmed_failures(wait=lambda: waited.append(1), sleep=slept.append)
        check("confirm: checked again after a pause and the locks", slept == [U.RECHECK_AFTER] and waited == [1]
              and [k for k, _d in got] == ["boot", "services"], got)
    calls = iter([[("services", "sddm.service")], []])
    with mock.patch.object(U, "failures", lambda keys=U.CHECKS: next(calls)):
        check("confirm: a service that was only restarting is not a problem",
              U.confirmed_failures(wait=lambda: True, sleep=lambda s: None) == [])
    with mock.patch.object(U, "failures", lambda keys=U.CHECKS: 1 / 0 if keys != U.CHECKS else []):
        check("confirm: all passed at once, no pause", U.confirmed_failures(wait=lambda: 1 / 0, sleep=lambda s: 1 / 0)
              == [])


def test_locks():
    free = os.path.join(TMP, "lock-free")
    write(free, "")
    check("locks: free at once", U.wait_for_package_manager(timeout=5, locks=(free, os.path.join(TMP, "absent"))))
    held = os.path.join(TMP, "lock-held")
    write(held, "")
    holder = subprocess.Popen([sys.executable, "-c", "import fcntl, os, sys, time\n"
                               "fd = os.open(sys.argv[1], os.O_RDWR); fcntl.lockf(fd, fcntl.LOCK_EX)\n"
                               "print('locked', flush=True); time.sleep(30)", held],
                              stdout=subprocess.PIPE, text=True)
    try:
        holder.stdout.readline()
        check("locks: apt busy -> gives up after the timeout", not U.wait_for_package_manager(timeout=1, locks=(held,)))
        check("locks: busy at once (zeta-watch's probe, no wait)", not U.locks_free((free, held)))
        os.chmod(held, 0o444)
        check("locks: read-only access is enough", not U.locks_free((held,)))
        os.chmod(held, 0o644)
    finally:
        holder.kill()
        holder.wait()
    check("locks: free again once apt ended", U.wait_for_package_manager(timeout=5, locks=(held,)))
    check("locks: free at once (no wait)", U.locks_free((free, held, os.path.join(TMP, "absent"))))
    watch = open(os.path.join(CHROOT, "usr", "libexec", "zeta-watch")).read()
    check("locks: zeta-watch uses the same probe", "update_check.locks_free()" in watch
          and "fcntl.lockf" not in watch)


def test_problem_file():
    def snap(name, auto=True):
        when = datetime.datetime.strptime(name, "%Y-%m-%d_%H-%M-%S")
        return {"name": name, "time": when, "auto": auto, "manual": not auto, "comment": ""}
    listing = [snap("2026-12-17_10-00-00"), snap("2026-12-17_09-30-00", auto=False), snap("2026-12-16_08-00-00")]
    started = datetime.datetime(2026, 12, 17, 9, 45).timestamp()
    point = U.restore_point_before(listing, started)
    check("restore point: the newest made before the change", point["name"] == "2026-12-17_09-30-00", point)
    check("restore point: none before", U.restore_point_before(listing, 0) is None)
    check("restore point: none at all", U.restore_point_before([], started) is None)
    record = U.problem_record([("boot", "initrd.img-6.12"), ("services", "x" * 500)], point, 1000.0)
    check("record: what failed, short details, the restore point",
          record["failed"][0] == {"check": "boot", "detail": "initrd.img-6.12"}
          and len(record["failed"][1]["detail"]) == 300 and record["restore_point"] == point["name"]
          and record["restore_time"] == point["time"].timestamp(), record)
    path = os.path.join(TMP, "var", "lib", "zeta", "update-problem.json")
    U.save_problem(record, path)
    check("problem file: readable by everyone", oct(os.stat(path).st_mode & 0o777) == "0o644")
    check("problem file: read back", U.read_problem(path) == record)
    check("problem file: keys", U.failed_keys(record) == ["boot", "services"])
    check("summary: one sentence", U.summary(record) == "A kernel is missing its boot files; a core service "
                                                        "stopped working.", U.summary(record))
    check("summary: unknown keys skipped", U.summary({"failed": [{"check": "rm -rf"}]}) == "A check failed.")
    U.save_problem(None, path)
    check("problem file: removed when everything passes", not os.path.exists(path))
    U.save_problem(None, path)
    check("problem file: removing twice is fine", U.read_problem(path) is None)
    write(path, '{"time": "x", "failed": []}')
    check("problem file: a bad file is no problem", U.read_problem(path) is None)
    check("notify: a new problem", U.should_notify({"time": 5.0}, None) and U.should_notify({"time": 5.0}, "4.0"))
    check("notify: once per problem", not U.should_notify({"time": 5.0}, "5.0"))
    check("notify: nothing to tell", not U.should_notify(None, None))
    event = os.path.join(TMP, "run", "zeta-events", "update")
    check("event: written", U.signal_users(event) and read(event).endswith(" update\n"))
    os.makedirs(os.path.join(TMP, "real"), exist_ok=True)
    os.symlink(os.path.join(TMP, "real"), os.path.join(TMP, "linked"))
    check("event: never through a link", not U.signal_users(os.path.join(TMP, "linked", "update"))
          and not os.listdir(os.path.join(TMP, "real")))


def test_update_helper():
    H = load_script("zeta-update-check")
    for argv in ([], ["run", "x"], ["notify", "now"], ["--help"]):
        check("helper: refuses %s" % argv, exit_code(H.main, argv)[0] == 2)
    with mock.patch.object(H.os, "geteuid", lambda: 1000):
        check("helper run: root only", exit_code(H.main, ["run"])[0] == 2)
    with mock.patch.object(H.os, "geteuid", lambda: 0):
        check("helper notify: never as root", exit_code(H.main, ["notify"])[0] == 2)
    problem = os.path.join(TMP, "h", "update-problem.json")
    event = os.path.join(TMP, "h", "events", "update")
    listing = [{"name": NAME, "time": datetime.datetime(2026, 12, 17, 9, 30), "auto": True, "manual": False,
                "comment": ""}]
    patches = [mock.patch.object(H.os, "geteuid", lambda: 0), mock.patch.object(R, "in_chroot", lambda: False),
               mock.patch.object(snapshots, "is_live", lambda: False), mock.patch.object(snapshots, "listing",
                                                                                        lambda folder=None: listing),
               mock.patch.object(U, "PROBLEM", problem), mock.patch.object(U, "EVENT", event),
               mock.patch.object(U, "wait_for_package_manager", lambda: True),
               mock.patch.object(U.save_problem, "__defaults__", (problem,)),
               mock.patch.object(U.signal_users, "__defaults__", (event,)),
               mock.patch.object(H, "log", lambda m: None)]
    for p in patches:
        p.start()
    try:
        with mock.patch.object(U, "confirmed_failures", lambda: [("boot", "initrd.img-6.12")]):
            code, _d = exit_code(H.main, ["run"])
        record = U.read_problem(problem)
        check("run: the problem written with the restore point before it", code == 0 and record
              and record["restore_point"] == NAME and U.failed_keys(record) == ["boot"], record)
        check("run: the sessions are told", os.path.exists(event))
        os.remove(event)
        with mock.patch.object(U, "confirmed_failures", lambda: []):
            code, _d = exit_code(H.main, ["run"])
        check("run: all passed -> no problem, nobody disturbed", code == 0 and not os.path.exists(problem)
              and not os.path.exists(event))
        with mock.patch.object(R, "in_chroot", lambda: True), \
                mock.patch.object(U, "confirmed_failures", lambda: 1 / 0):
            check("run: nothing in a chroot", exit_code(H.main, ["run"])[0] == 0)
        with mock.patch.object(U, "wait_for_package_manager", lambda: False), \
                mock.patch.object(U, "confirmed_failures", lambda: 1 / 0):
            check("run: apt never finished -> no check", exit_code(H.main, ["run"])[0] == 0)
    finally:
        for p in patches:
            p.stop()
    U.save_problem(U.problem_record([("services", "sddm.service")], listing[0], 2000.0), problem)
    sent = []

    def fake_run(argv, **kw):
        sent.append(argv)
        return done(0, "default\n")
    ran = []
    import system
    with mock.patch.object(H.os, "geteuid", lambda: 1000), mock.patch.object(U, "PROBLEM", problem), \
            mock.patch.object(U.read_problem, "__defaults__", (problem,)), \
            mock.patch.object(H.subprocess, "run", fake_run), \
            mock.patch.object(system, "run", lambda cmd, **kw: ran.append(cmd) or ""):
        code, _d = exit_code(H.main, ["notify"])
        cmd = sent[0] if sent else []
        check("notice: one notification with the button", code == 0 and len(sent) == 1 and cmd[0] == "notify-send"
              and "default=Go back to before the update" in cmd and "--wait" in cmd, sent)
        check("notice: says what broke and that personal files stay",
              cmd[-2] == "Something broke after the update" and "core service" in cmd[-1]
              and "personal files" in cmd[-1], cmd[-2:])
        choice = R.take_choice()
        check("notice: the click opens Settings on that restore point, asking at once",
              choice == {"name": NAME, "ask": True} and ran and ran[0][-2:] == ["/usr/local/bin/zeta-settings",
                                                                                  "backup"], (choice, ran))
        exit_code(H.main, ["notify"])
        check("notice: once per problem (login after the event)", len(sent) == 1, sent)
    U.save_problem(U.problem_record([("boot", "x")], None, 3000.0), problem)
    told = []
    with mock.patch.object(H.os, "geteuid", lambda: 1000), mock.patch.object(U.read_problem, "__defaults__", (problem,)), \
            mock.patch.object(system, "notify", lambda *a, **k: told.append((a, k)) or True), \
            mock.patch.object(H.subprocess, "run", lambda *a, **k: 1 / 0):
        exit_code(H.main, ["notify"])
    check("notice: without a restore point, no button, ZETA can help",
          told and "no restore point" in told[0][0][1] and told[0][1].get("wait") is True, told)


# ================================================================ the hook, the units, the session
def test_wiring():
    text = read(os.path.join(CHROOT, "etc", "apt", "apt.conf.d", "81zeta-update-check"))
    code = "\n".join(line for line in text.splitlines() if not line.startswith("//"))
    m = re.fullmatch(r'\s*DPkg::Post-Invoke \{ "(.*)"; \};\s*', code, re.S)
    check("hook: one DPkg::Post-Invoke command", m is not None, code)
    cmd = m.group(1) if m else ""
    check("hook: starts the unit without waiting, never fails",
          "systemctl --no-block start zeta-update-check.service" in cmd and "|| true" in cmd and '"' not in cmd)
    check("hook: not on the live system, only with systemd running",
          "[ ! -e /run/live/medium ]" in cmd and "[ -d /run/systemd/system ]" in cmd)
    fake_bin = os.path.join(TMP, "bin")
    write(os.path.join(fake_bin, "systemctl"), "#!/bin/sh\necho \"$@\" >> %s/systemctl.log\nexit 1\n" % TMP)
    os.chmod(os.path.join(fake_bin, "systemctl"), 0o755)
    systemd_dir = os.path.join(TMP, "run-systemd")
    os.makedirs(systemd_dir)
    env = dict(os.environ, PATH=fake_bin + ":/usr/bin:/bin")
    r = subprocess.run(["sh", "-c", cmd.replace("/run/systemd/system", systemd_dir)
                        .replace("/run/live/medium", os.path.join(TMP, "no-live"))], env=env)
    check("hook: sh exit 0 even when systemctl fails", r.returncode == 0)
    check("hook: the unit was asked for", read(os.path.join(TMP, "systemctl.log")).split()
          == ["--no-block", "start", "zeta-update-check.service"])
    r = subprocess.run(["sh", "-c", cmd.replace("/run/systemd/system", os.path.join(TMP, "absent"))], env=env)
    check("hook: nothing without systemd (image build chroot)", r.returncode == 0
          and len(read(os.path.join(TMP, "systemctl.log")).splitlines()) == 1)

    unit = read(os.path.join(CHROOT, "etc", "systemd", "system", "zeta-update-check.service"))
    check("unit: oneshot, the helper, not on the live system",
          "Type=oneshot" in unit and "ExecStart=/usr/libexec/zeta-update-check run" in unit
          and "ConditionPathExists=!/run/live/medium" in unit and "[Install]" not in unit)
    path_unit = read(os.path.join(CHROOT, "usr", "lib", "systemd", "user", "zeta-update-event.path"))
    check("path unit: watches the event file", "PathChanged=%s" % U.EVENT in path_unit
          and "Unit=zeta-update-notice.service" in path_unit)
    link = os.path.join(CHROOT, "etc", "systemd", "user", "default.target.wants", "zeta-update-event.path")
    check("path unit: on for every user", os.readlink(link) == "/usr/lib/systemd/user/zeta-update-event.path")
    notice = read(os.path.join(CHROOT, "usr", "lib", "systemd", "user", "zeta-update-notice.service"))
    check("notice unit: only with a problem waiting", "ConditionPathExists=%s" % U.PROBLEM in notice
          and "ExecStart=/usr/libexec/zeta-update-check notify" in notice and "Type=oneshot" in notice)
    session = read(os.path.join(CHROOT, "usr", "local", "bin", "zeta-session"))
    check("session: a waiting problem is told at login",
          "[ -e %s ]" % U.PROBLEM in session and "systemctl --user start --no-block zeta-update-notice.service"
          in session)
    selftest = read(os.path.join(CHROOT, "usr", "local", "bin", "zeta-selftest"))
    check("selftest: the group core runs the same checks",
          '@test("core")' in selftest and "update_check.failures()" in selftest and '"core": tr(' in selftest)


def main():
    for t in (test_restore_command, test_protect_snapshot, test_restore_onto, test_snapshots_restore,
              test_restore_helpers, test_pure_checks, test_checks_with_fakes, test_locks, test_problem_file,
              test_update_helper, test_wiring):
        try:
            t()
        except Exception as e:  # noqa: BLE001 - a crash is a failure of that group
            import traceback
            traceback.print_exc()
            check(t.__name__ + " crashed", False, repr(e))
    shutil.rmtree(TMP, ignore_errors=True)
    if FAILED:
        print("%d FAILED: %s" % (len(FAILED), ", ".join(FAILED)))
        return 1
    print("OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
