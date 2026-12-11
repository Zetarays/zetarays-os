#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""system.tool(): commands in /usr/sbin are found also by a program started
without the desktop's PATH (Debian leaves /usr/sbin out of ordinary users'
PATH; from such a shell the hotspot said "no access point", 9 Dec 2026)."""
import os
import stat
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot", "usr", "lib", "zeta"))
import system  # noqa: E402

failed = 0


def check(name, cond):
    global failed
    print(("ok   " if cond else "FAIL ") + name)
    failed += 0 if cond else 1


with tempfile.TemporaryDirectory() as tmp:
    sbin, bindir = os.path.join(tmp, "sbin"), os.path.join(tmp, "bin")
    os.makedirs(sbin)
    os.makedirs(bindir)
    for folder, name in ((sbin, "iwfake"), (bindir, "inpath")):
        path = os.path.join(folder, name)
        with open(path, "w") as f:
            f.write("#!/bin/sh\n")
        os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR)
    saved_path, saved_sbin = os.environ.get("PATH", ""), system.SBIN
    os.environ["PATH"] = bindir
    system.SBIN = (sbin,)
    try:
        check("a command outside PATH is found in sbin", system.tool("iwfake") == os.path.join(sbin, "iwfake"))
        check("a command in PATH is found there", system.tool("inpath") == os.path.join(bindir, "inpath"))
        check("a missing command stays its bare name", system.tool("nothing-here") == "nothing-here")
    finally:
        os.environ["PATH"], system.SBIN = saved_path, saved_sbin

for module in ("hotspot", "bluetooth", "printers", "programs"):
    src = open(os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot", "usr", "lib",
                            "zeta", "system", module + ".py"), encoding="utf-8").read()
    check("system/%s.py runs its sbin command through tool()" % module, "tool(\"" in src)

print("system tools: %s" % ("all checks passed" if not failed else "%d failed" % failed))
sys.exit(1 if failed else 0)
