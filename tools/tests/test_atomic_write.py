#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for system.atomic_file / atomic_write (5.0 update of 14 Dec).

Files were saved through a temporary file with a fixed name, "path.tmp":
two processes saving the same file at once wrote into the same temporary
file and one could put the other's half-written text in place. The shared
helper uses a unique temporary name in the same folder, then os.replace.
Also checked: no ".tmp" file with a fixed name is left in the modules that
were converted.

    python3 tools/tests/test_atomic_write.py
"""
import json
import os
import re
import stat
import sys
import tempfile
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
ZETA = os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot", "usr", "lib", "zeta")
sys.path.insert(0, ZETA)

from system import atomic_file, atomic_write  # noqa: E402

passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
    else:
        failed += 1
        print("FAIL", name, detail)


with tempfile.TemporaryDirectory() as d:
    path = os.path.join(d, "settings.json")

    # ---- a new file: written whole, the usual permissions, nothing left over
    with atomic_file(path) as f:
        json.dump({"a": 1}, f)
    check("new file written", json.load(open(path)) == {"a": 1})
    check("no temporary file left", os.listdir(d) == ["settings.json"], os.listdir(d))
    umask = os.umask(0)
    os.umask(umask)
    check("new file: 0666 less the umask", stat.S_IMODE(os.stat(path).st_mode) == 0o666 & ~umask,
          oct(stat.S_IMODE(os.stat(path).st_mode)))

    # ---- private files keep 0600; a rewrite keeps the old permissions
    atomic_write(path, "x", 0o600)
    check("perms given: 0600", stat.S_IMODE(os.stat(path).st_mode) == 0o600)
    atomic_write(path, "y")
    check("rewrite keeps the permissions", stat.S_IMODE(os.stat(path).st_mode) == 0o600
          and open(path).read() == "y")
    atomic_write(path, "àè “x”")
    check("text is UTF-8", open(path, encoding="utf-8").read() == "àè “x”")
    atomic_write(path, b"\x00\x01")
    check("bytes are written as they are", open(path, "rb").read() == b"\x00\x01")

    # ---- an error while writing: the old file stays, the temporary goes
    atomic_write(path, "old")
    try:
        with atomic_file(path) as f:
            f.write("half")
            raise ValueError("boom")
    except ValueError:
        pass
    check("error: old file kept", open(path).read() == "old")
    check("error: temporary removed", os.listdir(d) == ["settings.json"], os.listdir(d))

    # ---- a folder that does not exist: OSError, as open() would raise
    try:
        atomic_write(os.path.join(d, "missing", "f.json"), "x")
        check("missing folder raises OSError", False)
    except OSError:
        check("missing folder raises OSError", True)

    # ---- many writers at once: the file is always one whole text
    texts = [json.dumps({"writer": i, "pad": "x" * 20000}) for i in range(8)]

    def writer(i):
        for _ in range(25):
            atomic_write(path, texts[i])
    threads = [threading.Thread(target=writer, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    bad = []
    while any(t.is_alive() for t in threads):
        try:
            if open(path).read() not in texts:
                bad.append(1)
        except OSError:
            pass
    for t in threads:
        t.join()
    check("concurrent writers: never a mixed or half file", not bad and open(path).read() in texts,
          "%d bad reads" % len(bad))
    check("concurrent writers: no temporary left", os.listdir(d) == ["settings.json"], os.listdir(d))

# ---- the converted modules no longer write to a fixed "….tmp" name
CONVERTED = [
    "intelligence/memory.py", "intelligence/registry.py", "intelligence/speech.py",
    "intelligence/agent/agent.py", "intelligence/agent/journal.py", "intelligence/reminders.py",
    "intelligence/phone.py", "intelligence/planner.py", "intelligence/agenda.py",
    "intelligence/resume.py", "intelligence/texts.py", "intelligence/captions.py",
    "intelligence/tidy.py", "intelligence/resources.py", "intelligence/wake.py",
    "intelligence/repair.py", "intelligence/winapps.py", "intelligence/sources/places.py",
    "intelligence/sources/news.py", "intelligence/sources/weather.py",
    "intelligence/providers/colibri.py", "intelligence/providers/core.py",
    "core/firstrun.py", "core/greeting.py", "ui/page_tools.py", "system/notifications.py",
]
fixed = re.compile(r'''\+ ?"\.tmp"|with_suffix\("\.tmp"\)|META \+ "\.tmp"''')
for rel in CONVERTED:
    src = open(os.path.join(ZETA, rel), encoding="utf-8").read()
    check("no fixed .tmp name in " + rel, not fixed.search(src))
app = open(os.path.join(ZETA, "system", "applications.py"), encoding="utf-8").read()
check("applications: hidden list and JSON writer converted",
      'HIDDEN_APPS_FILE + ".tmp"' not in app and 'open(path + ".tmp"' not in app)

print("test_atomic_write: %d passed, %d failed" % (passed, failed))
if failed:
    sys.exit(1)
print("OK")
