#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for safety (5.0): restore points (system/restore_points.py, the APT
hook, /usr/libexec/zeta-restore-point, the changes to zeta-snapshot), the
battery charge limit (system/battery_limit.py, /usr/libexec/zeta-battery-limit,
its unit and udev rule) and the fingerprint (system/fingerprint.py, the PAM
profile, /usr/libexec/zeta-fingerprint, the hyprlock block), plus the voice
commands of agent/cap_safety.py.

Nothing of this computer is touched: HOME is a temporary folder, sysfs is a
fake tree, every root-only path is redirected, and commands are recorded
instead of run. What needs a real laptop, a reader or Timeshift is in the
task report (.cache/v50/reports/safety.md). The Italian sentences are in
tools/tests/data/safety.json.

    python3 tools/tests/test_safety.py
"""
import contextlib
import datetime
import importlib.machinery
import importlib.util
import io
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
TMP = os.path.realpath(tempfile.mkdtemp(prefix="zeta-safety-test-"))
os.environ["HOME"] = TMP
os.environ["XDG_DATA_HOME"] = os.path.join(TMP, ".local", "share")
os.environ.pop("XDG_CONFIG_HOME", None)
for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES"):
    os.environ.pop(name, None)
os.environ["LANG"] = "C"

from system import battery_limit as B  # noqa: E402
from system import fingerprint as F  # noqa: E402
from system import restore_points as R  # noqa: E402
from system import snapshots  # noqa: E402
from intelligence.agent import capabilities as C  # noqa: E402
from intelligence.agent import cap_safety as S  # noqa: E402
from intelligence.agent import cap_undo  # noqa: E402
from intelligence.agent.understanding import understanding  # noqa: E402

DATA = json.load(open(os.path.join(HERE, "data", "safety.json"), encoding="utf-8"))
passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
    else:
        failed += 1
        print("FAIL", name, detail)


def load_script(name):
    """A /usr/libexec Python helper as a module (its main() is not run)."""
    path = os.path.join(LIBEXEC, name)
    loader = importlib.machinery.SourceFileLoader("helper_" + name.replace("-", "_"), path)
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


def run_main(fn, argv):
    """(exit code, last JSON line or None, stdout) of a helper's main()."""
    out = io.StringIO()
    code = 0
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
        try:
            r = fn(argv)
            code = r if isinstance(r, int) else 0
        except SystemExit as e:
            code = e.code if isinstance(e.code, int) else 1
    text = out.getvalue().strip()
    try:
        data = json.loads(text.splitlines()[-1]) if text else None
    except ValueError:
        data = None
    return code, data, text


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


# ================================================================ restore points: rules
def test_decide():
    now = 1_000_000.0
    GB = R.GB
    # later restore points: 10% and 5 GB free
    L = dict(free_bytes=50 * GB, previous=True)
    ok = R.decide(now, None, 0.5, None, None, **L)
    check("decide: desktop, room", ok == (True, R.OK), ok)
    check("decide: off", R.decide(now, None, 0.5, None, None, is_enabled=False, **L) == (False, R.OFF))
    check("decide: live", R.decide(now, None, 0.5, None, None, live=True, **L) == (False, R.LIVE))
    check("decide: chroot", R.decide(now, None, 0.5, None, None, chroot=True, **L) == (False, R.CHROOT))
    check("decide: no timeshift",
          R.decide(now, None, 0.5, None, None, timeshift=False, **L) == (False, R.NO_TIMESHIFT))
    check("decide: 6 h interval, 1 s short",
          R.decide(now, now - 6 * 3600 + 1, 0.5, True, 90, **L) == (False, R.RECENT))
    check("decide: 6 h interval, exactly",
          R.decide(now, now - 6 * 3600, 0.5, True, 90, **L) == (True, R.OK))
    check("decide: 5 minutes ago", R.decide(now, now - 300, 0.5, True, 90, **L)[1] == R.RECENT)
    check("decide: disk 9.9% free", R.decide(now, None, 0.099, True, 90, **L) == (False, R.DISK))
    check("decide: disk 10% free", R.decide(now, None, 0.10, True, 90, **L) == (True, R.OK))
    check("decide: 10%+ but 4.9 GB free", R.decide(now, None, 0.3, True, 90, free_bytes=int(4.9 * GB),
                                                   previous=True) == (False, R.DISK))
    check("decide: exactly 5 GB free", R.decide(now, None, 0.3, True, 90, free_bytes=5 * GB,
                                                previous=True) == (True, R.OK))
    check("decide: free bytes unknown -> skip",
          R.decide(now, None, 0.5, None, None, previous=True) == (False, R.DISK_UNKNOWN))
    check("decide: fraction unknown -> skip",
          R.decide(now, None, None, None, None, **L) == (False, R.DISK_UNKNOWN))
    # the first restore point: free >= 1.2 x the estimated copy
    F = dict(previous=False, first_size=10 * GB)
    check("decide: first, 12 GB free for 10 GB", R.decide(now, None, 0.5, True, 90, free_bytes=12 * GB,
                                                          **F) == (True, R.OK))
    check("decide: first, 11.9 GB free for 10 GB",
          R.decide(now, None, 0.5, True, 90, free_bytes=int(11.9 * GB), **F) == (False, R.DISK_FIRST))
    check("decide: first, 10% rule not enough", R.decide(now, None, 0.9, True, 90, free_bytes=8 * GB,
                                                         **F) == (False, R.DISK_FIRST))
    check("decide: first, small disk with 3% free is fine when it fits",
          R.decide(now, None, 0.03, True, 90, free_bytes=13 * GB, **F) == (True, R.OK))
    check("decide: first, size unknown -> skip",
          R.decide(now, None, 0.5, True, 90, free_bytes=99 * GB, previous=False) == (False, R.DISK_UNKNOWN))
    check("decide: battery 29% unplugged", R.decide(now, None, 0.5, False, 29, **L) == (False, R.BATTERY))
    check("decide: battery 30% unplugged", R.decide(now, None, 0.5, False, 30, **L) == (True, R.OK))
    check("decide: battery 5% plugged in", R.decide(now, None, 0.5, True, 5, **L) == (True, R.OK))
    check("decide: unplugged, charge unknown", R.decide(now, None, 0.5, False, None, **L)[0])
    check("decide: constants as asked", (R.INTERVAL, R.KEEP, R.MIN_FREE, R.MIN_FREE_BYTES,
                                         R.FIRST_MARGIN, R.MIN_BATTERY)
          == (6 * 3600, 5, 0.10, 5 * GB, 1.2, 30))
    # the order of the reasons: the cheap facts first, the disk before the battery
    check("decide: recent wins over disk", R.decide(now, now - 10, 0.01, False, 1, **L)[1] == R.RECENT)
    check("decide: disk before battery", R.decide(now, None, 0.01, False, 1, **L)[1] == R.DISK)


DPKG_STATUS_TEXT = """Package: bash
Status: install ok installed
Installed-Size: 7000
Version: 5.2

Package: old-thing
Status: deinstall ok config-files
Installed-Size: 999999

Package: held
Status: hold ok installed
Installed-Size: 1000

Package: half
Status: install ok half-configured
Installed-Size: 5
"""


def test_first_copy_estimate():
    check("dpkg: installed only", R.dpkg_bytes(DPKG_STATUS_TEXT) == 8000 * 1024)
    check("dpkg: empty", R.dpkg_bytes("") == 0)
    GB = R.GB
    check("first size: smaller of used and parts", R.first_size(40 * GB, 8 * GB, 4 * GB) == 12 * GB)
    check("first size: used is the upper bound", R.first_size(10 * GB, 8 * GB, 4 * GB) == 10 * GB)
    check("first size: no used", R.first_size(None, 8 * GB, None) == 8 * GB)
    check("first size: nothing", R.first_size(None, 0, None) is None)
    status = os.path.join(TMP, "dpkg-status")
    write(status, DPKG_STATUS_TEXT)
    measured = []

    def fake_measure(trees=R.EXTRA_TREES, protected=(), timeout=120):
        measured.append(list(protected))
        return 3 * GB
    with mock.patch.object(R, "DPKG_STATUS", status), mock.patch.object(R, "measure_extra", fake_measure):
        size, st = R.estimate_first({}, 1000.0, 100 * GB)
        check("estimate: user side never measures", measured == [] and size == 8000 * 1024
              and "extra_bytes" not in st, (size, st))
        size, st = R.estimate_first({}, 1000.0, 100 * GB, measure=True, protected=["/srv/nas"])
        check("estimate: root measures the extra trees", measured == [["/srv/nas"]]
              and size == 8000 * 1024 + 3 * GB and st["extra_bytes"] == 3 * GB, (size, st))
        size2, st2 = R.estimate_first(st, 1000.0 + 3600, 100 * GB, measure=True)
        check("estimate: at most once a day", len(measured) == 1 and size2 == size)
        R.estimate_first(st, 1000.0 + 25 * 3600, 100 * GB, measure=True)
        check("estimate: again after a day", len(measured) == 2)
        size, _st = R.estimate_first(st, 1000.0, 2 * GB)
        check("estimate: never above the used bytes", size == 2 * GB)
    # measure_extra: protected trees are never sized
    calls = []
    trees = [os.path.join(TMP, "opt"), os.path.join(TMP, "nas")]
    for t in trees:
        os.makedirs(t, exist_ok=True)
    with mock.patch("subprocess.run", lambda argv, **kw: (calls.append(argv),
                                                          types.SimpleNamespace(stdout="1000\t" + argv[-1]))[1]):
        total = R.measure_extra(trees, protected=[os.path.join(TMP, "nas")])
    check("measure: du on one filesystem, protected skipped",
          total == 1000 and calls == [["du", "-sxb", trees[0]]], calls)


