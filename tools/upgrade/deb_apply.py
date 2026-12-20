#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS: what the zeta-rays-desktop package does on the computer after
dpkg unpacked it (Settings > Software Update), with the upgrade engine of the
.run file, so both paths decide and act the same way.

tools/make-zeta-debs.py puts this file in /usr/share/zeta-rays-desktop/ with
zeta_upgrade.py (the engine, unchanged), manifest.json (make_bundle.compute,
limited to the files dpkg does not own) and files.tar.gz (those files).

    deb_apply.py configure [--root DIR]
        run by postinst. The files dpkg does not own, judged by the release
        the computer has (os-release, raised only at the end, so a repeated
        postinst judges the same way): /etc files by that release's copies
        (an owner's change is kept, the new version goes next to it as
        FILE.dpkg-dist), files only an earlier release shipped removed, the
        steps the image build does for what changed (services, udev,
        caches...), the system version raised (only upwards). Packages of
        that release no longer wanted are left to «retire».
    deb_apply.py retire SYSTEM
        a one-off unit started by «configure»: waits until apt and dpkg are
        done, then removes each package of SYSTEM's lists that this release
        dropped, when nothing else needs it (as the .run does).

--root: a test folder used as the system root (nothing is run, only
printed). The users' settings move at their next login (zeta-migrate-user).
"""
import argparse
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import zeta_upgrade as zu  # noqa: E402

RETIRE_UNIT = "zeta-rays-retire"


def load(system, root="/"):
    zu.C.bundle = HERE
    with open(os.path.join(HERE, "manifest.json"), encoding="utf-8") as f:
        zu.C.m = json.load(f)
    zu.C.root = os.path.abspath(root)
    zu.C.test = zu.C.root != "/"
    zu.C.system = system or zu.os_release().get("VERSION_ID", "")
    if not zu.C.test:
        zu.C.log = open("/var/log/zeta-rays-upgrade.log", "a", encoding="utf-8")


def owned_changed():
    """The files dpkg owns that differ from what this computer's release
    shipped (each release's list; none on a computer of this release, a
    repeated postinst; any of them for a release not listed)."""
    by_release = zu.C.m["owned_changed"]
    if zu.C.system == zu.C.m["to"]:
        return set()
    if zu.C.system in by_release:
        return set(by_release[zu.C.system])
    return set().union(*by_release.values())


def start_new_triggers(actions):
    """System .path and .timer units this package enabled (a new wants
    link) start now, not at the next boot: Software Update asks for no
    restart (5.1: the folder watcher of the alarm wake-up)."""
    for path, act in sorted(actions.items()):
        if act == "new" and re.match(r"/etc/systemd/system/[^/]+\.wants/[^/]+\.(path|timer)$", path):
            zu.run(["systemctl", "start", os.path.basename(path)])


def configure():
    m = zu.C.m
    zu.say(zu._("ZETA RAYS {old} -> {new} upgrade ({arch})").format(
        old=zu.C.system or "?", new=m["to"], arch=m["arch"]))
    actions, removals = zu.plan_files()
    conflicts, skipped = zu.files_step(None, actions, removals, 0)
    zu.units_step(None)
    changed = ({p for p, a in actions.items() if a in ("new", "replace")} | set(m["remove"])
               | owned_changed())
    warnings = zu.post_steps(None, changed, False, False)
    if zu.C.test or os.path.isdir("/run/systemd/system"):
        start_new_triggers(actions)
    if zu.version_key(m["to"]) > zu.version_key(zu.os_release().get("VERSION_ID", "")):
        zu.write_version()
    if zu.plan_retired() and (zu.C.test or os.path.isdir("/run/systemd/system")):
        zu.run(["systemd-run", "--no-block", "--quiet", "--collect", "--unit", RETIRE_UNIT,
                sys.executable, "-I", "-B", os.path.abspath(__file__), "retire", zu.C.system])
    if conflicts:
        zu.say("   " + zu._("Compare these settings files with the new version (.dpkg-dist) when you have time:"))
        for p in conflicts:
            zu.say("     " + p)
    if skipped:
        zu.say("   " + zu._("Not installed (check failed): {list}").format(list=", ".join(skipped)))
    for w in warnings:
        zu.say("   " + zu._("Warning: {step} did not complete (see the log)").format(step=w))
    return 0


def retire():
    sys.path.insert(0, zu.R("/usr/lib/zeta"))
    from system import update_check
    if not update_check.wait_for_package_manager(locks=[zu.R(p) for p in update_check.DPKG_LOCKS]):
        zu.say("apt or dpkg still busy: retired packages left installed")
        return 0
    zu.retire_packages(zu.plan_retired())
    return 0


def main(argv):
    ap = argparse.ArgumentParser(prog="deb_apply.py")
    ap.add_argument("step", choices=("configure", "retire"))
    ap.add_argument("system", nargs="?", default="")
    ap.add_argument("--root", default="/")
    a = ap.parse_args(argv)
    load(a.system, a.root)
    return configure() if a.step == "configure" else retire()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
