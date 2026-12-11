# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS — the on-screen keyboard (wvkbd, Debian 13 main).

Why wvkbd and not squeekboard (both in trixie main, compared on 8 Dec 2026):
  - wvkbd 0.15: 0.8 MB installed, depends only on cairo, pango and
    libwayland-client (already in the image). A wlr layer-shell surface on
    the TOP layer with keyboard interactivity OFF (it never takes the
    keyboard focus: the trap of a layer surface that does, see
    ui/desktop icons, cannot happen) and an exclusive zone, so windows move
    up instead of hiding under it. It types through the virtual-keyboard
    protocol, which Hyprland implements. Shown and hidden by signals:
    SIGUSR2 show, SIGUSR1 hide (wvkbd's own interface).
  - squeekboard 1.43: about 19 MB installed plus libgnome-desktop-3,
    libfeedback and GTK 3 bits (111 packages on a bare trixie against 34);
    it reads its layout from GNOME's input-sources keys, wants the
    input-method-v2 slot (the one fcitx5/ibus would use) and is made for
    Phosh. Its real plus is showing up by itself when a text field gets the
    focus and a true Italian layout.
  The Italian letters are all on wvkbd's QWERTY "full" layer; the accented
  vowels Italian needs come from its Cmp key followed by the vowel.

When it appears ("mode", ~/.config/zeta/osk.json, Settings › Accessibility):
  auto  (default) only on a computer with a touch screen: it appears when no
        real keyboard is connected; with one, nothing runs until the bar
        button is pressed;
  on    always available (for people who type with the mouse);
  off   never.
Plugging a keyboard or a touch screen in or out runs `zeta-osk hotplug`
through a udev rule and a user unit (no polling): the keyboard hides or
shows itself (a detachable tablet: cover off, keyboard on the screen).
wvkbd always runs in its own transient user unit (systemd-run): started
from the hotplug unit it must not be stopped with it, and from the bar it
must not depend on Waybar.

Detection reads /proc/bus/input/devices (kernel capability bitmaps, readable
by every user) and, when present, udev's own ID_INPUT_* properties in
/run/udev/data. A "real keyboard" has the letter keys, is not virtual
(/devices/virtual: ydotool, remote desktops) and is not a security key
that pretends to be a keyboard. A convertible laptop keeps its built-in
keyboard attached even when folded (the tablet-mode switch cannot be read
without root), so there the keyboard does not appear by itself: the bar
button is the way.
"""
import json
import os
import signal
import struct

PROG = "wvkbd-mobintl"
CONFIG = os.path.expanduser("~/.config/zeta/osk.json")
MODES = ("auto", "on", "off")
DEVICES = "/proc/bus/input/devices"
UDEV_DATA = "/run/udev/data"
BAR_SIGNAL = 16             # SIGRTMIN+16: the keyboard button in the bar (system/dock.py)
WORD_BITS = 8 * struct.calcsize("l")     # the kernel prints its bitmaps in longs

# key codes (linux/input-event-codes.h)
EV_KEY, EV_ABS = 1, 3
INPUT_PROP_DIRECT = 1
BTN_TOUCH, BTN_TOOL_PEN = 330, 320
ABS_X, ABS_MT_POSITION_X = 0, 53
LETTERS = (16, 17, 18, 19, 20, 21, 22, 23, 24, 25,      # q w e r t y u i o p
           30, 31, 32, 33, 34, 35, 36, 37, 38,           # a s d f g h j k l
           44, 45, 46, 47, 48, 49, 50,                   # z x c v b n m
           57, 28)                                       # space, enter
# devices that announce a full keyboard but are not one people type on
NOT_KEYBOARDS = ("yubikey", "nitrokey", "solokey", "onlykey", "token")

# wvkbd: the dark ZETA RAYS look, heights in logical pixels (portrait and
# landscape), the QWERTY layer first, then symbols and emoji
WVKBD_ARGS = ["-H", "280", "-L", "230",
              "-l", "full,special,emoji", "--landscape-layers", "landscape,landscapespecial,emoji",
              "--bg", "141416", "--fg", "2c2c30", "--fg-sp", "3a3a40",
              "--text", "f5f5f7", "--text-sp", "f5f5f7"]


# ================================================================ detection
def parse_devices(text):
    """The blocks of /proc/bus/input/devices -> [{name, bus, sysfs, handlers,
    bits: {"PROP": str, "EV": str, "KEY": str, "ABS": str}}]."""
    out, cur = [], None
    for line in (text or "").splitlines():
        line = line.rstrip()
        if not line:
            if cur:
                out.append(cur)
            cur = None
            continue
        if cur is None:
            cur = {"name": "", "bus": "", "sysfs": "", "handlers": [], "bits": {}}
        kind, _, rest = line.partition(": ")
        if kind == "I":
            for part in rest.split():
                k, _, v = part.partition("=")
                if k == "Bus":
                    cur["bus"] = v.lower()
        elif kind == "N":
            k, _, v = rest.partition("=")
            cur["name"] = v.strip().strip('"')
        elif kind == "S":
            cur["sysfs"] = rest.partition("=")[2].strip()
        elif kind == "H":
            cur["handlers"] = rest.partition("=")[2].split()
        elif kind == "B":
            k, _, v = rest.partition("=")
            cur["bits"][k.strip()] = v.strip()
    if cur:
        out.append(cur)
    return out


def has_bit(bitmap, bit, word_bits=WORD_BITS):
    """Is `bit` set in a kernel bitmap as printed in /proc ("402000000 3803078f800d001 ...":
    longs in hex, the most significant first)?"""
    words = (bitmap or "").split()
    i, b = divmod(bit, word_bits)
    if i >= len(words):
        return False
    try:
        return bool(int(words[len(words) - 1 - i], 16) >> b & 1)
    except ValueError:
        return False


def event_name(dev):
    return next((h for h in dev["handlers"] if h.startswith("event")), "")


def udev_properties(event, root=UDEV_DATA):
    """ID_INPUT_* properties udev stored for /dev/input/eventN ({} if unknown)."""
    if not event.startswith("event") or not event[5:].isdigit():
        return {}
    path = os.path.join(root, "c13:%d" % (64 + int(event[5:])))
    props = {}
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                if line.startswith("E:ID_INPUT"):
                    k, _, v = line[2:].strip().partition("=")
                    props[k] = v
    except OSError:
        pass
    return props


def is_virtual(dev):
    return dev["sysfs"].startswith("/devices/virtual/")


def is_keyboard(dev, word_bits=WORD_BITS):
    """A keyboard people type on: letter keys, not virtual, not a security key."""
    if is_virtual(dev) or not has_bit(dev["bits"].get("EV", ""), EV_KEY, word_bits):
        return False
    name = dev["name"].lower()
    if any(w in name for w in NOT_KEYBOARDS):
        return False
    keys = dev["bits"].get("KEY", "")
    return all(has_bit(keys, k, word_bits) for k in LETTERS)


def is_touchscreen(dev, udev=None, word_bits=WORD_BITS):
    """A touch screen (not a touchpad, not a pen-only tablet)."""
    if is_virtual(dev):
        return False
    if udev and udev.get("ID_INPUT_TOUCHSCREEN") == "1":
        return True
    bits = dev["bits"]
    if not has_bit(bits.get("PROP", ""), INPUT_PROP_DIRECT, word_bits):
        return False
    if not has_bit(bits.get("EV", ""), EV_ABS, word_bits):
        return False
    abs_ = bits.get("ABS", "")
    keys = bits.get("KEY", "")
    if has_bit(abs_, ABS_MT_POSITION_X, word_bits):
        return True
    return (has_bit(abs_, ABS_X, word_bits) and has_bit(keys, BTN_TOUCH, word_bits)
            and not has_bit(keys, BTN_TOOL_PEN, word_bits))


def detect(text=None, udev_root=UDEV_DATA, gone=(), word_bits=WORD_BITS):
    """{"touch": bool, "keyboard": bool, "keyboards": [names], "touchscreens": [names]}.
    `gone`: event names just removed (a removal can be seen before the kernel list changes)."""
    if text is None:
        try:
            with open(DEVICES, encoding="utf-8", errors="replace") as f:
                text = f.read()
        except OSError:
            text = ""
    kbd, touch = [], []
    for dev in parse_devices(text):
        ev = event_name(dev)
        if ev and ev in gone:
            continue
        udev = udev_properties(ev, udev_root) if ev else {}
        if is_touchscreen(dev, udev, word_bits):
            touch.append(dev["name"])
        elif is_keyboard(dev, word_bits):
            kbd.append(dev["name"])
    return {"touch": bool(touch), "keyboard": bool(kbd), "keyboards": kbd, "touchscreens": touch}


# ================================================================ decisions
def load_config(path=None):
    """{"mode": auto|on|off}; a missing or broken file gives the default."""
    try:
        with open(path or CONFIG, encoding="utf-8") as f:
            mode = json.load(f).get("mode")
    except (OSError, ValueError, AttributeError):
        mode = None
    return {"mode": mode if mode in MODES else "auto"}


def save_config(mode, path=None):
    if mode not in MODES:
        raise ValueError(mode)
    path = path or CONFIG
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump({"mode": mode}, f)
    os.replace(path + ".tmp", path)


def plan(mode, found):
    """What the keyboard should be now at login or after a change in
    Settings: "show" or "stop" (nothing running; the bar button starts it)."""
    if mode == "off":
        return "stop"
    if mode == "on":
        return "show"
    if not found["touch"]:
        return "stop"
    return "stop" if found["keyboard"] else "show"


def hotplug_plan(mode, found, running):
    """After a keyboard or touch screen came or went: "show" (start it or
    show it), "hide" or None (nothing to do). Only in auto mode."""
    if mode != "auto":
        return None
    if not found["touch"] or found["keyboard"]:
        return "hide" if running else None
    return "show"


def bar_visible(mode, found):
    """The bar button: on touch screens (auto) or when always on."""
    return mode == "on" or (mode == "auto" and found["touch"])


def switch_state(mode, found):
    """Settings › Accessibility: the switch is on when the keyboard can appear."""
    return mode == "on" or (mode == "auto" and found["touch"])


def mode_for_switch(on, found):
    """The mode the Settings switch writes: on a touch screen "auto" (it
    appears by itself), elsewhere "on"; off is "off"."""
    if not on:
        return "off"
    return "auto" if found["touch"] else "on"


def wvkbd_argv(hidden=False, extra=None):
    argv = [PROG] + list(extra if extra is not None else WVKBD_ARGS)
    if hidden:
        argv.append("--hidden")
    return argv


# ================================================================ the process
def runtime_state_path():
    base = os.environ.get("XDG_RUNTIME_DIR") or "/tmp"
    return os.path.join(base, "zeta", "osk.json")


def own_pids(name=PROG, proc="/proc", uid=None):
    """PIDs of `name` (exact process name) owned by this user."""
    uid = os.getuid() if uid is None else uid
    pids = []
    try:
        entries = os.listdir(proc)
    except OSError:
        return pids
    for e in entries:
        if not e.isdigit():
            continue
        try:
            with open(os.path.join(proc, e, "comm"), encoding="utf-8") as f:
                if f.read().strip() != name[:15]:
                    continue
            if os.stat(os.path.join(proc, e)).st_uid != uid:
                continue
        except OSError:
            continue
        pids.append(int(e))
    return sorted(pids)


def read_visible():
    try:
        with open(runtime_state_path(), encoding="utf-8") as f:
            return json.load(f).get("visible") is True
    except (OSError, ValueError, AttributeError):
        return False


def write_visible(visible):
    path = runtime_state_path()
    try:
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        with open(path + ".tmp", "w", encoding="utf-8") as f:
            json.dump({"visible": bool(visible)}, f)
        os.replace(path + ".tmp", path)
    except OSError:
        pass


def installed():
    import shutil
    return shutil.which(PROG) is not None


UNIT = "zeta-osk-keyboard"


def wayland_display(env=None, runtime=None):
    """The Wayland socket to draw on: $WAYLAND_DISPLAY, else the newest
    wayland-N socket of this user (a unit started by udev may not have the
    session's environment); "" when there is no graphical session."""
    env = os.environ if env is None else env
    if env.get("WAYLAND_DISPLAY"):
        return env["WAYLAND_DISPLAY"]
    runtime = runtime or env.get("XDG_RUNTIME_DIR") or ""
    best, newest = "", -1.0
    try:
        names = os.listdir(runtime)
    except OSError:
        return ""
    for n in names:
        if n.startswith("wayland-") and not n.endswith(".lock"):
            try:
                t = os.stat(os.path.join(runtime, n)).st_mtime
            except OSError:
                continue
            if t > newest:
                best, newest = n, t
    return best


def run_argv(display, hidden=False):
    """wvkbd in its own transient user unit (it outlives whoever started it)."""
    return (["systemd-run", "--user", "--quiet", "--collect", "--unit", UNIT,
             "--setenv=WAYLAND_DISPLAY=" + display] + wvkbd_argv(hidden))


def start(hidden):
    """Start wvkbd (or show/hide the one running)."""
    import subprocess
    if own_pids():
        return show() if not hidden else hide()
    display = wayland_display()
    if not display:
        return False
    try:
        ok = subprocess.run(run_argv(display, hidden), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, timeout=15).returncode == 0
    except FileNotFoundError:
        # no systemd-run (never on ZETA RAYS): started detached from here
        try:
            subprocess.Popen(wvkbd_argv(hidden), start_new_session=True, stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             env=dict(os.environ, WAYLAND_DISPLAY=display))
            ok = True
        except OSError:
            ok = False
    except (OSError, subprocess.SubprocessError):
        ok = False
    if not ok:
        # the unit already exists: someone started it a moment ago (login and
        # a device check at the same time); never a second keyboard
        return bool(own_pids()) and (show() if not hidden else hide())
    write_visible(not hidden)
    return True


def _signal(sig):
    sent = False
    for pid in own_pids():
        try:
            os.kill(pid, sig)
            sent = True
        except OSError:
            pass
    return sent


def show():
    ok = _signal(signal.SIGUSR2)
    if ok:
        write_visible(True)
    return ok


def hide():
    ok = _signal(signal.SIGUSR1)
    if ok:
        write_visible(False)
    return ok


def stop():
    _signal(signal.SIGTERM)
    write_visible(False)
    return True


def refresh_bar():
    import subprocess
    try:
        subprocess.run(["pkill", "-RTMIN+%d" % BAR_SIGNAL, "-x", "waybar"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
    except (OSError, subprocess.SubprocessError):
        pass


def apply(mode=None, found=None):
    """Bring the keyboard to what the mode and the devices want (login, Settings)."""
    mode = mode or load_config()["mode"]
    found = found or detect()
    what = plan(mode, found)
    if what == "stop":
        stop()
    elif installed():
        start(hidden=False)
    refresh_bar()
    return what


def toggle():
    """The bar button and "show/hide the keyboard"."""
    if own_pids() and read_visible():
        return "hidden" if hide() else "error"
    if not installed():
        return "missing"
    return "shown" if start(hidden=False) else "error"