def fake_supply(root, items):
    """items: name -> dict of sysfs files."""
    shutil.rmtree(root, ignore_errors=True)
    for name, files in items.items():
        for f, v in files.items():
            write(os.path.join(root, name, f), str(v) + "\n")


def test_power_state():
    root = os.path.join(TMP, "ps")
    fake_supply(root, {})
    check("power: desktop", R.power_state(root) == (None, None))
    fake_supply(root, {"AC": {"type": "Mains", "online": 0},
                       "BAT0": {"type": "Battery", "capacity": 25, "status": "Discharging"}})
    check("power: laptop on battery 25%", R.power_state(root) == (False, 25), R.power_state(root))
    fake_supply(root, {"AC": {"type": "Mains", "online": 1},
                       "BAT0": {"type": "Battery", "capacity": 12, "status": "Charging"}})
    check("power: plugged in", R.power_state(root) == (True, 12))
    fake_supply(root, {"ucsi-source-psy-USBC000:001": {"type": "USB", "online": 1},
                       "BAT1": {"type": "Battery", "capacity": 50, "status": "Not charging"}})
    check("power: USB-C charger", R.power_state(root) == (True, 50))
    fake_supply(root, {"BAT0": {"type": "Battery", "capacity": 40, "status": "Discharging"},
                       "BAT1": {"type": "Battery", "capacity": 20, "status": "Discharging"}})
    check("power: two batteries averaged", R.power_state(root) == (False, 30))
    fake_supply(root, {"hidpp_battery_0": {"type": "Battery", "scope": "Device", "capacity": 5,
                                           "status": "Discharging"}})
    check("power: a mouse battery is not the computer's", R.power_state(root) == (None, None))
    fake_supply(root, {"BAT0": {"type": "Battery", "capacity": 80, "status": "Full"}})
    check("power: full without a Mains entry = on AC", R.power_state(root) == (True, 80))


def snap(name, auto=False, manual=False):
    return {"name": name, "time": datetime.datetime.strptime(name, "%Y-%m-%d_%H-%M-%S"),
            "comment": "", "auto": auto, "manual": manual}


def test_listing_rules():
    listing = [snap("2026-12-0%d_10-00-00" % d, auto=True) for d in range(1, 8)]
    listing.append(snap("2026-12-01_09-00-00", manual=True))
    last = R.last_time(listing)
    check("last: newest snapshot", last == snap("2026-12-07_10-00-00")["time"].timestamp())
    check("last: newer attempt wins", R.last_time(listing, {"last_attempt": last + 50}) == last + 50)
    check("last: nothing", R.last_time([], {}) is None)
    now = datetime.datetime(2026, 12, 8, 15, 0)
    y = R.for_day(listing, 1, now)
    check("for_day: yesterday", y and y["name"] == "2026-12-07_10-00-00", y)
    y = R.for_day(listing, 0, now)
    check("for_day: today -> the newest before", y and y["name"] == "2026-12-07_10-00-00")
    y = R.for_day(listing, 5, now)
    check("for_day: 5 days ago", y and y["name"] == "2026-12-03_10-00-00")
    check("for_day: older than all", R.for_day(listing, 30, now) is None)
    gap = [snap("2026-12-01_10-00-00"), snap("2026-12-05_08-00-00")]
    y = R.for_day(gap, 4, now)          # 4 Dec: none that day -> the newest before
    check("for_day: a day without one", y and y["name"] == "2026-12-01_10-00-00")


def test_conf_and_state():
    on, off = {"enabled": True, "origin": ""}, {"enabled": False, "origin": ""}
    check("conf: default on", R.parse_conf("") == on)
    check("conf: off", R.parse_conf("enabled=0\n") == off)
    check("conf: comments", R.parse_conf("# enabled=0\nenabled = yes # x") == on)
    check("conf: round trip off", R.parse_conf(R.conf_text(False)) == off)
    check("conf: round trip on", R.parse_conf(R.conf_text(True)) == on)
    check("conf: origin upgrade", R.parse_conf(R.conf_text(False, "upgrade"))
          == {"enabled": False, "origin": "upgrade"})
    check("conf: unknown origin ignored", R.parse_conf("origin=elsewhere")["origin"] == "")
    check("conf: missing file = on", R.enabled(os.path.join(TMP, "nope.conf")))
    p = os.path.join(TMP, "state", "rp.json")
    R.write_state({"last_attempt": 5.0}, p)
    check("state: round trip", R.read_state(p) == {"last_attempt": 5.0})
    write(p, "{broken")
    check("state: broken = empty", R.read_state(p) == {})
    check("chroot: answers a bool", isinstance(R.in_chroot(), bool))


def test_excludes():
    cfg, changed = R.merge_excludes({"exclude": ["/root/**"], "btrfs_mode": "false"},
                                    ["/srv/share/media", "/srv/share/media/", "relative",
                                     "/", "/x/*", "/data/a\nb"])
    check("excludes: added once", cfg["exclude"] == ["/root/**", "/srv/share/media/***"],
          cfg["exclude"])
    check("excludes: changed", changed)
    check("excludes: other keys kept", cfg["btrfs_mode"] == "false")
    cfg2, changed2 = R.merge_excludes(cfg, ["/srv/share/media"])
    check("excludes: idempotent", not changed2 and cfg2["exclude"] == cfg["exclude"])
    cfg3, _c = R.merge_excludes({}, [])
    check("excludes: empty config", cfg3 == {"exclude": []})


def chosen_name():
    """The name of the restore point the page would highlight (read once)."""
    return (R.take_choice() or {}).get("name")


def test_choice():
    R.write_choice("2026-12-07_10-00-00", now=1000.0)
    p = os.path.join(TMP, ".cache", "zeta", "restore-choice.json")
    check("choice: private file", oct(os.stat(p).st_mode & 0o777) == "0o600")
    check("choice: stale refused", R.take_choice(now=1000.0 + R.CHOICE_MAX_AGE + 1) is None)
    check("choice: read once (removed)", not os.path.exists(p))
    R.write_choice("2026-12-07_10-00-00", now=1000.0)
    check("choice: fresh", R.take_choice(now=1010.0) == {"name": "2026-12-07_10-00-00", "ask": False})
    R.write_choice("2026-12-07_10-00-00", now=1000.0, ask=True)
    check("choice: asks at once (the notification after a broken update)",
          R.take_choice(now=1010.0) == {"name": "2026-12-07_10-00-00", "ask": True})
    check("choice: gone after reading", R.take_choice(now=1010.0) is None)


# ================================================================ the APT hook and the helpers
def test_apt_hook():
    text = read(os.path.join(CHROOT, "etc", "apt", "apt.conf.d", "80zeta-restore-point"))
    code = [line for line in text.splitlines() if not line.startswith("//")]
    joined = "\n".join(code)
    check("hook: DPkg::Pre-Invoke", joined.strip().startswith("DPkg::Pre-Invoke {"), joined)
    m = re.search(r'\{\s*"(.*)";\s*\};\s*$', joined, re.S)
    check("hook: one quoted command", m is not None)
    cmd = m.group(1) if m else ""
    check("hook: never fails", "|| true" in cmd and cmd.count('"') == 0)
    check("hook: helper missing is fine", "[ -x /usr/libexec/zeta-restore-point ]" in cmd)
    check("hook: no input", "</dev/null" in cmd)
    # the command as apt runs it, with a missing helper: exit 0
    r = subprocess.run(["sh", "-c", cmd.replace("/usr/libexec/zeta-restore-point",
                                                os.path.join(TMP, "missing-helper"))])
    check("hook: sh exit 0 without the helper", r.returncode == 0)
    failing = os.path.join(TMP, "failing-helper")
    write(failing, "#!/bin/sh\nexit 7\n")
    os.chmod(failing, 0o755)
    r = subprocess.run(["sh", "-c", cmd.replace("/usr/libexec/zeta-restore-point", failing)])
    check("hook: sh exit 0 when the helper fails", r.returncode == 0)
    check("hook: helper is executable",
          os.access(os.path.join(LIBEXEC, "zeta-restore-point"), os.X_OK))


