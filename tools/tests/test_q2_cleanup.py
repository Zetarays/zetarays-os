#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for the 6.0 cleanup Q2: processes, Hyprland queries, palette, the
two behaviour fixes it carries.

  - «open the latest download» never picks an unfinished download: the tidy's
    rule (tidy.is_partial: «.aria2», «.!ut», «.filepart», the empty file next
    to «name.part»...), not a shorter list of its own;
  - the tidy reads a photo's date like Photos (system/photos.py): a blank
    DateTimeOriginal falls back to DateTimeDigitized / DateTime, impossible
    and future dates are not believed, fill bytes before the EXIF segment;
  - system.run c_locale (auto, True, False) and system.spawn cwd;
  - system/hypr_ipc.py: signature() with and without any_instance (the rule
    agent/state.py and zeta-switcher had), request_json_any through a fake
    Hyprland socket, query_json with its hyprctl fallback;
  - one fallback palette (ui/theme.py) for the panels, launcher and search;
  - context_menu.action_block gives the same block of the template as the
    regular expressions zeta-quicklook and zeta-admin-paste used.

No Hyprland, no GTK: a fake socket and a fake hyprctl.

    python3 tools/tests/test_q2_cleanup.py
"""
import json
import os
import re
import socket
import struct
import sys
import tempfile
import threading
import time
from datetime import datetime
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
CHROOT = os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot")
ZETA = os.path.join(CHROOT, "usr", "lib", "zeta")
sys.path.insert(0, ZETA)
os.environ.setdefault("ZETA_I18N_DATA", os.path.join(CHROOT, "usr", "share", "zeta", "i18n-data"))
for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LC_TIME"):
    os.environ.pop(name, None)
os.environ["LANG"] = "C"
os.environ.pop("HYPRLAND_INSTANCE_SIGNATURE", None)
TMP = os.path.realpath(tempfile.mkdtemp(prefix="zq2-"))     # short: AF_UNIX paths are limited
os.environ["HOME"] = TMP
os.environ["XDG_RUNTIME_DIR"] = os.path.join(TMP, "run")
os.makedirs(os.environ["XDG_RUNTIME_DIR"])

passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
        print("OK  ", name)
    else:
        failed += 1
        print("FAIL", name, detail)


# ================================================================ (a) latest download
from intelligence.agent import cap_recent  # noqa: E402

DL = os.path.join(TMP, "Downloads")
os.makedirs(DL)
NOW = time.time()
for name, age in (("done.pdf", 300), ("film.mkv", 1), ("film.mkv.part", 2), ("disk.iso.aria2", 3),
                  ("song.mp3.!ut", 4), ("photo.jpg.filepart", 5), ("app.temp", 6)):
    with open(os.path.join(DL, name), "w") as f:
        f.write("x")
    os.utime(os.path.join(DL, name), (NOW - age, NOW - age))
check("latest download: the empty file next to «.part» and «.aria2», «.!ut», «.filepart», "
      "«.temp» are skipped", cap_recent.newest_file(DL) == os.path.join(DL, "done.pdf"),
      cap_recent.newest_file(DL))
os.remove(os.path.join(DL, "film.mkv.part"))
check("latest download: the same file once the download ended",
      cap_recent.newest_file(DL) == os.path.join(DL, "film.mkv"), cap_recent.newest_file(DL))

# ================================================================ (b) the photo's date
from intelligence import tidy  # noqa: E402
from system import photos  # noqa: E402


def ifd(entries, start):
    """One little-endian IFD at offset `start` with ASCII values after it."""
    out = struct.pack("<H", len(entries))
    data, data_at = b"", start + 2 + 12 * len(entries) + 4
    for tag, value in entries:
        if isinstance(value, int):
            out += struct.pack("<HHII", tag, 4, 1, value)
        else:
            raw = value + b"\0"
            out += struct.pack("<HHII", tag, 2, len(raw), data_at + len(data))
            data += raw
    return out + struct.pack("<I", 0) + data


def jpeg(original=None, digitized=None, plain=None, fill=False):
    exif = [(t, v) for t, v in ((0x9003, original), (0x9004, digitized)) if v is not None]
    ifd0 = [(0x0132, plain)] if plain is not None else []
    size0 = 2 + 12 * (len(ifd0) + 1) + 4 + (len(plain) + 1 if plain is not None else 0)
    tiff = b"II*\0" + struct.pack("<I", 8) + ifd(ifd0 + [(0x8769, 8 + size0)], 8) + ifd(exif, 8 + size0)
    app1 = b"Exif\0\0" + tiff
    return b"\xff\xd8" + (b"\xff" if fill else b"") + b"\xff\xe1" + struct.pack(">H", len(app1) + 2) + app1 + b"\xff\xd9"


def photo(name, data):
    path = os.path.join(TMP, "photos", name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)
    return path


CASES = [
    ("DateTimeOriginal", jpeg(original=b"2019:07:14 10:00:00", plain=b"2001:01:01 00:00:00"), (2019, 7)),
    ("blank DateTimeOriginal: DateTime", jpeg(original=b"0000:00:00 00:00:00", plain=b"2018:05:01 12:00:00"), (2018, 5)),
    ("only DateTimeDigitized (scanners)", jpeg(digitized=b"2017:03:02 08:00:00"), (2017, 3)),
    ("Original before Digitized", jpeg(original=b"2016:11:30 23:59:59", digitized=b"2017:03:02 08:00:00"), (2016, 11)),
    ("an impossible day is not a date", jpeg(original=b"2019:07:00 10:00:00"), None),
    ("a camera clock in the future: DateTime", jpeg(original=b"2099:01:01 00:00:00", plain=b"2015:08:15 09:00:00"), (2015, 8)),
    ("a fill byte before the EXIF segment", jpeg(original=b"2014:02:03 04:05:06", fill=True), (2014, 2)),
    ("no EXIF", b"\xff\xd8\xff\xd9", None),
]
for label, data, want in CASES:
    p = photo(re.sub(r"\W+", "-", label) + ".jpg", data)
    got = tidy.exif_date(p)
    check("tidy photo date: " + label, got == want, got)
    ts = photos.parse_exif_date(photos.read_exif(p).get("taken", ""))
    same = (datetime.fromtimestamp(ts).year, datetime.fromtimestamp(ts).month) if ts is not None else None
    check("tidy and Photos agree: " + label, got == same, (got, same))
p = photo("month.jpg", jpeg(original=b"0000:00:00 00:00:00", plain=b"2018:05:01 12:00:00"))
check("photo_month from the fallback date", tidy.photo_month(p, NOW)[0] == "2018-05", tidy.photo_month(p, NOW))

# ================================================================ system.run / spawn
import system  # noqa: E402

BIN = os.path.join(TMP, "bin")
os.makedirs(BIN)
for name in ("zeta-q2-env", "q2-env"):
    with open(os.path.join(BIN, name), "w") as f:
        f.write("#!/bin/sh\necho \"${LC_ALL:-unset}\"\n")
    os.chmod(os.path.join(BIN, name), 0o755)
ENV, ZENV = os.path.join(BIN, "q2-env"), os.path.join(BIN, "zeta-q2-env")
check("run: a system tool answers in C.UTF-8", system.run([ENV]).strip() == "C.UTF-8")
check("run: a zeta- program keeps the user's language", system.run([ZENV]).strip() == "unset")
check("run c_locale=False: the user's language", system.run([ENV], c_locale=False).strip() == "unset")
check("run c_locale=True: C.UTF-8 also for zeta-", system.run([ZENV], c_locale=True).strip() == "C.UTF-8")
check("run check=True: None on a failure", system.run(["sh", "-c", "exit 3"], check=True, c_locale=False) is None)
check("run: a missing command is empty", system.run([os.path.join(BIN, "missing")], c_locale=False) == "")
WHERE = os.path.join(TMP, "spawned-in")
check("spawn with cwd", system.spawn(["sh", "-c", "pwd > %s" % WHERE], cwd=BIN))
for _ in range(100):
    if os.path.exists(WHERE) and os.path.getsize(WHERE):
        break
    time.sleep(0.05)
check("spawn: the program ran in that folder", open(WHERE).read().strip() == os.path.realpath(BIN))
check("spawn: a missing program is False", system.spawn([os.path.join(BIN, "missing")]) is False)

# ================================================================ hypr_ipc
from system import hypr_ipc  # noqa: E402
from intelligence.agent import state as S  # noqa: E402

HYPR = os.path.join(os.environ["XDG_RUNTIME_DIR"], "hypr")
check("no Hyprland folder: no instance", hypr_ipc.signature(any_instance=True) is None)
for sig, when in (("older", NOW - 50), ("newest", NOW - 10)):
    os.makedirs(os.path.join(HYPR, sig))
    os.utime(os.path.join(HYPR, sig), (when, when))
check("no signature: none for the session's callers", hypr_ipc.signature() is None)
check("no signature: the newest instance with any_instance", hypr_ipc.signature(any_instance=True) == "newest")
os.environ["HYPRLAND_INSTANCE_SIGNATURE"] = "older"
check("the session's own instance first", hypr_ipc.signature(any_instance=True) == "older")
check("the session's own instance (session callers)", hypr_ipc.signature() == "older")
os.environ["HYPRLAND_INSTANCE_SIGNATURE"] = "gone"
check("a signature that is gone: the newest with any_instance", hypr_ipc.signature(any_instance=True) == "newest")
check("a signature that is gone: kept for the session's callers", hypr_ipc.signature() == "gone")
os.environ["HYPRLAND_INSTANCE_SIGNATURE"] = "../evil"
check("a signature with a slash is never used", hypr_ipc.signature() is None and
      hypr_ipc.signature(any_instance=True) == "newest")
check("state._signature is the any_instance rule", S._signature() == "newest")
os.environ.pop("HYPRLAND_INSTANCE_SIGNATURE")

# a fake Hyprland on the newest instance: one request per connection
REPLIES = {"j/clients": json.dumps([{"address": "0xa1"}]), "j/version": "{}", "j/broken": "not json",
           "dispatch x": "ok"}
SEEN = []
server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
server.bind(os.path.join(HYPR, "newest", ".socket.sock"))
server.listen(8)
server.settimeout(0.2)
stop = threading.Event()


def serve():
    while not stop.is_set():
        try:
            conn, _ = server.accept()
        except OSError:
            continue
        with conn:
            msg = conn.recv(4096).decode()
            SEEN.append(msg)
            conn.sendall(REPLIES.get(msg, "").encode())


thread = threading.Thread(target=serve, daemon=True)
thread.start()
try:
    check("request_json_any: the newest instance answers", hypr_ipc.request_json_any("clients") == [{"address": "0xa1"}])
    check("request_json_any: not JSON is None", hypr_ipc.request_json_any("broken") is None)
    check("request_json_any: an empty answer is None", hypr_ipc.request_json_any("nothing") is None)
    check("state.hypr_json through hypr_ipc", S.hypr_json("clients") == [{"address": "0xa1"}])
    check("state.dispatch through hypr_ipc", S.dispatch("x") is True)
    check("state.desktop_active", S.desktop_active() is True)
    check("the session's callers do not use another instance",
          hypr_ipc.request_json("clients") is hypr_ipc.NO_SOCKET)
finally:
    stop.set()
    thread.join()
    server.close()
check("nothing listening: state.hypr is None", S.hypr("j/clients") is None)


class Ran:
    def __init__(self, code, out):
        self.returncode, self.stdout = code, out


calls = []
with mock.patch.object(hypr_ipc.subprocess, "run", lambda argv, **k: calls.append(argv) or Ran(0, '[{"id": 0}]')):
    got = hypr_ipc.query_json("monitors all")
check("query_json outside a session: hyprctl -j with the arguments",
      calls == [["hyprctl", "-j", "monitors", "all"]] and got == [{"id": 0}], (calls, got))
with mock.patch.object(hypr_ipc.subprocess, "run", lambda argv, **k: Ran(1, "[]")):
    check("query_json: a failing hyprctl is None", hypr_ipc.query_json("monitors") is None)
with mock.patch.object(hypr_ipc.subprocess, "run", lambda argv, **k: Ran(0, "oops")):
    check("query_json: hyprctl text that is not JSON is None", hypr_ipc.query_json("monitors") is None)

# ================================================================ one palette
from ui import theme  # noqa: E402


def text_of(*rel):
    with open(os.path.join(CHROOT, *rel), encoding="utf-8") as f:
        return f.read()


check("the fallback palette is defined once (ui/theme.py)",
      [rel for rel in (("usr", "lib", "zeta", "ui", "popup.py"), ("usr", "local", "bin", "zeta-launcher"),
                       ("usr", "local", "bin", "zeta-search")) if "@define-color" in text_of(*rel)] == [])
check("the panels use ui/theme.py's palette",
      "from ui.theme import FALLBACK as DEFAULT_COLORS" in text_of("usr", "lib", "zeta", "ui", "popup.py")
      and "@define-color surface " in theme.FALLBACK)

# ================================================================ uca.xml blocks
from system import context_menu  # noqa: E402

TEMPLATE = text_of("etc", "skel", ".config", "Thunar", "uca.xml")
uids = re.findall(r"<unique-id>([^<]+)</unique-id>", TEMPLATE)
same = all(context_menu.action_block(TEMPLATE, uid) == re.search(
    r"<action>(?:(?!</action>).)*<unique-id>%s</unique-id>.*?</action>\n" % re.escape(uid), TEMPLATE, re.S).group(0)
    for uid in uids)
check("action_block = the old regular expression for all %d actions of the template" % len(uids), uids and same)
check("action_block: an action that is not there", context_menu.action_block(TEMPLATE, "zeta-nothing") is None)

import shutil  # noqa: E402
shutil.rmtree(TMP, ignore_errors=True)
print("test_q2_cleanup: %d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
