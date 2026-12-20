#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""A plan step that reports its own numbered steps (a computer session) is
shown under the plan step's name, never as «✓ 1. ✓ 1. ...» (VM check of
19 December, FX-UI report). No model, no desktop: execute() is a fake.

    python3 tools/tests/test_plan_nested_steps.py
"""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
CHROOT = os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot")
sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))
os.environ.setdefault("ZETA_I18N_DATA", os.path.join(CHROOT, "usr", "share", "zeta", "i18n-data"))
os.environ["HOME"] = tempfile.mkdtemp(prefix="zeta-nested-")
os.environ["LANGUAGE"] = "en"

from intelligence.agent import agent  # noqa: E402
from intelligence.agent.capabilities import Outcome  # noqa: E402

passed = failed = 0


def check(name, ok, got=""):
    global passed, failed
    if ok:
        passed += 1
        print("OK", name)
    else:
        failed += 1
        print("FAIL", name, "->", repr(got))


def fake(name, args, confirm=None, origin="local", authorized=False):
    if name == "use_computer":
        return Outcome(True, '✓ 1. Press "Send" in Firefox\nDone: Press "Send" in Firefox.')
    return Outcome(True, "Volume at 40%")


agent.execute = fake
agent._shown = lambda n, a: (("Use the computer: press Send in Firefox", None) if n == "use_computer"
                             else ("Set the volume to 40%", None))
agent.changes_something = lambda actions: False
agent.remember = lambda done: None
out = agent.run_all([("use_computer", {"goal": "press Send"}), ("set_volume", {"level": 40})])
check("no doubled step mark", "✓ 1. ✓" not in out, out)
check("the plan step names the session",
      "✓ 1. Use the computer: press Send in Firefox" in out, out)
check("the session's own line goes under it", '\n   ✓ 1. Press "Send" in Firefox' in out, out)
check("a plain step keeps its message", "✓ 2. Volume at 40%" in out, out)

print("%d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