def test_restore_point_helper():
    H = load_script("zeta-restore-point")
    state = os.path.join(TMP, "var", "restore-point.json")
    calls = []

    def fake_run(argv, **kw):
        calls.append(list(argv))
        return types.SimpleNamespace(returncode=0, stdout='{"created": "before-update"}\n',
                                     stderr="")
    logged = []
    with mock.patch.object(R, "STATE", state), \
            mock.patch.object(snapshots, "listing", lambda: []), \
            mock.patch.object(snapshots, "is_live", lambda: False), \
            mock.patch.object(R, "in_chroot", lambda: False), \
            mock.patch.object(R, "power_state", lambda root=None: (True, 90)), \
            mock.patch.object(R, "disk_facts", lambda path="/": (0.5, 100 * R.GB, 20 * R.GB)), \
            mock.patch.object(R, "estimate_first", lambda st, now, used, measure=False, protected=():
                              (10 * R.GB, dict(st, extra_bytes=1))), \
            mock.patch.object(R, "enabled", lambda path=None: True), \
            mock.patch.object(H.os, "access", lambda p, m: True), \
            mock.patch.object(H.os, "geteuid", lambda: 0), \
            mock.patch.object(H, "log", logged.append), \
            mock.patch.object(H.subprocess, "run", fake_run):
        code, _d, out = run_main(H.main, ["apt"])
        check("helper apt: exit 0", code == 0)
        check("helper apt: zeta-snapshot create before-update",
              calls == [[H.SNAPSHOT_HELPER, "create", "before-update"]], calls)
        check("helper apt: says why apt waits", "restore point" in out.lower(), out)
        st = R.read_state(state)
        check("helper apt: attempt and success noted", "last_attempt" in st and "last_ok" in st, st)
        calls.clear()
        code, _d, _o = run_main(H.main, ["apt"])
        check("helper apt: not again within 6 h", code == 0 and calls == [], calls)
        check("helper apt: the reason is logged", any("recent" in m for m in logged), logged)
        # a failing Timeshift: apt still goes on
        os.remove(state)

        def failing(argv, **kw):
            calls.append(list(argv))
            return types.SimpleNamespace(returncode=1, stdout='{"error": "no"}\n', stderr="")
        with mock.patch.object(H.subprocess, "run", failing):
            code, _d, _o = run_main(H.main, ["apt"])
        check("helper apt: failure -> exit 0", code == 0 and len(calls) == 1)
        check("helper apt: failure logged", any("failed" in m for m in logged))
        # an exception anywhere: exit 0
        with mock.patch.object(H, "apt_mode", lambda: 1 / 0):
            code, _d, _o = run_main(H.main, ["apt"])
        check("helper apt: an error never stops apt", code == 0)
        # low battery: no snapshot
        os.remove(state)
        calls.clear()
        with mock.patch.object(R, "power_state", lambda root=None: (False, 12)):
            code, _d, _o = run_main(H.main, ["apt"])
        check("helper apt: low battery skipped", code == 0 and calls == [])
        # the first copy does not fit: skipped, the reason and sizes logged,
        # the measured trees kept for a day
        calls.clear()
        del logged[:]
        with mock.patch.object(R, "disk_facts", lambda path="/": (0.6, 11 * R.GB, 30 * R.GB)):
            code, _d, _o = run_main(H.main, ["apt"])
        check("helper apt: first copy too big skipped", code == 0 and calls == [])
        check("helper apt: disk-first logged with sizes",
              any("disk-first" in m and "11.0 GB" in m and "10.0 GB" in m for m in logged), logged)
        check("helper apt: estimate kept", R.read_state(state).get("extra_bytes") == 1)
        # a later restore point with 10% but under 5 GB: skipped
        calls.clear()
        with mock.patch.object(snapshots, "listing", lambda: [snap("2020-01-01_10-00-00")]), \
                mock.patch.object(R, "disk_facts", lambda path="/": (0.2, 4 * R.GB, 30 * R.GB)):
            code, _d, _o = run_main(H.main, ["apt"])
        check("helper apt: later, under 5 GB skipped", code == 0 and calls == []
              and any("disk (" in m for m in logged), logged)
        # unreadable disk: skipped, exit 0
        with mock.patch.object(R, "disk_facts", lambda path="/": (None, None, None)):
            code, _d, _o = run_main(H.main, ["apt"])
        check("helper apt: unknown disk skipped", code == 0 and calls == [])
    with mock.patch.object(H.os, "geteuid", lambda: 1000):
        calls.clear()
        with mock.patch.object(H.subprocess, "run", fake_run):
            code, _d, _o = run_main(H.main, ["apt"])
        check("helper apt: as a user does nothing", code == 0 and calls == [])
        code, _d, _o = run_main(H.main, ["now", "extra"])
        check("helper: strict argv", code == 2)
        code, _d, _o = run_main(H.main, ["create"])
        check("helper: unknown command", code == 2)
        notified = []
        with mock.patch.object(snapshots, "create", lambda kind: (kind == "manual", "x")), \
                mock.patch.object(H.subprocess, "run", lambda argv, **kw: notified.append(argv)):
            code, _d, _o = run_main(H.main, ["now"])
        check("helper now: notifies", code == 0 and notified and notified[0][0] == "notify-send",
              notified)
        check("helper now: says where to find it", "Settings" in notified[0][-1])
    with mock.patch.object(H.os, "geteuid", lambda: 0):
        code, _d, _o = run_main(H.main, ["now"])
        check("helper now: refused as root", code == 2)


def test_zeta_snapshot():
    Z = load_script("zeta-snapshot")
    check("snapshot: keeps five automatic", Z.KEEP_AUTOMATIC == 5)
    conf = os.path.join(TMP, "etc", "zeta", "restore-points.conf")
    with mock.patch.object(Z.os, "geteuid", lambda: 0), mock.patch.object(R, "CONF", conf):
        code, data, _o = run_main(Z.main, ["auto", "off"])
        check("snapshot auto off", code == 0 and data == {"auto": False}, (code, data))
        check("snapshot auto off: file", R.enabled(conf) is False)
        code, data, _o = run_main(Z.main, ["auto", "on"])
        check("snapshot auto on", code == 0 and R.enabled(conf) is True)
        for bad in (["auto"], ["auto", "maybe"], ["auto", "on", "x"], ["create", "other"],
                    ["restore"], ["restore", "../etc"], ["restore", "2026-12-07_10-00-00", "x"], []):
            code, _d, _o = run_main(Z.main, bad)
            check("snapshot: refuses %s" % bad, code == 2)
    with mock.patch.object(Z.os, "geteuid", lambda: 1000):
        code, _d, _o = run_main(Z.main, ["auto", "on"])
        check("snapshot: needs root", code == 2)
    # protected folders excluded before a snapshot
    prot = os.path.join(TMP, "etc", "zeta", "protected-paths")
    write(prot, "/srv/share/media\n\n# comment\n")
    ts_conf = os.path.join(TMP, "etc", "timeshift", "timeshift.json")
    ts_default = os.path.join(TMP, "etc", "timeshift", "default.json")
    write(ts_default, json.dumps({"backup_device_uuid": "", "exclude": [], "exclude-apps": []}))
    no_mounts = os.path.join(TMP, "mountinfo-none")
    write(no_mounts, "")
    no_snaps = os.path.join(TMP, "no-snapshots")
    prot_d = os.path.join(TMP, "etc", "zeta", "protected-paths-data")
    write(prot_d, "/data/share/media\n\n# comment\n")
    with mock.patch.object(Z, "PROTECTED_LIST", prot_d), mock.patch.object(Z, "TIMESHIFT_CONF", ts_conf), \
            mock.patch.object(Z, "TIMESHIFT_DEFAULT", ts_default), mock.patch.object(Z, "MOUNTINFO", no_mounts), \
            mock.patch.object(Z, "SNAPSHOT_DIR", no_snaps):
        Z.exclude_protected()
        cfg = json.load(open(ts_conf))
        check("snapshot: protected folder excluded", "/data/share/media/***" in cfg["exclude"], cfg)
        check("snapshot: shares' usual places always excluded (review I6)",
              all(p + "/***" in cfg["exclude"] for p in ("/srv", "/mnt", "/media", "/run/media")), cfg)
        check("snapshot: default keys kept", "exclude-apps" in cfg and "backup_device_uuid" in cfg)
        before = read(ts_conf)
        Z.exclude_protected()
        check("snapshot: excludes idempotent", read(ts_conf) == before)
    os.remove(ts_conf)
    with mock.patch.object(Z, "PROTECTED_LIST", prot), mock.patch.object(Z, "TIMESHIFT_CONF", ts_conf), \
            mock.patch.object(Z, "TIMESHIFT_DEFAULT", ts_default), mock.patch.object(Z, "MOUNTINFO", no_mounts), \
            mock.patch.object(Z, "SNAPSHOT_DIR", no_snaps):
        Z.exclude_protected()
        cfg = json.load(open(ts_conf))
        check("snapshot: a protected folder under /srv is covered by /srv",
              "/srv/***" in cfg["exclude"] and "/srv/share/media/***" not in cfg["exclude"], cfg)
    untouched = os.path.join(TMP, "untouched.json")
    with mock.patch.object(Z, "PROTECTED_LIST", os.path.join(TMP, "none")), \
            mock.patch.object(Z, "TIMESHIFT_CONF", untouched), mock.patch.object(Z, "TIMESHIFT_DEFAULT", ts_default), \
            mock.patch.object(Z, "MOUNTINFO", no_mounts), mock.patch.object(Z, "SNAPSHOT_DIR", no_snaps):
        Z.exclude_protected()
        cfg = json.load(open(untouched))
        check("snapshot: no protected list -> the shares' places are still excluded",
              "/srv/***" in cfg["exclude"] and "/mnt/***" in cfg["exclude"], cfg)
    test_snapshot_mounts(Z)
    # prune: only the automatic beyond five
    deleted = []
    names = [("2026-12-0%d_10-00-00" % d, Z.COMMENTS["before-update"]) for d in range(1, 8)]
    names.append(("2026-11-30_10-00-00", Z.COMMENTS["manual"]))
    with mock.patch.object(Z, "snapshots", lambda: sorted(names)), \
            mock.patch.object(Z, "device_args", lambda: []), \
            mock.patch.object(Z.subprocess, "run", lambda argv, **kw: deleted.append(argv[3])):
        Z.prune()
    check("snapshot: prune oldest two automatic", deleted == ["2026-12-01_10-00-00", "2026-12-02_10-00-00"],
          deleted)
    # room for the first copy: the cheap estimate x 1.2, no du over the system
    with mock.patch.object(Z, "snapshots", lambda: []), \
            mock.patch.object(R, "read_state", lambda path=None: {}), \
            mock.patch.object(R, "write_state", lambda d, path=None: None), \
            mock.patch.object(R, "estimate_first", lambda st, now, used, measure=False, protected=():
                              (10 * R.GB, st)), \
            mock.patch.object(Z.subprocess, "run", lambda *a, **k: 1 / 0):
        check("snapshot: first needs 1.2 x estimate", Z.needed_bytes() == int(12 * R.GB))
    with mock.patch.object(Z, "snapshots", lambda: [("x", "")]):
        check("snapshot: later needs 2 GB", Z.needed_bytes() == 2 * R.GB)
    check("snapshot: no du over system folders", "SYSTEM_DIRS" not in read(os.path.join(LIBEXEC,
                                                                                      "zeta-snapshot")))
    pol = xml.dom.minidom.parse(os.path.join(CHROOT, "usr", "share", "polkit-1", "actions",
                                             "org.zetarays.snapshot.policy"))
    path = [a for a in pol.getElementsByTagName("annotate")][0].firstChild.data
    check("snapshot: polkit path", path == "/usr/libexec/zeta-snapshot")


