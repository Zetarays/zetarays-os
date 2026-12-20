#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for the hardware check of the live USB stick (6.0): the verdict of
system/hardware_check.py on fake computers, its readers of the disks, Wi-Fi
and sound devices on fake sysfs trees, planner.forecast, gpu.pci_devices and
gpu.tier_for_vram, the app zeta-check and the installer's welcome.conf.

Nothing of this computer is read: every machine is a dict or a file tree in
a temporary folder, and HOME is a temporary folder.

    python3 tools/tests/test_hardware_check.py
"""
import ast
import copy
import os
import shutil
import sys
import tempfile
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..", "..")
CHROOT = os.path.join(ROOT, "live-build", "config", "includes.chroot")
sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))
TMP = os.path.realpath(tempfile.mkdtemp(prefix="zeta-hwcheck-test-"))
os.environ["HOME"] = os.path.join(TMP, "home")
for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES"):
    os.environ.pop(name, None)
os.environ["LANG"] = "C"

from intelligence import models, planner  # noqa: E402
from system import gpu, hardware_check as hc  # noqa: E402

GB = 10 ** 9
passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
        print("OK   " + name)
    else:
        failed += 1
        print("FAIL " + name + ("  -> %s" % (detail,) if detail != "" else ""))


def write(path, text=""):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)


def link(target, path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    os.symlink(target, path)


# --- the verdict on fake computers ---------------------------------------------------
def card(vendor="intel", driver="i915", integrated=True, vram=None, name="UHD Graphics 620"):
    return {"vendor": vendor, "vendor_id": "0x8086", "pci_id": "8086:5917", "slot": "0000:00:02.0",
            "name": name, "integrated": integrated, "vram_mb": vram, "vram_free_mb": None,
            "driver": driver}


GOOD = {
    "arch": "x86_64", "cpu": "Intel(R) Core(TM) i5-8250U", "cores": 4, "threads": 8,
    "vector": "AVX2", "ram_gb": 16.0, "uefi": True, "secure_boot": True,
    "disks": [{"name": "nvme0n1", "model": "Samsung SSD 970", "bytes": 512 * GB, "kind": "nvme",
               "usb": False, "live": False},
              {"name": "sdb", "model": "Flash Disk", "bytes": 16 * GB, "kind": "ssd",
               "usb": True, "live": True}],
    "cards": [card()], "usable": [],
    "wifi": [{"name": "Wi-Fi 6 AX201", "bus": "pci", "driver": "iwlwifi", "ready": True}],
    "sound": [{"name": "Cannon Point-LP HD Audio", "bus": "pci", "driver": "snd_hda_intel",
               "ready": True}],
    "zeta": {"tier": "16gb", "model": "qwen3:4b-instruct", "loaded_gb": 3.38,
             "estimate": {"tok_s": 12.0, "prompt_tok_s": 50.0, "source": "bandwidth", "load_s": 2.0},
             "placement": {"tier": "warm", "fits": True, "why": "fits"}},
}


def machine(**changes):
    m = copy.deepcopy(GOOD)
    m.update(changes)
    return m


def levels(v):
    return [r["level"] for r in v["reasons"]]


v = hc.verdict(GOOD)
check("good laptop: ready, nothing to say", v == {"level": "ready", "reasons": []}, v)

v = hc.verdict(machine(ram_gb=8.0, zeta=dict(GOOD["zeta"], tier="8gb")))
check("8 GB: ready", v["level"] == "ready", v)
v = hc.verdict(machine(ram_gb=6.0))
check("6 GB: limits (the local AI)", v["level"] == "limits" and levels(v) == ["limit"]
      and "8 GB" in v["reasons"][0]["text"], v)
v = hc.verdict(machine(ram_gb=3.0))
check("3 GB: not recommended", v["level"] == "no" and "4 GB" in v["reasons"][0]["text"], v)
v = hc.verdict(machine(ram_gb=4.0))
check("4 GB: limits, not refused", v["level"] == "limits", v)

disk = GOOD["disks"][0]
v = hc.verdict(machine(disks=[GOOD["disks"][1]]))
check("only the USB stick: no disk to install on", v["level"] == "no", v)
v = hc.verdict(machine(disks=[]))
check("no disk at all: not recommended", v["level"] == "no", v)
v = hc.verdict(machine(disks=[dict(disk, bytes=15 * GB)]))
check("15 GB (13.97 GiB): below the installer's 15 GiB", v["level"] == "no", v)
v = hc.verdict(machine(disks=[dict(disk, bytes=15 * hc.GIB)]))
check("15 GiB: installs, with a limit", v["level"] == "limits", v)
v = hc.verdict(machine(disks=[dict(disk, bytes=hc.GOOD_DISK_GIB * hc.GIB)]))
check("20 GiB: ready", v["level"] == "ready", v)
v = hc.verdict(machine(disks=[dict(disk, kind="hdd", bytes=1000 * GB)]))
check("hard disk: a note, still ready", v["level"] == "ready" and levels(v) == ["note"], v)
v = hc.verdict(machine(disks=[dict(disk, bytes=10 * GB), dict(disk, name="sda", bytes=500 * GB)]))
check("the largest disk counts", v["level"] == "ready", v)

v = hc.verdict(machine(vector="AVX"))
check("no AVX2: limits", v["level"] == "limits" and "AVX" in v["reasons"][0]["text"], v)
v = hc.verdict(machine(arch="aarch64", vector="NEON dotprod", uefi=True))
check("arm64 with dot product: ready", v["level"] == "ready", v)
v = hc.verdict(machine(arch="aarch64", vector="NEON"))
check("arm64 without dot product: limits", v["level"] == "limits", v)
slow = dict(GOOD["zeta"], estimate=dict(GOOD["zeta"]["estimate"], tok_s=planner.USABLE_TPS - 0.5))
v = hc.verdict(machine(zeta=slow))
check("slow estimate: limits, with the speed", v["level"] == "limits"
      and "words per second" in v["reasons"][0]["text"], v)
v = hc.verdict(machine(vector="SSE", zeta=slow))
check("slow processor: one reason, not two", levels(v) == ["limit"], v)
nofit = dict(GOOD["zeta"], placement={"tier": "", "fits": False, "why": "too large"})
v = hc.verdict(machine(zeta=nofit))
check("model does not fit: limits", v["level"] == "limits" and "too large" in v["reasons"][0]["text"], v)

v = hc.verdict(machine(wifi=[]))
check("no Wi-Fi: a note (cable)", v["level"] == "ready" and levels(v) == ["note"], v)
v = hc.verdict(machine(wifi=[dict(GOOD["wifi"][0], driver=None, ready=False)]))
check("Wi-Fi without a driver: limits", v["level"] == "limits"
      and "no driver" in v["reasons"][0]["text"], v)
v = hc.verdict(machine(wifi=[dict(GOOD["wifi"][0], ready=False)]))
check("Wi-Fi driver without firmware: limits", v["level"] == "limits"
      and "firmware" in v["reasons"][0]["text"], v)
v = hc.verdict(machine(wifi=[dict(GOOD["wifi"][0], ready=False), dict(GOOD["wifi"][0], bus="usb")]))
check("one working Wi-Fi is enough", v["level"] == "ready", v)
v = hc.verdict(machine(sound=[]))
check("no sound device: limits", v["level"] == "limits", v)
v = hc.verdict(machine(sound=[dict(GOOD["sound"][0], ready=False)]))
check("sound card not working: limits", v["level"] == "limits", v)

v = hc.verdict(machine(cards=[card(driver=None)]))
check("graphics without driver: limits", v["level"] == "limits", v)
nvidia = card(vendor="nvidia", driver="nouveau", integrated=False, name="GA106 [GeForce RTX 3060]")
v = hc.verdict(machine(cards=[card(), nvidia], secure_boot=False))
check("NVIDIA on nouveau: a note about the driver", v["level"] == "ready" and levels(v) == ["note"]
      and "Secure Boot" not in v["reasons"][0]["text"], v)
v = hc.verdict(machine(cards=[nvidia], secure_boot=True))
check("NVIDIA with Secure Boot: the note says so", "Secure Boot" in v["reasons"][0]["text"], v)
v = hc.verdict(machine(cards=[dict(nvidia, driver="nvidia")]))
check("NVIDIA with its driver: nothing to say", v["reasons"] == [], v)
amd = card(vendor="amd", driver="amdgpu", integrated=False, vram=16384, name="Navi 33")
v = hc.verdict(machine(cards=[amd], usable=[amd]))
check("16 GB card on a 16 GB tier: nothing more", v["reasons"] == [], v)
big = dict(amd, vram_mb=24576)
v = hc.verdict(machine(cards=[big], usable=[big]))
check("24 GB card: larger models after the installation",
      levels(v) == ["note"] and "Navi 33" in v["reasons"][0]["text"], v)
v = hc.verdict(machine(cards=[big], usable=[]))
check("card ZETA cannot use: no promise", v["reasons"] == [], v)

v = hc.verdict(machine(ram_gb=3.0, disks=[], vector="SSE", wifi=[]))
check("reasons: refusals first, notes last", levels(v) == ["no", "no", "limit", "note"], levels(v))

check("device status: works", hc.device_status(GOOD["wifi"][0]) == "works (driver iwlwifi)")
check("sizes as disks are sold", hc.size_text(512 * GB) == "512 GB" and hc.size_text(2 * 10 ** 12) == "2.0 TB",
      hc.size_text(2 * 10 ** 12))
check("every tier has a label", all(hc.tier_label(t) != t for t in models.TIER_ORDER))

# --- the readers on a fake sysfs -------------------------------------------------------
R = os.path.join(TMP, "root")
PCI = os.path.join(R, gpu.PCI)
DEV = os.path.join(R, "sys", "devices")


def pci(slot, cls, vendor, device, driver=None):
    d = os.path.join(PCI, slot)
    for key, value in (("class", cls), ("vendor", vendor), ("device", device)):
        write(os.path.join(d, key), value + "\n")
    if driver:
        link("../../../bus/pci/drivers/" + driver, os.path.join(d, "driver"))
    return d


write(os.path.join(R, gpu.PCI_IDS[0]),
      "8086  Intel Corporation\n\t02f0  Comet Lake PCH-LP CNVi WiFi\n\t02c8  Comet Lake PCH-LP cAVS\n"
      "10ec  Realtek Semiconductor Co., Ltd.\n\tc822  RTL8822CE 802.11ac PCIe Wireless Network Adapter\n")
wifi_ok = pci("0000:00:14.3", "0x028000", "0x8086", "0x02f0", "iwlwifi")
write(os.path.join(wifi_ok, "net", "wlp0s20f3", "uevent"))
pci("0000:02:00.0", "0x028000", "0x10ec", "0xc822")                     # no driver
audio = pci("0000:00:1f.3", "0x040380", "0x8086", "0x02c8", "sof-audio-pci-intel-cnl")
write(os.path.join(audio, "skl_hda_dsp_generic", "sound", "card0", "uevent"))
pci("0000:00:02.0", "0x030000", "0x8086", "0x9b41", "i915")              # graphics: not listed
pci("0000:01:00.1", "0x040300", "0x10de", "0x228b", "snd_hda_intel")     # HDMI audio, no card

usb = os.path.join(DEV, "usb1", "1-2")
write(os.path.join(usb, "manufacturer"), "Realtek\n")
write(os.path.join(usb, "product"), "802.11ac WLAN Adapter\n")
link(os.path.join(usb, "1-2:1.0"), os.path.join(R, "sys", "class", "net", "wlx00e0", "device"))
write(os.path.join(usb, "1-2:1.0", "uevent"))
link("../../../../bus/usb/drivers/rtw88_8822cu", os.path.join(usb, "1-2:1.0", "driver"))
write(os.path.join(R, "sys", "class", "net", "wlx00e0", "phy80211"))
link(wifi_ok, os.path.join(R, "sys", "class", "net", "wlp0s20f3", "device"))
write(os.path.join(R, "sys", "class", "net", "wlp0s20f3", "wireless", "uevent"))
write(os.path.join(R, "sys", "class", "net", "enp3s0", "uevent"))      # wired: not Wi-Fi

headset = os.path.join(DEV, "usb1", "1-3")
write(os.path.join(headset, "product"), "USB Headset\n")
for iface, sub in (("1-3:1.0", "01"), ("1-3:1.1", "02")):
    write(os.path.join(headset, iface, "bInterfaceClass"), "01\n")
    write(os.path.join(headset, iface, "bInterfaceSubClass"), sub + "\n")
    link(os.path.join(headset, iface), os.path.join(R, hc.USB_DEVICES, iface))
link("../../../../bus/usb/drivers/snd-usb-audio", os.path.join(headset, "1-3:1.0", "driver"))
write(os.path.join(headset, "1-3:1.0", "sound", "card1", "uevent"))

w = hc.wifi(R)
check("Wi-Fi: PCI cards and the USB adapter, once each",
      [(x["name"], x["bus"], x["driver"], x["ready"]) for x in w] == [
          ("Comet Lake PCH-LP CNVi WiFi", "pci", "iwlwifi", True),
          ("RTL8822CE 802.11ac PCIe Wireless Network Adapter", "pci", None, False),
          ("Realtek 802.11ac WLAN Adapter", "usb", "rtw88_8822cu", True)], w)
s = hc.sound(R)
check("sound: SOF card one level down, HDMI without card, USB headset once",
      [(x["name"], x["ready"]) for x in s] == [
          ("Comet Lake PCH-LP cAVS", True), ("PCI 10de:228b", False), ("USB Headset", True)], s)
check("gpu.pci_devices: only the asked classes",
      [e[0] for e in gpu.pci_devices(PCI, ("0x03",))] == ["0000:00:02.0"])
check("graphics still read as before", [c["slot"] for c in gpu.cards(R, details=False)] == ["0000:00:02.0"])

BLOCK = os.path.join(R, hc.SYS_BLOCK)


def block(name, sectors, rotational="0", model="", usb=False):
    d = os.path.join(BLOCK, name)
    write(os.path.join(d, "size"), "%d\n" % sectors)
    write(os.path.join(d, "queue", "rotational"), rotational + "\n")
    target = os.path.join(DEV, ("usb2/2-1/host0/" if usb else "pci0000:00/ata1/") + name)
    write(os.path.join(target, "model"), model + "\n")
    link(target, os.path.join(d, "device"))
    return d


block("nvme0n1", 1000215216, model="WD Blue SN570")
block("sda", 1953525168, rotational="1", model="ST1000LM035")
stick = block("sdb", 60062500, model="Ultra Fit", usb=True)
write(os.path.join(stick, "sdb1", "partition"), "1\n")
block("loop0", 4000000)
block("sr0", 2000000)
block("zram0", 8000000)
write(os.path.join(block("mmcblk0", 61071360), "device", "type"), "MMC\n")
block("mmcblk1", 61071360)
block("mmcblk0boot0", 8192)
block("sdc", 0)                                                     # card reader, empty
write(os.path.join(R, hc.MOUNTS), "/dev/sdb1 /run/live/medium iso9660 ro 0 0\n"
      "/dev/loop0 /run/live/rootfs/filesystem.squashfs squashfs ro 0 0\n")
d = hc.disks(R)
check("disks: real disks only, with kind, USB and the live stick",
      [(x["name"], x["kind"], x["usb"], x["live"]) for x in d] == [
          ("mmcblk0", "emmc", False, False), ("mmcblk1", "card", False, False),
          ("nvme0n1", "nvme", False, False),
          ("sda", "hdd", False, False), ("sdb", "ssd", True, True)], d)
check("disk size in bytes", d[2]["bytes"] == 1000215216 * 512 and d[2]["model"] == "WD Blue SN570")
check("live disk from a partition", hc.live_disk(R) == "sdb")
write(os.path.join(R, hc.MOUNTS), "/dev/sr0 /run/live/medium iso9660 ro 0 0\n")
check("live from a DVD: no disk is the stick", hc.live_disk(R) == "sr0"
      and not any(x["live"] for x in hc.disks(R)))
check("nothing mounted: no live disk", hc.live_disk(os.path.join(TMP, "nowhere")) == "")

# --- planner.forecast and gpu.tier_for_vram ---------------------------------------------------
hw = {"ram_gb": 16.0, "profile": "16gb", "disk": "nvme", "ram_gbs": 20.0}
with mock.patch.object(models, "model_tier", return_value="16gb"):
    f = planner.forecast(hw)
check("forecast: the tier's first model", f["tier"] == "16gb" and f["model"] == models.DEFAULT_MODEL, f)
check("forecast: speed from the RAM's bandwidth", f["estimate"]["source"] == "bandwidth"
      and f["estimate"]["tok_s"] > 0 and f["placement"]["fits"], f)
with mock.patch.object(models, "model_tier", return_value="64gb"):
    f = planner.forecast(dict(hw, ram_gb=64.0, ram_gbs=0.0))
check("forecast: 64 GB, the large model, default speed", f["model"] == models.MODEL_64GB
      and f["estimate"]["source"] == "default" and f["placement"]["fits"], f)
check("tier_for_vram", [gpu.tier_for_vram(mb) for mb in (None, 4000, 8192, 24576, 32768)]
      == ["", "", "16gb", "32gb", "64gb"])

# --- the app, the welcome window, the installer --------------------------------------------
BIN = os.path.join(CHROOT, "usr", "local", "bin")
app = open(os.path.join(BIN, "zeta-check"), encoding="utf-8").read()
ast.parse(app)
check("zeta-check: executable, parses", os.access(os.path.join(BIN, "zeta-check"), os.X_OK))
check("zeta-check: device names are not markup", "use_markup=False" in app)
check("zeta-check: no network", not any(w in app for w in ("urllib", "http", "socket", "requests")))
welcome = open(os.path.join(BIN, "zeta-welcome"), encoding="utf-8").read()
check("welcome window opens the check", '["zeta-check"]' in welcome)
desktop = open(os.path.join(CHROOT, "usr", "share", "applications", "zeta-check.desktop")).read()
icon = os.path.join(CHROOT, "usr", "share", "icons", "zeta", "scalable", "apps", "zeta-hardware-check.svg")
check("menu entry with its own icon", "Exec=zeta-check\n" in desktop
      and "Icon=zeta-hardware-check\n" in desktop and os.path.isfile(icon))
registry = ast.parse(open(os.path.join(CHROOT, "usr", "lib", "zeta", "system", "applications.py")).read())
live_apps = [ast.literal_eval(n.value) for n in registry.body if isinstance(n, ast.Assign)
             and getattr(n.targets[0], "id", "") == "LIVE_APPS"]
check("menu entry only on the live system",
      live_apps == [{"zeta-install-system.desktop", "zeta-check.desktop"}], live_apps)
conf = open(os.path.join(CHROOT, "etc", "calamares", "modules", "welcome.conf")).read()
try:
    import yaml
    data = yaml.safe_load(conf)["requirements"]
    check("installer: disk as the check, RAM a warning, no internet",
          data["requiredStorage"] == hc.MIN_DISK_GIB and "ram" in data["check"]
          and "ram" not in data["required"] and "storage" in data["required"]
          and "internet" not in data["check"], data)
except ImportError:
    check("installer: disk as the check (no yaml module: text)",
          "requiredStorage:    %d\n" % hc.MIN_DISK_GIB in conf and "- internet" not in conf)

shutil.rmtree(TMP, ignore_errors=True)
print("\n%d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
