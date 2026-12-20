# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA uses the computer (6.0): the eyes and the hands of a session.

The session loop (intelligence/agent/computer.py) asks for one observation,
lets the model propose one action, checks it, and calls act(). This module
only sees and acts; it decides nothing.

    observe(window=None, want_image=False, whole_screen=False) -> dict
    act(action, obs, mode) -> (ok, detail)        detail: a code, explain() words it
    begin(on_stop, mode="drive", window=None) -> Session
    status(session, text); user_took_over(session) -> bool; end(session)
    countdown(session, text, seconds) -> "now" | "cancel" | "go" | None
    with answering(session, window): the confirmation card (see answering)

Observation. By default only the window in front (reading.target_window:
the last used one that is not ZETA), for privacy; the whole screen only
when asked. Its controls come from the accessibility bus (system/ui.py,
"items"): role, name, state words and box, numbered from 1, at most
ITEMS_MAX, the most useful ones kept (the focused one, enabled, named,
fields and buttons before list rows), then listed in reading order. A
picture (grim, the observed area only) is taken only when asked: the loop
asks when a model that sees is installed and the list is not enough
(a canvas, web images, apps without accessibility) or to verify. "hash"
changes only when what is seen changes, so identical frames can be skipped.
The picture is written to the user's runtime folder (memory, 0600) and
deleted at the end of the session.

Coordinates. Hyprland works in logical pixels: window places and sizes,
monitor places, the cursor (cursorpos), the virtual pointer and grim's -g.
A monitor at scale 2 (HiDPI, or the VMs) has twice as many physical
pixels as logical ones (capture.monitor_rects divides them back). Every
coordinate this module gives or takes is in FRAME pixels: logical pixels
from the top-left corner of the observed area (obs["frame"], [x, y, w, h]
in global logical pixels). So:
  - an item's "box" is in frame pixels (AT-SPI gives window coordinates,
    the window's place in the frame is added);
  - the picture is captured at obs["image_scale"] image pixels per frame
    pixel (at most the monitor scale, smaller for big areas): image pixel
    / image_scale = frame pixel;
  - a model that answers 0-1000 coordinates relative to the picture it was
    given (qwen3.5 grounding: bbox_2d [x1, y1, x2, y2]): from_normalized()
    gives frame pixels, rel_box_to_screen() the box's centre in global
    logical pixels. They go through the region (obs["frame"]), never through
    image pixels, so a picture made smaller for the model's token budget
    (vision.shrink) gives the same point; obs["image_size"] is the size grim
    wrote, before any shrinking;
  - "click X Y" takes frame pixels; to_screen() adds the frame's place
    (global logical), and zeta-pointer moves there absolutely over the box
    around every monitor (layout_box, move_command);
  - the overlay draws in its monitor's own logical pixels (ink_command).