MOUNTINFO_SAMPLE = """\
22 1 8:2 / / rw,relatime shared:1 - ext4 /dev/sda2 rw
23 22 8:1 / /boot/efi rw,relatime shared:2 - vfat /dev/sda1 rw
24 22 8:3 / /home rw,relatime shared:3 - ext4 /dev/sda3 rw
25 22 0:5 / /proc rw,nosuid shared:4 - proc proc rw
26 22 0:25 / /run rw,nosuid shared:5 - tmpfs tmpfs rw
27 26 0:44 / /run/user/1000 rw,nosuid shared:6 - tmpfs tmpfs rw
28 22 0:55 / /srv/share rw,relatime shared:7 - nfs4 nas.local:/export rw
29 22 0:56 / /data/My\\040Share rw,relatime shared:8 - cifs //nas.local/share rw
30 22 0:57 / /opt/remote rw,relatime shared:9 - fuse.sshfs user@host: rw
31 22 0:58 / /mnt/auto rw,relatime shared:10 - autofs systemd-1 rw
32 26 8:17 / /run/media/u/USB rw,relatime shared:11 - vfat /dev/sdb1 rw
33 22 8:2 /var/www /srv/www rw,relatime shared:1 - ext4 /dev/sda2 rw
34 22 0:59 / /var/lib/docker/overlay2/abc/merged rw,relatime - overlay overlay rw
35 22 0:60 / /backup/odd[1] rw,relatime - nfs nas.local:/b rw
36 22 8:2 / /var/tmp rw,relatime shared:1 - ext4 /dev/sda2 rw
37 22 8:4 / /var rw,relatime shared:12 - ext4 /dev/sda4 rw
38 22 0:62 / /opt rw,relatime shared:13 - nfs4 nas.local:/opt rw
"""


def test_snapshot_mounts(Z):
    mounts = Z.parse_mountinfo(MOUNTINFO_SAMPLE)
    check("mounts: parsed with escapes", ("/data/My Share", "cifs", "0:56") in mounts and len(mounts) == 17, mounts)
    ex = Z.mount_excludes(mounts)
    check("mounts: shares, automounts, FUSE and other disks excluded",
          ex == ["/home", "/srv/share", "/data/My Share", "/opt/remote", "/mnt/auto",
                 "/var/lib/docker/overlay2/abc/merged", "/backup/odd[1]", "/opt"], ex)
    check("mounts: a separate /var partition is still copied (dpkg's database)", "/var" not in ex, ex)
    check("mounts: the system's own disk, /boot and the kernel's trees kept",
          not any(p in ex for p in ("/", "/boot/efi", "/proc", "/run", "/run/user/1000", "/var/tmp", "/srv/www")))
    check("mounts: an odd name excludes the folder above it", R.safe_entry("/backup/odd[1]") == "/backup"
          and R.safe_entry("/data/a*b/c") == "/data" and R.safe_entry("/x\ny") is None
          and R.safe_entry("/data/My Share") == "/data/My Share")
    paths = Z.excluded_paths(["/srv/share/media", "relative", "/"], ex)
    check("mounts: one list, nothing twice, /srv covers what is under it",
          paths[:4] == ["/srv", "/mnt", "/media", "/run/media"] and "/srv/share" not in paths
          and "/srv/share/media" not in paths and "/backup" in paths and "/data/My Share" in paths
          and len(paths) == len(set(paths)), paths)
    try:
        Z.excluded_paths(["/[odd]"], [])
        check("mounts: a share that cannot be named refuses the snapshot", False)
    except ValueError:
        check("mounts: a share that cannot be named refuses the snapshot", True)
    # the whole helper: Timeshift's file and the lists of the snapshots already made
    mi = os.path.join(TMP, "mountinfo")
    write(mi, MOUNTINFO_SAMPLE)
    snapdir = os.path.join(TMP, "timeshift", "snapshots")
    old_list = os.path.join(snapdir, "2026-12-01_10-00-00", "exclude.list")
    write(old_list, "/root/**\n/home/**\n")
    write(os.path.join(snapdir, "2026-12-01_10-00-00", "info.json"), json.dumps({"comments": "x"}))
    ts_conf = os.path.join(TMP, "mounts", "timeshift.json")
    with mock.patch.object(Z, "PROTECTED_LIST", os.path.join(TMP, "none")), \
            mock.patch.object(Z, "TIMESHIFT_CONF", ts_conf), \
            mock.patch.object(Z, "TIMESHIFT_DEFAULT", os.path.join(TMP, "none.json")), \
            mock.patch.object(Z, "MOUNTINFO", mi), mock.patch.object(Z, "SNAPSHOT_DIR", snapdir):
        Z.exclude_protected()
        cfg = json.load(open(ts_conf))
        check("helper: the NFS share, the cifs share and the automount are excluded",
              all(p in cfg["exclude"] for p in ("/srv/***", "/data/My Share/***", "/mnt/***", "/opt/***",
                                                "/backup/***")) and "/var/***" not in cfg["exclude"], cfg["exclude"])
        lines = read(old_list).splitlines()
        check("helper: an older snapshot cannot restore over them",
              lines[:2] == ["/root/**", "/home/**"] and "/srv/***" in lines and "/data/My Share/***" in lines
              and "/run/media/***" in lines, lines)
        before = read(old_list)
        Z.exclude_protected()
        check("helper: older snapshot list idempotent", read(old_list) == before)
    write(mi, "22 1 8:2 / / rw - ext4 /dev/sda2 rw\n40 22 0:61 / /[x] rw - nfs h:/x rw\n")
    with mock.patch.object(Z, "PROTECTED_LIST", os.path.join(TMP, "none")), \
            mock.patch.object(Z, "TIMESHIFT_CONF", ts_conf), mock.patch.object(Z, "MOUNTINFO", mi), \
            mock.patch.object(Z, "SNAPSHOT_DIR", snapdir), mock.patch.object(Z, "check_space", lambda: None), \
            mock.patch.object(Z, "TIMESHIFT", sys.executable), \
            mock.patch.object(Z.os.path, "exists", lambda p: False if p == "/run/live/medium" else os.path.lexists(p)), \
            mock.patch.object(Z.subprocess, "run", lambda *a, **k: 1 / 0):
        code, data, _o = run_main(lambda a: Z.create(a[0]), ["manual"])
        check("helper: a share it cannot exclude -> no snapshot at all", code == 1 and "error" in data, (code, data))


