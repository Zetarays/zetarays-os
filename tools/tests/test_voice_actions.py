#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for three actions by voice (5.0 update of 14 Dec): windows placed
on the screen (agent/cap_snap.py, zeta-snap), screen recording
(agent/cap_record.py, zeta-screenshot record) and «open my latest download»
(agent/cap_recent.py). Before them these sentences became a file to move or
an app to open with a strange name.

No Hyprland, no recorder: the commands go through a fake state.run that
records them, and the apps are a fake find_app. HOME is a temporary folder.
What the person says is data (tools/tests/data/voice_actions.json).

    python3 tools/tests/test_voice_actions.py
"""
import json
import os
import sys
import tempfile
import time
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
CHROOT = os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot")
sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))
os.environ.setdefault("ZETA_I18N_DATA", os.path.join(CHROOT, "usr", "share", "zeta", "i18n-data"))
TMP = os.path.realpath(tempfile.mkdtemp(prefix="zeta-voice-actions-test-"))
os.environ["HOME"] = TMP
os.environ["XDG_DATA_HOME"] = os.path.join(TMP, ".local", "share")
os.environ.pop("XDG_CONFIG_HOME", None)
for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LC_TIME"):
    os.environ.pop(name, None)
os.environ["LANG"] = "C"

from intelligence.agent import capabilities as C, cap_recent as CRe, cap_record as CRc, cap_snap as CS  # noqa: E402
from intelligence.agent import state as S  # noqa: E402
from intelligence.agent import understanding as U  # noqa: E402

with open(os.path.join(HERE, "data", "voice_actions.json"), encoding="utf-8") as f:
    DATA = json.load(f)
passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
    else:
        failed += 1
        print("FAIL", name, detail)


APPS = set(DATA["apps"])


def fake_find_app(text, roles=True):
    t = S.norm(text)
    for art in ("the ", "il ", "l'", "la "):
        if t.startswith(art):
            t = t[len(art):]
    return t if t in APPS else None


# ================================================================ understanding
with mock.patch.object(S, "find_app", fake_find_app):
    for said, args in DATA["snap"]:
        got = U.understanding(said)
        check("snap: %r" % said, got == [("snap_window", args)], str(got))
    for said, name in DATA["record"]:
        got = U.understanding(said)
        check("record: %r" % said, got == [(name, {})], str(got))
    for said in DATA["latest_download"]:
        got = U.understanding(said)
        check("latest download: %r" % said, got == [("open_latest_download", {})], str(got))
    for said, never in DATA["not_ours"]:
        got = U.understanding(said) or []
        check("not ours: %r" % said, all(g[0] != never for g in got), str(got))
        check("not an app called so: %r" % said,
              not any(g[0] == "open_application" and len(g[1].get("app", "").split()) > 2 for g in got), str(got))

check("zone words", [CS.zone_of(w) for w in ("left", "top_right", "Top Right", "nowhere")] ==
      ["left", "top-right", "top-right", ""])
check("the model may pick the actions", all(n in C.REGISTRY and C.REGISTRY[n].name == n for n in (
    "snap_window", "start_screen_recording", "stop_screen_recording", "open_latest_download")))
from intelligence.agent import agent  # noqa: E402
check("the model's words know them",
      agent._plausible("snap_window", DATA["snap"][0][0]) and agent._plausible("start_screen_recording", DATA["record"][0][0])
      and agent._plausible("open_latest_download", DATA["latest_download"][0]))

# ================================================================ snap_window
RAN = []
WINDOWS = {"firefox": {"address": "0xa1", "class": "firefox"}, "terminal": {"address": "0xb2", "class": "kitty"}}


def fake_target(args):
    app = fake_find_app(args.get("app") or "") or ("terminal" if "termin" in (args.get("app") or "") else None)
    if not (args.get("app") or "").strip():
        return None, {"address": "0xff", "class": "active"}, None
    if app not in WINDOWS:
        return None, None, C.Outcome(False, "%s isn't open." % args.get("app"))
    return None, WINDOWS[app], None


def fake_run(cmd, timeout=10, input_=None, c_locale=False):
    RAN.append(list(cmd))
    return 0, "ok", ""


with mock.patch.object(CS, "_target_window", fake_target), mock.patch.object(S, "run", fake_run):
    o = CS.snap_window({"app": "firefox", "zone": "left", "app2": "the terminal", "zone2": "right"})
    check("two windows snapped", o.ok and RAN == [["zeta-snap", "left", "0xa1"], ["zeta-snap", "right", "0xb2"]],
          "%s %s" % (o, RAN))
    RAN.clear()
    o = CS.snap_window({"app": "firefox", "zone": "left", "app2": "the terminal"})
    check("the second goes to the other side", RAN[-1] == ["zeta-snap", "right", "0xb2"], str(RAN))
    RAN.clear()
    o = CS.snap_window({"zone": "top-right"})
    check("no app: the active window", o.ok and RAN == [["zeta-snap", "top-right", "0xff"]], str(RAN))
    RAN.clear()
    o = CS.snap_window({"app": "firefox", "zone": "somewhere"})
    check("an unknown zone is asked back, nothing runs", not o.ok and RAN == [], str(o))
    o = CS.snap_window({"app": "editor", "zone": "left"})
    check("an app that isn't open is said", not o.ok and "isn't open" in o.message, o.message)

with mock.patch.object(CS, "_target_window", fake_target), \
        mock.patch.object(S, "run", lambda cmd, timeout=10, **k: (1, "", "")):
    o = CS.snap_window({"app": "firefox", "zone": "left"})
    check("zeta-snap failing is said", not o.ok and "couldn't" in o.message, o.message)

# ================================================================ screen recording
STATE = {"recording": False, "file": None}


def fake_tool(cmd, timeout=10, input_=None, c_locale=False):
    RAN.append(list(cmd))
    if cmd[1] == "status":
        return 0, json.dumps(STATE), ""
    if cmd[1] == "record":
        STATE.update(recording=True, file=os.path.join(TMP, "rec.mp4"))
        open(STATE["file"], "w").close()
        return 0, "", ""
    if cmd[1] == "record-stop":
        STATE.update(recording=False)
        return 0, "", ""
    return 2, "", ""


RAN.clear()
with mock.patch.object(S, "run", fake_tool):
    o = CRc.start_screen_recording({})
    check("start records the screen", o.ok and ["zeta-screenshot", "record", "screen"] in RAN, "%s %s" % (o, RAN))
    RAN.clear()
    o = CRc.start_screen_recording({})
    check("start while recording never stops it", o.ok and o.data.get("already")
          and not any(c[1] in ("record", "record-stop") for c in RAN), str(RAN))
    o = CRc.stop_screen_recording({})
    check("stop saves and says where", o.ok and ["zeta-screenshot", "record-stop"] in RAN and "rec.mp4" in o.message,
          o.message)
    RAN.clear()
    o = CRc.stop_screen_recording({})
    check("stop with nothing running", o.ok and o.data.get("already") and ["zeta-screenshot", "record-stop"] not in RAN)

with mock.patch.object(S, "run", lambda cmd, timeout=10, **k: (0, json.dumps({"recording": False}), "")), \
        mock.patch.object(S, "wait", lambda cond, seconds, step=0.2: cond()):
    o = CRc.start_screen_recording({})
    check("a recording that does not start is said", not o.ok, o.message)

# ================================================================ latest download
DL = os.path.join(TMP, "Downloads")
os.makedirs(DL)
now = time.time()
for name, age in (("old.pdf", 300), ("new.zip", 10), ("partial.iso.part", 1), (".hidden", 0)):
    with open(os.path.join(DL, name), "w") as f:
        f.write("x")
    os.utime(os.path.join(DL, name), (now - age, now - age))
os.makedirs(os.path.join(DL, "a folder"))
check("newest file, partial and hidden ones skipped", CRe.newest_file(DL) == os.path.join(DL, "new.zip"),
      str(CRe.newest_file(DL)))
check("an empty folder has none", CRe.newest_file(os.path.join(DL, "a folder")) is None)
check("a missing folder has none", CRe.newest_file(os.path.join(TMP, "nope")) is None)
OPENED = []
with mock.patch.object(CRe, "folder_of", lambda place: DL if place == "downloads" else None), \
        mock.patch.object(CRe, "open_file", lambda args: OPENED.append(args["item"]) or C.Outcome(True, "opened")):
    o = CRe.open_latest_download({})
    check("opens the newest download", o.ok and OPENED == [os.path.join(DL, "new.zip")], str(OPENED))
    from intelligence import guest  # noqa: E402
    with mock.patch.object(guest, "active", lambda: True):
        o = CRe.open_latest_download({})
        check("guest mode: the owner's downloads are not shown", not o.ok and len(OPENED) == 1, o.message)
with mock.patch.object(CRe, "folder_of", lambda place: None):
    check("no Downloads folder is said", not CRe.open_latest_download({}).ok)

print("test_voice_actions: %d passed, %d failed" % (passed, failed))
if failed:
    sys.exit(1)
print("OK")