Hands (the mode decides which ones):
  guide       never acts: the overlay marks where to click or what to type
  background  the accessibility bus (press, focus, insert text at the cursor,
              replace a field's text) and keys sent to that window only
              (Hyprland's send_shortcut); never the pointer
  drive       also the pointer, held keys and typed text. The pointer and
              held keys are /usr/libexec/zeta-pointer (built by hook 0410):
              a Wayland virtual pointer (zwlr_virtual_pointer_manager_v1,
              Hyprland src/managers/ProtocolManager.cpp:175) that moves
              absolutely, presses and releases buttons (a real drag, hold
              and release, middle, double and triple clicks) and turns the
              wheel, and from the first held key a virtual keyboard
              (zwp_virtual_keyboard_manager_v1, line 174). It is started at
              the first pointer action of a session and ends with it, and it
              releases whatever it holds when it ends. Typed text goes
              through wtype (texts.type_text).
The accessibility bus comes first in every mode: it does not move the
user's pointer. Password fields are never typed into (system/ui.py refuses
them too), and act() never writes or returns the typed text.

The actions (the loop's parsed lines; x, y, x2, y2 and "box" in frame pixels):
  press      n | name                    a control (a field gets the cursor)
  type       text [n] [replace]          n: into that field; replace: its whole
                                         text, only after reading back that all
                                         of it is selected (system/ui.py select
                                         and replace)
  key        keys                        "ctrl+s": to the observed window only
  click      x y [button] [times]        button left|right|middle, times 1-3
  double / right  x y                    click with times 2 / button right
  move       x y                         the pointer only
  drag       x y x2 y2 [button]          press, move in steps, release
  hold       button [x y] | keys         stays down until release (Drive)
  release    button [x y] | keys | -     nothing named: everything held
  scroll     direction [amount] [x y]    up|down|left|right, wheel notches
  open app, focus (title | n), wait seconds
  point / circle / arrow / highlight     ink on the overlay, in every mode,
             n | name | box | x y [x2 y2: where an arrow starts] [text]
  clear                                  the ink goes away
Guide mode turns every action into ink and never acts.

Before an action that needs the user's yes, countdown() shows a pill with
the action, the seconds left, Cancel and Now; when time runs out it goes
ahead (the loop decides when to use it, and for how many seconds).

The session. begin() turns on, for the session only:
  - Esc twice stops (on_stop() is called from the watcher thread), a key,
    a click or a moved pointer of the user's own pauses: user_took_over()
    says so once. Hyprland binds report them as custom events on the event
    socket (non-consuming: the apps still get every key). They are created
    the first time and then only enabled and disabled: a keybind's remove()
    deletes every bind with the same keys (KeybindManager.cpp:193), which
    would also take Escape from read-aloud and the left button from the
    drag snapper. They count their users: a zeta-mcp action that ends
    while ZETA's own session runs leaves them on. A 15-minute Lua timer
    disables them even if ZETA dies.
  - the watcher thread: reads those events and asks Hyprland where the
    cursor is every WATCH_SECONDS. This is the only polling, 5 small socket
    requests per second, and it exists only while a session runs.
  - the overlay (/usr/libexec/zeta-drive-hud): a thin accent border, a pill
    "ZETA is using the computer / Press Esc twice to stop" with the current
    step, the ink, and the countdown pill (the only part that takes clicks,
    and only while it is shown); it takes no keys, hides itself for the
    pictures, and ends with the session (or when ZETA dies: its standard
    input closes).
end() turns everything off: nothing stays running.

Ideas credited to freefall (github.com/walidboulanouar/freefall, MIT):
numbered accessibility elements, change-gated frames, Esc twice, user
input pauses, ink in Guide, the countdown pill, checking a whole field is
selected before replacing it. No code of it is used.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import select
import socket
import subprocess
import threading
import time

from i18n import tr
from system import hypr_ipc

ITEMS_MAX = 150                  # controls listed to the model
IMAGE_MAX_SIDE = 1600            # picture side, in image pixels, at most
WATCH_SECONDS = 0.2              # cursor look while a session runs
DOUBLE_ESC = 0.6                 # Esc twice within this stops
MOVED = 4                        # frame pixels the user's pointer may drift
OWN_GRACE = 0.4                  # ZETA's own input is still arriving after it acted
SCROLL_DEFAULT = 5              # wheel notches
SCROLL_MAX = 25                  # zeta-pointer's limit too
WAIT_MAX = 10.0
ACK_SECONDS = 0.5                # the overlay hides before a picture
HUD = "/usr/libexec/zeta-drive-hud"
FRAME_FILE = "zeta-drive-frame.png"
POINTER_HELPER = "/usr/libexec/zeta-pointer"
HELPER_SECONDS = 3.0             # one answer of zeta-pointer, at most
BUTTONS = ("left", "right", "middle")
CLICKS_MAX = 3
DRAG_STEPS = 12                  # moves between the press and the release
DRAG_STEP_SECONDS = 0.015
DRAG_SETTLE = 0.08               # after the press and before the release: apps see a drag
INK_RADIUS = 22                  # ink around a point, frame pixels
INK_TEXT = 80
ARROW_FROM = (110, 80)           # where an arrow starts, from its target, by default
COUNTDOWN_MAX = 30
COUNTDOWN_GRACE = 2.0            # the overlay answers when its own countdown ends
GIVE_BACK = 2.0                  # seconds to give the keyboard back to the window after the card

INK = ("point", "circle", "arrow", "highlight", "clear")
VERBS = ("press", "type", "key", "click", "double", "right", "move", "drag", "hold", "release",
         "scroll", "open", "focus", "wait") + INK
POINTER = ("click", "double", "right", "move", "drag", "hold", "release")   # Drive only
FIELD_ROLES = ("text", "entry", "password text", "spin button", "combo box", "terminal")
# Keys that may be held down, the only list (the loop's grammar reads it
# too): the virtual keyboard goes through Hyprland's shortcuts, unlike
# send_shortcut, so never Super, Escape (Esc twice is the user's stop), Tab,
# function keys or Ctrl with Alt (system shortcuts), and no key that types,
# confirms or deletes: the modifiers, space (to pan a canvas) and the arrows.
HOLD_MODS = {"ctrl": "Control_L", "control": "Control_L", "shift": "Shift_L", "alt": "Alt_L"}
HOLD_KEYS = frozenset(("space", "Up", "Down", "Left", "Right"))
WATCH_KEYS = tuple("abcdefghijklmnopqrstuvwxyz0123456789") + (
    "space", "Return", "BackSpace", "Tab", "Delete", "period", "comma", "minus")
WATCH_BUTTONS = ("mouse:272", "mouse:273", "mouse:274")

# The binds of a session, created once (see the top of this file).
WATCH_ON = (
    "if not zeta_drive then "
    "local d = { binds = {} } "
    "local function watch(key, what) "
    "local b = hl.bind(key, hl.dsp.event('zeta-drive ' .. what), { non_consuming = true, "
    "ignore_mods = true, dont_inhibit = true, description = 'zeta-drive:' .. what }) "
    "if b then b:set_enabled(false) d.binds[#d.binds + 1] = b end "
    "end "
    "watch('Escape', 'esc') "
    "for _, k in ipairs({ %s }) do watch(k, 'key') end "
    "for _, k in ipairs({ %s }) do watch(k, 'click') end "
    "function d.set(on) for _, b in ipairs(d.binds) do b:set_enabled(on) end d.timer:set_enabled(on) end "
    "d.timer = hl.timer(function() d.users = 0 d.set(false) end, { timeout = 900000, type = 'repeat' }) "
    "d.timer:set_enabled(false) "
    "zeta_drive = d "
    "end "
    "zeta_drive.users = (zeta_drive.users or 0) + 1 "
    "zeta_drive.set(true)"
) % (", ".join("'%s'" % k for k in WATCH_KEYS), ", ".join("'%s'" % k for k in WATCH_BUTTONS))
# Off only when no other session uses them (ZETA's own and zeta-mcp's may overlap).
WATCH_OFF = ("if zeta_drive then "
             "zeta_drive.users = (zeta_drive.users or 1) - 1 "
             "if zeta_drive.users <= 0 then zeta_drive.users = 0 zeta_drive.set(false) end "
             "end")
EVENT = "custom>>zeta-drive "

# The names of keys, the only table (the loop's grammar, agent/computer.py
# _key, reads it too): a modifier's canonical name, an X keysym name.
MODS = {"ctrl": "ctrl", "control": "ctrl", "shift": "shift", "alt": "alt", "super": "super",
        "win": "super", "meta": "super", "logo": "super", "cmd": "super"}
MOD_ORDER = ("ctrl", "alt", "shift", "super")
KEYS = {"enter": "Return", "return": "Return", "esc": "Escape", "escape": "Escape", "tab": "Tab",
        "space": "space", "backspace": "BackSpace", "delete": "Delete", "del": "Delete",
        "insert": "Insert", "home": "Home", "end": "End", "pageup": "Page_Up", "page_up": "Page_Up",
        "pgup": "Page_Up", "pagedown": "Page_Down", "page_down": "Page_Down", "pgdn": "Page_Down",
        "up": "Up", "down": "Down", "left": "Left", "right": "Right", "menu": "Menu",
        "plus": "plus", "+": "plus", "minus": "minus", "-": "minus", "comma": "comma", ",": "comma",
        "period": "period", ".": "period", "slash": "slash", "/": "slash", "equal": "equal", "=": "equal",
        ";": "semicolon", ":": "colon", "'": "apostrophe", '"': "quotedbl", "[": "bracketleft",
        "]": "bracketright", "\\": "backslash", "`": "grave", "!": "exclam", "?": "question",
        "@": "at", "#": "numbersign", "$": "dollar", "%": "percent", "&": "ampersand", "*": "asterisk",
        "(": "parenleft", ")": "parenright", "_": "underscore", "<": "less", ">": "greater",
        "~": "asciitilde", "^": "asciicircum", "|": "bar", "{": "braceleft", "}": "braceright"}
ADDRESS = re.compile(r"0x[0-9a-fA-F]{1,16}")
TYPE_CHUNK = 24                # Drive typing: characters sent before the window in front is checked again


def explain(detail: str) -> str:
    """What act()'s detail code means, in the user's words ("" when it went well)."""
    words = {
        "needs-drive": tr("This needs the pointer: turn on Drive in Settings › AI › ZETA uses the "
                          "computer."),
        "no-window": tr("I don't see the window any more."),
        "changed": tr("The window changed before I could act: I'll look again."),
        "no-such-item": tr("That control is not on the screen any more."),
        "disabled": tr("That control can't be used right now."),
        "password": tr("That is a password field: I never type there. Please type it yourself."),
        "no-field": tr("No text field is selected."),
        "outside": tr("That point is outside the window I'm looking at."),
        "bad-keys": tr("I don't know those keys."),
        "system-keys": tr("I never hold Super, Esc, Tab, function keys or Ctrl with Alt: they "
                          "control the system, not the app."),
        "bad-button": tr("I don't know that mouse button."),
        "not-selected": tr("I couldn't check that the whole field was selected, so I didn't "
                           "replace its text."),
        "no-pointer-tool": tr("ZETA's pointer (zeta-pointer) is not available."),
        "no-such-app": tr("I can't find that app."),
        "open-failed": tr("The app didn't open."),
        "no-such-window": tr("I can't find that window."),
        "failed": tr("That didn't work."),
        "interrupted": tr("Another window came in front while I was typing, so I stopped."),
        "unknown-action": tr("I don't know that action."),
    }
    return words.get(detail, "")


# ================================================================ geometry
def frame_of(window: dict | None, monitors: list, whole_screen: bool = False):
    """(frame {x, y, w, h} in global logical pixels, monitor rect) of what is
    observed: the window, clipped to its monitor, or the whole monitor.
    (None, None) without any monitor."""
    from system import capture
    if window:
        (x, y), (w, h) = window.get("at") or (0, 0), window.get("size") or (0, 0)
        mon = capture.monitor_at(monitors, x + w / 2, y + h / 2)
    else:
        mon = next((m for m in monitors if m.get("focused")), monitors[0] if monitors else None)
    if mon is None:
        return None, None
    screen = {"x": mon["x"], "y": mon["y"], "w": mon["w"], "h": mon["h"]}
    if whole_screen or not window:
        return screen, mon
    x0, y0 = max(x, mon["x"]), max(y, mon["y"])
    x1, y1 = min(x + w, mon["x"] + mon["w"]), min(y + h, mon["y"] + mon["h"])
    if x1 - x0 < 1 or y1 - y0 < 1:
        return screen, mon
    return {"x": int(x0), "y": int(y0), "w": int(x1 - x0), "h": int(y1 - y0)}, mon


def image_scale(width: int, height: int, monitor_scale: float) -> float:
    """Image pixels per frame pixel: the monitor's own detail, less for a big
    area (the model reads a smaller picture anyway, and faster)."""
    side = max(width, height, 1)
    return round(max(0.25, min(float(monitor_scale or 1), IMAGE_MAX_SIDE / side)), 2)


def to_screen(obs: dict, x: float, y: float) -> tuple[int, int]:
    """Frame pixels -> global logical pixels (what the pointer moves to)."""
    fx, fy, _w, _h = obs["frame"]
    return int(round(fx + x)), int(round(fy + y))


def from_normalized(obs: dict, nx: float, ny: float) -> tuple[int, int]:
    """A model's 0-1000 coordinates over the picture -> frame pixels."""
    _x, _y, fw, fh = obs["frame"]
    clamp = lambda v, top: int(min(max(round(v), 0), max(top - 1, 0)))  # noqa: E731
    return clamp(nx * fw / 1000.0, fw), clamp(ny * fh / 1000.0, fh)


def rel_box_to_screen(bbox: list, obs: dict) -> tuple[int, int]:
    """The centre of a 0-1000 box over the picture, in global logical pixels
    (where the pointer goes)."""
    x1, y1, x2, y2 = (float(v) for v in bbox)
    return to_screen(obs, *from_normalized(obs, (x1 + x2) / 2, (y1 + y2) / 2))


def png_size(data: bytes) -> list:
    """[width, height] from a PNG's header, [0, 0] when it is not one."""
    if len(data) < 24 or not data.startswith(b"\x89PNG\r\n\x1a\n"):
        return [0, 0]
    return [int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")]


def inside(obs: dict, x: float, y: float) -> bool:
    _x, _y, fw, fh = obs["frame"]
    return 0 <= x < fw and 0 <= y < fh


def center(item: dict) -> tuple[int, int]:
    x, y, w, h = item["box"]
    return x + w // 2, y + h // 2


def place_items(raw: list, offset: tuple, size: tuple, limit: int = ITEMS_MAX) -> list:
    """The worker's items (boxes in window coordinates) as the model sees
    them: boxes in frame pixels clipped to the frame (what is outside is
    dropped), the `limit` most useful kept, in reading order, numbered."""
    ox, oy = offset
    fw, fh = size
    placed = []
    for it in raw:
        try:
            x, y, w, h = (int(v) for v in it["box"])
        except (KeyError, TypeError, ValueError):
            continue
        x0, y0 = max(x + ox, 0), max(y + oy, 0)
        x1, y1 = min(x + ox + w, fw), min(y + oy + h, fh)
        if x1 - x0 < 2 or y1 - y0 < 2:
            continue
        placed.append(dict(it, box=[x0, y0, x1 - x0, y1 - y0]))

    def useful(it):
        words = str(it.get("state") or "").split()
        return ("focused" not in words, "disabled" in words, not it.get("name"),
                int(it.get("rank", 9)), it["box"][1], it["box"][0])
    kept = sorted(placed, key=useful)[:limit]
    kept.sort(key=lambda it: (it["box"][1] // 10, it["box"][0]))
    for n, it in enumerate(kept, 1):
        it["n"] = n
        it.pop("rank", None)
    return kept


def observation_hash(window: dict | None, frame: list, items: list, text: str, image: bytes = b"") -> str:
    """Changes only when what is seen changes."""
    seen = {"window": [(window or {}).get(k) for k in ("address", "title")], "frame": frame,
            "items": [[it.get(k) for k in ("role", "name", "state", "box", "value")] for it in items],
            "text": text}
    h = hashlib.sha1(json.dumps(seen, sort_keys=True, ensure_ascii=False).encode("utf-8"))
    h.update(hashlib.sha1(image).digest() if image else b"")
    return h.hexdigest()


def keys_to_shortcut(keys: str):
    """("CTRL SHIFT", "t") for "ctrl+shift+t" (also the "keys" the loop's
    grammar writes, such as "ctrl+Return" or "alt+F4"); None for anything
    else than modifiers and exactly one known key. Keys are X keysym names,
    which Hyprland's send_shortcut turns into the keyboard's keycodes."""
    parts = [p.strip() for p in re.split(r"\s*\+\s*(?=.)", str(keys or "").strip()) if p.strip()]
    mods, key = [], None
    for p in parts:
        low = p.lower()
        if low in MODS and key is None:
            if MODS[low].upper() not in mods:
                mods.append(MODS[low].upper())
            continue
        if key is not None:
            return None
        if low in KEYS:
            key = KEYS[low]
        elif re.fullmatch(r"f([1-9]|1[0-9]|2[0-4])", low):
            key = low.upper()
        elif re.fullmatch(r"[a-z0-9]", low):
            key = low
        else:
            return None
    return (" ".join(mods), key) if key else None


def hold_keysyms(keys: str, held=()) -> tuple[list, str]:
    """(X keysym names, "") of the keys to hold down for "shift" or
    "ctrl+Left"; ([], code) when they cannot be held: "bad-keys" for keys
    outside HOLD_KEYS or more than one of them, "system-keys" for HOLD_MODS'
    rule (also counting the keys already `held`)."""
    syms = []
    for p in re.split(r"\s*\+\s*(?=.)", str(keys or "").strip()):
        low = p.strip().lower()
        if low in HOLD_MODS:
            sym = HOLD_MODS[low]
        elif low in MODS or low in ("esc", "escape", "tab") or re.fullmatch(r"f\d{1,2}", low):
            return [], "system-keys"
        else:
            sym = KEYS.get(low) or low
            if sym not in HOLD_KEYS:
                return [], "bad-keys"
        if sym not in syms:
            syms.append(sym)
    if not syms or len([s for s in syms if s not in HOLD_MODS.values()]) > 1:
        return [], "bad-keys"
    if {"Control_L", "Alt_L"} <= set(syms) | set(held):
        return [], "system-keys"
    return syms, ""


def layout_box(monitors: list):
    """(x, y, w, h) around every monitor, in global logical pixels: the box
    Hyprland maps a virtual pointer's absolute motion onto
    (PointerManager.cpp:811-885). None without monitors."""
    if not monitors:
        return None
    x0, y0 = min(m["x"] for m in monitors), min(m["y"] for m in monitors)
    x1 = max(m["x"] + m["w"] for m in monitors)
    y1 = max(m["y"] + m["h"] for m in monitors)
    return x0, y0, x1 - x0, y1 - y0


def move_command(box, gx: int, gy: int) -> str:
    """zeta-pointer's "move" to a global logical point (see layout_box)."""
    bx, by, bw, bh = box
    return "move %d %d %d %d" % (min(max(gx - bx, 0), bw), min(max(gy - by, 0), bh), bw, bh)


def drag_path(start: tuple, end: tuple, steps: int = DRAG_STEPS) -> list:
    """The points a drag passes through after its start, the end last."""
    (x0, y0), (x1, y1) = start, end
    return [(int(round(x0 + (x1 - x0) * i / steps)), int(round(y0 + (y1 - y0) * i / steps)))
            for i in range(1, steps + 1)]


def ink_command(shape: str, box: list, obs: dict, monitor: dict, start=None, text: str = "") -> dict:
    """The overlay's "ink" command: `box` (and an arrow's `start`) from frame
    pixels to the monitor's own logical pixels, where the overlay draws."""
    fx, fy = obs["frame"][0] - monitor["x"], obs["frame"][1] - monitor["y"]
    x, y, w, h = (int(v) for v in box)
    out = {"cmd": "ink", "shape": shape, "box": [fx + x, fy + y, max(w, 1), max(h, 1)]}
    if shape == "arrow":
        tx, ty = out["box"][0] + out["box"][2] // 2, out["box"][1] + out["box"][3] // 2
        if start is not None:
            out["from"] = [fx + int(start[0]), fy + int(start[1])]
        else:
            dx, dy = ARROW_FROM
            out["from"] = [tx - dx if tx - dx >= 0 else tx + dx, ty - dy if ty - dy >= 0 else ty + dy]
    text = " ".join(str(text or "").split())[:INK_TEXT]
    if text:
        out["text"] = text
    return out


def parse_event(line: str) -> str | None:
    """"esc", "key" or "click" from an event socket line of the session's
    binds; None for every other event."""
    if not line.startswith(EVENT):
        return None
    what = line[len(EVENT):].strip()
    return what if what in ("esc", "key", "click") else None


# ================================================================ the user
class Watch:
    """What the user does during a session. Esc twice stops (ZETA never
    sends Escape through the binds: its keys go with send_shortcut, and
    typed text holds no control characters). A key, a click or a moved
    pointer takes over, unless it is ZETA's own input: while ZETA acts and
    OWN_GRACE after."""

    def __init__(self):
        self.busy = 0
        self.quiet_until = 0.0
        self.last_esc = None
        self.cursor = None
        self.stop = False
        self.took = False
        self.lock = threading.Lock()

    def own_begin(self):
        with self.lock:
            self.busy += 1

    def own_end(self, now: float, cursor=None):
        with self.lock:
            self.busy = max(0, self.busy - 1)
            self.quiet_until = now + OWN_GRACE
            if cursor is not None:
                self.cursor = cursor

    def _mine(self, now: float) -> bool:
        return self.busy > 0 or now < self.quiet_until

    def event(self, kind: str, now: float) -> str | None:
        """"stop" on the second Esc, "took" for the user's key or click."""
        with self.lock:
            if kind == "esc":
                if self.last_esc is not None and now - self.last_esc <= DOUBLE_ESC:
                    self.stop = True
                    self.last_esc = None
                    return "stop"
                self.last_esc = now
                return None
            if kind in ("key", "click") and not self._mine(now):
                self.took = True
                return "took"
            return None

    def cursor_at(self, pos, now: float) -> str | None:
        with self.lock:
            if self.cursor is None or self._mine(now):
                self.cursor = pos
                return None
            if abs(pos[0] - self.cursor[0]) > MOVED or abs(pos[1] - self.cursor[1]) > MOVED:
                self.cursor = pos
                self.took = True
                return "took"
            return None

    def taken(self) -> bool:
        """True once after the user took over."""
        with self.lock:
            took, self.took = self.took, False
            return took


class Session:
    def __init__(self, on_stop, mode: str):
        self.on_stop = on_stop
        self.mode = mode
        self.watch = Watch()
        self.done = threading.Event()
        self.stopped = False
        self.esc_bound = False
        self.hud = None
        self.hud_lock = threading.Lock()
        self.asked = 0
        self.monitor = None
        self.thread = None
        self.ended = False
        self.pointer = None              # zeta-pointer, from the first pointer action
        self.held_keys = []              # keysyms zeta-pointer holds down

    def fire_stop(self):
        if self.stopped:
            return
        self.stopped = True
        try:
            self.on_stop()
        except Exception:  # noqa: BLE001 - the watcher must keep running until end()
            pass


_current: Session | None = None
_spare = None                            # zeta-pointer for one act() outside a session


# ================================================================ outside world
# Small seams: the tests replace them.
def _hypr(msg: str, timeout: float = 3.0) -> str | None:
    return hypr_ipc.request(msg, timeout, any_instance=True)


def _dispatch(lua: str) -> bool:
    r = _hypr("dispatch " + lua)
    return r is not None and r.strip().lower().startswith("ok")


def _clients() -> list:
    return hypr_ipc.request_json_any("clients") or []


def _active_address() -> str:
    w = hypr_ipc.request_json_any("activewindow")
    return str(w.get("address") or "") if isinstance(w, dict) else ""


def _monitors() -> list:
    from system import capture
    return capture.monitor_rects(hypr_ipc.request_json_any("monitors") or [])


def _cursor():
    c = hypr_ipc.request_json_any("cursorpos", timeout=1.0)
    try:
        return int(c["x"]), int(c["y"])
    except (KeyError, TypeError, ValueError):
        return None


def _target_window() -> dict | None:
    """The window in front (reading.target_window), never one of this very
    process: ZETA's main window or its confirmation card, a dialog whose
    class is not always ZETA's and that may still be on the screen for a
    moment after the user answered it."""
    from intelligence import reading
    from intelligence.agent import state
    me = os.getpid()
    return reading.target_window([c for c in state.windows() if isinstance(c, dict) and c.get("pid") != me])


def _ui(command: str, window: dict | None, **arguments) -> dict:
    from system import ui
    return ui.call(command, window, **arguments)


def _grab(target: dict) -> bytes:
    from intelligence import vision
    try:
        r = subprocess.run(vision.capture_command(target), capture_output=True, timeout=15)
    except (OSError, subprocess.SubprocessError):
        return b""
    return r.stdout if r.returncode == 0 else b""


def _type(text: str) -> bool:
    from intelligence import texts
    return texts.type_text(text)


def _focus(address: str) -> bool:
    from system import windows
    return windows.focus(address)


def _open_app(name: str) -> str:
    from intelligence.agent import state, capabilities
    if state.find_app(name) is None:
        return "no-such-app"
    return "opened" if capabilities.open_application({"app": name}).ok else "open-failed"


def _events_socket():
    path = hypr_ipc.events_path(any_instance=True)
    if not path:
        return None
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        s.connect(path)
    except OSError:
        s.close()
        return None
    return s


class Pipe:
    """A helper program of the session (the overlay, zeta-pointer): lines
    in on its standard input, answer lines out of its standard output."""

    def __init__(self, proc):
        self.proc = proc
        self.pending = b""
        self.closed = False              # its output ended: it is gone

    def alive(self) -> bool:
        return self.proc.poll() is None

    def send(self, line: str) -> bool:
        try:
            self.proc.stdin.write(line + "\n")
            self.proc.stdin.flush()
            return True
        except (OSError, ValueError):
            return False

    def read_line(self, timeout: float) -> str | None:
        """The next answer line, None when none comes in `timeout` seconds."""
        deadline = time.monotonic() + timeout
        fd = self.proc.stdout.fileno()
        while b"\n" not in self.pending:
            left = deadline - time.monotonic()
            if left <= 0 or not select.select([fd], [], [], left)[0]:
                return None
            chunk = os.read(fd, 4096)
            if not chunk:
                self.closed = True
                return None
            self.pending += chunk
        line, self.pending = self.pending.split(b"\n", 1)
        return line.decode("utf-8", "replace").strip()

    def stop(self):
        """Its standard input closes (it ends by itself), killed if it does not."""
        try:
            self.proc.stdin.close()
        except OSError:
            pass
        try:
            self.proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()
        try:
            self.proc.stdout.close()
        except OSError:
            pass


def _start_hud():
    return _start(HUD)


def _start_pointer():
    return _start(POINTER_HELPER)


def _start(program: str) -> Pipe | None:
    try:
        return Pipe(subprocess.Popen([program], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL, text=True, bufsize=1, start_new_session=True))
    except OSError:
        return None


def _frame_path() -> str:
    return os.path.join(os.environ.get("XDG_RUNTIME_DIR") or "/run/user/%d" % os.getuid(), FRAME_FILE)


# ================================================================ observe
def observe(window: dict | None = None, want_image: bool = False, whole_screen: bool = False) -> dict:
    """What is on screen now (see the top of this file)."""
    w = window if window is not None else _target_window()
    monitors = _monitors()
    frame, mon = frame_of(w, monitors, whole_screen)
    if frame is None:
        return {"items": [], "image": "", "hash": observation_hash(None, [], [], ""), "screen": [0, 0],
                "window": None, "text": "", "frame": [0, 0, 0, 0], "image_scale": 1.0, "image_size": [0, 0],
                "monitor": "", "a11y": False}
    raw = _ui("items", w) if w else {"ok": False}
    items, text = [], ""
    if raw.get("ok"):
        (wx, wy) = w.get("at") or (0, 0)
        items = place_items(raw.get("items") or [], (wx - frame["x"], wy - frame["y"]),
                            (frame["w"], frame["h"]))
        text = str(raw.get("text") or "")
    box = [frame["x"], frame["y"], frame["w"], frame["h"]]
    scale = image_scale(frame["w"], frame["h"], mon.get("scale") or 1)
    image, data = "", b""
    if want_image:
        target = {"geometry": "%d,%d %dx%d" % tuple(box), "scale": scale}
        with _hud_hidden(_current):
            data = _grab(target)
        if data:
            from system import atomic_write
            try:
                atomic_write(_frame_path(), data, perms=0o600)
                image = _frame_path()
            except OSError:
                data = b""
    window_info = None
    if w:
        window_info = {k: w.get(k) for k in ("address", "class", "title", "pid", "at", "size")}
    return {"items": items, "image": image, "hash": observation_hash(window_info, box, items, text, data),
            "screen": [mon["w"], mon["h"]], "window": window_info, "text": text, "frame": box,
            "image_scale": scale, "image_size": png_size(data), "monitor": mon["name"],
            "a11y": bool(raw.get("ok"))}


# ================================================================ act
def act(action: dict, obs: dict, mode: str) -> tuple[bool, str]:
    """Do one action of the loop (verbs in VERBS); (ok, detail code)."""
    verb = (action or {}).get("verb")
    if verb not in VERBS:
        return False, "unknown-action"
    if verb in INK:
        return _ink(action, obs)
    if mode == "guide":
        return _guide(action, obs)
    if verb in POINTER and mode != "drive":
        return False, "needs-drive"
    watch = _current.watch if _current else None
    if watch:
        watch.own_begin()
    moved = None
    try:
        ok, detail, moved = _HANDS[verb](action, obs, mode)
        return ok, detail
    finally:
        if watch:
            watch.own_end(time.monotonic(), moved)
        if _current is None:
            _close_spare()


# ---------------------------------------------------------------- the elements
def states(item: dict | None) -> set:
    """An element's state words, lowercase (a string or a list of them)."""
    st = (item or {}).get("state") or ()
    if isinstance(st, str):
        st = re.split(r"[\s,|]+", st)
    return {str(s).lower() for s in st if s}


def focused(obs: dict) -> dict | None:
    """The element with the keyboard's cursor, None when none says so."""
    return next((it for it in obs.get("items") or () if "focused" in states(it)), None)


def is_password(item: dict | None) -> bool:
    """A password field: its role or its state words say so."""
    return bool(item) and ("password" in str(item.get("role") or "").lower()
                           or bool(states(item) & {"password", "protected"}))


def _item(action: dict, obs: dict) -> dict | None:
    """The element an action names, exactly: number n (and when the action
    also names it, the element of that number must have that very name),
    else the first element with exactly that name. Never a partial name:
    the loop resolves descriptions (agent/computer.py resolve) and hands
    over the number of the element its safety gate judged."""
    from system import ui
    items = obs.get("items") or []
    name = action.get("name")
    if action.get("n") is not None:
        item = next((it for it in items if it.get("n") == action["n"]), None)
        if item is not None and name is not None and ui.norm(item.get("name")) != ui.norm(name):
            return None
        return item
    if not ui.norm(name):
        return None
    return next((it for it in items if ui.norm(it.get("name")) == ui.norm(name)), None)


def _is_field(item: dict) -> bool:
    return item.get("role") in FIELD_ROLES or "editable" in states(item)


def _still_there(obs: dict) -> bool:
    """The window is where it was observed (pointer actions use its place)."""
    w = obs.get("window")
    if not w:
        return True
    now = next((c for c in _clients() if c.get("address") == w.get("address")), None)
    return bool(now) and now.get("at") == w.get("at") and now.get("size") == w.get("size")


def _in_front(obs: dict) -> bool:
    """The observed window has the keyboard (typed text goes to it)."""
    address = (obs.get("window") or {}).get("address") or ""
    if not address or _active_address() == address:
        return True
    _focus(address)
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        if _active_address() == address:
            return True
        time.sleep(0.1)
    return False


def _press(action, obs, mode):
    item = _item(action, obs)
    w = obs.get("window")
    if item is None:
        return False, "no-such-item", None
    if is_password(item):
        return False, "password", None
    command = "focus" if _is_field(item) else "press"
    r = _ui(command, w, path=item.get("path"), name=item.get("name") or "")
    if r.get("ok"):
        return True, "pressed", None
    if mode == "drive" and r.get("error") in ("no-action", "failed", "no-focus", "no-app"):
        return _click_at(obs, *center(item), button="left", times=1)
    return False, _ui_detail(r), None


def _ui_detail(r: dict) -> str:
    error = r.get("error")
    if error in ("changed", "disabled", "password", "not-selected"):
        return error
    if error == "not-found":
        return "no-such-item"
    if error in ("no-window", "no-app"):
        return "no-window"
    return "failed"


def _type_text(action, obs, mode):
    """Text into the field `n` (else the focused one); with "replace" its
    whole text is replaced, only once all of it is seen selected."""
    text = str(action.get("text") or "")
    field = _item(action, obs) if action.get("n") is not None else focused(obs)
    if action.get("n") is not None and field is None:
        return False, "no-such-item", None
    if is_password(field):
        return False, "password", None
    w = obs.get("window")
    known = field is not None and _is_field(field)
    if mode == "background":
        if not known:
            return False, "no-field", None
        command = "replace" if action.get("replace") else "insert"
        r = _ui(command, w, path=field.get("path"), name=field.get("name") or "", text=text)
        return bool(r.get("ok")), "typed" if r.get("ok") else _ui_detail(r), None
    if not _in_front(obs):
        return False, "no-window", None
    if action.get("replace") or action.get("n") is not None:
        if not known:
            return False, "not-selected" if action.get("replace") else "no-field", None
        r = _ui("select" if action.get("replace") else "focus", w, path=field.get("path"),
                name=field.get("name") or "")
        if not r.get("ok"):
            return False, _ui_detail(r), None
    for k in range(0, len(text), TYPE_CHUNK):
        if not _still_in_front(obs):          # a password prompt or the lock screen came up: not one key more
            return False, "interrupted", None
        if not _type(text[k:k + TYPE_CHUNK]):
            return False, "failed", None
    return True, "typed", None


def _still_in_front(obs: dict) -> bool:
    """The observed window still has the keyboard and the screen is not
    locked (hyprlock is a layer: activewindow never shows it)."""
    address = (obs.get("window") or {}).get("address") or ""
    return not _locked() and (not address or _active_address() == address)


def _locked() -> bool:
    from intelligence.agent.cap_ui import _screen_locked
    return _screen_locked()


def _key(action, obs, mode):
    shortcut = keys_to_shortcut(action.get("keys") or "")
    if shortcut is None:
        return False, "bad-keys", None
    return (True, "sent", None) if _send_keys(obs, *shortcut) else (False, "failed", None)


def _send_keys(obs: dict, mods: str, key: str) -> bool:
    """The keys go to the observed window only (Hyprland's send_shortcut:
    no keyboard device, no pointer, and the session's binds do not see it)."""
    address = (obs.get("window") or {}).get("address") or ""
    if not ADDRESS.fullmatch(address):
        return False
    return _dispatch('hl.dsp.send_shortcut({ mods = "%s", key = "%s", window = "address:%s" })'
                     % (mods, key, address))


# ---------------------------------------------------------------- the pointer
def _helper():
    """zeta-pointer of this session (or of this one action), started when
    first needed; None when it cannot start."""
    global _spare
    proc = _current.pointer if _current else _spare
    if proc is not None and proc.alive():
        return proc
    proc = _start_pointer()
    if proc is not None and proc.read_line(HELPER_SECONDS) != "ready":
        proc.stop()
        proc = None
    if _current:
        _current.pointer = proc
    else:
        _spare = proc
    return proc


def _close_spare():
    global _spare
    proc, _spare = _spare, None
    if proc is not None:
        proc.stop()


def _pointer(command: str) -> str:
    """One command to zeta-pointer: "" when done, else the problem code
    ("no-pointer-tool" when the helper is missing or stopped answering)."""
    proc = _helper()
    if proc is None:
        return "no-pointer-tool"
    answer = proc.read_line(HELPER_SECONDS) if proc.send(command) else None
    if answer is None:
        return "no-pointer-tool"
    if answer == "ok":
        return ""
    code = answer.split()[-1]
    return {"bad-key": "bad-keys", "bad-button": "bad-button"}.get(code, "failed")


def _point(obs: dict, x, y):
    """(global point, "") for frame pixels the pointer may go to now, else
    (None, problem)."""
    try:
        x, y = float(x), float(y)
    except (TypeError, ValueError):
        return None, "outside"
    if not inside(obs, x, y):
        return None, "outside"
    if not _still_there(obs):
        return None, "changed"
    return to_screen(obs, x, y), ""


def _move(gx: int, gy: int) -> str:
    box = layout_box(_monitors())
    return _pointer(move_command(box, gx, gy)) if box else "failed"


def _button(action: dict) -> str | None:
    button = str(action.get("button") or "left").lower()
    return button if button in BUTTONS else None


def _click(action, obs, mode):
    verb = action["verb"]
    button = "right" if verb == "right" else _button(action)
    if button is None:
        return False, "bad-button", None
    try:
        times = 2 if verb == "double" else int(action.get("times") or 1)
    except (TypeError, ValueError):
        times = 1
    return _click_at(obs, action.get("x"), action.get("y"), button, min(max(times, 1), CLICKS_MAX))


def _click_at(obs, x, y, button, times):
    at, problem = _point(obs, x, y)
    if at is None:
        return False, problem, None
    problem = _move(*at) or _pointer("click %s %d" % (button, times))
    return (False, problem, at) if problem else (True, "clicked", at)


def _move_only(action, obs, mode):
    at, problem = _point(obs, action.get("x"), action.get("y"))
    if at is None:
        return False, problem, None
    problem = _move(*at)
    return (False, problem, at) if problem else (True, "moved", at)


def _drag(action, obs, mode):
    """Press at (x, y), move there in steps, release at (x2, y2)."""
    button = _button(action)
    if button is None:
        return False, "bad-button", None
    start, problem = _point(obs, action.get("x"), action.get("y"))
    end = None
    if start is not None:
        end, problem = _point(obs, action.get("x2"), action.get("y2"))
    if end is None:
        return False, problem, None
    problem = _move(*start) or _pointer("down " + button)
    if problem:
        return False, problem, start
    time.sleep(DRAG_SETTLE)
    for at in drag_path(start, end):
        problem = _move(*at)
        if problem:
            _pointer("up " + button)
            return False, problem, at
        time.sleep(DRAG_STEP_SECONDS)
    time.sleep(DRAG_SETTLE)
    problem = _pointer("up " + button)
    return (False, problem, end) if problem else (True, "dragged", end)


def _hold(action, obs, mode):
    """A button (at x, y when given) or keys stay down until release."""
    held = _current.held_keys if _current else []
    if action.get("keys"):
        syms, problem = hold_keysyms(action["keys"], held)
        for sym in syms:
            problem = problem or _pointer("keydown " + sym)
            if not problem and sym not in held:
                held.append(sym)
        return (False, problem, None) if problem else (True, "held", None)
    return _button_at(action, obs, "down", "held")


def _release(action, obs, mode):
    """What `hold` pressed; nothing named: everything held."""
    held = _current.held_keys if _current else []
    if action.get("keys"):
        syms, problem = hold_keysyms(action["keys"])
        for sym in reversed(syms):
            problem = problem or _pointer("keyup " + sym)
            if not problem and sym in held:
                held.remove(sym)
        return (False, problem, None) if problem else (True, "released", None)
    if not action.get("button"):
        problem = _pointer("release")
        if not problem:
            held.clear()
        return (False, problem, None) if problem else (True, "released", None)
    return _button_at(action, obs, "up", "released")


def _button_at(action, obs, direction: str, done: str):
    button = _button(action)
    if button is None:
        return False, "bad-button", None
    at = None
    if action.get("x") is not None:
        at, problem = _point(obs, action.get("x"), action.get("y"))
        if at is None:
            return False, problem, None
        problem = _move(*at)
        if problem:
            return False, problem, at
    problem = _pointer("%s %s" % (direction, button))
    return (False, problem, at) if problem else (True, done, at)


def _scroll(action, obs, mode):
    direction = str(action.get("direction") or "down")
    try:
        steps = int(action.get("amount") or SCROLL_DEFAULT)
    except (TypeError, ValueError):
        steps = SCROLL_DEFAULT
    steps = min(max(steps, 1), SCROLL_MAX)
    if mode != "drive":
        if direction not in ("up", "down"):
            return False, "needs-drive", None
        key = "Page_Up" if direction == "up" else "Page_Down"
        pages = math.ceil(steps / SCROLL_DEFAULT)
        ok = all(_send_keys(obs, "", key) for _n in range(pages))
        return ok, "scrolled" if ok else "failed", None
    _x, _y, fw, fh = obs["frame"]
    at, problem = _point(obs, action.get("x", fw / 2), action.get("y", fh / 2))
    if at is None:
        return False, problem, None
    sign = -1 if direction in ("up", "left") else 1
    vertical = direction not in ("left", "right")
    problem = _move(*at) or _pointer("scroll %d %d" % ((sign * steps, 0) if vertical else (0, sign * steps)))
    return (False, problem, at) if problem else (True, "scrolled", at)


# ---------------------------------------------------------------- apps and windows
def _open(action, obs, mode):
    detail = _open_app(str(action.get("app") or action.get("name") or ""))
    return detail == "opened", detail, None


def _focus_window(action, obs, mode):
    """A window by its title (or the "address" find_window gave), or with
    "n" a field or control of this one."""
    if action.get("n") is not None:
        item = _item(action, obs)
        if item is None:
            return False, "no-such-item", None
        if is_password(item):
            return False, "password", None
        r = _ui("focus", obs.get("window"), path=item.get("path"), name=item.get("name") or "")
        return (True, "focused", None) if r.get("ok") else (False, _ui_detail(r), None)
    best = find_window(str(action.get("title") or ""), action.get("address"))
    if best is None:
        return False, "no-such-window", None
    return (True, "focused", None) if _focus(best["address"]) else (False, "failed", None)


def find_window(title: str, address: str | None = None) -> dict | None:
    """The window `focus window "title"` brings in front: the one at
    `address` (the window the loop's gate judged) while it is still open,
    else the best match of the title or the class; never ZETA's own."""
    from system import ui
    from intelligence.reading import OWN_CLASSES
    best, score = None, 0
    for c in _clients():
        if c.get("class") in OWN_CLASSES or not ADDRESS.fullmatch(c.get("address") or ""):
            continue
        if address is not None:
            if c.get("address") == address:
                return c
            continue
        s = max(ui.score(title, c.get("title") or ""), ui.score(title, c.get("class") or ""))
        if s > score:
            best, score = c, s
    return best


def _wait(action, obs, mode):
    try:
        seconds = min(max(float(action.get("seconds") or 1), 0.0), WAIT_MAX)
    except (TypeError, ValueError):
        seconds = 1.0
    if _current:
        _current.done.wait(seconds)
    else:
        time.sleep(seconds)
    return True, "waited", None


_HANDS = {"press": _press, "type": _type_text, "key": _key, "click": _click, "double": _click,
          "right": _click, "move": _move_only, "drag": _drag, "hold": _hold, "release": _release,
          "scroll": _scroll, "open": _open, "focus": _focus_window, "wait": _wait}


# ---------------------------------------------------------------- ink and Guide
def _ink(action: dict, obs: dict) -> tuple[bool, str]:
    """Draw on the overlay (never acts): point, circle, arrow, highlight
    around a control or a point, or clear."""
    shape = action["verb"]
    if shape == "clear":
        _hud(_current, cmd="clear")
        return True, "shown"
    box, problem = _ink_box(action, obs)
    if box is None:
        return False, problem
    start = None
    if shape == "arrow" and action.get("x2") is not None:
        try:
            start = (float(action["x2"]), float(action["y2"]))
        except (KeyError, TypeError, ValueError):
            return False, "outside"
        if not inside(obs, *start):
            return False, "outside"
    if _current and _current.monitor:
        _hud(_current, **ink_command(shape, box, obs, _current.monitor, start, action.get("text") or ""))
    return True, "shown"


def _ink_box(action: dict, obs: dict):
    """(box in frame pixels, "") of what the ink marks, else (None, problem)."""
    if action.get("n") is not None or action.get("name"):
        item = _item(action, obs)
        return (list(item["box"]), "") if item else (None, "no-such-item")
    box = action.get("box")
    if box is not None:
        try:
            x, y, w, h = (int(v) for v in box)
        except (TypeError, ValueError):
            return None, "outside"
        return ([x, y, w, h], "") if w > 0 and h > 0 and inside(obs, x, y) else (None, "outside")
    try:
        x, y = int(float(action["x"])), int(float(action["y"]))
    except (KeyError, TypeError, ValueError):
        return None, "outside"
    if not inside(obs, x, y):
        return None, "outside"
    return [x - INK_RADIUS, y - INK_RADIUS, 2 * INK_RADIUS, 2 * INK_RADIUS], ""


def _guide(action: dict, obs: dict) -> tuple[bool, str]:
    """Guide mode: show the place on the overlay, never act."""
    verb = action["verb"]
    if verb == "press":
        return _ink(dict(action, verb="highlight"), obs) if _item(action, obs) else (True, "shown")
    if verb == "type":
        field = _item(action, obs) if action.get("n") is not None else focused(obs)
        if field is None:
            return True, "shown"
        return _ink({"verb": "highlight", "box": field["box"], "text": action.get("text")}, obs)
    if verb == "drag":
        return _ink({"verb": "arrow", "x": action.get("x2"), "y": action.get("y2"),
                     "x2": action.get("x"), "y2": action.get("y")}, obs)
    if verb in POINTER and action.get("x") is not None:
        return _ink({"verb": "point", "x": action["x"], "y": action["y"]}, obs)
    return True, "shown"


# ---------------------------------------------------------------- the countdown
def countdown(session: Session | None, text: str, seconds: int) -> str | None:
    """Show the countdown pill (what is about to happen, the seconds left,
    Cancel and Now) and wait for it: "now" (Now clicked), "cancel" (Cancel
    clicked, Esc twice, or the overlay stopped answering) or "go" (the time
    ran out). None when there is no overlay to show it: the caller asks
    another way. The user's pointer and clicks on the pill are not taking
    over."""
    if session is None or session.hud is None or session.ended:
        return None
    seconds = min(max(int(seconds), 1), COUNTDOWN_MAX)
    session.asked += 1
    ask = session.asked
    session.watch.own_begin()
    answer = None
    try:
        _hud(session, cmd="countdown", id=ask, text=" ".join(str(text or "").split())[:160], seconds=seconds)
        deadline = time.monotonic() + seconds + COUNTDOWN_GRACE
        while answer is None and not session.stopped and time.monotonic() < deadline:
            answer = _hud_answer(session, "answer", ask, min(0.2, max(0.0, deadline - time.monotonic())))
        if answer not in ("now", "cancel", "go"):
            answer = "cancel"
            _hud(session, cmd="countdown-off")
    finally:
        session.watch.own_end(time.monotonic(), _cursor())
    return answer


class answering:
    """While ZETA's confirmation card (a window of ZETA's own) waits for the
    user: the clicks, keys and pointer moves that answer it are not taking
    over (Esc twice still stops). When the card took the keyboard from the
    observed window (it had it before the card, and ZETA's own window has
    it after), that window gets it back, so the look after the card sees
    the same window as before. Never from another app the user went to."""

    def __init__(self, session: Session | None, window: dict | None):
        self.session = session
        self.address = str((window or {}).get("address") or "")
        self.had = False

    def __enter__(self):
        self.had = bool(ADDRESS.fullmatch(self.address)) and _active_address() == self.address
        if self.session is not None:
            self.session.watch.own_begin()
        return self

    def __exit__(self, *_exc):
        try:
            if self.had:
                _give_back(self.address)
        finally:
            if self.session is not None:
                self.session.watch.own_end(time.monotonic(), _cursor())
        return False


def _own_in_front() -> bool:
    """One of ZETA's own windows (its card, its main window) has the keyboard."""
    from intelligence.reading import OWN_CLASSES
    w = hypr_ipc.request_json_any("activewindow")
    return isinstance(w, dict) and (w.get("class") in OWN_CLASSES or w.get("pid") == os.getpid())


def _give_back(address: str):
    """The keyboard back to `address` after ZETA's card, while ZETA's own
    window has it (the card closing may hand it to ZETA's main window a
    moment later: then once more), for at most GIVE_BACK seconds. Not when
    another window was in front since (a dialog that came during the card):
    the look after the card must see that one."""
    if _active_address() == address:
        return                           # the card did not take it
    if ((_target_window() or {}).get("address") or "") != address:
        return
    deadline = time.monotonic() + GIVE_BACK
    steady = 0
    while time.monotonic() < deadline and steady < 3:
        if _active_address() == address:
            steady += 1
        elif _own_in_front():
            steady = 0
            _focus(address)
        else:
            return                       # another app has the keyboard: the user's choice
        time.sleep(0.1)


# ================================================================ the session
def begin(on_stop, mode: str = "drive", window: dict | None = None) -> Session:
    """Start what a session needs (see the top of this file). on_stop() is
    called once, from a thread, when the user presses Esc twice."""
    global _current
    if _current is not None:
        end(_current)
    s = Session(on_stop, mode)
    w = window if window is not None else _target_window()
    _frame, s.monitor = frame_of(w, _monitors())
    reply = _hypr("eval " + WATCH_ON)
    s.esc_bound = reply is not None and reply.strip().startswith("ok")
    s.hud = _start_hud()
    _hud(s, cmd="start", monitor=(s.monitor or {}).get("name") or "", mode=mode)
    s.thread = threading.Thread(target=_watch_loop, args=(s,), name="zeta-drive-watch", daemon=True)
    s.thread.start()
    _current = s
    return s


def status(session: Session, text: str):
    """The current step, under the pill."""
    _hud(session, cmd="status", text=" ".join(str(text or "").split())[:160])


def user_took_over(session: Session) -> bool:
    """True once after the user typed, clicked or moved the pointer."""
    return session.watch.taken()


def end(session: Session):
    """Turn everything of the session off; safe to call twice."""
    global _current
    if session.ended:
        return
    session.ended = True
    session.done.set()
    for name in ("pointer", "hud"):              # zeta-pointer releases what it holds
        helper = getattr(session, name)
        setattr(session, name, None)
        if helper is not None:
            helper.stop()
    session.held_keys.clear()
    _hypr("eval " + WATCH_OFF)
    if session.thread is not None:
        session.thread.join(timeout=2)
    try:
        os.unlink(_frame_path())
    except OSError:
        pass
    if _current is session:
        _current = None


def _hud(session: Session | None, **command):
    """One command to the overlay; with "ack", wait until it says it is done."""
    if session is None or session.hud is None:
        return
    with session.hud_lock:
        if not session.hud.send(json.dumps(command, ensure_ascii=False)):
            return
    if "ack" in command:
        _hud_answer(session, "ack", command["ack"], ACK_SECONDS)


def _hud_answer(session: Session, kind: str, ask: int, timeout: float) -> str | None:
    """The overlay's line "<kind> <ask> [word]": the word ("" without one,
    or when the overlay is gone), None when it does not come within
    `timeout`. Other lines are dropped."""
    deadline = time.monotonic() + timeout
    with session.hud_lock:
        while session.hud is not None:
            line = session.hud.read_line(max(0.0, deadline - time.monotonic()))
            if line is None:
                return "" if session.hud.closed else None
            words = line.split()
            if words[:2] == [kind, str(ask)]:
                return words[2] if len(words) > 2 else ""
    return None


class _hud_hidden:
    """The overlay is out of the picture while it is taken."""

    def __init__(self, session: Session | None):
        self.session = session

    def __enter__(self):
        if self.session is not None and self.session.hud is not None:
            self.session.asked += 1
            _hud(self.session, cmd="hide", ack=self.session.asked)

    def __exit__(self, *_exc):
        _hud(self.session, cmd="show")
        return False


def _watch_loop(session: Session):
    """The session's watcher: the binds' events and the cursor (see the top
    of this file). Ends with end()."""
    sock = _events_socket()
    pending = b""
    last_look = 0.0
    try:
        while not session.done.is_set():
            if sock is not None:
                try:
                    ready = select.select([sock], [], [], WATCH_SECONDS)[0]
                except (OSError, ValueError):
                    ready = []
                if ready:
                    try:
                        chunk = sock.recv(65536)
                    except OSError:
                        chunk = b""
                    if not chunk:
                        sock.close()
                        sock = None
                    pending += chunk
                    *lines, pending = pending.split(b"\n")
                    for line in lines:
                        kind = parse_event(line.decode("utf-8", "replace"))
                        if kind and session.watch.event(kind, time.monotonic()) == "stop":
                            session.fire_stop()
            elif session.done.wait(WATCH_SECONDS):
                break
            now = time.monotonic()
            if now - last_look >= WATCH_SECONDS:
                last_look = now
                pos = _cursor()
                if pos is not None:
                    session.watch.cursor_at(pos, now)
    finally:
        if sock is not None:
            sock.close()