def test_snapshots_module():
    with mock.patch.object(R, "hook_installed", lambda: True), \
            mock.patch.object(snapshots, "before_update_enabled", lambda: True), \
            mock.patch.object(snapshots, "installed", lambda: True), \
            mock.patch.object(snapshots, "is_live", lambda: False):
        check("updater: no own snapshot when the hook does it", not snapshots.before_update_wanted())
        with mock.patch.object(R, "hook_installed", lambda: False):
            check("updater: own snapshot without the hook", snapshots.before_update_wanted())
    calls = []

    def fake_run(argv, **kw):
        calls.append(argv)
        return types.SimpleNamespace(returncode=126, stdout="", stderr="")
    with mock.patch.object(snapshots.os, "access", lambda p, m: True), \
            mock.patch.object(snapshots.subprocess, "run", fake_run):
        ok, message = snapshots.set_automatic(False)
    check("set_automatic: pkexec argv", calls and calls[0][0] == "pkexec"
          and calls[0][1] == snapshots.HELPER and calls[0][-2:] == ["auto", "off"], calls)
    check("set_automatic: closed password window", ok is False and message is None)


# ================================================================ battery limit
def fake_battery(root, end=100, start=None, name="BAT0"):
    shutil.rmtree(root, ignore_errors=True)
    files = {"type": "Battery", "capacity": 70, B.END: end}
    if start is not None:
        files[B.START] = start
    fake_supply(root, {name: files, "AC": {"type": "Mains", "online": 1}})


def test_battery_paths():
    root = os.path.join(TMP, "bat")
    fake_supply(root, {"BAT0": {"type": "Battery", "capacity": 70}})
    check("battery: no threshold -> unsupported", not B.supported(root) and B.current(root) is None)
    fake_supply(root, {})
    check("battery: desktop -> unsupported", not B.supported(root))
    fake_battery(root, 100, 0)
    check("battery: supported", B.supported(root) and B.current(root) == 100)
    check("battery: not limited", not B.is_limited(root))
    ok, errors = B.apply(80, root)
    check("battery: limit applied", ok and errors == [] and B.current(root) == 80, errors)
    check("battery: start 75", read(os.path.join(root, "BAT0", B.START)).strip() == "75")
    check("battery: limited", B.is_limited(root))
    ok, _e = B.apply(None, root)
    check("battery: off -> 100", ok and B.current(root) == 100)
    check("battery: off -> start 0", read(os.path.join(root, "BAT0", B.START)).strip() == "0")
    fake_battery(root, 100)                     # end threshold only (ASUS)
    ok, errors = B.apply(80, root)
    check("battery: end only", ok and B.current(root) == 80 and not os.path.exists(
        os.path.join(root, "BAT0", B.START)), errors)
    fake_battery(root, 100, 0, name="BAT1")
    check("battery: BAT1 found", B.batteries(root) == [os.path.join(root, "BAT1")])
    # a driver that refuses the value
    fake_battery(root, 100, 0)
    os.chmod(os.path.join(root, "BAT0", B.END), 0o444)
    ok, errors = B.apply(80, root)
    check("battery: refused write reported", not ok and errors and B.END in errors[0], errors)
    os.chmod(os.path.join(root, "BAT0", B.END), 0o644)


def test_battery_plan():
    d = "/x/BAT0"
    e, s = os.path.join(d, B.END), os.path.join(d, B.START)
    check("plan: limit from default", B.plan(d, 80, 0) == [(e, 80), (s, 75)])
    check("plan: start above the new end first", B.plan(d, 80, 90) == [(s, 75), (e, 80)])
    check("plan: off", B.plan(d, None, 75) == [(e, 100), (s, 0)])
    check("plan: end only", B.plan(d, 80, None, has_start=False) == [(e, 80)])
    check("targets", B.targets(80) == (80, 75) and B.targets(None) == (100, 0))
    check("conf: parse 80", B.parse_conf("limit=80\n") == {"limit": 80})
    check("conf: parse off", B.parse_conf("limit=off") == {"limit": None})
    check("conf: nonsense = off", B.parse_conf("limit=5\nlimit=abc") == {"limit": None})
    check("conf: round trip", B.parse_conf(B.conf_text(80)) == {"limit": 80}
          and B.parse_conf(B.conf_text(None)) == {"limit": None})


def test_battery_helper():
    H = load_script("zeta-battery-limit")
    root = os.path.join(TMP, "bat-helper")
    conf = os.path.join(TMP, "etc", "zeta", "battery.conf")
    fake_battery(root, 100, 0)
    with mock.patch.object(B, "SYSFS", root), mock.patch.object(B, "CONF", conf):
        with mock.patch.object(H.os, "geteuid", lambda: 1000):
            code, data, _o = run_main(H.main, ["status"])
            check("helper status as a user", code == 0 and data["supported"] and data["end"] == 100,
                  data)
            code, data, _o = run_main(H.main, ["set", "80"])
            check("helper set: needs root", code == 2 and B.current() == 100)
        with mock.patch.object(H.os, "geteuid", lambda: 0):
            code, data, _o = run_main(H.main, ["--lang=it", "set", "80"])
            check("helper set 80", code == 0 and data["limit"] == 80 and B.current() == 80, data)
            check("helper set 80: file", B.read_conf() == {"limit": 80})
            write(os.path.join(root, "BAT0", B.END), "100\n")    # the laptop forgot it at boot
            code, data, _o = run_main(H.main, ["apply"])
            check("helper apply", code == 0 and data["applied"] and B.current() == 80, data)
            code, data, _o = run_main(H.main, ["set", "off"])
            check("helper set off", code == 0 and B.current() == 100 and B.read_conf()["limit"] is None)
            code, data, _o = run_main(H.main, ["apply"])
            check("helper apply when off: nothing", code == 0 and data["applied"] is False)
            for bad in (["set", "60"], ["set", "100"], ["set", "80", "x"], ["set", "../x"],
                        ["apply", "now"], ["status", "x"], ["--lang=it"], []):
                code, _d, _o = run_main(H.main, bad)
                check("helper refuses %s" % bad, code == 2)
        shutil.rmtree(root)
        with mock.patch.object(H.os, "geteuid", lambda: 0):
            code, data, _o = run_main(H.main, ["set", "80"])
            check("helper set: unsupported refused", code == 1 and "error" in data)
    unit = read(os.path.join(CHROOT, "etc", "systemd", "system", "zeta-battery-limit.service"))
    check("unit: oneshot", "Type=oneshot" in unit and "ExecStart=/usr/libexec/zeta-battery-limit apply"
          in unit)
    check("unit: only once chosen", "ConditionPathExists=/etc/zeta/battery.conf" in unit)
    check("unit: no Install (started by udev)", "[Install]" not in unit)
    rule = read(os.path.join(CHROOT, "etc", "udev", "rules.d", "90-zeta-battery-limit.rules"))
    rule_line = [r for r in rule.splitlines() if r and not r.startswith("#")]
    check("udev: one rule", len(rule_line) == 1)
    check("udev: battery add -> unit", 'ENV{SYSTEMD_WANTS}+="zeta-battery-limit.service"' in rule_line[0]
          and 'KERNEL=="BAT*"' in rule_line[0] and 'ACTION=="add"' in rule_line[0])
    pol = xml.dom.minidom.parse(os.path.join(CHROOT, "usr", "share", "polkit-1", "actions",
                                             "org.zetarays.battery-limit.policy"))
    path = pol.getElementsByTagName("annotate")[0].firstChild.data
    check("battery polkit: exec path", path == B.HELPER)
    check("battery polkit: an administrator's password, as the other system settings (review)",
          [pol.getElementsByTagName(k)[0].firstChild.data for k in ("allow_any", "allow_inactive", "allow_active")]
          == ["auth_admin", "auth_admin", "auth_admin_keep"])
    check("battery helper: executable", os.access(os.path.join(LIBEXEC, "zeta-battery-limit"), os.X_OK))


