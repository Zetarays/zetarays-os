#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for what the 6.0 upgrade runs in QEMU found (VM-U, 19 Dec):

- the AI engine line shows the version, not the "client version" warning
  `ollama --version` prints while the service is stopped;
- sudo rules with the image's content but mode 0644 (the 5.1 and 6.0 OVAs,
  make-ova.sh copied the source tree over hook 0100) get 0440;
- the zeta-rays-desktop package that apt pulled in on 5.x is marked as
  installed by hand, so "apt autoremove" cannot delete the 6.0 files it owns;
- snap while dragging hands its opts to the snapper itself (a kept 5.1
  hyprland.lua has a zeta_snap without them), in /etc/skel and the migration;
- restore points: Timeshift 24.06 refuses "--tags O", so zeta-snapshot asks
  without tags, and the upgrade takes the argument out of the computer's own
  (older) helper before its restore point.

    python3 tools/tests/test_upgrade_vmu.py
"""
import json
import os
import re
import stat
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(HERE, "..", "upgrade"))
import zeta_upgrade as U  # noqa: E402

IC = os.path.join(ROOT, "live-build", "config", "includes.chroot")
passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
    else:
        failed += 1
        print("FAIL", name, detail)


U.say = lambda text="", detail="": None

# ---------------------------------------------------------------- AI engine line
check("version line", U.ollama_version("ollama version is 0.40.24") == "0.40.24")
check("service stopped: the client version, no warning",
      U.ollama_version("Warning: could not connect to a running Ollama instance\n"
                       "Warning: client version is 0.40.24\n") == "0.40.24")
check("nothing readable", U.ollama_version("") == "?" and U.ollama_version(None) == "?")

# ---------------------------------------------------------------- sudo rule modes
root = tempfile.mkdtemp(prefix="zeta-vmu-")
os.makedirs(os.path.join(root, "etc", "sudoers.d"))
os.makedirs(os.path.join(root, "usr", "share", "zeta"))
files = {"/etc/sudoers.d/zeta-monitor": 0o644, "/etc/sudoers.d/zeta-disk-encryption": 0o644,
         "/etc/sudoers.d/zeta-ok": 0o440, "/etc/sudoers.d/owner-rule": 0o600, "/usr/share/zeta/x.txt": 0o600}
for path, mode in files.items():
    full = os.path.join(root, path.lstrip("/"))
    with open(full, "w") as f:
        f.write("x\n")
    os.chmod(full, mode)
U.C.root, U.C.test, U.C.log = root, True, None
# the Software Update package's manifest lists only files changed since 5.1:
# zeta-monitor is not in it, and must be repaired all the same
U.C.m = {"files": {"/etc/sudoers.d/zeta-disk-encryption": {"type": "file", "mode": 0o440, "sha256": "s"}}}
U.repair_modes({"/etc/sudoers.d/zeta-disk-encryption": "replace"})


def mode(path):
    return stat.S_IMODE(os.stat(os.path.join(root, path.lstrip("/"))).st_mode)


check("zeta rule at 0644, not in the manifest -> 0440", mode("/etc/sudoers.d/zeta-monitor") == 0o440,
      oct(mode("/etc/sudoers.d/zeta-monitor")))
check("zeta rule of another action -> 0440 too", mode("/etc/sudoers.d/zeta-disk-encryption") == 0o440)
check("a right mode stays", mode("/etc/sudoers.d/zeta-ok") == 0o440)
check("the owner's own rule is left alone", mode("/etc/sudoers.d/owner-rule") == 0o600)
check("only sudo rules are touched", mode("/usr/share/zeta/x.txt") == 0o600)
U.C.root = tempfile.mkdtemp(prefix="zeta-vmu-empty-")
U.repair_modes({})        # no /etc/sudoers.d at all: no error
check("a missing folder is no error", True)
U.C.root = root
src = open(os.path.join(HERE, "..", "upgrade", "zeta_upgrade.py"), encoding="utf-8").read()
fs = src[src.index("def files_step("):src.index("def repair_modes(")]
check("files_step repairs the modes", "repair_modes(actions)" in fs)

ova = open(os.path.join(ROOT, "tools", "make-ova.sh"), encoding="utf-8").read()
copy_at = ova.find("cp -a /zeta/. $W/target/")
chmod_at = ova.find("chmod 0440 $W/target/etc/sudoers.d/zeta-*")
check("make-ova.sh: sudo rules 0440 after the source copy", 0 <= copy_at < chmod_at, "%d %d" % (copy_at, chmod_at))

# ---------------------------------------------------------------- zeta-rays-desktop kept
calls = []
real_capture, real_run = U.capture, U.run
U.run = lambda cmd, **kw: calls.append(cmd) or 0
for status, want in (("ii ", True), ("rc ", False), ("", False)):
    calls.clear()
    U.capture = lambda cmd, s=status: s
    U.keep_desktop_package()
    check("desktop package %r: marked by hand = %s" % (status, want),
          (calls == [["apt-mark", "manual", "zeta-rays-desktop"]]) == want, str(calls))
U.capture, U.run = real_capture, real_run
ps = src[src.index("def post_steps("):src.index("def keep_desktop_package(")]
check("post_steps keeps the package after the release package",
      ps.index('step(["dpkg", "-i"') < ps.index("keep_desktop_package()"))

# ---------------------------------------------------------------- snap while dragging: opts
skel = open(os.path.join(IC, "etc", "skel", ".config", "hypr", "hyprland.lua"), encoding="utf-8").read()
mig = json.load(open(os.path.join(IC, "usr", "share", "zeta", "migration", "update-6.0-snap-drag.json"),
                     encoding="utf-8"))["steps"][0]["text"]
for name, text in (("skel", skel), ("migration", mig)):
    start = text.index("zd = zs_lib.dragger({")
    block = text[start:text.index("}, ZG_BAR)", start)]
    check(name + ": no plain zeta_snap (a 5.1 one drops opts)", not re.search(r"snap = zeta_snap\s*,", block))
    check(name + ": the snapper gets opts", "pcall(zs_snapper.snap, name, addr, opts)" in block)

# ---------------------------------------------------------------- restore points
snap = open(os.path.join(IC, "usr", "libexec", "zeta-snapshot"), encoding="utf-8").read()
create = snap[snap.index("def create(kind):"):snap.index("def restore(name):")]
check("zeta-snapshot: no --tags (Timeshift 24.06 refuses O)", '"--tags"' not in create and "--create" in create)

old51 = os.path.join(ROOT, ".cache", "v60", "src-5.1", "live-build", "config", "includes.chroot",
                     "usr", "libexec", "zeta-snapshot")
helper = ('    r = subprocess.run([TIMESHIFT, "--create", "--comments", COMMENTS[kind], "--tags", "O",\n'
          '                        "--scripted"] + device_args(),\n')
if os.path.exists(old51):
    check("the 5.1 helper has the refused argument", U.REFUSED_TAGS in open(old51, encoding="utf-8").read())
root = tempfile.mkdtemp(prefix="zeta-vmu-snap-")
full = os.path.join(root, U.SNAPSHOT_HELPER.lstrip("/"))
os.makedirs(os.path.dirname(full))
for act, want_fixed in (("replace", True), ("same", False)):
    with open(full, "w", encoding="utf-8") as f:
        f.write(helper)
    os.chmod(full, 0o755)
    U.C.root, U.C.log = root, None
    U.fix_snapshot_helper({U.SNAPSHOT_HELPER: act})
    text = open(full, encoding="utf-8").read()
    check("old helper, %s: fixed = %s" % (act, want_fixed), (U.REFUSED_TAGS not in text) == want_fixed, text)
    check("old helper, %s: still a program" % act, stat.S_IMODE(os.stat(full).st_mode) == 0o755)
    if want_fixed:
        check("the fixed helper still creates", '"--create", "--comments", COMMENTS[kind], \n' in text, text)
src = open(os.path.join(HERE, "..", "upgrade", "zeta_upgrade.py"), encoding="utf-8").read()
rp = src[src.index("def restore_point_step("):src.index("SNAPSHOT_HELPER = ")]
check("restore_point_step fixes the helper before running it",
      rp.index("fix_snapshot_helper(actions)") < rp.index("run([RESTORE_POINT_HELPER"))
main_src = src[src.index("def main(argv):"):]
check("main: backup before the restore point", main_src.index("make_backup(") < main_src.index("restore_point_step(actions)"))

print("%d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
