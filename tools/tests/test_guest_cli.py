#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for guest mode in the `zeta` command (5.0 review): every option that
reads or changes the owner's memories, lists or journal is refused while
guest mode is on, before anything is read or written; with guest mode off
they work as before.

HOME and XDG_RUNTIME_DIR are temporary folders: nothing of the user's is
read or written. The memory is replaced by a fake that records calls.

    python3 tools/tests/test_guest_cli.py
"""
import contextlib
import importlib.machinery
import importlib.util
import io
import os
import shutil
import sys
import tempfile
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
CHROOT = os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot")
sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))
os.environ.setdefault("ZETA_I18N_DATA", os.path.join(CHROOT, "usr", "share", "zeta", "i18n-data"))
TMP = os.path.realpath(tempfile.mkdtemp(prefix="zeta-guest-cli-test-"))
os.environ["HOME"] = TMP
os.environ["XDG_DATA_HOME"] = os.path.join(TMP, ".local", "share")
RUNTIME = os.path.join(TMP, "run")
os.makedirs(RUNTIME, mode=0o700)
os.environ["XDG_RUNTIME_DIR"] = RUNTIME
os.environ.pop("XDG_CONFIG_HOME", None)
for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES"):
    os.environ.pop(name, None)
os.environ["LANG"] = "C"

from intelligence import guest  # noqa: E402

path = os.path.join(CHROOT, "usr", "local", "bin", "zeta")
loader = importlib.machinery.SourceFileLoader("zeta_cli", path)
spec = importlib.util.spec_from_loader("zeta_cli", loader)
Z = importlib.util.module_from_spec(spec)
loader.exec_module(Z)

passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
        print("OK   " + name)
    else:
        failed += 1
        print("FAIL " + name + (" " + repr(detail) if detail else ""))


calls = []


class FakeMemory:
    def __init__(self, *a, **k):
        calls.append(("Memory",))

    def clear(self, what):
        calls.append(("clear", what))

    def remember(self, text):
        calls.append(("remember", text))
        return "added", text


def run(*args):
    calls.clear()
    out = io.StringIO()
    with contextlib.redirect_stdout(out), mock.patch.object(Z, "Memory", FakeMemory), \
            mock.patch.object(Z, "cmd_learn", lambda f: calls.append(("learn", f)) or 0), \
            mock.patch.object(Z, "cmd_memories", lambda: calls.append(("memories",)) or 0), \
            mock.patch.object(Z, "Assistant", lambda *a, **k: calls.append(("Assistant",)) or 1 / 0):
        try:
            code = Z.main(["zeta"] + list(args))
        except ZeroDivisionError:
            code = "assistant"
    return code, out.getvalue()


CHANGING = (["--forget"], ["--forget-all"], ["--remember", "the gate code is 4521"], ["--learn", "/tmp/x.txt"])
READING = (["--memories"], ["--reminders"], ["--notes"], ["--actions"])

check("guest mode starts", guest.start() and guest.active())
for args in CHANGING + READING:
    code, out = run(*args)
    check("guest: %s refused" % args[0], code == 1 and out.strip() == guest.refusal(), (code, out))
    check("guest: %s touches nothing" % args[0], calls == [], calls)
code, out = run("--memories", "extra")
check("guest: extra words do not get past the refusal", code == 1 and calls == [], (code, calls))
check("every memory option is closed", set(Z.GUEST_CLOSED) >= {a[0] for a in CHANGING + READING})

check("guest mode ends", guest.stop() and not guest.active())
code, _o = run("--forget-all")
check("owner: --forget-all clears everything", code == 0 and ("clear", "everything") in calls, calls)
code, _o = run("--forget")
check("owner: --forget clears the conversation", code == 0 and ("clear", "conversation") in calls, calls)
code, _o = run("--remember", "the gate code is 4521")
check("owner: --remember saves", code == 0 and ("remember", "the gate code is 4521") in calls, calls)
code, _o = run("--learn", "/tmp/x.txt")
check("owner: --learn", code == 0 and ("learn", "/tmp/x.txt") in calls, calls)
code, _o = run("--memories")
check("owner: --memories", code == 0 and ("memories",) in calls, calls)

shutil.rmtree(TMP, ignore_errors=True)
print("test_guest_cli: %d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