# ================================================================ fingerprint
LIST_OUT = """found 1 devices
Device at /net/reactivated/Fprint/Device/0
Using device /net/reactivated/Fprint/Device/0
Fingerprints for user anna on Synaptics Sensors (press):
 - #0: right-index-finger
 - #1: left-thumb
"""
LIST_NONE = """found 1 devices
Device at /net/reactivated/Fprint/Device/0
Using device /net/reactivated/Fprint/Device/0
User anna has no fingers enrolled for Synaptics Sensors.
"""
COMMON_AUTH = """# here are the per-package modules (the "Primary" block)
auth	[success=ignore default=1]	pam_succeed_if.so quiet service in sudo:sudo-i:polkit-1
auth	[success=2 default=ignore]	pam_fprintd.so max-tries=1 timeout=10
auth	[success=1 default=ignore]	pam_unix.so nullok
auth	requisite			pam_deny.so
auth	required			pam_permit.so
"""


def test_fingerprint_parsers():
    check("devices: one", F.parse_devices('ao 1 "/net/reactivated/Fprint/Device/0"')
          == ["/net/reactivated/Fprint/Device/0"])
    check("devices: none", F.parse_devices("ao 0") == [] and F.parse_devices("") == [])
    check("list: two fingers", F.parse_list(LIST_OUT) == ["right-index-finger", "left-thumb"])
    check("list: none", F.parse_list(LIST_NONE) == [])
    check("enroll argv", F.enroll_argv("left-thumb") == ["stdbuf", "-oL", "fprintd-enroll", "-f",
                                                          "left-thumb"])
    for bad in ("left-toe", "", "-f", "right-index-finger; rm"):
        try:
            F.enroll_argv(bad)
            check("enroll argv refuses %r" % bad, False)
        except ValueError:
            check("enroll argv refuses %r" % bad, True)
    check("delete argv", F.delete_argv("anna", "left-thumb") == ["fprintd-delete", "anna", "-f",
                                                                  "left-thumb"])
    for user, finger in (("anna", "nose"), ("-x", "left-thumb"), ("a b", "left-thumb"), ("", "left-thumb")):
        try:
            F.delete_argv(user, finger)
            check("delete argv refuses %r" % ((user, finger),), False)
        except ValueError:
            check("delete argv refuses %r" % ((user, finger),), True)
    ev = [F.enroll_event(x)[0] for x in (
        "Enrolling right-index-finger finger.", "Enroll result: enroll-stage-passed",
        "Enroll result: enroll-retry-scan", "Enroll result: enroll-completed",
        "Enroll result: enroll-duplicate", "Enroll result: enroll-something-new",
        "failed to claim device: busy", "Using device /net/reactivated/Fprint/Device/0")]
    check("enroll events", ev == [None, "stage", "retry", "done", "failed", "failed", "failed", None], ev)
    check("finger names", all(F.finger_name(f) != f for f in F.FINGERS))
    check("admin state: on", F.admin_enabled(COMMON_AUTH))
    check("admin state: commented", not F.admin_enabled("#auth pam_fprintd.so\nauth pam_unix.so"))


def _profile():
    text = read(os.path.join(CHROOT, "usr", "share", "pam-configs", "zeta-fingerprint"))
    fields, key = {}, None
    for line in text.splitlines():
        if line[:1].isspace() and key:
            fields[key].append(line.strip())
        elif ":" in line:
            key, value = line.split(":", 1)
            fields[key] = [value.strip()] if value.strip() else []
    return text, fields


def _expand(lines, following):
    """What pam-auth-update writes for a Primary profile followed by
    `following` lines of other primary modules: «end» becomes the count of
    lines left in the block (its merge_one_line)."""
    out, count = [], len(lines) + following
    for line in lines:
        control, rest = line.split("]", 1)
        out.append(control.replace("end", str(count)) + "]" + rest)
        count -= 1
    return out


def _simulate(stack, service, finger, password):
    """Linux-PAM jumps on a tiny stack: True when the user gets in."""
    results = {"pam_succeed_if.so": None, "pam_fprintd.so": finger, "pam_unix.so": password,
               "pam_deny.so": False, "pam_permit.so": True}
    i, ok, asked = 0, None, []
    while i < len(stack):
        control, module, args = stack[i]
        if module == "pam_succeed_if.so":
            services = args.split(" in ", 1)[1].split(":")
            r = service in services
        else:
            r = results[module]
        asked.append(module)
        if control in ("requisite", "required"):
            if not r:
                return False, asked
            ok = True if ok is None else ok
            i += 1
            continue
        act = dict(part.split("=") for part in control.strip("[]").split())
        a = act.get("success" if r else "default", "ignore")
        if a == "ignore":
            i += 1
        elif a.isdigit():
            ok = True if r else ok
            i += 1 + int(a)
        else:
            i += 1
    return bool(ok), asked


def test_pam_profile():
    text, f = _profile()
    check("pam: off by default", f.get("Default") == ["no"])
    check("pam: before pam_unix (256)", int(f["Priority"][0]) > 256)
    check("pam: conflicts with Debian's", f.get("Conflicts") == ["fprintd"])
    check("pam: Primary", f.get("Auth-Type") == ["Primary"])
    check("pam: Auth = Auth-Initial", f["Auth"] == f["Auth-Initial"] and len(f["Auth"]) == 2)
    check("pam: only sudo and polkit", "service in sudo:sudo-i:polkit-1" in f["Auth"][0])
    check("pam: one try, 10 s", "max-tries=1 timeout=10" in f["Auth"][1])
    # pam-auth-update replaces every «end» in the line: nothing else may contain it
    check("pam: no stray 'end'", all(line.split("]", 1)[1].find("end") < 0 for line in f["Auth"]))
    check("pam: never the disk", not re.search(r"crypt|luks", text, re.I))
    lines = _expand(f["Auth"], 1) + _expand(["[success=end default=ignore]\tpam_unix.so nullok"], 0)
    stack = []
    for line in lines + ["requisite\tpam_deny.so", "required\tpam_permit.so"]:
        control, rest = (line.split("]", 1)[0] + "]", line.split("]", 1)[1]) if line.startswith("[") \
            else line.split("\t", 1)
        parts = rest.split()
        stack.append((control.strip(), parts[0], " ".join(parts[1:])))
    check("pam: expanded like common-auth", "\n".join(
        "%s %s" % (c, m) for c, m, _a in stack[:3]) ==
        "[success=ignore default=1] pam_succeed_if.so\n[success=2 default=ignore] pam_fprintd.so\n"
        "[success=1 default=ignore] pam_unix.so", stack)
    for service in ("sudo", "sudo-i", "polkit-1"):
        ok, asked = _simulate(stack, service, True, False)
        check("pam %s: finger alone" % service, ok and "pam_unix.so" not in asked, asked)
        ok, asked = _simulate(stack, service, False, True)
        check("pam %s: password after the finger" % service, ok and "pam_unix.so" in asked)
        ok, _a = _simulate(stack, service, False, False)
        check("pam %s: neither -> refused" % service, not ok)
    for service in ("sddm", "login", "hyprlock", "su", "sshd", "cron"):
        ok, asked = _simulate(stack, service, True, False)
        check("pam %s: finger never asked" % service, not ok and "pam_fprintd.so" not in asked, asked)
        ok, _a = _simulate(stack, service, False, True)
        check("pam %s: password works" % service, ok)


def test_fingerprint_helper():
    helper = os.path.join(LIBEXEC, "zeta-fingerprint")
    check("fp helper: executable", os.access(helper, os.X_OK))
    check("fp helper: sh -n", subprocess.run(["sh", "-n", helper]).returncode == 0)
    for argv, want in ((["admin", "maybe"], 2), (["admin"], 2), (["--lang=it", "admin", "x"], 2),
                       (["status"], 2), (["admin", "on", "x"], 2), ([], 2)):
        r = subprocess.run(["sh", helper] + argv, capture_output=True, text=True)
        check("fp helper refuses %s" % argv, r.returncode == want, (r.returncode, r.stderr))
    if os.geteuid() != 0:
        r = subprocess.run(["sh", helper, "--lang=it", "admin", "on"], capture_output=True, text=True)
        check("fp helper: needs root", r.returncode == 1 and "root" in r.stderr)
    text = read(helper)
    check("fp helper: never --force", "--force" not in text.replace("never --force", ""))
    check("fp helper: only its own profile", text.count("pam-auth-update") >= 1
          and "zeta-fingerprint </dev/null" in text)
    code = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
    check("fp helper: no disk encryption", not re.search(r"crypt|luks|initramfs", code, re.I))
    pol = xml.dom.minidom.parse(os.path.join(CHROOT, "usr", "share", "polkit-1", "actions",
                                             "org.zetarays.fingerprint.policy"))
    check("fp polkit: exec path", pol.getElementsByTagName("annotate")[0].firstChild.data == F.HELPER)
    active = pol.getElementsByTagName("allow_active")[0].firstChild.data
    check("fp polkit: admin password every time", active == "auth_admin")


# the keys hyprlock 0.9.6 (trixie-backports) registers, read in its
# src/config/ConfigManager.cpp, and the text variables of its widgets
HYPRLOCK_AUTH_KEYS = {"auth:pam:enabled", "auth:pam:module", "auth:fingerprint:enabled",
                      "auth:fingerprint:ready_message", "auth:fingerprint:present_message",
                      "auth:fingerprint:retry_delay"}


