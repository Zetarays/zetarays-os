#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for the G2 fixes of the root helpers (AUD-5 M2, M4, L1-L5, L9).

- M2: the locks of the root helpers are root's only (0600, a file left
  readable is replaced), a waiting lock gives up after a bounded time, and
  "is a job running?" is answered from /proc/locks, never by taking a lock.
- M4: the NVIDIA driver job has a time limit, holds a shutdown and sleep
  inhibitor, ends with a clean "stopped" result when systemd stops it, and
  Settings follows it as the user (killable), never through pkexec.
- L1 grace on the boot clock, L2 a failed start never overwrites the state,
  L3 an old failure is shown only while nothing changed since, L4 apt's
  refusal to remove an essential (Protected) package in plain words, L5 the
  brain's password refused, L9 the build's edition file outside the packages.

Nothing runs as root, nothing is installed: fake trees in a temporary folder.

    python3 tools/tests/test_g2_fixes.py
"""
import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import types
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..", "..")
CHROOT = os.path.join(ROOT, "live-build", "config", "includes.chroot")
LIBEXEC = os.path.join(CHROOT, "usr", "libexec")
sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))
sys.path.insert(0, os.path.join(ROOT, "tools", "upgrade"))
TMP = os.path.realpath(tempfile.mkdtemp(prefix="zeta-g2-test-"))
os.environ["HOME"] = os.path.join(TMP, "home")
for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES"):
    os.environ.pop(name, None)

passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
        print("OK   " + name)
    else:
        failed += 1
        print("FAIL " + name + ("  " + repr(detail) if detail != "" else ""))


def write(path, text=""):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)


def load_script(name):
    loader = importlib.machinery.SourceFileLoader("g2_" + name.replace("-", "_"),
                                                  os.path.join(LIBEXEC, name))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


def proc_locks_line(path, waiter=False):
    """The line /proc/locks shows for an flock held on path."""
    st = os.stat(path)
    return "1: %sFLOCK  ADVISORY  WRITE 4242 %02x:%02x:%d 0 EOF\n" % (
        "-> " if waiter else "", os.major(st.st_dev), os.minor(st.st_dev), st.st_ino)


from system import root_helper  # noqa: E402
from system import gpu  # noqa: E402

# --- M2: root's own locks ----------------------------------------------------------------
LOCK = os.path.join(TMP, "run", "a.lock")
os.makedirs(os.path.dirname(LOCK))
with root_helper.lock(LOCK):
    check("lock: root's only (0600)", os.stat(LOCK).st_mode & 0o777 == 0o600, oct(os.stat(LOCK).st_mode))
# a file left readable by an older run: whoever opened it cannot block the next run
os.chmod(LOCK, 0o644)
import fcntl  # noqa: E402
squatter = open(LOCK)
fcntl.flock(squatter, fcntl.LOCK_SH | fcntl.LOCK_NB)
try:
    with root_helper.lock(LOCK):
        check("lock: a readable file left behind is replaced (its reader blocks nothing)",
              os.stat(LOCK).st_mode & 0o777 == 0o600)
except root_helper.Failed:
    check("lock: a readable file left behind is replaced (its reader blocks nothing)", False)
squatter.close()
# bounded wait: gives up, or gets it when the holder lets go in time
holder = root_helper.lock(LOCK)
start = time.monotonic()
try:
    root_helper.lock(LOCK, wait=0.6)
    check("lock: wait gives up after its time", False)
except root_helper.Failed as e:
    took = time.monotonic() - start
    check("lock: wait gives up after its time (busy)", e.code == "busy" and 0.5 <= took < 3, took)
threading.Timer(0.3, holder.close).start()
try:
    with root_helper.lock(LOCK, wait=5):
        check("lock: wait gets the lock once the holder lets go", True)
except root_helper.Failed:
    check("lock: wait gets the lock once the holder lets go", False)

# "held?" from /proc/locks: never a lock call, so it cannot make the job's own attempt fail
LOCKS = os.path.join(TMP, "proc", "locks")
write(LOCKS, "1: POSIX  ADVISORY  WRITE 99 00:01:1 0 EOF\n")
with mock.patch.object(root_helper.fcntl, "flock", side_effect=AssertionError("took a lock")):
    try:
        check("held: no entry -> no", root_helper.lock_held(LOCK, LOCKS) is False)
        write(LOCKS, proc_locks_line(LOCK, waiter=True))
        check("held: a waiter is not a holder", root_helper.lock_held(LOCK, LOCKS) is False)
        write(LOCKS, "7: POSIX  ADVISORY  READ 1 00:01:2 0 EOF\n" + proc_locks_line(LOCK))
        check("held: the flock on that file -> yes", root_helper.lock_held(LOCK, LOCKS) is True)
        check("held: a missing lock file -> no", root_helper.lock_held(LOCK + ".x", LOCKS) is False)
    except AssertionError as e:
        check("held: answered without taking a lock", False, str(e))

# --- L1: the grace on the boot clock -------------------------------------------------------
with mock.patch.object(gpu.time, "time", side_effect=AssertionError("wall clock")):
    try:
        up = gpu.uptime()
        check("uptime: the boot clock, not the wall clock", isinstance(up, float) and up >= 0)
    except AssertionError:
        check("uptime: the boot clock, not the wall clock", False)
JOB = os.path.join(TMP, "job")
write(os.path.join(JOB, gpu.JOB_STATE), json.dumps({"command": "install", "started": 100.0}))
write(os.path.join(JOB, gpu.PROC_LOCKS), "")
with mock.patch.object(gpu, "uptime", return_value=105.0), \
        mock.patch.object(gpu.time, "time", side_effect=AssertionError("wall clock")):
    check("job: in its grace by the boot clock -> running", gpu.job_state(JOB)["running"])
with mock.patch.object(gpu, "uptime", return_value=500.0):
    check("job: no lock after the grace -> not running", not gpu.job_state(JOB)["running"])
    write(os.path.join(JOB, gpu.JOB_LOCK))
    write(os.path.join(JOB, gpu.PROC_LOCKS), proc_locks_line(os.path.join(JOB, gpu.JOB_LOCK)))
    check("job: its lock in /proc/locks -> running", gpu.job_state(JOB)["running"])
check("gpu: the dead installed_packages is gone (AUD-5)", not hasattr(gpu, "installed_packages"))

# --- L3: an old failure only while nothing changed since --------------------------------------
ds = {"packages": ["nvidia-driver"]}
failed_job = {"command": "install", "running": False, "packages": ["nvidia-driver"],
              "result": {"error": "command"}}
check("problem: a failure, nothing changed since -> shown", gpu.job_problem(failed_job, ds) == {"error": "command"})
check("problem: the driver changed since (fixed another way) -> not shown",
      gpu.job_problem(failed_job, {"packages": ["nvidia-driver", "nvidia-kernel-dkms"]}) is None)
check("problem: a job that ended well -> nothing",
      gpu.job_problem(dict(failed_job, result={"ok": True}), ds) is None)
check("problem: a running job -> nothing", gpu.job_problem(dict(failed_job, running=True), ds) is None)
check("problem: killed with nothing changed -> interrupted",
      gpu.job_problem({"command": "remove", "running": False, "packages": ["nvidia-driver"]}, ds)
      == {"error": "interrupted"})
check("problem: no job -> nothing", gpu.job_problem(None, ds) is None)

# --- M4 + L2: the job's start, its limit and its end ----------------------------------------------
H = load_script("zeta-gpu-driver")
saved, held = [], []


class Held:
    def __init__(self, *a, **k):
        pass

    def __enter__(self):
        held.append(True)

    def __exit__(self, *a):
        held.append(False)


def recording(**d):
    saved.append(dict(d, locked=held[-1] if held else None))


ok_run = mock.Mock(return_value=subprocess.CompletedProcess([], 0, "", ""))
with mock.patch.object(H, "save_job", recording), mock.patch.object(H, "lock", Held), \
        mock.patch.object(H, "load_job", return_value=None), \
        mock.patch.object(H.gpu, "package_states", return_value={"nvidia-driver": "installed"}), \
        mock.patch.object(H.gpu, "uptime", return_value=42.0), \
        mock.patch.object(H.subprocess, "run", ok_run):
    H.start_job("remove")
argv = ok_run.call_args[0][0]
check("start: a time limit on the unit", "RuntimeMaxSec=%d" % gpu.JOB_LIMIT in argv, argv)
inhibit = argv.index("/usr/bin/systemd-inhibit") if "/usr/bin/systemd-inhibit" in argv else -1
check("start: shutdown and sleep blocked while it runs",
      inhibit > 0 and "--what=shutdown:sleep" in argv and "--mode=block" in argv
      and argv[-3:] == [H.SELF, "job", "remove"], argv)
check("start: state saved after systemd-run, with the boot clock and the packages, under the lock",
      saved and saved[-1]["started"] == 42.0 and saved[-1]["packages"] == ["nvidia-driver"]
      and saved[-1]["locked"] is True and "result" not in saved[-1], saved)
saved.clear()
with mock.patch.object(H, "save_job", recording), mock.patch.object(H, "lock", Held), \
        mock.patch.object(H, "load_job", return_value=None), mock.patch.object(H, "log", lambda _t: None), \
        mock.patch.object(H.gpu, "package_states", return_value={}), \
        mock.patch.object(H.subprocess, "run", return_value=subprocess.CompletedProcess([], 1, "", "exists")):
    try:
        H.start_job("install")
        check("start: systemd-run failed -> error", False)
    except H.Failed as e:
        check("start: systemd-run failed -> error, the state of another job untouched (L2)",
              e.code == "command" and saved == [], saved)
with mock.patch.object(H, "lock", Held), \
        mock.patch.object(H, "load_job", return_value={"command": "install", "started": 40.0}), \
        mock.patch.object(H.gpu, "uptime", return_value=45.0), \
        mock.patch.object(H.subprocess, "run", side_effect=AssertionError("started twice")):
    try:
        H.start_job("install")
        check("start: a job just started (still in its grace) -> busy", False)
    except H.Failed as e:
        check("start: a job just started (still in its grace) -> busy", e.code == "busy")


def no_lock(*a, **k):
    raise H.Failed("busy")


with mock.patch.object(H, "lock", no_lock), mock.patch.object(H.subprocess, "run",
                                                              side_effect=AssertionError("started")):
    try:
        H.start_job("install")
        check("start: the lock held by a job -> busy", False)
    except H.Failed as e:
        check("start: the lock held by a job -> busy", e.code == "busy")
with mock.patch.object(H, "preflight", lambda c: None), mock.patch.object(H, "start_job", lambda c: None), \
        mock.patch.object(H, "follow", side_effect=AssertionError("followed as root")):
    check("launch: returns once started (Settings follows as the user)",
          H.launch("install") == {"ok": True, "started": "install"})

# the job: waits a little for the starter's lock; a lock it can't get is a result too
waits = []


def lock_wait(*a, **k):
    waits.append(k.get("wait", 0))
    return Held()


saved.clear()
with mock.patch.object(H, "save_job", recording), mock.patch.object(H, "take_lock", lock_wait), \
        mock.patch.object(H, "load_job", return_value={"command": "install", "started": 7.0, "packages": []}), \
        mock.patch.object(H.gpu, "package_states", return_value={"nvidia-driver": "installed"}), \
        mock.patch.object(H, "preflight", lambda c: None), \
        mock.patch.object(H, "install", lambda progress: {"ok": True}):
    result = H.job("install")
check("job: waits a bounded time for its lock", waits and 0 < waits[0] <= 120, waits)
check("job: the packages after it, with its result",
      saved[-1]["result"] == {"ok": True} and saved[-1]["packages"] == ["nvidia-driver"]
      and saved[-1]["started"] == 7.0, saved)
saved.clear()
with mock.patch.object(H, "save_job", recording), mock.patch.object(H, "take_lock", no_lock), \
        mock.patch.object(H, "load_job", return_value={"command": "remove", "started": 7.0}), \
        mock.patch.object(H.gpu, "package_states", return_value={}):
    result = H.job("remove")
check("job: no lock -> a busy result, written", result["error"] == "busy" and saved[-1]["result"] == result,
      saved)


def stopped(progress):
    progress("install", 30)
    raise H.Stopped()


saved.clear()
with mock.patch.object(H, "save_job", recording), mock.patch.object(H, "take_lock", lock_wait), \
        mock.patch.object(H, "load_job", return_value={"command": "install", "started": 7.0}), \
        mock.patch.object(H.gpu, "package_states", return_value={}), \
        mock.patch.object(H, "preflight", lambda c: None), mock.patch.object(H, "install", stopped), \
        mock.patch.object(H, "log", lambda _t: None):
    result = H.job("install")
check("job: stopped by systemd (time limit, shutdown) -> a clean 'stopped' result",
      result.get("error") == "stopped" and saved[-1]["result"] == result, result)
try:
    H.on_stop(15, None)
    check("job: SIGTERM raises Stopped", False)
except H.Stopped:
    check("job: SIGTERM raises Stopped", True)


def apt_stopped(progress, *args, step=None):
    if "install" in args:
        raise H.Stopped()


with mock.patch.object(H, "apt", apt_stopped), mock.patch.object(H, "log", lambda _t: None), \
        mock.patch.object(H, "enable_nonfree", lambda: None), mock.patch.object(H, "kernel", lambda: "6.12"), \
        mock.patch.object(H.gpu, "package_states", lambda: {}), \
        mock.patch.object(H, "take_out", side_effect=AssertionError("rolled back while stopping")):
    try:
        H.install(lambda step, percent=None: None)
        check("install: stopped -> no rollback started", False)
    except H.Stopped:
        check("install: stopped -> no rollback started", True)
    except AssertionError:
        check("install: stopped -> no rollback started", False)

# --- Settings: follows as the user, ends with the job ------------------------------------------
gs = open(os.path.join(CHROOT, "usr", "lib", "zeta", "ui", "gpu_settings.py")).read()
check("settings: the follower outlives the job's limit a little, never 4 h",
      "FOLLOW_TIMEOUT = gpu.JOB_LIMIT +" in gs and "4 * 3600" not in gs)
check("settings: after pkexec starts the job, follows it as the user",
      gs.count('"follow"') == 1 and "as_root=False" in gs and 'outcome.get("started")' in gs)
check("settings: an old failure through job_problem (L3)", "gpu.job_problem(" in gs)
check("settings: a stopped job has its own words",
      '"stopped"' in gs and "took too long" in gs)

# --- brain: bounded wait (M2) and the password refused (L5) -------------------------------------
B = load_script("zeta-brain-install")
check("brain-install: a bounded wait for the lock", isinstance(B.LOCK_WAIT, (int, float))
      and 0 < B.LOCK_WAIT < 1800)
out = io.StringIO()
with mock.patch.object(B, "lock", side_effect=root_helper.Failed("busy")), \
        mock.patch.object(B.os, "geteuid", return_value=0), \
        mock.patch.object(B, "caller_folder", return_value=TMP), \
        mock.patch.object(B.pwd, "getpwnam", return_value=types.SimpleNamespace(pw_uid=1, pw_gid=1)), \
        mock.patch.object(B.store, "pinned", return_value=["m"]), \
        mock.patch.object(B, "install", side_effect=AssertionError("installed")), \
        contextlib.redirect_stdout(out):
    code = B.main(["m"])
last = json.loads(out.getvalue().splitlines()[-1])
check("brain-install: busy -> a clear error, no endless wait", code == 1 and last["error"] == "busy", last)

from intelligence import brain  # noqa: E402
for rc, want in ((126, "canceled"), (127, "admin")):
    with mock.patch.object(brain.subprocess, "run", return_value=subprocess.CompletedProcess([], rc, "", "")):
        check("brain: pkexec exit %d -> %s" % (rc, want), brain.install_with_helper(["m"])[0] == want)
with mock.patch.object(brain.subprocess, "run", side_effect=subprocess.TimeoutExpired("pkexec", 1800)):
    check("brain: nobody answered the password -> canceled (files kept for Resume)",
          brain.install_with_helper(["m"])[0] == "canceled")
with mock.patch.object(brain.subprocess, "run", return_value=subprocess.CompletedProcess(
        [], 1, '{"error": "busy", "detail": "x"}\n', "")):
    check("brain: helper busy -> busy", brain.install_with_helper(["m"])[0] == "busy")
generic = brain.failure_text("install")
check("brain: own words for a refused password and for busy",
      brain.failure_text("admin") not in (generic, brain.failure_text("canceled"))
      and brain.failure_text("busy") != generic)

# --- L4: apt's refusal to remove an essential or Protected package ------------------------------
GI_STUB = types.ModuleType("gi")
GI_STUB.require_version = lambda *a: None
repo = types.ModuleType("gi.repository")


class FakeError(Exception):
    def __init__(self, message, domain="pk-client-error-quark", code=0):
        super().__init__(message)
        self.message, self.domain, self.code = message, domain, code

    def matches(self, *_a):
        return False


repo.GLib = types.SimpleNamespace(Error=FakeError)
repo.Gio = mock.MagicMock()
with mock.patch.dict(sys.modules, {"gi": GI_STUB, "gi.repository": repo}):
    sys.modules.pop("system.software_update", None)
    from system import software_update as su  # noqa: E402
    kind, text = su.classify(FakeError("E: Essential packages were removed and -y was used without "
                                       "--allow-remove-essential."))
    generic_kind, generic_text = su.classify(FakeError("something else"))
    check("updates: an essential (Protected) removal in plain words",
          kind == su.CONFLICT and text != generic_text and "ZETA RAYS" in text, (kind, text))

# --- L9: the build's edition never in the packages ------------------------------------------
import zeta_files  # noqa: E402
check("packages: the build's edition file is left out", zeta_files.excluded("usr/share/zeta/edition"))
ignore = open(os.path.join(ROOT, ".gitignore")).read().split("\n")
staged = ("live-build/config/includes.chroot/usr/share/zeta/edition",
          "live-build/config/includes.chroot/usr/share/zeta/version",
          "live-build/config/includes.chroot/usr/share/zeta/colibri-runtime.tar.zst",
          "live-build/config/includes.chroot/usr/share/zeta/apt-release/")
check(".gitignore: the build's staged files", all(s in ignore for s in staged),
      [s for s in staged if s not in ignore])

print("\n%d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
