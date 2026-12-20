#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""The upgrade says whether a restore point was made (20 Dec, VM-F F5: on a
5.1 OVA disk with no room for the first copy, the .run printed "one is made
now if it is on and due" and then nothing). restore_point_outcome() reads the
helper's journal lines; restore_point_text() turns the outcome into one line,
in English and Italian, for every reason system/restore_points.decide() can
give."""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "upgrade"))
import zeta_upgrade as U  # noqa: E402

FAILS = []


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else "  " + repr(detail)[:300]))
    if not ok:
        FAILS.append(name)


O = U.restore_point_outcome
check("created", O(["creating a restore point before a package change", "restore point created in 812 s"]) == "created")
check("skipped: disk-first", O(["no restore point before this package change: disk-first (free 9.3 GB, first copy 12.8 GB)"]) == "disk-first")
check("skipped: off", O(["no restore point before this package change: off (free 30.0 GB, first copy -)"]) == "off")
check("failed", O(["restore point failed (exit 1, 3 s): E: no space"]) == "failed")
check("error", O(["restore point skipped after an error: OSError()"]) == "failed")
check("nothing logged", O([]) is None and O(["unrelated"]) is None)
check("the last decision counts", O(["restore point created in 5 s",
                                     "no restore point before this package change: recent (free 1 GB, first copy -)"]) == "recent")

U.LANG = "en"
check("nothing logged: no line", U.restore_point_text(None) == "")
check("created: where to find it", "Settings > Backup" in U.restore_point_text("created"))
for reason in ("off", "recent", "disk", "disk-first", "battery", "no-timeshift", "failed", "something-new"):
    text = U.restore_point_text(reason)
    check("%s: says no restore point and the upgrade's own copy" % reason,
          text.startswith("No restore point") and "rollback.sh" in text, text)

table = json.load(open(os.path.join(HERE, "..", "upgrade", "data", "it.json"), encoding="utf-8"))
U.IT = {e["en"]: e["it"] for e in table}
U.LANG = "it"
for reason in ("created", "off", "recent", "disk", "disk-first", "battery", "no-timeshift", "failed"):
    text = U.restore_point_text(reason)
    check("%s: translated" % reason, "No restore point" not in text and "Restore point created" not in text
          and "upgrade keeps" not in text, text)
U.LANG = "en"

src = open(os.path.join(HERE, "..", "upgrade", "zeta_upgrade.py"), encoding="utf-8").read()
rp = src[src.index("def restore_point_step("):src.index("def restore_point_outcome(")]
check("the journal is read after the helper ran", rp.index("run([RESTORE_POINT_HELPER") < rp.index("journalctl"))
check("test mode reads no journal", rp.index("if C.test:") < rp.index("journalctl"))

print("%d failed" % len(FAILS) if FAILS else "OK")
sys.exit(1 if FAILS else 0)