def test_hyprlock():
    skel = read(os.path.join(CHROOT, "etc", "skel", ".config", "hypr", "hyprlock.conf"))
    on = F.hyprlock_text(skel, True, "Touch the reader # now", "Reading {x}")
    check("hyprlock: block added", F.hyprlock_enabled(on) and not F.hyprlock_enabled(skel))
    check("hyprlock: original kept", on.startswith(skel.rstrip("\n")))
    keys = set(re.findall(r"^(auth:[a-z_:]+)\s*=", on, re.M))
    check("hyprlock: only real 0.9.6 keys", keys and keys <= HYPRLOCK_AUTH_KEYS, keys)
    check("hyprlock: fingerprint on", re.search(r"^auth:fingerprint:enabled = true$", on, re.M))
    check("hyprlock: password stays (pam not disabled)", "auth:pam:enabled" not in on)
    check("hyprlock: prompt label", "$FPRINTPROMPT" in on)
    check("hyprlock: values cleaned", "Touch the reader  now" in on and "Reading x" in on)
    check("hyprlock: braces balanced", on.count("{") == on.count("}"))
    check("hyprlock: adding twice = once", F.hyprlock_text(on, True, "a", "b").count(F.BLOCK_BEGIN) == 1)
    off = F.hyprlock_text(on, False)
    check("hyprlock: removed -> original", off == skel, (off[-80:], skel[-80:]))
    check("hyprlock: off on a file without it", F.hyprlock_text(skel, False) == skel)
    custom = "general {\n}\n# mine\n"
    check("hyprlock: user lines kept", F.hyprlock_text(F.hyprlock_text(custom, True), False) == custom)
    hypr = os.path.join(TMP, ".config", "hypr", "hyprlock.conf")
    write(hypr, skel)
    check("hyprlock: set on", F.set_lock_screen(True) and F.lock_screen_state())
    check("hyprlock: set off", F.set_lock_screen(False) and not F.lock_screen_state()
          and read(hypr) == skel)
    os.remove(hypr)
    check("hyprlock: no file -> not changed", F.set_lock_screen(True) is False)


def test_package_list():
    text = read(os.path.join(ROOT, "live-build", "config", "package-lists", "zeta.list.chroot"))
    names = {line.strip() for line in text.splitlines() if line.strip() and not line.startswith("#")}
    check("packages: fprintd and its PAM module", {"fprintd", "libpam-fprintd"} <= names)
    check("packages: timeshift there", "timeshift" in names)


# ================================================================ voice
def test_understanding():
    for sentence, want in DATA["understood"]:
        got = understanding(sentence)
        check("understood: %s" % sentence, got == [tuple(want)], got)
    for sentence in DATA["not_ours"]:
        got = understanding(sentence) or []
        names = {n for n, _a in got}
        check("not ours: %s" % sentence, not names & {"create_restore_point", "restore_point_choice",
                                                       "list_restore_points", "battery_limit"}, got)
    for word, days in DATA["days"]:
        check("days: %s" % word, S.days_ago(word) == days, S.days_ago(word))
    for name in ("create_restore_point", "restore_point_choice", "list_restore_points", "battery_limit"):
        check("registered: %s" % name, name in C.REGISTRY)
    check("risk: list is read-only", C.REGISTRY["list_restore_points"].risk == "read")
    check("no capability restores by itself",
          not any("restore" in n and n not in ("restore_point_choice", "list_restore_points",
                                               "create_restore_point")
                  and C.REGISTRY[n].execute.__module__.endswith("cap_safety") for n in C.REGISTRY))


def test_restore_capabilities():
    now = datetime.datetime.now()
    y = now - datetime.timedelta(days=1)
    listing = [{"name": now.strftime("%Y-%m-%d_%H-%M-%S"), "time": now.replace(microsecond=0),
                "comment": "", "auto": False, "manual": True},
               {"name": y.strftime("%Y-%m-%d_08-00-00"), "time": y.replace(hour=8, minute=0, second=0,
                                                                         microsecond=0),
                "comment": "", "auto": True, "manual": False}]
    opened, started, ran = [], [], []
    with mock.patch.object(snapshots, "listing", lambda: listing), \
            mock.patch.object(snapshots, "is_live", lambda: False), \
            mock.patch.object(snapshots, "installed", lambda: True), \
            mock.patch.object(C, "open_settings", lambda a: (opened.append(a), C.Outcome(True, "ok"))[1]), \
            mock.patch.object(S.subprocess, "Popen", lambda argv, **kw: started.append(argv)), \
            mock.patch.object(S.subprocess, "run", lambda argv, **kw: ran.append(argv)):
        # the page reads the choice as soon as it is shown, inside open_settings (review I8)
        seen = []
        with mock.patch.object(C, "open_settings", lambda a: (seen.append(chosen_name()),
                                                              C.Outcome(True, "ok"))[1]):
            o = S.restore_point_choice({"day": 1})
        check("choice: written before Settings shows the page", o.ok and seen == [listing[1]["name"]], seen)
        with mock.patch.object(C, "open_settings", lambda a: C.Outcome(False, "no settings")):
            o = S.restore_point_choice({"day": 1})
        check("choice: Settings did not open, nothing left behind", not o.ok and R.take_choice() is None)
        o = S.restore_point_choice({"day": 1})
        check("choice: ok", o.ok, o.message)
        check("choice: opens Backup", opened == [{"page": "backup"}])
        check("choice: yesterday's highlighted", chosen_name() == listing[1]["name"])
        check("choice: says nothing changes yet", "Nothing changes until you click Restore" in o.message
              and "yesterday at 08:00" in o.message, o.message)
        check("choice: nothing run, nothing restored", started == [] and ran == [])
        check("choice: no undo (nothing changed)", "undo" not in o.data)
        o = S.restore_point_choice({})
        check("choice: newest without a day", o.ok and chosen_name() == listing[0]["name"])
        o = S.restore_point_choice({"before_update": True})
        check("choice: before the update -> the automatic one", o.ok and chosen_name() == listing[1]["name"])
        o = S.restore_point_choice({"day": 40})
        check("choice: too old", o.ok and "no restore point that old" in o.message
              and R.take_choice() is None, o.message)
        o = S.list_restore_points({})
        check("list: count and newest", o.ok and "2 restore points" in o.message
              and "today at" in o.message, o.message)
        o = S.create_restore_point({})
        check("create: started detached", o.ok and started == [[R.HELPER, "now"]], started)
        check("create: no undo", "undo" not in o.data)
    with mock.patch.object(snapshots, "listing", lambda: []), \
            mock.patch.object(snapshots, "is_live", lambda: False), \
            mock.patch.object(snapshots, "installed", lambda: True):
        o = S.restore_point_choice({"day": 1})
        check("choice: none yet", not o.ok and "no restore points" in o.message)
        check("list: none yet", "no restore points yet" in S.list_restore_points({}).message)
    with mock.patch.object(snapshots, "is_live", lambda: True):
        check("live: refused", not S.create_restore_point({}).ok
              and not S.restore_point_choice({"day": 1}).ok)
    with mock.patch.object(snapshots, "is_live", lambda: False), \
            mock.patch.object(snapshots, "installed", lambda: False):
        check("no timeshift: refused", not S.create_restore_point({}).ok)


def test_battery_capability():
    root = os.path.join(TMP, "bat-cap")
    fake_battery(root, 100, 0)
    calls = []

    def fake_pkexec(argv, **kw):
        calls.append(argv)
        if argv[:2] != ["pkexec", B.HELPER] or not argv[2].startswith("--lang="):
            return types.SimpleNamespace(returncode=2, stdout="", stderr="")
        B.apply(B.LIMIT if argv[-1] != "off" else None)
        return types.SimpleNamespace(returncode=0, stdout="{}", stderr="")
    with mock.patch.object(B, "SYSFS", root), mock.patch.object(S.subprocess, "run", fake_pkexec):
        o = S.battery_limit({"state": "status"})
        check("battery cap: status off", o.ok and "100%" in o.message)
        o = S.battery_limit({"state": "on", "percent": 80})
        check("battery cap: on", o.ok and B.current() == 80, o.message)
        check("battery cap: argv", calls[-1][3:] == ["set", "80"], calls)
        u = o.data.get("undo") or {}
        check("battery cap: undo data", u.get("capability") == "battery_limit"
              and u.get("arguments") == {"state": "off"} and u.get("check") == "battery_limit", u)
        check("battery cap: undo check registered", cap_undo._CHECKS.get("battery_limit") is S.check_battery)
        check("battery cap: undo allowed while unchanged", S.check_battery(u["left"]) is None)
        n = len(calls)
        o = S.battery_limit({"state": "on"})
        check("battery cap: already on, nothing run", o.ok and len(calls) == n and "already" in o.message)
        r = cap_undo.revert(u)
        check("battery cap: undo -> 100%", r.ok and B.current() == 100, r.message)
        check("battery cap: undo refused after a change", S.check_battery(u["left"]) is not None)
        o = S.battery_limit({"state": "on", "percent": 60})
        check("battery cap: 60 -> 80 said", o.ok and B.current() == 80 and "only use 80%" in o.message,
              o.message)
        o = S.battery_limit({"state": "status"})
        check("battery cap: status on", o.ok and "80%" in o.message)
        o = S.battery_limit({"state": "off"})
        check("battery cap: off", o.ok and B.current() == 100
              and o.data["undo"]["arguments"] == {"state": "on"})
        o = S.battery_limit({"state": "sideways"})
        check("battery cap: unknown state", not o.ok)

        def canceled(argv, **kw):
            return types.SimpleNamespace(returncode=126, stdout="", stderr="")
        with mock.patch.object(S.subprocess, "run", canceled):
            o = S.battery_limit({"state": "on"})
        check("battery cap: canceled", not o.ok and "Canceled" in o.message and B.current() == 100)
    shutil.rmtree(root)
    with mock.patch.object(B, "SYSFS", root):
        o = S.battery_limit({"state": "on"})
        check("battery cap: unsupported", not o.ok and "doesn't let me" in o.message)


