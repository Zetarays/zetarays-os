#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for the on-screen keyboard, the hotspot and game mode (5.0):
system/osk.py, system/hotspot.py, system/game_mode.py, agent/cap_devices.py,
the Settings texts (ui/osk_group.py, ui/hotspot_group.py,
ui/game_mode_group.py, without GTK) and the files around them (udev rule,
user unit, NetworkManager dispatcher, nftables set, gamemode.ini, bar).

No device, NetworkManager, wvkbd or GameMode is needed: /proc/bus/input/devices
and udev data are samples written from real machines' formats, nmcli/iw
answers are samples, every command is recorded by a fake. HOME and
XDG_RUNTIME_DIR are temporary folders.

    python3 tools/tests/test_devices.py
"""
import json
import os
import re
import shutil
import signal
import sys
import tempfile
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..", "..")
CHROOT = os.path.join(ROOT, "live-build", "config", "includes.chroot")
sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))
os.environ.setdefault("ZETA_I18N_DATA", os.path.join(CHROOT, "usr", "share", "zeta", "i18n-data"))
TMP = os.path.realpath(tempfile.mkdtemp(prefix="zeta-devices-test-"))
os.environ["HOME"] = TMP
RUNTIME = os.path.join(TMP, "run")
os.makedirs(RUNTIME, mode=0o700)
os.environ["XDG_RUNTIME_DIR"] = RUNTIME
os.environ.pop("XDG_CONFIG_HOME", None)
for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES"):
    os.environ.pop(name, None)
os.environ["LANG"] = "C"

from system import game_mode as G, hotspot as H, osk as K  # noqa: E402
from intelligence.agent import capabilities as C, cap_devices as CD  # noqa: E402
from intelligence.agent.understanding import understanding  # noqa: E402
from ui import game_mode_group as GG, hotspot_group as HG, osk_group as OG  # noqa: E402

DATA = json.load(open(os.path.join(HERE, "data", "devices.json"), encoding="utf-8"))
passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
    else:
        failed += 1
        print("FAIL", name, detail)


def read(rel):
    with open(os.path.join(CHROOT, rel), encoding="utf-8") as f:
        return f.read()


# ================================================================ samples
LAPTOP_KBD = """I: Bus=0011 Vendor=0001 Product=0001 Version=ab83
N: Name="AT Translated Set 2 keyboard"
P: Phys=isa0060/serio0/input0
S: Sysfs=/devices/platform/i8042/serio0/input/input0
U: Uniq=
H: Handlers=sysrq kbd leds event0
B: PROP=0
B: EV=120013
B: KEY=402000000 3803078f800d001 feffffdfffefffff fffffffffffffffe
B: MSC=10
B: LED=7
"""
POWER = """I: Bus=0019 Vendor=0000 Product=0001 Version=0000
N: Name="Power Button"
P: Phys=PNP0C0C/button/input0
S: Sysfs=/devices/LNXSYSTM:00/LNXSYBUS:00/PNP0C0C:00/input/input2
U: Uniq=
H: Handlers=kbd event2
B: PROP=0
B: EV=3
B: KEY=10000000000000 0
"""
TOUCHPAD = """I: Bus=0018 Vendor=06cb Product=ce67 Version=0100
N: Name="SYNA8004:00 06CB:CE67 Touchpad"
P: Phys=i2c-SYNA8004:00
S: Sysfs=/devices/pci0000:00/0000:00:15.0/i2c_designware.0/i2c-0/i2c-SYNA8004:00/0018:06CB:CE67.0001/input/input5
U: Uniq=
H: Handlers=mouse0 event5
B: PROP=5
B: EV=1b
B: KEY=e520 10000 0 0 0 0
B: ABS=2e0800000000003
B: MSC=20
"""
TOUCHSCREEN = """I: Bus=0018 Vendor=04f3 Product=2a8c Version=0100
N: Name="ELAN2514:00 04F3:2A8C"
P: Phys=i2c-ELAN2514:00
S: Sysfs=/devices/pci0000:00/0000:00:15.1/i2c_designware.1/i2c-1/i2c-ELAN2514:00/0018:04F3:2A8C.0002/input/input7
U: Uniq=
H: Handlers=mouse1 event7
B: PROP=2
B: EV=1b
B: KEY=400 0 0 0 0 0
B: ABS=3273800000000003
B: MSC=20
"""
PEN_DISPLAY = """I: Bus=0003 Vendor=056a Product=0390 Version=0110
N: Name="Wacom Cintiq 16 Pen"
P: Phys=usb-0000:00:14.0-2/input0
S: Sysfs=/devices/pci0000:00/0000:00:14.0/usb1/1-2/1-2:1.0/0003:056A:0390.0003/input/input9
U: Uniq=
H: Handlers=mouse2 event9
B: PROP=2
B: EV=1b
B: KEY=1c03 0 0 0 0 0
B: ABS=3000003
B: MSC=11
"""
USB_KBD = """I: Bus=0003 Vendor=046d Product=c31c Version=0110
N: Name="Logitech USB Keyboard"
P: Phys=usb-0000:00:14.0-3/input0
S: Sysfs=/devices/pci0000:00/0000:00:14.0/usb1/1-3/1-3:1.0/0003:046D:C31C.0004/input/input11
U: Uniq=
H: Handlers=sysrq kbd leds event11
B: PROP=0
B: EV=120013
B: KEY=1000000000007 ff9f207ac14057ff febeffdfffefffff fffffffffffffffe
B: MSC=10
B: LED=7
"""
YDOTOOL = """I: Bus=0006 Vendor=2333 Product=6666 Version=0000
N: Name="ydotoold virtual device"
P: Phys=
S: Sysfs=/devices/virtual/input/input20
U: Uniq=
H: Handlers=sysrq kbd mouse3 event20
B: PROP=0
B: EV=7
B: KEY=ffffffffffffffff ffffffffffffffff ffffffffffffffff fffffffffffffffe
"""
YUBIKEY = """I: Bus=0003 Vendor=1050 Product=0407 Version=0110
N: Name="Yubico YubiKey OTP+FIDO+CCID"
P: Phys=usb-0000:00:14.0-4/input0
S: Sysfs=/devices/pci0000:00/0000:00:14.0/usb1/1-4/1-4:1.0/0003:1050:0407.0005/input/input12
U: Uniq=
H: Handlers=sysrq kbd leds event12
B: PROP=0
B: EV=120013
B: KEY=1000000000007 ff800000000007ff febeffdfffefffff fffffffffffffffe
"""
# a touch screen udev knows about but whose bitmaps say little (a USB one, single touch)
USB_TOUCH = """I: Bus=0003 Vendor=0eef Product=0001 Version=0100
N: Name="eGalax Inc. USB TouchController"
P: Phys=usb-0000:00:14.0-5/input0
S: Sysfs=/devices/pci0000:00/0000:00:14.0/usb1/1-5/1-5:1.0/0003:0EEF:0001.0006/input/input13
U: Uniq=
H: Handlers=mouse4 event13
B: PROP=0
B: EV=b
B: KEY=400 0 0 0 0 0
B: ABS=3
"""


def devices(*blocks):
    return "\n".join(blocks)


# ================================================================ osk: bitmaps and detection
check("bit 0 of the lowest word", K.has_bit("1", 0, 64) and not K.has_bit("2", 0, 64))
check("bit 330 (BTN_TOUCH) in the 6th word", K.has_bit("400 0 0 0 0 0", 330, 64))
check("bit beyond the bitmap", not K.has_bit("1", 200, 64))
check("32-bit words (armhf)", K.has_bit("400 0 0 0 0 0 0 0 0 0 0", 330, 32)
      and not K.has_bit("400 0 0 0 0 0 0 0 0 0 0", 330, 64))
check("garbage bitmap", not K.has_bit("zz", 0, 64) and not K.has_bit("", 3, 64))

parsed = K.parse_devices(devices(LAPTOP_KBD, TOUCHSCREEN))
check("parse: two devices", len(parsed) == 2, parsed)
check("parse: name, bus, sysfs, handlers", parsed[0]["name"] == "AT Translated Set 2 keyboard"
      and parsed[0]["bus"] == "0011" and parsed[0]["handlers"][-1] == "event0"
      and parsed[1]["sysfs"].endswith("input7"))
check("parse: bits", parsed[1]["bits"]["PROP"] == "2" and parsed[1]["bits"]["ABS"] == "3273800000000003")
check("parse: empty", K.parse_devices("") == [] and K.parse_devices(None) == [])

UDEV = os.path.join(TMP, "udev")
os.makedirs(UDEV)


def detect(*blocks, gone=()):
    return K.detect(devices(*blocks), udev_root=UDEV, gone=gone, word_bits=64)


d = detect(LAPTOP_KBD, POWER, TOUCHPAD)
check("laptop: keyboard, no touch", d["keyboard"] and not d["touch"]
      and d["keyboards"] == ["AT Translated Set 2 keyboard"], d)
check("power button is not a keyboard", "Power Button" not in d["keyboards"])
check("touchpad is not a touch screen", not d["touch"])
d = detect(POWER, TOUCHSCREEN)
check("tablet: touch, no keyboard", d["touch"] and not d["keyboard"], d)
d = detect(POWER, TOUCHSCREEN, USB_KBD)
check("tablet + USB keyboard", d["touch"] and d["keyboard"] and d["keyboards"] == ["Logitech USB Keyboard"], d)
d = detect(POWER, TOUCHSCREEN, USB_KBD, gone=("event11",))
check("keyboard just unplugged (gone)", d["touch"] and not d["keyboard"], d)
d = detect(TOUCHSCREEN, YDOTOOL)
check("virtual keyboard (ydotool) ignored", d["touch"] and not d["keyboard"], d)
d = detect(TOUCHSCREEN, YUBIKEY)
check("security key ignored", not d["keyboard"], d)
d = detect(PEN_DISPLAY)
check("pen display is not a touch screen", not d["touch"], d)
d = detect(USB_TOUCH)
check("single-touch USB screen without udev data: not seen", not d["touch"], d)
with open(os.path.join(UDEV, "c13:77"), "w") as f:          # event13 -> 64 + 13
    f.write("I:123\nE:ID_INPUT=1\nE:ID_INPUT_TOUCHSCREEN=1\nG:seat\n")
d = detect(USB_TOUCH)
check("udev says touch screen", d["touch"] and d["touchscreens"] == ["eGalax Inc. USB TouchController"], d)
check("udev properties", K.udev_properties("event13", UDEV) == {"ID_INPUT": "1", "ID_INPUT_TOUCHSCREEN": "1"})
check("udev: bad names", K.udev_properties("mouse1", UDEV) == {} and K.udev_properties("event", UDEV) == {})
check("detect with no file", K.detect("", udev_root=UDEV) == {"touch": False, "keyboard": False,
                                                              "keyboards": [], "touchscreens": []})

# ================================================================ osk: decisions
T, TK, N, NK = ({"touch": True, "keyboard": False}, {"touch": True, "keyboard": True},
                {"touch": False, "keyboard": False}, {"touch": False, "keyboard": True})
check("plan auto", K.plan("auto", T) == "show" and K.plan("auto", TK) == "stop"
      and K.plan("auto", N) == "stop" and K.plan("auto", NK) == "stop")
check("plan on/off", K.plan("on", NK) == "show" and K.plan("off", T) == "stop")
check("hotplug: keyboard plugged", K.hotplug_plan("auto", TK, True) == "hide")
check("hotplug: keyboard unplugged", K.hotplug_plan("auto", T, True) == "show")
check("hotplug: keyboard unplugged, not running: start it", K.hotplug_plan("auto", T, False) == "show")
check("hotplug: keyboard plugged, not running: nothing", K.hotplug_plan("auto", TK, False) is None)
check("hotplug: only in auto", K.hotplug_plan("on", TK, True) is None and K.hotplug_plan("off", T, True) is None)
check("hotplug: touch screen gone", K.hotplug_plan("auto", NK, True) == "hide")
check("bar button", K.bar_visible("auto", T) and K.bar_visible("auto", TK) and not K.bar_visible("auto", NK)
      and K.bar_visible("on", N) and not K.bar_visible("off", T))
check("switch state", K.switch_state("auto", T) and not K.switch_state("auto", N) and K.switch_state("on", N)
      and not K.switch_state("off", T))
check("switch writes", K.mode_for_switch(True, T) == "auto" and K.mode_for_switch(True, N) == "on"
      and K.mode_for_switch(False, T) == "off")
argv = K.wvkbd_argv()
check("wvkbd argv", argv[0] == "wvkbd-mobintl" and "--hidden" not in argv and "-l" in argv
      and argv[argv.index("-l") + 1].startswith("full,"), argv)
check("wvkbd hidden", K.wvkbd_argv(hidden=True)[-1] == "--hidden")
check("wvkbd: process name fits comm", len(K.PROG) <= 15)

cfg = os.path.join(TMP, "osk.json")
check("config default", K.load_config(cfg) == {"mode": "auto"})
K.save_config("on", cfg)
check("config saved", K.load_config(cfg) == {"mode": "on"})
with open(cfg, "w") as f:
    f.write('{"mode": "sideways"}')
check("config unknown mode", K.load_config(cfg) == {"mode": "auto"})
with open(cfg, "w") as f:
    f.write("[1, 2")
check("config broken", K.load_config(cfg) == {"mode": "auto"})
try:
    K.save_config("maybe", cfg)
    check("config refuses a bad mode", False)
except ValueError:
    check("config refuses a bad mode", True)

# processes by /proc, exact name and own uid
PROC = os.path.join(TMP, "proc")
for pid, comm in ((101, "wvkbd-mobintl"), (102, "bash"), (103, "wvkbd-mobintl-x")):
    os.makedirs(os.path.join(PROC, str(pid)))
    with open(os.path.join(PROC, str(pid), "comm"), "w") as f:
        f.write(comm + "\n")
os.makedirs(os.path.join(PROC, "self"))
check("own pids: exact name", K.own_pids(proc=PROC) == [101], K.own_pids(proc=PROC))
check("own pids: other user", K.own_pids(proc=PROC, uid=os.getuid() + 1) == [])

# toggle / show / hide with fake processes and signals
sent = []
with mock.patch.object(K, "own_pids", lambda *a, **k: [4242]), \
        mock.patch.object(K, "installed", lambda: True), \
        mock.patch.object(K.os, "kill", lambda pid, sig: sent.append((pid, sig))):
    K.write_visible(False)
    check("toggle shows", K.toggle() == "shown")
check("show = SIGUSR2", (4242, signal.SIGUSR2) in sent, sent)
check("state visible", K.read_visible())
sent.clear()
with mock.patch.object(K, "own_pids", lambda *a, **k: [4242]), \
        mock.patch.object(K.os, "kill", lambda pid, sig: sent.append((pid, sig))):
    check("toggle hides", K.toggle() == "hidden")
check("hide = SIGUSR1", sent == [(4242, signal.SIGUSR1)], sent)
check("state hidden", not K.read_visible())
started = []


class Done:
    def __init__(self, rc):
        self.returncode = rc


with mock.patch.object(K, "own_pids", lambda *a, **k: []), \
        mock.patch.object(K, "installed", lambda: True), \
        mock.patch.dict(os.environ, {"WAYLAND_DISPLAY": "wayland-1"}), \
        mock.patch("subprocess.run", lambda argv, **kw: started.append((argv, kw)) or Done(0)):
    check("toggle starts when not running", K.toggle() == "shown")
check("started visible in its own unit", started and started[0][0][:2] == ["systemd-run", "--user"]
      and "zeta-osk-keyboard" in started[0][0] and "--setenv=WAYLAND_DISPLAY=wayland-1" in started[0][0]
      and "--hidden" not in started[0][0] and started[0][0][started[0][0].index("wvkbd-mobintl"):] == K.wvkbd_argv(),
      started)
started.clear()
with mock.patch.object(K, "own_pids", lambda *a, **k: []), \
        mock.patch.object(K, "installed", lambda: True), \
        mock.patch.dict(os.environ, {"WAYLAND_DISPLAY": "wayland-1"}), \
        mock.patch("subprocess.run", lambda argv, **kw: Done(1)), \
        mock.patch("subprocess.Popen", lambda argv, **kw: started.append(argv)):
    check("unit exists already and nothing runs: no second keyboard", K.start(hidden=False) is False and not started)
env = {"XDG_RUNTIME_DIR": os.path.join(TMP, "rt2")}
os.makedirs(env["XDG_RUNTIME_DIR"])
check("no Wayland socket: no session", K.wayland_display(env) == "")
for n in ("wayland-0", "wayland-0.lock", "wayland-1"):
    open(os.path.join(env["XDG_RUNTIME_DIR"], n), "w").close()
os.utime(os.path.join(env["XDG_RUNTIME_DIR"], "wayland-0"), (1, 1))
check("newest Wayland socket", K.wayland_display(env) == "wayland-1")
check("WAYLAND_DISPLAY wins", K.wayland_display({"WAYLAND_DISPLAY": "wayland-7"}) == "wayland-7")
with mock.patch.object(K, "own_pids", lambda *a, **k: []), mock.patch.dict(os.environ, {"WAYLAND_DISPLAY": ""}), \
        mock.patch.object(K, "wayland_display", lambda *a: ""):
    check("no session: not started", K.start(hidden=False) is False)
with mock.patch.object(K, "own_pids", lambda *a, **k: []), mock.patch.object(K, "installed", lambda: False):
    check("toggle: not installed", K.toggle() == "missing")
calls = []
with mock.patch.object(K, "own_pids", lambda *a, **k: []), \
        mock.patch.object(K, "installed", lambda: True), \
        mock.patch.object(K, "refresh_bar", lambda: None), \
        mock.patch.object(K, "start", lambda hidden: calls.append(("start", hidden)) or True), \
        mock.patch.object(K, "stop", lambda: calls.append(("stop",)) or True):
    K.apply("auto", T)
    K.apply("auto", TK)
    K.apply("auto", N)
    K.apply("off", T)
check("apply at login", calls == [("start", False), ("stop",), ("stop",), ("stop",)], calls)

# ================================================================ hotspot: pure parts
class Seq:
    def __init__(self, s):
        self.s, self.i = s, 0

    def choice(self, alphabet):
        c = alphabet[self.i % len(alphabet)]
        self.i += 1
        return c


pw = H.new_password()
check("password shape", re.fullmatch(r"[a-z2-9]{4}-[a-z2-9]{4}-[a-z2-9]{4}", pw), pw)
check("password valid for WPA2", H.valid_password(pw))
check("password alphabet: nothing that looks alike", not set("lo01") & set(H.ALPHABET) and len(H.ALPHABET) == 32)
check("passwords differ", len({H.new_password() for _ in range(50)}) == 50)
check("password with a given rng", H.new_password(rng=Seq("")) == "abcd-efgh-ijkm")
check("valid_password bounds", not H.valid_password("short") and not H.valid_password("x" * 64)
      and H.valid_password("x" * 63) and not H.valid_password("abcdefgh" + chr(232)))
check("ssid", H.ssid_for("lab-pc.local") == "ZETA-lab-pc")
check("ssid: odd host", H.ssid_for("") == "ZETA-hotspot" and H.ssid_for("pc of lab") == "ZETA-pcoflab")
check("ssid: at most 32 bytes", len(H.ssid_for("a" * 60).encode()) == 32)
check("qr escape", H.qr_escape('a;b,c:d\\e"f') == 'a\\;b\\,c\\:d\\\\e\\"f', H.qr_escape('a;b,c:d\\e"f'))
check("qr text", H.qr_text("ZETA-pc", "abcd-efgh-ijkm") == "WIFI:T:WPA;S:ZETA-pc;P:abcd-efgh-ijkm;;")
check("qr text escaped", H.qr_text("Home;1", "p:w") == "WIFI:T:WPA;S:Home\\;1;P:p\\:w;;")
qa = H.qrencode_argv()
check("qrencode reads stdin, PNG to stdout", qa[0] == "qrencode" and qa[-2:] == ["-o", "-"]
      and "PNG" in qa and not any("WIFI" in a for a in qa), qa)

IW_LIST_AP = """Wiphy phy0
\twiphy index: 0
\tmax # scan SSIDs: 4
\tSupported interface modes:
\t\t * IBSS
\t\t * managed
\t\t * AP
\t\t * AP/VLAN
\t\t * monitor
\t\t * P2P-client
\t\t * P2P-GO
\tBand 1:
\t\tCapabilities: 0x1ff
\tsoftware interface modes (can always be added):
\t\t * AP/VLAN
\t\t * monitor
\tvalid interface combinations:
\t\t * #{ managed } <= 1, #{ AP, P2P-client, P2P-GO } <= 1,
\t\t   total <= 3, #channels <= 2
"""
IW_LIST_NOAP = """Wiphy phy1
\tSupported interface modes:
\t\t * managed
\t\t * AP/VLAN
\t\t * monitor
\tBand 1:
"""
IW_DEV = """phy#1
\tInterface wlx001122
\t\tifindex 5
\t\ttype managed
phy#0
\tInterface wlp2s0
\t\tifindex 3
\t\twdev 0x1
\t\taddr 00:11:22:33:44:55
\t\ttype managed
"""
modes = H.parse_iw_list(IW_LIST_AP + IW_LIST_NOAP)
check("iw list: AP", "AP" in modes["phy0"] and "managed" in modes["phy0"], modes)
check("iw list: AP/VLAN is not AP", "AP" not in modes["phy1"] and "AP/VLAN" in modes["phy1"], modes)
check("iw list: software modes not mixed in", modes["phy0"] >= {"AP"} and "Capabilities: 0x1ff" not in modes["phy0"])
check("iw dev", H.parse_iw_dev(IW_DEV) == {"wlx001122": "phy1", "wlp2s0": "phy0"})


def nmdev(*rows):
    return H.parse_devices("\n".join(rows))


ETH_UP = "enp3s0:ethernet:connected:Wired connection 1"
WIFI_UP = "wlp2s0:wifi:connected:Home\\:5G"
WIFI_FREE = "wlp2s0:wifi:disconnected:"
LO = "lo:loopback:connected (externally):lo"
check("nm devices: escaped colon", nmdev(WIFI_UP)[0]["connection"] == "Home:5G")
check("can share: cable + Wi-Fi card free", H.check(IW_LIST_AP, IW_DEV, nmdev(ETH_UP, WIFI_FREE, LO)) == ("wlp2s0", None))
check("can share: cable + Wi-Fi in use as client", H.check(IW_LIST_AP, IW_DEV, nmdev(ETH_UP, WIFI_UP)) == ("wlp2s0", None))
check("refuse: no Wi-Fi", H.check(IW_LIST_AP, IW_DEV, nmdev(ETH_UP, LO)) == (None, "no_wifi"))
check("refuse: no AP mode", H.check(IW_LIST_NOAP, "phy#1\n\tInterface wlp2s0\n", nmdev(ETH_UP, WIFI_FREE))
      == (None, "no_ap"))
check("refuse: internet on the same card", H.check(IW_LIST_AP, IW_DEV, nmdev(WIFI_UP, LO)) == (None, "same_card"))
check("refuse: nothing to share", H.check(IW_LIST_AP, IW_DEV, nmdev(WIFI_FREE, LO)) == (None, "offline"))
check("loopback is not an uplink", H.check(IW_LIST_AP, IW_DEV, nmdev(WIFI_FREE, LO))[1] == "offline")
check("two cards: AP on the free one", H.check(IW_LIST_AP + IW_LIST_NOAP, IW_DEV,
                                               nmdev("wlx001122:wifi:connected:Home", WIFI_FREE)) == ("wlp2s0", None))
check("hotspot itself is not the uplink", H.check(IW_LIST_AP, IW_DEV, nmdev("wlp2s0:wifi:connected:zeta-hotspot"))
      == (None, "offline"))
for r in ("no_wifi", "no_ap", "same_card", "offline", "failed", "wifi_off", "other"):
    check("reason text " + r, len(H.reason_text(r)) > 20)
check("reason: AP mode named", "access point" in H.reason_text("no_ap"))

add = H.add_argv("wlp2s0", "ZETA-pc")
check("profile: WPA2 only", all(x in add for x in ("wpa-psk", "rsn", "ccmp")) and "ap" in add
      and add[add.index("ipv4.method") + 1] == "shared", add)
check("profile: never automatic", add[add.index("autoconnect") + 1] == "no")
check("profile: no password in the command line", "wifi-sec.psk" not in add and "psk" not in " ".join(add)
      .replace("wpa-psk", "").replace("psk-flags", ""), add)
check("profile: secret kept by the system", add[add.index("wifi-sec.psk-flags") + 1] == "0")
check("profile: English nmcli", add[:3] == ["env", "LC_ALL=C.UTF-8", "LANGUAGE=C"])
check("up reads the password from stdin", H.up_args() == ["--ask", "connection", "up", "id", "zeta-hotspot"])
check("secret argv", "-s" in H.secret_argv() and H.secret_argv()[-1] == "zeta-hotspot")
check("parse secret", H.parse_secret("ZETA-pc\nabcd-efgh-ijkm\n") == ("ZETA-pc", "abcd-efgh-ijkm"))
check("parse secret: empty", H.parse_secret("") == ("", ""))
check("parse active", H.parse_active("Home:wlx001122\nzeta-hotspot:wlp2s0\n") == "wlp2s0"
      and H.parse_active("Home:wlp2s0\n") == "")


# ================================================================ hotspot: start/stop with a fake NetworkManager
class FakeNM:
    def __init__(self, exists=False, active=False, add_ok=True, up_rc=0, devices=(ETH_UP, WIFI_FREE),
                 secret="ZETA-pc\nabcd-efgh-ijkm\n"):
        self.calls, self.stdin = [], []
        self.exists, self.active, self.add_ok, self.up_rc, self.devices = exists, active, add_ok, up_rc, devices
        self.secret = secret

    def run(self, argv, timeout=6, check=False):
        self.calls.append(list(argv))
        assert isinstance(argv, list) and all(isinstance(a, str) for a in argv), argv
        tail = argv[3:] if argv[:1] == ["env"] else argv
        if argv[:2] == ["iw", "list"]:
            return IW_LIST_AP
        if argv[:2] == ["iw", "dev"]:
            return IW_DEV
        if tail[:5] == ["nmcli", "-t", "-f", "DEVICE,TYPE,STATE,CONNECTION", "device"]:
            return "\n".join(self.devices)
        if tail[:3] == ["nmcli", "-t", "-f"] and "--active" in tail:
            return "zeta-hotspot:wlp2s0\n" if self.active else "Wired connection 1:enp3s0\n"
        if "-s" in tail:
            return self.secret
        if tail[:4] == ["nmcli", "-t", "-f", "NAME"]:
            return "Wired connection 1\nzeta-hotspot\n" if self.exists else "Wired connection 1\n"
        if tail[1:3] == ["connection", "add"]:
            if not self.add_ok:
                return None if check else ""
            self.exists = True
            return "added"
        if tail[1:3] == ["connection", "down"]:
            self.active = False
            return ""
        return ""

    def activate(self, args, password, limit=40):
        self.calls.append(["nmcli", "--wait", str(limit)] + list(args))
        self.stdin.append(password)
        if self.up_rc == 0:
            self.active = True
        return self.up_rc, "", None


def with_nm(nm, fn):
    with mock.patch.object(H, "run", nm.run), \
            mock.patch.object(H.network, "_activate_connection", nm.activate), \
            mock.patch.object(H.network, "wifi_enabled", lambda: True), \
            mock.patch.object(H.network, "has_wifi", lambda: True), \
            mock.patch.object(H.socket, "gethostname", lambda: "lab-pc"):
        return fn()


nm = FakeNM()
ok, why, info = with_nm(nm, lambda: H.start())
check("start: new profile", ok and why is None and info["on"] and info["ssid"] == "ZETA-pc", (ok, why, info))
check("start: profile created then started", any(c[3:6] == ["nmcli", "connection", "add"] for c in nm.calls)
      and nm.calls[-3][:3] == ["nmcli", "--wait", "30"], nm.calls)
check("start: password only on stdin", H.valid_password(nm.stdin[0])
      and not any(nm.stdin[0] in " ".join(c) for c in nm.calls), nm.stdin)
nm = FakeNM(exists=True)
ok, why, info = with_nm(nm, lambda: H.start())
check("start: existing profile keeps its password", ok and nm.stdin == [""]
      and not any("add" in c for c in nm.calls) and any("modify" in c for c in nm.calls), nm.calls)
nm = FakeNM(exists=True)
with_nm(nm, lambda: H.start(renew=True))
check("new password: profile replaced", any("delete" in c for c in nm.calls) and any("add" in c for c in nm.calls)
      and H.valid_password(nm.stdin[0]))
nm = FakeNM(devices=(WIFI_UP,))
ok, why, _ = with_nm(nm, lambda: H.start())
check("start refused: same card, nothing created", not ok and why == "same_card"
      and not any("add" in c or "up" in c for c in nm.calls), nm.calls)
nm = FakeNM(add_ok=False)
check("start: add failed", with_nm(nm, lambda: H.start())[:2] == (False, "failed"))
nm = FakeNM(up_rc=1)
check("start: activation failed", with_nm(nm, lambda: H.start())[:2] == (False, "failed"))
check("start: a new profile that never started is deleted again",
      nm.calls[-2][1:2] == ["--wait"] and "delete" in nm.calls[-1], nm.calls)
nm = FakeNM(exists=True, up_rc=1)
with_nm(nm, lambda: H.start())
check("start: a saved profile that fails to start is kept", not any("delete" in c for c in nm.calls), nm.calls)
nm = FakeNM(exists=True, secret="ZETA-pc\n\n")
ok, why, _ = with_nm(nm, lambda: H.start())
check("start: saved profile without a password gets a new one (not stuck)",
      ok and any("delete" in c for c in nm.calls) and any("add" in c for c in nm.calls)
      and H.valid_password(nm.stdin[0]), (nm.calls, nm.stdin))
nm = FakeNM(exists=True, secret="")
with_nm(nm, lambda: H.start())
check("start: an unreadable profile keeps its password", nm.stdin == [""]
      and not any("add" in c for c in nm.calls), nm.calls)
nm = FakeNM(exists=True, active=True)
check("stop", with_nm(nm, H.stop) and any("down" in c for c in nm.calls))
with mock.patch.object(H.network, "wifi_enabled", lambda: False), mock.patch.object(H.network, "has_wifi", lambda: True):
    check("Wi-Fi off", H.can_start() == (None, "wifi_off"))

# ================================================================ game mode
check("gamemode.ini shipped = ini_text()", read("etc/gamemode.ini") == G.ini_text())
custom = G.parse_ini_custom(G.ini_text())
check("ini: start/end hooks", custom["start"] == "/usr/local/bin/zeta-game-mode hook start"
      and custom["end"] == "/usr/local/bin/zeta-game-mode hook end" and custom["script_timeout"] == "10", custom)
check("ini: only [custom]", re.findall(r"^\[(\w+)\]", G.ini_text(), re.M) == ["custom"])
check("ini parse ignores other sections", G.parse_ini_custom("[general]\nstart=x\n[custom]\nend=y\n") == {"end": "y"})

s0 = G.empty_state()
s1, first = G.begin(s0, "game", now=100)
check("begin: first applies", first and s1["sources"] == ["game"] and s1["since"] == 100)
s2, again = G.begin(s1, "manual", now=200)
check("begin: second does not", not again and s2["sources"] == ["game", "manual"] and s2["since"] == 100)
s3, restore = G.finish(s2, "game")
check("finish: one left, nothing restored", not restore and s3["sources"] == ["manual"])
s4, restore = G.finish(s3, "manual")
check("finish: last one restores", restore and s4 == G.empty_state())
s5, restore = G.finish(s2, "manual", force=True)
check("finish: by hand ends everything", restore and s5["sources"] == [])
s6, restore = G.finish(G.empty_state(), "game")
check("finish: not on, nothing", not restore)
s7, restore = G.finish(s3, "game")
check("finish: unknown source, nothing", not restore and s7["sources"] == ["manual"])
check("begin does not change its input", s0 == G.empty_state() and s1["sources"] == ["game"])

todo, saved = G.apply_plan(False, {"active": "balanced", "available": ["power-saver", "balanced", "performance"]},
                           ["zeta-index.timer", "zeta-index.service"])
check("apply plan", todo == {"dnd_on": True, "profile": "performance", "stop": ["zeta-index.timer"],
                             "freeze": ["zeta-index.service"]}, todo)
check("apply plan remembers", saved == {"dnd": False, "profile": "balanced", "set_profile": "performance",
                                        "stopped": ["zeta-index.timer"], "frozen": ["zeta-index.service"]}, saved)
todo, saved = G.apply_plan(True, {"active": "balanced", "available": ["power-saver", "balanced"]}, [])
check("apply plan: DND already on, no performance mode", todo == {"dnd_on": False, "profile": None, "stop": [],
                                                                    "freeze": []} and saved["dnd"] is True)
todo, _ = G.apply_plan(False, None, [])
check("apply plan: no power-profiles-daemon", todo["profile"] is None)
todo, _ = G.apply_plan(False, {"active": "performance", "available": ["performance"]}, [])
check("apply plan: already performance", todo["profile"] is None)
rp = G.restore_plan(saved | {"dnd": False, "profile": "balanced", "set_profile": "performance",
                             "stopped": ["zeta-index.timer"], "frozen": ["zeta-index.service"]}, True, "performance")
check("restore plan", rp == {"dnd_off": True, "profile": "balanced", "start": ["zeta-index.timer"],
                             "thaw": ["zeta-index.service"]}, rp)
rp = G.restore_plan({"dnd": True, "profile": "balanced", "set_profile": "performance"}, True, "power-saver")
check("restore plan: user changed things meanwhile", rp["dnd_off"] is False and rp["profile"] is None, rp)
rp = G.restore_plan({"stopped": ["ssh.service"], "frozen": ["dbus.service"]}, False, None)
check("restore plan: only indexer units", rp["start"] == [] and rp["thaw"] == [], rp)
check("systemctl argv", G.systemctl_argv("freeze", ["zeta-index.service"])
      == ["systemctl", "--user", "freeze", "zeta-index.service"])

gcfg = os.path.join(TMP, "gm.json")
check("game config default", G.load_config(gcfg) == {"automatic": True})
G.save_config(False, gcfg)
check("game config off", G.load_config(gcfg) == {"automatic": False})
with open(gcfg, "w") as f:
    f.write("nope")
check("game config broken", G.load_config(gcfg) == {"automatic": True})


class FakeSystem:
    """zeta-dnd, systemctl --user and power-profiles-daemon."""

    def __init__(self, dnd=False, profile="balanced", units=("zeta-index.timer", "zeta-index-watch.service")):
        self.dnd, self.profile, self.units, self.calls = dnd, profile, set(units), []

    def call(self, argv, timeout=8):
        self.calls.append(list(argv))
        if argv[:2] == ["zeta-dnd", "status"]:
            return 0, json.dumps({"dnd": self.dnd})
        if argv[:1] == ["zeta-dnd"]:
            self.dnd = argv[1] == "on"
            return 0, ""
        if argv[:3] == ["systemctl", "--user", "is-active"]:
            return 3, "\n".join("active" if u in self.units else "inactive" for u in argv[3:]) + "\n"
        if argv[:3] == ["systemctl", "--user", "stop"]:
            self.units -= set(argv[3:])
        if argv[:3] == ["systemctl", "--user", "start"]:
            self.units |= {u for u in argv[3:] if not u.startswith("-")}
        return 0, ""

    def profiles(self):
        return {"active": self.profile, "available": ["power-saver", "balanced", "performance"]}

    def set_profile(self, name):
        self.calls.append(["set-profile", name])
        self.profile = name
        return True


def with_system(fs, fn):
    from system import power
    with mock.patch.object(G, "_call", fs.call), \
            mock.patch.object(power, "power_profiles", fs.profiles), \
            mock.patch.object(power, "set_power_profile", fs.set_profile):
        return fn()


fs = FakeSystem()
check("turn on by hand", with_system(fs, lambda: G.turn_on("manual")))
check("on: DND, performance, indexer stopped", fs.dnd and fs.profile == "performance" and not fs.units, fs.calls)
check("on: state file", G.load_state()["sources"] == ["manual"] and G.is_on())
check("on again: nothing new", not with_system(fs, lambda: G.turn_on("game")))
check("game ends while on by hand: stays on", not with_system(fs, lambda: G.hook("end")) and fs.dnd)
check("off by hand: restored", with_system(fs, lambda: G.turn_off("manual")))
check("off: DND off, balanced, indexer back", not fs.dnd and fs.profile == "balanced"
      and fs.units == {"zeta-index.timer", "zeta-index-watch.service"}, (fs.dnd, fs.profile, fs.units))
check("off: not on any more", not G.is_on())
fs = FakeSystem(dnd=True)
with_system(fs, lambda: G.hook("start"))
check("game starts: game mode on", G.load_state()["sources"] == ["game"])
with_system(fs, lambda: G.hook("end"))
check("game ends: DND stays on (it was on before)", fs.dnd and not G.is_on())
G.save_config(False)
fs = FakeSystem()
check("automatic off: a game changes nothing", not with_system(fs, lambda: G.hook("start")) and not fs.calls)
G.save_config(True)
fs = FakeSystem()
with_system(fs, lambda: G.hook("start"))
fs.profile = "power-saver"                     # the user changed it during the game
with_system(fs, lambda: G.turn_off("manual"))
check("by hand off ends a game's mode, keeps the user's power mode", not G.is_on() and fs.profile == "power-saver")

# ================================================================ by voice
PHRASES = DATA["phrases"]
for want, phrases in PHRASES.items():
    for p in phrases:
        got = understanding(p)
        check("voice: %s -> %s" % (p, want), got == [(want, {})], got)
for p in DATA["not_device"]:
    got = understanding(p)
    check("voice: not a device command: " + p, not got or got[0][0] not in PHRASES, got)
for name in PHRASES:
    check("registered: " + name, name in C.REGISTRY)
check("reads are read-only", C.REGISTRY["hotspot_info"].risk == "read" and C.REGISTRY["game_mode_status"].risk == "read")

with mock.patch.object(H, "status", lambda: {"on": False, "device": "", "ssid": "", "password": ""}), \
        mock.patch.object(H, "can_start", lambda: (None, "no_ap")), \
        mock.patch.object(H, "start", lambda **k: (_ for _ in ()).throw(AssertionError("must not start"))):
    out = C.REGISTRY["hotspot_on"].check({})
check("voice hotspot refused before anything", out is not None and not out.ok and "access point" in out.message,
      out)
with mock.patch.object(H, "status", lambda: {"on": False, "device": "", "ssid": "", "password": ""}), \
        mock.patch.object(H, "start", lambda **k: (True, None, {"on": True, "ssid": "ZETA-pc",
                                                                 "password": "abcd-efgh-ijkm", "device": "w"})):
    out = CD.hotspot_on({})
check("voice hotspot on: says name and password", out.ok and "ZETA-pc" in out.message
      and "abcd-efgh-ijkm" in out.message, out)
check("voice hotspot on: password not in the log", "abcd" not in json.dumps(out.data))
with mock.patch.object(H, "status", lambda: {"on": False, "device": "", "ssid": "", "password": ""}):
    out = CD.hotspot_info({})
check("voice hotspot info when off", out.ok and "off" in out.message)
with mock.patch.object(K, "installed", lambda: False):
    out = C.REGISTRY["osk_show"].check({})
check("voice keyboard: not installed", out is not None and not out.ok)
with mock.patch.object(K, "own_pids", lambda *a, **k: []):
    check("voice hide when not open", CD.osk_hide({}).ok)
fs = FakeSystem()
out = with_system(fs, lambda: CD.game_mode_on({}))
check("voice game mode on", out.ok and G.is_on() and fs.dnd)
check("voice game mode status", "on" in CD.game_mode_status({}).message)
out = with_system(fs, lambda: CD.game_mode_off({}))
check("voice game mode off", out.ok and not G.is_on() and not fs.dnd)
check("voice game mode off again", "already off" in CD.game_mode_off({}).message)

# ================================================================ Settings texts (no GTK)
check("osk subtitle: touch", "touch screen" in OG.subtitle(T, True))
check("osk subtitle: mouse", "mouse" in OG.subtitle(N, True))
check("osk subtitle: missing", OG.subtitle(T, False) == "Not installed")
check("hotspot texts", "ZETA-pc" in HG.switch_subtitle({"on": True, "ssid": "ZETA-pc"}, None)
      and HG.switch_subtitle({"on": False}, "no_ap") == H.reason_text("no_ap")
      and HG.switch_subtitle({"on": False}, None) == "Off")
check("hotspot hint", "camera" in HG.join_hint(True) and "camera" not in HG.join_hint(False))
check("game texts", "game is running" in GG.now_subtitle({"sources": ["game"]})
      and "until" in GG.now_subtitle({"sources": ["manual"]}) and GG.now_subtitle({"sources": []}))
check("game hint: Steam option outside the translation", "gamemoderun %command%" in GG.launch_hint())
for rel, needle in (("usr/lib/zeta/ui/accessibility_page.py", "osk_group.group()"),
                    ("usr/lib/zeta/ui/settings_pages.py", "hotspot_group.group()"),
                    ("usr/lib/zeta/ui/power_page.py", "game_mode_group.group()")):
    check("Settings hooks the group: " + rel, needle in read(rel))

# ================================================================ files around
rule = read("etc/udev/rules.d/70-zeta-osk.rules")
check("udev: keyboards and touch screens", 'ENV{ID_INPUT_KEYBOARD}=="1"' in rule and 'ENV{ID_INPUT_TOUCHSCREEN}=="1"' in rule)
check("udev: systemd tag on add and change", 'ACTION=="remove", GOTO' in rule and 'TAG+="systemd"' in rule
      and 'SYSTEMD_USER_WANTS}+="zeta-osk-hotplug@%k.service"' in rule)
check("udev: runs nothing itself", "RUN" not in rule)
unit = read("usr/lib/systemd/user/zeta-osk-hotplug@.service")
check("unit: bound to the device", "BindsTo=dev-input-%i.device" in unit and "RemainAfterExit=yes" in unit
      and "ExecStop=/usr/local/bin/zeta-osk hotplug --gone %i" in unit)
check("bar: osk button", '"image#osk"' in read("usr/lib/zeta/system/dock.py")
      and '"exec": "zeta-osk bar"' in read("usr/lib/zeta/system/dock.py")
      and '"signal": 16' in read("usr/lib/zeta/system/dock.py"))
check("bar: signal 16 used only by the keyboard", read("usr/lib/zeta/system/dock.py").count('"signal": 16') == 1)
check("bar icon", os.path.isfile(os.path.join(CHROOT, "usr/share/zeta/status/keyboard.svg")))
check("login starts it", "zeta-osk login" in read("usr/libexec/zeta-session-services"))
nft = read("etc/nftables.conf")
check("nft: hotspot set", re.search(r"set hotspot_ifaces \{\s*type ifname;", nft.replace("\n", ";").replace(";;", ";"))
      or "set hotspot_ifaces {\n        type ifname\n" in nft)
check("nft: DHCP and DNS on the hotspot only", 'iifname @hotspot_ifaces udp dport { 53, 67 } accept' in nft
      and 'iifname @hotspot_ifaces tcp dport 53 accept' in nft)
fwd = nft[nft.index("chain forward"):nft.index("chain output")]
check("nft: forward only from the hotspot, answers back", "policy drop" in fwd
      and "iifname @hotspot_ifaces accept" in fwd and "oifname @hotspot_ifaces ct state established,related accept" in fwd)
disp = read("etc/NetworkManager/dispatcher.d/91-zeta-hotspot")
check("dispatcher: only AP + shared", '[ "$mode" = ap ] && [ "$method" = shared ]' in disp)
check("dispatcher: add and delete the element", "nft add element $SET" in disp and "nft delete element $SET" in disp)
check("dispatcher: interface name checked", "*[!A-Za-z0-9_.-]*) exit 0" in disp)
check("dispatcher executable", os.access(os.path.join(CHROOT, "etc/NetworkManager/dispatcher.d/91-zeta-hotspot"), os.X_OK))
# the dispatcher played with a fake nmcli and nft
import subprocess  # noqa: E402
FAKEBIN = os.path.join(TMP, "bin")
os.makedirs(FAKEBIN)
NFTLOG = os.path.join(TMP, "nft.log")
for name, body in (("nmcli", 'printf "%s\\n%s\\n" "$FAKE_MODE" "$FAKE_METHOD"\n'),
                   ("nft", 'echo "$*" >> "%s"\n' % NFTLOG), ("logger", "exit 0\n")):
    with open(os.path.join(FAKEBIN, name), "w") as f:
        f.write("#!/bin/sh\n" + body)
    os.chmod(os.path.join(FAKEBIN, name), 0o755)


def dispatch(iface, action, mode="ap", method="shared", uuid="u-1"):
    if os.path.exists(NFTLOG):
        os.remove(NFTLOG)
    env = dict(os.environ, PATH=FAKEBIN + ":/usr/bin:/bin", FAKE_MODE=mode, FAKE_METHOD=method,
               CONNECTION_UUID=uuid)
    subprocess.run(["sh", os.path.join(CHROOT, "etc/NetworkManager/dispatcher.d/91-zeta-hotspot"), iface, action],
                   env=env, timeout=10, check=False)
    return open(NFTLOG).read().strip() if os.path.exists(NFTLOG) else ""


check("dispatcher: hotspot up adds the interface", dispatch("wlp2s0", "up") == 'add element inet zeta hotspot_ifaces { "wlp2s0" }',
      dispatch("wlp2s0", "up"))
check("dispatcher: down removes it", dispatch("wlp2s0", "down") == 'delete element inet zeta hotspot_ifaces { "wlp2s0" }')
check("dispatcher: a normal Wi-Fi changes nothing", dispatch("wlp2s0", "up", mode="infrastructure", method="auto") == "")
check("dispatcher: shared cable is not a hotspot", dispatch("enp3s0", "up", mode="", method="shared") == "")
check("dispatcher: odd interface name refused", dispatch('w"; reboot', "up") == "")
check("dispatcher: other events ignored", dispatch("wlp2s0", "dhcp4-change") == "")

# the commands, run here with the source tree (no /proc/bus/input on this machine: no touch screen)
ENV = dict(os.environ, PYTHONPATH=os.path.join(CHROOT, "usr", "lib", "zeta"), PATH=FAKEBIN + ":" + os.environ["PATH"])


def cli(*argv):
    r = subprocess.run([sys.executable, os.path.join(CHROOT, "usr/local/bin", argv[0])] + list(argv[1:]),
                       capture_output=True, text=True, env=ENV, timeout=30)
    return r.returncode, r.stdout.strip()


rc, out = cli("zeta-osk", "status")
st = json.loads(out)
check("zeta-osk status", rc == 0 and st["mode"] == "auto" and st["plan"] in ("stop", "show", "hidden"), out)
check("zeta-osk bar", cli("zeta-osk", "bar")[1] in ("off",) or cli("zeta-osk", "bar")[1].endswith("keyboard.svg"))
check("zeta-osk set off", cli("zeta-osk", "set", "off")[0] == 0 and K.load_config()["mode"] == "off")
check("zeta-osk bad use", cli("zeta-osk", "set", "sideways")[0] == 2 and cli("zeta-osk")[0] == 2)
rc, out = cli("zeta-game-mode", "status")
check("zeta-game-mode status", rc == 0 and json.loads(out)["on"] is False and "automatic" in json.loads(out), out)
check("zeta-game-mode automatic off", cli("zeta-game-mode", "automatic", "off")[0] == 0
      and G.load_config()["automatic"] is False)
check("zeta-game-mode hook start with automatic off", cli("zeta-game-mode", "hook", "start")[0] == 0
      and not G.is_on())
check("zeta-game-mode bad use", cli("zeta-game-mode", "hook", "middle")[0] == 2)
G.save_config(True)

for exe in ("usr/local/bin/zeta-osk", "usr/local/bin/zeta-game-mode"):
    check("executable: " + exe, os.access(os.path.join(CHROOT, exe), os.X_OK))
pkgs = read("../package-lists/zeta.list.chroot").split()
for p in ("wvkbd", "qrencode", "gamemode", "iw"):
    check("package listed: " + p, p in pkgs)
# steam-devices opens /dev/uinput to every program of the user: only with Steam, never by default
check("steam-devices not in the image", "steam-devices" not in pkgs)
from intelligence import winapps  # noqa: E402
steam = winapps.steam_text({"arch": "amd64"}, [("debian.sources", "Components: main contrib")])
check("Steam install command brings steam-devices", "apt install steam-installer steam-devices" in steam, steam)
check("Steam text says what steam-devices allows", "keyboard" in steam and "without it" in steam, steam)

# ZETA WATCH ignores NetworkManager's table of a shared connection
import importlib.machinery  # noqa: E402
import importlib.util  # noqa: E402
loader = importlib.machinery.SourceFileLoader("zeta_watch_t", os.path.join(CHROOT, "usr/libexec/zeta-watch"))
spec = importlib.util.spec_from_loader("zeta_watch_t", loader)
try:
    W = importlib.util.module_from_spec(spec)
    loader.exec_module(W)
    base = [{"metainfo": {"version": "1.1.3"}}, {"table": {"family": "inet", "name": "zeta"}},
            {"chain": {"family": "inet", "table": "zeta", "name": "input"}}]
    nm_tab = [{"table": {"family": "ip", "name": "nm-shared-wlp2s0"}},
              {"chain": {"family": "ip", "table": "nm-shared-wlp2s0", "name": "nat_postrouting"}},
              {"rule": {"family": "ip", "table": "nm-shared-wlp2s0", "chain": "nat_postrouting", "expr": []}}]
    with mock.patch.object(W, "capture", lambda argv: json.dumps({"nftables": base})):
        h1 = W.ruleset_hash()
    with mock.patch.object(W, "capture", lambda argv: json.dumps({"nftables": base + nm_tab})):
        h2 = W.ruleset_hash()
    with mock.patch.object(W, "capture", lambda argv: json.dumps({"nftables": base + [
            {"rule": {"family": "inet", "table": "zeta", "chain": "input", "expr": []}}]})):
        h3 = W.ruleset_hash()
    check("WATCH: hotspot table is not a firewall change", h1 and h1 == h2)
    check("WATCH: a real new rule still is", h3 and h3 != h1)
except Exception as e:  # noqa: BLE001 - zeta-watch may need modules absent on this machine
    check("WATCH: loadable for the test", False, repr(e))

# ================================================================ no Italian, no shell strings in the code
ITALIAN = DATA["italian_words"]
for rel in ("usr/lib/zeta/system/osk.py", "usr/lib/zeta/system/hotspot.py", "usr/lib/zeta/system/game_mode.py",
            "usr/lib/zeta/intelligence/agent/cap_devices.py", "usr/lib/zeta/ui/osk_group.py",
            "usr/lib/zeta/ui/hotspot_group.py", "usr/lib/zeta/ui/game_mode_group.py",
            "usr/local/bin/zeta-osk", "usr/local/bin/zeta-game-mode"):
    src = read(rel)
    check("SPDX: " + rel, "SPDX-License-Identifier" in src.splitlines()[0] + src.splitlines()[1])
    check("no shell=True: " + rel, "shell=True" not in src)
    check("no Italian words: " + rel, not re.search(ITALIAN, src.split('"""', 2)[-1] if rel.endswith("cap_devices.py")
                                                    else src), rel)

shutil.rmtree(TMP, ignore_errors=True)
print("test_devices: %d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
