#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA uses the computer: the eyes and hands of a session
(usr/lib/zeta/system/computer_io.py), the "items" and "insert" jobs of the
accessibility worker (system/ui.py, with a fake AT-SPI bus) and the
overlay's commands (usr/libexec/zeta-drive-hud).

Checked: the coordinate mapping (HiDPI scale 2, two monitors, grim pixels,
AT-SPI boxes, 0-1000 model coordinates, pointer moves), the item list (cap,
most useful first, reading order, numbers), the observation hash, the keys
grammar, every mode's hands (guide never acts, background never moves the
pointer, drive moves, clicks, drags, holds and scrolls through zeta-pointer's
commands), held keys (never system keys), replacing a field only after its
whole text is seen selected, password refusals, no typed text in any detail
or command, Esc twice, the user taking over, the session's Hyprland binds
enabled and disabled, the overlay started, hidden for a picture, drawing
ink, the countdown pill (Now, Cancel, time out, Esc twice, overlay gone),
zeta-pointer started at the first pointer action and ended with the session,
and nothing left running after end(). The helper's own protocol is in
test_zeta_pointer.py.

No Hyprland, no AT-SPI, no GTK: fakes stand in for them.

    python3 tools/tests/test_computer_io.py
"""
import importlib.machinery
import importlib.util
import json
import os
import socket
import stat
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import types

HERE = os.path.dirname(os.path.abspath(__file__))
CHROOT = os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot")
sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))
TMP = tempfile.mkdtemp(prefix="zc-")
os.environ["XDG_RUNTIME_DIR"] = TMP
os.environ["HOME"] = TMP
os.environ.pop("HYPRLAND_INSTANCE_SIGNATURE", None)
for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES"):
    os.environ.pop(name, None)
os.environ["LANG"] = "C"

from system import capture  # noqa: E402
from system import computer_io as C  # noqa: E402
from system import ui  # noqa: E402

failed = 0


def check(name, cond, detail=""):
    global failed
    print(("ok    " if cond else "FAIL  ") + name + ("" if cond else "  " + repr(detail)))
    if not cond:
        failed += 1


# ------------------------------------------------------------ coordinates
# A VM at scale 2 (2560x1600 physical = 1280x800 logical) and a second
# monitor at scale 1 on its right.
HYPR_MONITORS = [
    {"name": "Virtual-1", "x": 0, "y": 0, "width": 2560, "height": 1600, "scale": 2.0, "transform": 0,
     "focused": True, "activeWorkspace": {"id": 1}},
    {"name": "HDMI-A-1", "x": 1280, "y": 0, "width": 1920, "height": 1080, "scale": 1.0, "transform": 0,
     "focused": False, "activeWorkspace": {"id": 2}},
]
MONS = capture.monitor_rects(HYPR_MONITORS)
check("monitor rect: logical size and scale", MONS[0]["w"] == 1280 and MONS[0]["h"] == 800
      and MONS[0]["scale"] == 2.0 and MONS[1]["x"] == 1280, MONS)

WIN = {"address": "0xa1", "class": "org.gnome.TextEditor", "title": "Notes", "pid": 42,
       "at": [100, 50], "size": [800, 600]}
frame, mon = C.frame_of(WIN, MONS)
check("frame: the window", frame == {"x": 100, "y": 50, "w": 800, "h": 600} and mon["name"] == "Virtual-1",
      (frame, mon))
check("picture scale: the monitor's (HiDPI 2)", C.image_scale(800, 600, 2.0) == 2.0)
check("picture scale: smaller for a big area", C.image_scale(1280, 800, 2.0) == 1.25)
check("picture scale: never below 0.25", C.image_scale(20000, 100, 1.0) == 0.25)
frame, mon = C.frame_of(WIN, MONS, whole_screen=True)
check("frame: the whole monitor", frame == {"x": 0, "y": 0, "w": 1280, "h": 800})
half_out = dict(WIN, at=[1000, 700], size=[600, 400])
frame, mon = C.frame_of(half_out, MONS)
check("frame: clipped to the monitor of the window's center",
      frame == {"x": 1280, "y": 700, "w": 320, "h": 380} and mon["name"] == "HDMI-A-1", (frame, mon))
check("frame: no monitor", C.frame_of(WIN, []) == (None, None))

OBS = {"frame": [100, 50, 800, 600], "image_scale": 2.0}
check("model 0-1000 -> frame pixels", C.from_normalized(OBS, 500, 500) == (400, 300))
check("model 0-1000 clamped inside", C.from_normalized(OBS, 1000, 1000) == (799, 599))
check("frame pixels -> global logical", C.to_screen(OBS, 400, 300) == (500, 350))
# the same point read on the picture: image pixel / image_scale = frame pixel
ix, iy = 800, 600
check("grim pixel / scale = model point", (ix / OBS["image_scale"], iy / OBS["image_scale"]) ==
      C.from_normalized(OBS, 500, 500))
# qwen3.5 grounding: bbox_2d in 0-1000 of the picture it was given (lead's
# measurement); the window is not at the screen origin and the monitor is
# at scale 2: the centre maps through the region, whatever the picture size
check("bbox centre -> global logical (HiDPI 2, window at 100,50)",
      C.rel_box_to_screen([450, 450, 550, 550], OBS) == (500, 350))
check("bbox: the same point for a picture shrunk to the token budget",
      C.rel_box_to_screen([450, 450, 550, 550], dict(OBS, image_size=[448, 336])) ==
      C.rel_box_to_screen([450, 450, 550, 550], dict(OBS, image_size=[1600, 1200])))
OBS_RIGHT = {"frame": [1320, 30, 640, 480], "image_scale": 1.0}
check("bbox on the second monitor (scale 1, right of a scale-2 one)",
      C.rel_box_to_screen([0, 0, 100, 100], OBS_RIGHT) == (1352, 54))
check("bbox corner stays inside", C.rel_box_to_screen([990, 990, 1000, 1000], OBS) == (896, 647))
check("png size from the header", C.png_size(b"\x89PNG\r\n\x1a\n" + b"\0\0\0\rIHDR" + (1600).to_bytes(4, "big")
                                          + (1200).to_bytes(4, "big")) == [1600, 1200]
      and C.png_size(b"nope") == [0, 0])
check("inside / outside", C.inside(OBS, 0, 0) and not C.inside(OBS, 800, 10) and not C.inside(OBS, -1, 5))

# AT-SPI boxes (window coordinates) -> frame pixels -> pointer
raw = [{"path": [0], "role": "push button", "name": "Save", "state": "", "rank": 0, "box": [30, 20, 80, 30]},
       {"path": [1], "role": "push button", "name": "Gone", "state": "", "rank": 0, "box": [900, 20, 80, 30]},
       {"path": [2], "role": "link", "name": "Edge", "state": "", "rank": 3, "box": [-10, 100, 40, 20]}]
items = C.place_items(raw, (0, 0), (800, 600))
check("items: outside dropped, edge clipped", [it["name"] for it in items] == ["Save", "Edge"]
      and items[1]["box"] == [0, 100, 30, 20], items)
screen_items = C.place_items(raw[:1], (100, 50), (1280, 800))
check("items on the whole screen: the window's place added", screen_items[0]["box"] == [130, 70, 80, 30])
check("item center -> pointer (global logical)", C.to_screen(OBS, *C.center(items[0])) == (170, 85))

many = [{"path": [i], "role": "list item", "name": "row %d" % i, "state": "", "rank": 7,
         "box": [10, 10 + i * 3, 100, 3]} for i in range(200)]
many.append({"path": [999], "role": "text", "name": "Search", "state": "focused editable", "rank": 0,
             "box": [10, 700, 200, 30]})
many.append({"path": [998], "role": "push button", "name": "", "state": "", "rank": 0, "box": [5, 5, 4, 4]})
many.append({"path": [997], "role": "push button", "name": "Off", "state": "disabled", "rank": 0,
             "box": [5, 300, 20, 20]})
kept = C.place_items(many, (0, 0), (800, 800))
check("items: capped at ITEMS_MAX", len(kept) == C.ITEMS_MAX, len(kept))
check("items: the focused one is kept", any(it["name"] == "Search" for it in kept))
check("items: numbered 1..N in reading order",
      [it["n"] for it in kept] == list(range(1, len(kept) + 1))
      and all((a["box"][1] // 10, a["box"][0]) <= (b["box"][1] // 10, b["box"][0]) for a, b in zip(kept, kept[1:])))
check("items: no internal rank left", all("rank" not in it for it in kept))

h1 = C.observation_hash(WIN, [1, 2, 3, 4], items, "text")
h2 = C.observation_hash(dict(WIN), [1, 2, 3, 4], [dict(it) for it in items], "text")
changed = [dict(it) for it in items]
changed[0]["state"] = "focused"
check("hash: same frame, same hash", h1 == h2)
check("hash: a state changes it", h1 != C.observation_hash(WIN, [1, 2, 3, 4], changed, "text"))
check("hash: the picture changes it", h1 != C.observation_hash(WIN, [1, 2, 3, 4], items, "text", b"png"))

# ------------------------------------------------------------ keys and events
for keys, want in (("ctrl+s", ("CTRL", "s")), ("Ctrl+Shift+T", ("CTRL SHIFT", "t")), ("enter", ("", "Return")),
                   ("ctrl++", ("CTRL", "plus")), ("alt+F4", ("ALT", "F4")), ("page down", None),
                   ("pagedown", ("", "Page_Down")), ("ctrl+s+x", None), ("hello", None), ("", None),
                   ("ctrl", None), ("super+l", ("SUPER", "l")), ("ctrl+ctrl+a", ("CTRL", "a")),
                   # what the loop's grammar (agent/computer.py _key) writes
                   ("ctrl+Return", ("CTRL", "Return")), ("ctrl+shift+Return", ("CTRL SHIFT", "Return")),
                   ("alt+F4", ("ALT", "F4")), ("F13", ("", "F13")), ("Page_Down", ("", "Page_Down")),
                   ("BackSpace", ("", "BackSpace")), ("A", ("", "a")), ("ctrl+=", ("CTRL", "equal")),
                   ("@", ("", "at")), ("\\", ("", "backslash")), ("ß", None)):
    check("keys %r" % keys, C.keys_to_shortcut(keys) == want, C.keys_to_shortcut(keys))
check("event: Esc", C.parse_event("custom>>zeta-drive esc") == "esc")
check("event: other custom", C.parse_event("custom>>zeta-drive boom") is None)
check("event: other Hyprland event", C.parse_event("activewindow>>foot,~") is None)

# ------------------------------------------------------------ the user
w = C.Watch()
check("Esc once: nothing", w.event("esc", 10.0) is None)
check("Esc twice: stop", w.event("esc", 10.4) == "stop" and w.stop)
w = C.Watch()
w.event("esc", 10.0)
check("Esc twice too slowly: nothing", w.event("esc", 10.9) is None)
w = C.Watch()
w.own_begin()
check("ZETA typing: its keys are not the user's", w.event("key", 1.0) is None)
w.event("esc", 1.1)
check("Esc twice works while ZETA types", w.event("esc", 1.3) == "stop")
w.own_end(2.0, cursor=(500, 350))
check("just after ZETA acted: still its own", w.event("click", 2.2) is None)
check("then a key is the user's", w.event("key", 2.5) == "took")
check("user_took_over says it once", w.taken() and not w.taken())
check("pointer still: nothing", w.cursor_at((502, 351), 3.0) is None)
check("pointer moved by the user: took over", w.cursor_at((560, 351), 3.2) == "took" and w.taken())
w.own_begin()
check("pointer moved by ZETA: not the user", w.cursor_at((10, 10), 3.4) is None)
w.own_end(3.5, cursor=(10, 10))
check("after ZETA's move the new place counts", w.cursor_at((11, 10), 4.5) is None and not w.taken())

# ------------------------------------------------------------ Lua binds
on, off = C.WATCH_ON, C.WATCH_OFF
check("binds: Esc, keys and buttons, non-consuming, not eating keys",
      "watch('Escape', 'esc')" in on and "non_consuming = true" in on and "ignore_mods = true" in on
      and "'mouse:272'" in on and "'a'" in on and "'Return'" in on)
check("binds: created once, disabled, enabled for the session",
      on.startswith("if not zeta_drive then") and "b:set_enabled(false)" in on
      and on.endswith("zeta_drive.set(true)"))
check("binds: never removed (remove() would delete Escape of read-aloud)",
      ":remove(" not in on + off and "unbind" not in on + off)
check("binds: a 15-minute timer turns them off even if ZETA dies",
      "timeout = 900000" in on and "d.timer:set_enabled(false)" in on)
check("binds: counted, off at the end of the last user (AUD-4a L2)",
      "zeta_drive.users = (zeta_drive.users or 0) + 1" in on and off.startswith("if zeta_drive then")
      and "zeta_drive.users <= 0" in off and "zeta_drive.set(false)" in off and "d.users = 0 d.set(false)" in on)
check("binds: balanced Lua", on.count("(") == on.count(")") and on.count("{") == on.count("}")
      and on.count("'") % 2 == 0)

# ------------------------------------------------------------ hands
LOG = []


def fake(name, result=None):
    def f(*args, **kwargs):
        LOG.append((name, args, kwargs))
        return result(*args, **kwargs) if callable(result) else result
    return f


UI_REPLY = {"ok": True}
POINTER_REPLY = [""]
C._ui = fake("ui", lambda *a, **k: dict(UI_REPLY))
C._dispatch = fake("dispatch", True)
REAL_POINTER = C._pointer
C._pointer = fake("pointer", lambda command: POINTER_REPLY[0])
C._monitors = lambda: MONS
C._type = fake("type", True)
C._focus = fake("focus", True)
C._open_app = fake("open", "opened")
C._clients = fake("clients", lambda: [dict(WIN)])
C._active_address = fake("active", "0xa1")
C._locked = fake("locked", False)

OBS_W = {"frame": [100, 50, 800, 600], "image_scale": 2.0, "window": dict(WIN),
         "items": [{"n": 1, "path": [0, 1], "role": "push button", "name": "Send", "state": "", "box": [30, 20, 80, 30]},
                   {"n": 2, "path": [0, 2], "role": "text", "name": "Subject", "state": "focused editable",
                    "box": [30, 60, 300, 30]},
                   {"n": 3, "path": [0, 3], "role": "password text", "name": "Password", "state": "password",
                    "box": [30, 100, 300, 30]}]}
SECRET = "my secret words"


def kinds():
    return [e[0] for e in LOG]


LOG.clear()
for verb in ("press", "click", "type", "key", "scroll", "open", "focus", "double", "right", "drag"):
    C.act({"verb": verb, "n": 1, "x": 10, "y": 10, "text": SECRET, "keys": "ctrl+s", "app": "x",
           "title": "x"}, OBS_W, "guide")
check("guide: never acts", [k for k in kinds() if k != "clients"] == [], LOG)
LOG.clear()
for verb in ("hold", "release", "move"):
    C.act({"verb": verb, "x": 10, "y": 10, "keys": "shift", "button": "left"}, OBS_W, "guide")
check("guide: never holds, releases or moves", [k for k in kinds() if k != "clients"] == [], LOG)

LOG.clear()
check("background: no pointer", C.act({"verb": "click", "x": 10, "y": 10}, OBS_W, "background")
      == (False, "needs-drive") and not LOG)
for verb in ("drag", "hold", "release", "move"):
    check("background: no %s" % verb, C.act({"verb": verb, "x": 1, "y": 1, "x2": 5, "y2": 5, "keys": "shift"},
                                            OBS_W, "background") == (False, "needs-drive") and not LOG)
check("background: scroll sideways needs the wheel", C.act({"verb": "scroll", "direction": "left"}, OBS_W,
                                                           "background") == (False, "needs-drive"))
check("unknown verb", C.act({"verb": "dance"}, OBS_W, "drive") == (False, "unknown-action"))

LOG.clear()
ok = C.act({"verb": "press", "n": 1}, OBS_W, "background")
check("press N: the accessibility action, by path and name",
      ok == (True, "pressed") and LOG[0][1][0] == "press" and LOG[0][2] == {"path": [0, 1], "name": "Send"},
      LOG)
LOG.clear()
C.act({"verb": "press", "n": 2}, OBS_W, "background")
check("press on a field: focus, never its action (that would submit)", LOG[0][1][0] == "focus", LOG)
LOG.clear()
check("press a password field: refused", C.act({"verb": "press", "n": 3}, OBS_W, "drive") ==
      (False, "password") and not LOG)
check("press a number that is not there", C.act({"verb": "press", "n": 9}, OBS_W, "drive") ==
      (False, "no-such-item"))
LOG.clear()
C.act({"verb": "press", "name": "send"}, OBS_W, "background")
check("press \"name\": the listed control", LOG[0][2].get("path") == [0, 1], LOG)
LOG.clear()
check("press \"name\" not listed: never searched by name (AUD-4a H2)",
      C.act({"verb": "press", "name": "Archive"}, OBS_W, "background") == (False, "no-such-item") and not LOG, LOG)
check("press a partial name: no element (AUD-4a H2)",
      C.act({"verb": "press", "name": "Sen"}, OBS_W, "background") == (False, "no-such-item") and not LOG, LOG)
check("press N with a name that is not element N's: refused",
      C.act({"verb": "press", "n": 1, "name": "Subject"}, OBS_W, "background") == (False, "no-such-item")
      and not LOG, LOG)

LOG.clear()
UI_REPLY = {"ok": False, "error": "no-action"}
ok = C.act({"verb": "press", "n": 1}, OBS_W, "drive")
check("drive: no accessibility action -> click the center",
      ok == (True, "clicked") and [e[1][0] for e in LOG if e[0] == "pointer"] ==
      ["move 170 85 3200 1080", "click left 1"], LOG)
LOG.clear()
check("background: no accessibility action -> no click", C.act({"verb": "press", "n": 1}, OBS_W, "background")
      == (False, "failed") and "pointer" not in kinds())
UI_REPLY = {"ok": True}

TYPED_LOG = []
LOG.clear()
ok = C.act({"verb": "type", "text": SECRET}, OBS_W, "background")
check("background type: inserted at the cursor of the focused field",
      ok == (True, "typed") and LOG[-1][1][0] == "insert" and LOG[-1][2]["path"] == [0, 2], LOG)
LOG.clear()
ok = C.act({"verb": "type", "text": SECRET}, OBS_W, "drive")
check("drive type: typed into the window in front", ok == (True, "typed") and LOG[-1][0] == "type", LOG)
LONG = "x" * (C.TYPE_CHUNK * 2 + 5)
LOG.clear()
ok = C.act({"verb": "type", "text": LONG}, OBS_W, "drive")
typed = [e[1][0] for e in LOG if e[0] == "type"]
check("drive type: in pieces, the window checked before each", ok == (True, "typed") and "".join(typed) == LONG
      and len(typed) == 3 and sum(1 for e in LOG if e[0] == "locked") == 3, LOG)
LOG.clear()
C._locked = fake("locked", lambda: sum(1 for e in LOG if e[0] == "type") >= 1)
ok = C.act({"verb": "type", "text": LONG}, OBS_W, "drive")
check("drive type: the lock screen comes up while typing: not one key more", ok == (False, "interrupted")
      and len([e for e in LOG if e[0] == "type"]) == 1 and C.explain("interrupted"), LOG)
C._locked = fake("locked", False)
LOG.clear()
C._active_address = fake("active", lambda: "0xa1" if not any(e[0] == "type" for e in LOG) else "0xbad")
ok = C.act({"verb": "type", "text": LONG}, OBS_W, "drive")
check("drive type: a password prompt takes the keyboard while typing: stopped", ok == (False, "interrupted")
      and len([e for e in LOG if e[0] == "type"]) == 1, LOG)
C._active_address = fake("active", "0xa1")
TYPED_LOG += LOG
pw = dict(OBS_W, items=[dict(OBS_W["items"][2], state="focused password")])
LOG.clear()
TYPED_LOG += LOG
check("type into a password field: refused", C.act({"verb": "type", "text": SECRET}, pw, "drive")
      == (False, "password") and "type" not in kinds() and "ui" not in kinds())
check("background type without a field", C.act({"verb": "type", "text": "x"}, dict(OBS_W, items=[]),
                                               "background") == (False, "no-field"))
LOG.clear()
ok = C.act({"verb": "type", "text": SECRET, "n": 2, "replace": True}, OBS_W, "background")
check("background replace: the field's whole text, through the check of system/ui.py",
      ok == (True, "typed") and LOG[-1][1][0] == "replace" and LOG[-1][2]["path"] == [0, 2], LOG)
UI_REPLY = {"ok": False, "error": "not-selected"}
check("background replace: not all of it selected -> nothing replaced",
      C.act({"verb": "type", "text": "x", "n": 2, "replace": True}, OBS_W, "background") == (False, "not-selected"))
LOG.clear()
check("drive replace: not all of it selected -> nothing typed",
      C.act({"verb": "type", "text": "x", "n": 2, "replace": True}, OBS_W, "drive") == (False, "not-selected")
      and "type" not in kinds())
UI_REPLY = {"ok": True}
LOG.clear()
ok = C.act({"verb": "type", "text": SECRET, "n": 2, "replace": True}, OBS_W, "drive")
check("drive replace: the whole text selected and read back, then typed over it",
      ok == (True, "typed") and [e[1][0] if e[0] == "ui" else e[0] for e in LOG if e[0] in ("ui", "type")]
      == ["select", "type"], LOG)
TYPED_LOG += LOG
LOG.clear()
ok = C.act({"verb": "type", "text": "x", "n": 2}, OBS_W, "drive")
check("drive type into field N: the cursor put there first", ok == (True, "typed")
      and [e[1][0] for e in LOG if e[0] == "ui"] == ["focus"], LOG)
check("type into a field that is not listed", C.act({"verb": "type", "text": "x", "n": 9}, OBS_W, "drive")
      == (False, "no-such-item"))
check("type into field N, a password", C.act({"verb": "type", "text": "x", "n": 3}, OBS_W, "background")
      == (False, "password"))
check("drive replace without an accessible field: refused",
      C.act({"verb": "type", "text": "x", "replace": True}, dict(OBS_W, items=[]), "drive") == (False, "not-selected"))
LOG.clear()
check("focus N: the control gets the cursor", C.act({"verb": "focus", "n": 2}, OBS_W, "background")
      == (True, "focused") and LOG[-1][1][0] == "focus" and LOG[-1][2]["path"] == [0, 2])
check("focus N: never a password field", C.act({"verb": "focus", "n": 3}, OBS_W, "background") == (False, "password"))

LOG.clear()
ok = C.act({"verb": "key", "keys": "ctrl+s"}, OBS_W, "background")
check("key: send_shortcut to that window only", ok == (True, "sent") and LOG[-1][1][0] ==
      'hl.dsp.send_shortcut({ mods = "CTRL", key = "s", window = "address:0xa1" })', LOG)
check("key: unknown keys", C.act({"verb": "key", "keys": "ctrl+banana"}, OBS_W, "drive") == (False, "bad-keys"))
check("key: no window address", C.act({"verb": "key", "keys": "enter"}, dict(OBS_W, window=None), "drive")
      == (False, "failed"))

# second monitor at scale 1, window frame there: pointer goes to global logical
OBS2 = dict(OBS_W, frame=[1280 + 40, 30, 640, 480], window=dict(WIN, at=[1320, 30], size=[640, 480]))
C._clients = fake("clients", lambda: [dict(OBS2["window"])])


def sent():
    return [e[1][0] for e in LOG if e[0] == "pointer"]


LOG.clear()
ok = C.act({"verb": "double", "x": 100, "y": 200}, OBS2, "drive")
check("double click: absolute move over the box around both monitors, two clicks at once",
      ok == (True, "clicked") and sent() == ["move 1420 230 3200 1080", "click left 2"], LOG)
LOG.clear()
C.act({"verb": "right", "x": 1, "y": 1}, OBS2, "drive")
check("right click", sent()[-1:] == ["click right 1"], LOG)
LOG.clear()
C.act({"verb": "click", "x": 1, "y": 1, "button": "middle", "times": 3}, OBS2, "drive")
check("middle triple click", sent()[-1:] == ["click middle 3"], LOG)
LOG.clear()
C.act({"verb": "click", "x": 1, "y": 1, "times": 9}, OBS2, "drive")
check("at most a triple click", sent()[-1:] == ["click left 3"], LOG)
check("unknown button", C.act({"verb": "click", "x": 1, "y": 1, "button": "thumb"}, OBS2, "drive")
      == (False, "bad-button"))
LOG.clear()
check("click outside the frame: nothing", C.act({"verb": "click", "x": 700, "y": 10}, OBS2, "drive")
      == (False, "outside") and not sent())
C._clients = fake("clients", lambda: [dict(OBS2["window"], at=[0, 0])])
check("the window moved since the look: changed", C.act({"verb": "click", "x": 5, "y": 5}, OBS2, "drive")
      == (False, "changed"))
C._clients = fake("clients", lambda: [dict(OBS2["window"])])
POINTER_REPLY[0] = "no-pointer-tool"
check("zeta-pointer missing", C.act({"verb": "click", "x": 5, "y": 5}, OBS2, "drive") == (False, "no-pointer-tool"))
POINTER_REPLY[0] = ""
LOG.clear()
check("move only", C.act({"verb": "move", "x": 5, "y": 6}, OBS2, "drive") == (True, "moved")
      and sent() == ["move 1325 36 3200 1080"])

LOG.clear()
ok = C.act({"verb": "drag", "x": 100, "y": 200, "x2": 300, "y2": 100}, OBS2, "drive")
path = ["move %d %d 3200 1080" % p for p in C.drag_path((1420, 230), (1620, 130))]
check("drag: to the start, press, %d steps, release at the end" % C.DRAG_STEPS,
      ok == (True, "dragged") and sent() == ["move 1420 230 3200 1080", "down left"] + path + ["up left"]
      and path[-1] == "move 1620 130 3200 1080", sent())
LOG.clear()
C.act({"verb": "drag", "x": 1, "y": 1, "x2": 9, "y2": 9, "button": "middle"}, OBS2, "drive")
check("drag with the middle button", sent()[1] == "down middle" and sent()[-1] == "up middle", sent())
LOG.clear()
check("drag to outside the window: nothing", C.act({"verb": "drag", "x": 1, "y": 1, "x2": 900, "y2": 9},
                                                   OBS2, "drive") == (False, "outside") and not sent())
C._pointer = fake("pointer", lambda command: "failed" if command.startswith("move") and sent()[-2:-1] == ["down left"]
                  else "")
LOG.clear()
check("a drag that fails half way lets the button go", C.act({"verb": "drag", "x": 1, "y": 1, "x2": 9, "y2": 9},
                                                             OBS2, "drive") == (False, "failed")
      and sent()[-1] == "up left", sent())
C._pointer = fake("pointer", lambda command: POINTER_REPLY[0])

LOG.clear()
check("hold the left button at a point", C.act({"verb": "hold", "button": "left", "x": 10, "y": 20}, OBS2, "drive")
      == (True, "held") and sent() == ["move 1330 50 3200 1080", "down left"])
LOG.clear()
check("release it somewhere else (a drag in three lines)",
      C.act({"verb": "release", "button": "left", "x": 50, "y": 60}, OBS2, "drive") == (True, "released")
      and sent() == ["move 1370 90 3200 1080", "up left"])
LOG.clear()
check("hold keys", C.act({"verb": "hold", "keys": "ctrl+shift"}, OBS2, "drive") == (True, "held")
      and sent() == ["keydown Control_L", "keydown Shift_L"])
LOG.clear()
check("release keys", C.act({"verb": "release", "keys": "ctrl+shift"}, OBS2, "drive") == (True, "released")
      and sent() == ["keyup Shift_L", "keyup Control_L"])
LOG.clear()
check("release with nothing named: everything", C.act({"verb": "release"}, OBS2, "drive") == (True, "released")
      and sent() == ["release"])
LOG.clear()
for keys in ("super", "escape", "ctrl+alt", "shift+tab", "F4", "win+l"):
    check("never held: %s" % keys, C.act({"verb": "hold", "keys": keys}, OBS2, "drive") == (False, "system-keys")
          and not sent())
check("hold unknown keys", C.act({"verb": "hold", "keys": "a+b"}, OBS2, "drive") == (False, "bad-keys"))
# one allowlist with the grammar (AUD-4a): modifiers, space and arrows; never a key that types, confirms or deletes
for keys, held, want in (("shift", (), (["Shift_L"], "")), ("Ctrl+A", (), ([], "bad-keys")),
                         ("alt+Left", (), (["Alt_L", "Left"], "")), ("enter", (), ([], "bad-keys")),
                         ("space", (), (["space"], "")), ("delete", (), ([], "bad-keys")),
                         ("pgdn", (), ([], "bad-keys")), ("shift+shift", (), (["Shift_L"], "")),
                         ("alt", ("Control_L",), ([], "system-keys")), ("ctrl", ("Shift_L",), (["Control_L"], "")),
                         ("", (), ([], "bad-keys")), ("ctrl+plus", (), ([], "bad-keys")),
                         ("meta", (), ([], "system-keys")), ("f12", (), ([], "system-keys"))):
    check("hold keys %r with %r held" % (keys, held), C.hold_keysyms(keys, held) == want, C.hold_keysyms(keys, held))

LOG.clear()
C.act({"verb": "scroll", "direction": "down", "amount": 3}, OBS2, "drive")
check("drive scroll: the wheel in the middle of the frame", sent() == ["move 1640 270 3200 1080", "scroll 3 0"],
      LOG)
LOG.clear()
C.act({"verb": "scroll", "direction": "up"}, OBS2, "drive")
check("drive scroll up", sent()[-1:] == ["scroll -5 0"], LOG)
LOG.clear()
C.act({"verb": "scroll", "direction": "right", "amount": 99}, OBS2, "drive")
check("drive scroll right, at most SCROLL_MAX", sent()[-1:] == ["scroll 0 %d" % C.SCROLL_MAX], LOG)
LOG.clear()
C.act({"verb": "scroll", "direction": "down", "amount": 12}, OBS2, "background")
check("background scroll: Page Down keys, no pointer", kinds().count("dispatch") == 3 and "pointer" not in kinds()
      and all("Page_Down" in e[1][0] for e in LOG if e[0] == "dispatch"), LOG)

check("layout box: around both monitors", C.layout_box(MONS) == (0, 0, 3200, 1080) and C.layout_box([]) is None)
left = [{"x": -1920, "y": 200, "w": 1920, "h": 1080}, {"x": 0, "y": 0, "w": 1280, "h": 800}]
check("layout box: a monitor on the left, lower", C.layout_box(left) == (-1920, 0, 3200, 1280))
check("move command: relative to the box, kept inside", C.move_command((-1920, 0, 3200, 1280), -1900, 300)
      == "move 20 300 3200 1280" and C.move_command((0, 0, 100, 100), 500, -5) == "move 100 0 100 100")
check("drag path: ends at the end, even steps", C.drag_path((0, 0), (100, 50), 4) ==
      [(25, 12), (50, 25), (75, 38), (100, 50)], C.drag_path((0, 0), (100, 50), 4))

check("open app", C.act({"verb": "open", "app": "Firefox"}, OBS_W, "background") == (True, "opened"))
C._clients = fake("clients", lambda: [dict(WIN), {"address": "0xb2", "class": "firefox-esr",
                                                  "title": "Booking - Mozilla Firefox"},
                                      {"address": "0xc3", "class": "org.zetarays.Core", "title": "Booking"}])
LOG.clear()
ok = C.act({"verb": "focus", "title": "booking"}, OBS_W, "background")
check("focus window: by title, never ZETA's own", ok == (True, "focused") and ("focus", ("0xb2",), {}) in LOG, LOG)
check("focus window: none", C.act({"verb": "focus", "title": "zzz"}, OBS_W, "background") == (False, "no-such-window"))
check("find_window: the window the gate judged, by address (AUD-4a L1)",
      C.find_window("anything", "0xb2")["title"] == "Booking - Mozilla Firefox"
      and C.find_window("Booking", "0xc3") is None and C.find_window("Booking", "0xdead") is None)
LOG.clear()
check("focus window: the address from the loop", C.act({"verb": "focus", "title": "x", "address": "0xb2"}, OBS_W,
                                                       "background") == (True, "focused")
      and ("focus", ("0xb2",), {}) in LOG, LOG)
check("element helpers: one copy (AUD-4a duplicates)",
      C.states({"state": "focused, Editable"}) == {"focused", "editable"} and C.states({"state": ["A"]}) == {"a"}
      and C.is_password({"role": "password text"}) and C.is_password({"role": "entry", "state": "protected"})
      and not C.is_password({"role": "entry"})
      and C.focused({"items": [{"n": 1, "state": ""}, {"n": 2, "state": ["focused"]}]})["n"] == 2)
check("keys: one table, the grammar's names too", C.keys_to_shortcut("ctrl+equal") == ("CTRL", "equal")
      and C.keys_to_shortcut("logo+l") == ("SUPER", "l"))
start = time.monotonic()
check("wait", C.act({"verb": "wait", "seconds": 0.2}, OBS_W, "drive") == (True, "waited")
      and time.monotonic() - start >= 0.19)
check("guide: wait only shows", C.act({"verb": "wait", "seconds": "x"}, OBS_W, "guide") == (True, "shown"))

for code in ("needs-drive", "no-window", "changed", "no-such-item", "disabled", "password",
             "no-field", "outside", "bad-keys", "system-keys", "bad-button", "not-selected", "no-pointer-tool",
             "no-such-app", "open-failed", "no-such-window", "failed", "unknown-action"):
    if not C.explain(code):
        check("explained: " + code, False)
check("every failure code has words", True)
check("success codes have none", C.explain("clicked") == "" and C.explain("typed") == "")
check("typed text only reaches the typing hands, never a Hyprland command",
      all(SECRET not in json.dumps(e, default=str) for e in TYPED_LOG if e[0] not in ("type", "ui")))

# ------------------------------------------------------------ the session
HUD_LOG = os.path.join(TMP, "hud.log")
POINTER_LOG = os.path.join(TMP, "pointer.log")
hud_script = os.path.join(TMP, "fake-hud.py")
with open(hud_script, "w") as f:
    f.write(textwrap.dedent("""
        import json, sys
        log = open(sys.argv[1], "a")
        for line in sys.stdin:
            log.write(line); log.flush()
            c = json.loads(line)
            if c.get("cmd") == "hide":
                print("noise", flush=True)
                print("ack %d" % c["ack"], flush=True)
            if c.get("cmd") == "countdown":
                if c["text"].startswith("say "):
                    print("answer %d %s" % (c["id"] - 1, "now"), flush=True)   # an old one: ignored
                    print("answer %d %s" % (c["id"], c["text"][4:]), flush=True)
                if c["text"] == "die":
                    sys.exit(0)
    """))
pointer_script = os.path.join(TMP, "fake-pointer.py")
with open(pointer_script, "w") as f:
    f.write(textwrap.dedent("""
        import sys
        log = open(sys.argv[1], "a")
        print(sys.argv[2], flush=True)
        for line in sys.stdin:
            log.write(line); log.flush()
            print("ok", flush=True)
        log.write("ended\\n")
    """))

SENT = []
CURSOR = [(640, 400)]
EVENTS = socket.socketpair()


def hypr(msg, timeout=3.0):
    SENT.append(msg)
    return "ok"


def popen(*argv):
    return C.Pipe(subprocess.Popen([sys.executable] + list(argv), stdin=-1, stdout=-1, text=True, bufsize=1))


C._hypr = hypr
C._monitors = lambda: MONS
C._target_window = lambda: dict(WIN)
C._cursor = lambda: CURSOR[0]
C._events_socket = lambda: EVENTS[0]
C._start_hud = lambda: popen(hud_script, HUD_LOG)
POINTERS = []
C._start_pointer = lambda: POINTERS.append(1) or popen(pointer_script, POINTER_LOG, "ready")
C._pointer = REAL_POINTER
C._grab = fake("grab", b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR" + (1600).to_bytes(4, "big") + (1200).to_bytes(4, "big"))
UI_ITEMS = {"ok": True, "app": "gedit", "title": "Notes", "frame": [0, 0, 800, 600], "text": "Hello",
            "items": [{"path": [0], "role": "push button", "name": "Save", "state": "", "rank": 0,
                       "box": [30, 20, 80, 30]}]}
C._ui = fake("ui", lambda *a, **k: dict(UI_ITEMS))
C._clients = lambda: [dict(WIN)]

threads_before = threading.active_count()
check("countdown without a session: the caller asks another way", C.countdown(None, "x", 3) is None)
stops = []
s = C.begin(lambda: stops.append(1), mode="guide")
check("begin: the binds enabled through eval", SENT and SENT[0] == "eval " + C.WATCH_ON and s.esc_bound)
check("begin: the watcher runs", s.thread.is_alive())
check("begin: the overlay runs on the window's monitor", s.hud is not None and s.hud.alive()
      and s.monitor["name"] == "Virtual-1")
check("begin: zeta-pointer is not started", not POINTERS and s.pointer is None)
C.status(s, "Step 2 of 5: open   the menu")

obs = C.observe(want_image=True)
check("observe: items in frame pixels, numbered", obs["items"][0]["n"] == 1
      and obs["items"][0]["box"] == [30, 20, 80, 30] and obs["frame"] == [100, 50, 800, 600], obs)
check("observe: window, screen, scale, text", obs["window"]["address"] == "0xa1" and obs["screen"] == [1280, 800]
      and obs["image_scale"] == 2.0 and obs["image_size"] == [1600, 1200] and obs["text"] == "Hello"
      and obs["a11y"])
check("observe: grim on the window region at the monitor scale",
      LOG[-1][0] == "grab" and LOG[-1][1][0] == {"geometry": "100,50 800x600", "scale": 2.0}, LOG[-1])
check("observe: picture private in the runtime folder", obs["image"] and
      stat.S_IMODE(os.stat(obs["image"]).st_mode) == 0o600)
check("observe: same screen, same hash", C.observe(want_image=True)["hash"] == obs["hash"])

ok = C.act({"verb": "press", "n": 1}, obs, "guide")
oks = [ok,
       C.act({"verb": "click", "x": 400, "y": 300}, obs, "guide"),
       C.act({"verb": "drag", "x": 10, "y": 10, "x2": 400, "y2": 300}, obs, "guide"),
       C.act({"verb": "type", "text": "Hello  there"}, dict(obs, items=[dict(obs["items"][0], state="focused")]),
             "guide"),
       C.act({"verb": "circle", "n": 1, "text": "Save here"}, obs, "drive"),
       C.act({"verb": "arrow", "x": 400, "y": 300}, obs, "background"),
       C.act({"verb": "highlight", "box": [0, 0, 50, 20]}, obs, "drive"),
       C.act({"verb": "clear"}, obs, "drive")]
check("ink: shown in every mode", all(o == (True, "shown") for o in oks), oks)
check("ink: nothing outside the window, no such control",
      C.act({"verb": "point", "x": 900, "y": 10}, obs, "guide") == (False, "outside")
      and C.act({"verb": "circle", "n": 7}, obs, "guide") == (False, "no-such-item")
      and C.act({"verb": "arrow", "x": 9, "y": 9, "x2": 5000, "y2": 1}, obs, "guide") == (False, "outside"))
time.sleep(0.3)
lines = [json.loads(x) for x in open(HUD_LOG)]
ink = [x for x in lines if x["cmd"] in ("ink", "clear")]
check("overlay: start, status, hidden for the picture and shown again",
      lines[0] == {"cmd": "start", "monitor": "Virtual-1", "mode": "guide"}
      and {"cmd": "status", "text": "Step 2 of 5: open the menu"} in lines
      and {"cmd": "hide", "ack": 1} in lines and {"cmd": "show"} in lines, lines)
check("ink: in the monitor's own pixels; Guide turns press, click, drag and type into ink", ink == [
    {"cmd": "ink", "shape": "highlight", "box": [130, 70, 80, 30]},
    {"cmd": "ink", "shape": "point", "box": [478, 328, 44, 44]},
    {"cmd": "ink", "shape": "arrow", "box": [478, 328, 44, 44], "from": [110, 60]},
    {"cmd": "ink", "shape": "highlight", "box": [130, 70, 80, 30], "text": "Hello there"},
    {"cmd": "ink", "shape": "circle", "box": [130, 70, 80, 30], "text": "Save here"},
    {"cmd": "ink", "shape": "arrow", "box": [478, 328, 44, 44], "from": [390, 270]},
    {"cmd": "ink", "shape": "highlight", "box": [100, 50, 50, 20]},
    {"cmd": "clear"}], ink)
check("ink: an arrow near the corner starts inside the screen",
      C.ink_command("arrow", [0, 0, 10, 10], {"frame": [0, 0, 100, 100]}, {"x": 0, "y": 0})["from"] == [115, 85])
check("ink: on the second monitor", C.ink_command("point", [10, 10, 4, 4], {"frame": [1320, 30, 640, 480]},
                                                  {"x": 1280, "y": 0})["box"] == [50, 40, 4, 4])

EVENTS[1].sendall(b"activewindow>>foot,x\ncustom>>zeta-drive key\n")
time.sleep(0.5)
check("a key of the user: took over, once", C.user_took_over(s) and not C.user_took_over(s))
CURSOR[0] = (900, 100)
time.sleep(0.5)
check("the user's pointer moved: took over", C.user_took_over(s))

# the countdown pill
started = time.monotonic()
check("countdown: Now", C.countdown(s, "say now", 5) == "now" and time.monotonic() - started < 1)
check("countdown: Cancel", C.countdown(s, "say cancel", 5) == "cancel")
check("countdown: the time ran out", C.countdown(s, "say go", 5) == "go")
check("countdown: a strange answer is Cancel", C.countdown(s, "say maybe", 5) == "cancel")
CURSOR[0] = (100, 100)
threading.Timer(0.3, lambda: EVENTS[1].sendall(b"custom>>zeta-drive click\n")).start()
started = time.monotonic()
check("countdown: no answer -> Cancel after the seconds and a grace", C.countdown(s, "silent", 1) == "cancel"
      and 1 + C.COUNTDOWN_GRACE - 0.2 <= time.monotonic() - started < 1 + C.COUNTDOWN_GRACE + 1)
time.sleep(0.5)
check("countdown: the user's pointer and click on the pill are not taking over", not C.user_took_over(s))
lines = [json.loads(x) for x in open(HUD_LOG)]
check("countdown: the pill's commands, and taken away when nobody answered",
      any(x.get("cmd") == "countdown" and x["text"] == "say now" and x["seconds"] == 5 for x in lines)
      and lines[-1] == {"cmd": "countdown-off"}, lines[-3:])
threading.Timer(0.3, lambda: EVENTS[1].sendall(b"custom>>zeta-drive esc\ncustom>>zeta-drive esc\n")).start()
started = time.monotonic()
check("countdown: Esc twice is Cancel, at once", C.countdown(s, "silent", 20) == "cancel"
      and time.monotonic() - started < 2)
check("Esc twice: on_stop called once", stops == [1] and s.stopped)
EVENTS[1].sendall(b"custom>>zeta-drive esc\ncustom>>zeta-drive esc\n")
time.sleep(0.4)
check("on_stop is not called again", stops == [1])

# zeta-pointer: started at the first pointer action, kept for the session
pobs = dict(obs, window=dict(WIN))
check("drive click", C.act({"verb": "click", "x": 10, "y": 10}, pobs, "drive") == (True, "clicked"))
check("hold shift in the session", C.act({"verb": "hold", "keys": "shift"}, pobs, "drive") == (True, "held")
      and s.held_keys == ["Shift_L"])
check("then alt cannot join a held ctrl", C.act({"verb": "hold", "keys": "ctrl"}, pobs, "drive") == (True, "held")
      and C.act({"verb": "hold", "keys": "alt"}, pobs, "drive") == (False, "system-keys"))
check("zeta-pointer: one program for the whole session", POINTERS == [1] and s.pointer.alive())
helper = s.pointer
check("drive keys without a window address", C.act({"verb": "release"}, pobs, "drive") == (True, "released")
      and s.held_keys == [])

hud = s.hud
frame_file = obs["image"]
C.end(s)
check("end: binds disabled", SENT[-1] == "eval " + C.WATCH_OFF)
check("end: watcher stopped", not s.thread.is_alive())
check("end: overlay ended", hud.proc.poll() is not None)
check("end: zeta-pointer ended (it lets go of what it holds)", helper.proc.poll() is not None
      and s.pointer is None and open(POINTER_LOG).read().splitlines() == [
          "move 110 60 3200 1080", "click left 1", "keydown Shift_L", "keydown Control_L", "release", "ended"],
      open(POINTER_LOG).read())
check("end: picture deleted", not os.path.exists(frame_file))
check("end: no thread left", threading.active_count() == threads_before, threading.active_count())
check("end: no session", C._current is None)
C.end(s)
check("end twice: harmless", SENT.count("eval " + C.WATCH_OFF) == 1)
check("countdown after the end: nothing to show", C.countdown(s, "x", 3) is None)

# the overlay gone during a countdown, a helper that never says ready
s3 = C.begin(lambda: None, mode="drive")
started = time.monotonic()
check("countdown: the overlay gone is Cancel, at once", C.countdown(s3, "die", 20) == "cancel"
      and time.monotonic() - started < 2)
C._start_pointer = lambda: popen(pointer_script, POINTER_LOG, "hello")
check("zeta-pointer that does not start: no pointer", C.act({"verb": "click", "x": 10, "y": 10}, pobs, "drive")
      == (False, "no-pointer-tool") and s3.pointer is None)
C.end(s3)

# begin when Hyprland refuses the binds: the session still starts, says so
C._hypr = lambda msg, timeout=3.0: "error: no"
C._start_hud = lambda: None
s2 = C.begin(lambda: None, mode="drive")
check("binds refused: esc_bound False, no overlay, still a session", not s2.esc_bound and s2.hud is None)
check("no overlay: no countdown", C.countdown(s2, "x", 3) is None)
C.end(s2)
check("and it ends cleanly", not s2.thread.is_alive() and threading.active_count() == threads_before)

# ------------------------------------------------------------ the overlay's commands
loader = importlib.machinery.SourceFileLoader("zeta_drive_hud", os.path.join(CHROOT, "usr", "libexec",
                                                                              "zeta-drive-hud"))
spec = importlib.util.spec_from_loader("zeta_drive_hud", loader)
hud_mod = importlib.util.module_from_spec(spec)
loader.exec_module(hud_mod)
cmd = hud_mod.command
check("hud: start", cmd('{"cmd": "start", "monitor": "DP-1", "mode": "background"}') ==
      {"cmd": "start", "monitor": "DP-1", "mode": "background"})
check("hud: unknown mode is drive", cmd('{"cmd": "start", "mode": "x"}')["mode"] == "drive")
check("hud: status folded and cut", cmd(json.dumps({"cmd": "status", "text": "a\n b " + "x" * 300}))["text"]
      == ("a b " + "x" * 300)[:160])
check("hud: ink", cmd('{"cmd": "ink", "shape": "circle", "box": [1, 2, 3, 40], "text": " a\\n b "}') ==
      {"cmd": "ink", "shape": "circle", "box": [1, 2, 3, 40], "text": "a b"})
check("hud: arrow with its start", cmd('{"cmd": "ink", "shape": "arrow", "box": [1, 2, 3, 4], "from": [9, 9]}') ==
      {"cmd": "ink", "shape": "arrow", "box": [1, 2, 3, 4], "text": "", "from": [9, 9]})
check("hud: clear, countdown-off, show", [cmd('{"cmd": "%s"}' % w) for w in ("clear", "countdown-off", "show")]
      == [{"cmd": "clear"}, {"cmd": "countdown-off"}, {"cmd": "show"}])
check("hud: countdown, seconds kept to 1-30", cmd('{"cmd": "countdown", "id": 4, "text": "Send", "seconds": 99}')
      == {"cmd": "countdown", "id": 4, "text": "Send", "seconds": 30}
      and cmd('{"cmd": "countdown", "id": 4, "seconds": 0}')["seconds"] == 1)
check("hud: bad lines ignored", cmd("nonsense") is None and cmd("[1]") is None
      and cmd('{"cmd": "ink", "shape": "circle", "box": [1, 2]}') is None
      and cmd('{"cmd": "ink", "shape": "star", "box": [1, 2, 3, 4]}') is None
      and cmd('{"cmd": "ink", "shape": "arrow", "box": [1, 2, 3, 4]}') is None
      and cmd('{"cmd": "ink", "shape": "point", "box": [1, 2, 0, 4]}') is None
      and cmd('{"cmd": "countdown", "id": "x", "seconds": 3}') is None
      and cmd('{"cmd": "hide"}') is None and cmd('{"cmd": "rm -rf"}') is None)
check("hud: hide with ack", cmd('{"cmd": "hide", "ack": 3}') == {"cmd": "hide", "ack": 3})
head = hud_mod.arrow_head((0, 0), (100, 0))
check("hud: the arrow's head points back along the arrow", all(x < 100 for x, _y in head)
      and head[0][1] == -head[1][1] != 0, head)


# ------------------------------------------------------------ the worker's items, with a fake bus
class StateSet:
    def __init__(self, states):
        self.states = set(states)

    def contains(self, s):
        return s in self.states


class Node:
    def __init__(self, role, name="", states=("SHOWING", "VISIBLE", "SENSITIVE", "ENABLED"), box=None,
                 text=None, kids=(), pid=0, caret=-1):
        self.role, self.name, self.st, self.box = role, name, set(states), box
        self.text, self.kids, self.pid, self.caret = text, list(kids), pid, caret

    def get_child_count(self):
        return len(self.kids)

    def get_child_at_index(self, i):
        return self.kids[i] if 0 <= i < len(self.kids) else None

    def get_process_id(self):
        return self.pid

    def get_name(self):
        return self.name

    def get_state_set(self):
        return StateSet(self.st)

    def get_role(self):
        return self.role

    def get_role_name(self):
        return self.role.lower().replace("_", " ")

    def get_relation_set(self):
        return []

    def get_attributes(self):
        return {}

    def get_description(self):
        return ""

    def get_interfaces(self):
        out = []
        if self.box is not None:
            out.append("Component")
        if self.text is not None:
            out += ["Text", "EditableText"]
        return out


class Rect:
    def __init__(self, box):
        self.x, self.y, self.width, self.height = box


ROLES = ("PUSH_BUTTON TOGGLE_BUTTON MENU_ITEM CHECK_MENU_ITEM RADIO_MENU_ITEM LINK PAGE_TAB CHECK_BOX "
         "RADIO_BUTTON MENU LIST_ITEM TREE_ITEM TABLE_CELL ENTRY TEXT PASSWORD_TEXT SPIN_BUTTON COMBO_BOX "
         "MENU_BAR TOOL_BAR POPUP_MENU LABEL HEADING STATIC PARAGRAPH SLIDER FRAME APPLICATION PANEL").split()
STATES = "SHOWING VISIBLE ACTIVE SENSITIVE ENABLED FOCUSED CHECKED SELECTED EXPANDED EDITABLE".split()


def _insert(a, pos, text, length):
    a.text = a.text[:pos] + text + a.text[pos:]
    return True


def _delete(a, start, end):
    a.text = a.text[:start] + a.text[end:]
    return True


def _select(a, n, start, end):
    """An app may select less than asked (a.select_limit)."""
    end = min(end, getattr(a, "select_limit", end))
    a.sel = a.sel[:n] + [(start, end)] + a.sel[n + 1:]
    return True


Atspi = types.SimpleNamespace(
    Role=types.SimpleNamespace(**{r: r for r in ROLES}),
    StateType=types.SimpleNamespace(**{s: s for s in STATES}),
    CoordType=types.SimpleNamespace(WINDOW="window", SCREEN="screen"),
    RelationType=types.SimpleNamespace(LABELLED_BY="labelled-by"),
    set_timeout=lambda *a: None,
    Component=types.SimpleNamespace(get_extents=lambda a, coord: Rect(a.box),
                                    grab_focus=lambda a: a.st.add("FOCUSED") or True),
    Text=types.SimpleNamespace(get_character_count=lambda a: len(a.text),
                               get_text=lambda a, s, e: a.text[s:e],
                               get_caret_offset=lambda a: a.caret,
                               get_n_selections=lambda a: len(getattr(a, "sel", [])),
                               set_selection=_select,
                               add_selection=lambda a, s, e: _select(setattr(a, "sel", getattr(a, "sel", []))
                                                                     or a, len(a.sel), s, e),
                               get_selection=lambda a, n: types.SimpleNamespace(start_offset=a.sel[n][0],
                                                                                end_offset=a.sel[n][1])),
    EditableText=types.SimpleNamespace(insert_text=_insert, delete_text=_delete,
                                       set_text_contents=lambda a, t: setattr(a, "text", t) or True),
)
gi = types.ModuleType("gi")
gi.require_version = lambda *a: None
repo = types.ModuleType("gi.repository")
repo.Atspi = Atspi
sys.modules["gi"], sys.modules["gi.repository"] = gi, repo

SHOW = ("SHOWING", "VISIBLE", "SENSITIVE", "ENABLED")
entry = Node("ENTRY", "Name", SHOW + ("FOCUSED", "EDITABLE"), [60, 85, 200, 30], text="abc", caret=1)
password = Node("PASSWORD_TEXT", "Password", SHOW + ("EDITABLE",), [60, 125, 200, 30], text="hunter2")
frame_node = Node("FRAME", "Notes", SHOW + ("ACTIVE",), [10, 5, 800, 600], kids=[
    Node("PUSH_BUTTON", "Save", SHOW, [40, 25, 80, 30]),
    Node("LABEL", "Hello there", SHOW),
    entry, password,
    Node("PUSH_BUTTON", "Hidden", ("VISIBLE",), [40, 300, 80, 30]),
    Node("PUSH_BUTTON", "No box", SHOW),
    Node("CHECK_BOX", "Remember", ("SHOWING", "VISIBLE", "CHECKED"), [40, 200, 20, 20]),
])
app = Node("APPLICATION", "gedit", kids=[frame_node], pid=42)
Atspi.get_desktop = lambda i: Node("APPLICATION", "desktop", kids=[app])
JOB = {"pid": 42, "title": "Notes", "class": "gedit"}

r = ui._worker(dict(JOB, command="items"))
names = [it["name"] for it in r.get("items", [])]
check("worker items: on-screen controls with a box", r.get("ok") and names == ["Save", "Name", "Password",
                                                                                "Remember"], r)
by = {it["name"]: it for it in r.get("items", [])}
check("worker items: boxes relative to the frame's own box (CSD shadow)", by["Save"]["box"] == [30, 20, 80, 30]
      and r["frame"] == [10, 5, 800, 600], by.get("Save"))
check("worker items: state words", by["Name"]["state"] == "focused editable"
      and by["Password"]["state"] == "password", by)
check("worker items: a disabled checked box", by["Remember"]["state"] == "checked disabled", by["Remember"])
check("worker items: field text shown, never a password", by["Name"].get("value") == "abc"
      and "value" not in by["Password"])
check("worker items: short visible text", r["text"] == "Hello there")
r = ui._worker(dict(JOB, command="insert", path=[2], name="Name", text="XY"))
check("worker insert: at the cursor", r.get("ok") and entry.text == "aXYbc", (r, entry.text))
r = ui._worker(dict(JOB, command="insert", path=[3], name="Password", text="x"))
check("worker insert: never a password field", r.get("error") == "password" and password.text == "hunter2")
r = ui._worker(dict(JOB, command="insert", path=[2], name="Other", text="x"))
check("worker insert: a changed control is refused", r.get("error") == "changed" and entry.text == "aXYbc")
entry.st.discard("FOCUSED")
r = ui._worker(dict(JOB, command="focus", path=[2], name="Name"))
check("worker focus by path", r.get("ok") and "FOCUSED" in entry.st, r)

entry.text, entry.sel = "old words", []
r = ui._worker(dict(JOB, command="replace", path=[2], name="Name", text="new text"))
check("worker replace: whole text selected and read back, then replaced and read back",
      r.get("ok") and entry.text == "new text" and entry.sel == [(0, 9)], (r, entry.text, entry.sel))
entry.text, entry.sel, entry.select_limit = "old words", [(2, 3)], 5
r = ui._worker(dict(JOB, command="replace", path=[2], name="Name", text="new"))
check("worker replace: only part selected -> refused, nothing changed", r.get("error") == "not-selected"
      and entry.text == "old words", (r, entry.text))
del entry.select_limit
entry.st.discard("FOCUSED")
r = ui._worker(dict(JOB, command="select", path=[2], name="Name"))
check("worker select: the cursor in the field, all of it selected", r.get("ok") and "FOCUSED" in entry.st
      and entry.sel == [(0, 9)], (r, entry.sel))
entry.text = ""
r = ui._worker(dict(JOB, command="replace", path=[2], name="Name", text="first"))
check("worker replace: an empty field just gets the text", r.get("ok") and entry.text == "first", r)
r = ui._worker(dict(JOB, command="replace", path=[3], name="Password", text="x"))
check("worker replace: never a password field", r.get("error") == "password" and password.text == "hunter2")
r = ui._worker(dict(JOB, command="replace", name="Name", text="x"))
check("worker replace: only by path (what was seen)", r.get("error") == "not-found" and entry.text == "first")

print("FAILED: %d" % failed if failed else "ALL OK")
sys.exit(1 if failed else 0)