def test_guest_mode():
    from intelligence import guest
    from intelligence.agent import agent
    ran = []
    with mock.patch.object(guest, "active", lambda: True), \
            mock.patch.object(B, "supported", lambda root=None: True), \
            mock.patch.object(B, "is_limited", lambda root=None: False), \
            mock.patch.object(snapshots, "listing", lambda: []), \
            mock.patch.object(snapshots, "is_live", lambda: False), \
            mock.patch.object(snapshots, "installed", lambda: True), \
            mock.patch.object(S.subprocess, "Popen", lambda argv, **kw: ran.append(argv)), \
            mock.patch.object(S.subprocess, "run", lambda argv, **kw: ran.append(argv)), \
            mock.patch.object(C, "open_settings", lambda a: ran.append(a)):
        for name, args in (("create_restore_point", {}), ("restore_point_choice", {"day": 1}),
                           ("battery_limit", {"state": "on"}), ("battery_limit", {"state": "off"})):
            es = agent.execute(name, dict(args), None)
            check("guest refuses %s %s" % (name, args), not es.ok and es.message == guest.refusal(),
                  es.message)
        es = agent.execute("battery_limit", {"state": "status"}, None)
        check("guest may read the battery limit", es.ok and "100%" in es.message, es.message)
        es = agent.execute("list_restore_points", {}, None)
        check("guest may read the list", es.ok, es.message)
        check("guest: nothing run", ran == [], ran)


def test_upgrade_mapping():
    sys.path.insert(0, os.path.join(ROOT, "tools", "upgrade"))
    import zeta_upgrade as U
    passwd = ("root:x:0:0:root:/root:/bin/bash\nanna:x:1000:1000:Anna:/home/anna:/bin/bash\n"
              "luca:x:1001:1001::/home/luca:/usr/bin/fish\nnobody:x:65534:65534::/nonexistent:/x\n"
              "svc:x:999:999::/var/lib/svc:/usr/sbin/nologin\nbroken line\n")
    check("upgrade: homes", U.passwd_homes(passwd) == ["/home/anna", "/home/luca"])
    check("upgrade: on when someone had it on", U.restore_points_on(["", "1\n"]))
    check("upgrade: off when off", not U.restore_points_on(["0\n", ""]))
    check("upgrade: off when nobody chose", not U.restore_points_on([]))
    check("upgrade: conf readable by 5.0", R.parse_conf(U.restore_points_conf(False))
          == {"enabled": False, "origin": "upgrade"}
          and R.parse_conf(U.restore_points_conf(True))["enabled"] is True)
    saved = []
    bk = types.SimpleNamespace(save=saved.append, flush=lambda: None)
    U.say = lambda text="", detail="": None
    for name, switches, want in (("off", {"anna": None, "luca": "0\n"}, False),
                                 ("on", {"anna": None, "luca": "1\n"}, True),
                                 ("protected", {"anna": "1\n"}, False)):
        root = tempfile.mkdtemp(prefix="zeta-upgrade-rp-", dir=TMP)
        write(os.path.join(root, "etc", "passwd"), passwd)
        for user, value in switches.items():
            if value is not None:
                write(os.path.join(root, "home", user, ".config", "zeta", "snapshot-before-update"), value)
        if name == "protected":
            write(os.path.join(root, "etc", "zeta", "protected-paths"), "/home/anna\n")
        U.C.root, U.C.test, U.C.m = root, True, {}
        del saved[:]
        U.restore_points_step(bk)
        conf = os.path.join(root, "etc", "zeta", "restore-points.conf")
        got = R.read_conf(conf)
        check("upgrade step %s" % name, got == {"enabled": want, "origin": "upgrade"}, got)
        check("upgrade step %s: in the backup list (rollback removes it)" % name,
              saved == [U.RESTORE_POINTS_CONF])
        write(conf, R.conf_text(True))
        U.restore_points_step(bk)
        check("upgrade step %s: a re-run keeps the choice" % name, R.read_conf(conf)["enabled"] is True)
    U.C.root, U.C.test = "/", False
    src = read(os.path.join(ROOT, "tools", "upgrade", "zeta_upgrade.py"))
    check("upgrade: step after the files", "units_step(bk)\n        restore_points_step(bk)" in src)
    it = json.load(open(os.path.join(ROOT, "tools", "upgrade", "data", "it.json"), encoding="utf-8"))
    ens = {x["en"] for x in it}
    for msg in re.findall(r'_\("(Automatic restore points:[^"]+)"\)', src):
        check("upgrade: Italian for %s" % msg[:40], msg in ens)


def test_ui_text():
    """The Settings modules need GTK: here only what can be read."""
    for name in ("restore_points_group.py", "battery_limit_row.py", "fingerprint_group.py"):
        text = read(os.path.join(CHROOT, "usr", "lib", "zeta", "ui", name))
        check("ui %s: SPDX" % name, text.startswith("# SPDX-License-Identifier: GPL-3.0-or-later"))
        compile(text, name, "exec")
    rp = read(os.path.join(CHROOT, "usr", "lib", "zeta", "ui", "restore_points_group.py"))
    check("ui: restore after a confirmation, through the root helper (no timeshift command here)",
          "snapshots.restore(" in rp and "confirm(" in rp and "--restore" not in rp)
    # libadwaita final types cannot be subclassed: the GType registration
    # fails at run time ("could not create new GType") and the page is lost
    final = re.compile(r"^class \w+\(Adw\.(SwitchRow|SpinRow|ButtonRow|PasswordEntryRow|Toast|Banner|"
                       r"ToolbarView|Clamp|Avatar|StatusPage|SplitButton|ViewSwitcher|TabBar|Carousel|"
                       r"ToggleGroup|Toggle|Spinner|ShortcutLabel|WrapBox)\b", re.M)
    bad = []
    for top in ("usr/lib/zeta", "usr/local/bin", "usr/libexec", "usr/local/libexec"):
        for d, _dirs, files in os.walk(os.path.join(CHROOT, top)):
            for f in files:
                path = os.path.join(d, f)
                try:
                    text = read(path)
                except (OSError, UnicodeDecodeError):
                    continue
                if final.search(text):
                    bad.append(os.path.relpath(path, CHROOT))
    check("ui: no subclass of a final libadwaita type", not bad, bad)
    for page, cls in (("backup_page.py", "RestorePointsGroup"), ("power_page.py", "BatteryLimitRow"),
                      ("account_page.py", "FingerprintGroup")):
        check("ui: %s uses %s" % (page, cls),
              cls in read(os.path.join(CHROOT, "usr", "lib", "zeta", "ui", page)))


def main():
    for t in (test_decide, test_power_state, test_listing_rules, test_conf_and_state, test_excludes,
              test_choice, test_first_copy_estimate, test_apt_hook, test_restore_point_helper, test_zeta_snapshot,
              test_snapshots_module, test_battery_paths, test_battery_plan, test_battery_helper,
              test_fingerprint_parsers, test_pam_profile, test_fingerprint_helper, test_hyprlock,
              test_package_list, test_understanding, test_restore_capabilities,
              test_battery_capability, test_guest_mode, test_upgrade_mapping, test_ui_text):
        try:
            t()
        except Exception as e:  # noqa: BLE001 - a crash is a failure of that group
            import traceback
            traceback.print_exc()
            check(t.__name__ + " crashed", False, repr(e))
    print("OK %d passed" % passed if not failed else "%d passed, %d FAILED" % (passed, failed))
    shutil.rmtree(TMP, ignore_errors=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
