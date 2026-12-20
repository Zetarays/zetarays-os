# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS: is this computer ready for ZETA RAYS? (zeta-check, 6.0)

  - gather(): the facts, read once when asked (on the live USB stick, before
    installing): processor, RAM, disks, graphics cards (system/gpu.py),
    UEFI or BIOS and Secure Boot, the Wi-Fi and sound devices with their
    drivers, and how ZETA would answer here (intelligence/planner.py:
    hardware with the short RAM speed test, forecast).
  - verdict(facts): "ready", "limits" or "no", with the reasons. Pure: it
    only reads the facts it is given (tools/tests/test_hardware_check.py
    runs it on fake computers).

The thresholds are the requirements of README.md; the installer's welcome
page checks the same disk size (etc/calamares/modules/welcome.conf). A Wi-Fi
adapter on USB is found only when its driver made a network interface: USB
gives no class to tell Wi-Fi apart without one. Read only, no network,
nothing runs in the background.
"""
import glob
import os
import re

from i18n import fmt_number, tr
from intelligence import models, planner
from system import gpu
from system.gpu import _at, _read          # the same readers of /sys and /proc

GIB = 1 << 30
MIN_RAM_GB = 4          # the system without ZETA's local AI
AI_RAM_GB = 8           # ZETA's local AI
MIN_DISK_GIB = 15       # the installer refuses less (welcome.conf requiredStorage)
GOOD_DISK_GIB = 20      # room for the user's files and a larger model

SYS_BLOCK = "sys/block"
SYS_NET = "sys/class/net"
USB_DEVICES = "sys/bus/usb/devices"
EFI = "sys/firmware/efi"
MOUNTS = "proc/mounts"
LIVE_MOUNT = "/run/live/medium"
WIFI_CLASSES = ("0x0280",)
SOUND_CLASSES = ("0x0401", "0x0403")
USB_AUDIO_CONTROL = ("01", "01")          # bInterfaceClass, bInterfaceSubClass
NOT_DISKS = ("loop", "ram", "zram", "sr", "fd", "dm-", "nbd", "md")
MMC_EXTRA = re.compile(r"mmcblk\d+(boot\d+|rpmb)$")
# vector levels of planner.vector_level that make the model write slowly
SLOW_VECTOR = ("SSE", "AVX", "NEON")


def _driver(dev):
    try:
        return os.path.basename(os.readlink(os.path.join(dev, "driver")))
    except OSError:
        return None


def _listdir(path):
    try:
        return sorted(os.listdir(path))
    except OSError:
        return []


# --- disks ------------------------------------------------------------------------

def live_disk(root="/"):
    """The disk the live system started from ("sdb"), or ""."""
    for line in _read(_at(root, MOUNTS), 1 << 20).splitlines():
        parts = line.split()
        if len(parts) > 1 and parts[1] == LIVE_MOUNT and parts[0].startswith("/dev/"):
            part = os.path.basename(parts[0])
            block = _at(root, SYS_BLOCK)
            if os.path.isdir(os.path.join(block, part)):
                return part
            for disk in _listdir(block):
                if os.path.isdir(os.path.join(block, disk, part)):
                    return disk
    return ""


def disks(root="/"):
    """The disks: [{"name", "model", "bytes", "kind" (nvme, ssd, hdd, emmc, card),
    "usb", "live" (the USB stick the system started from)}]."""
    live = live_disk(root)
    out = []
    for name in _listdir(_at(root, SYS_BLOCK)):
        if name.startswith(NOT_DISKS) or MMC_EXTRA.match(name):
            continue
        d = os.path.join(_at(root, SYS_BLOCK), name)
        sectors = _read(os.path.join(d, "size"))
        if not sectors.isdigit() or int(sectors) == 0:
            continue
        if name.startswith("nvme"):
            kind = "nvme"
        elif name.startswith("mmcblk"):
            kind = "emmc" if _read(os.path.join(d, "device", "type")) == "MMC" else "card"
        else:
            kind = "hdd" if _read(os.path.join(d, "queue", "rotational")) == "1" else "ssd"
        device = os.path.realpath(os.path.join(d, "device"))
        out.append({"name": name, "bytes": int(sectors) * 512, "kind": kind,
                    "model": _read(os.path.join(d, "device", "model")) or
                    _read(os.path.join(d, "device", "name")),
                    "usb": "/usb" in device, "live": name == live})
    return out


# --- Wi-Fi and sound ------------------------------------------------------------------

def _pci_name(root, vendor_id, device_id):
    return gpu.pci_name(root, vendor_id, device_id) or "PCI %s:%s" % (vendor_id[2:], device_id[2:])


def _usb_name(device):
    """Manufacturer and product of a USB device, from one of its interfaces
    (its real folder: /sys/bus/usb/devices only holds links)."""
    device = os.path.realpath(device)
    if ":" in os.path.basename(device):
        device = os.path.dirname(device)
    words = [_read(os.path.join(device, key)) for key in ("manufacturer", "product")]
    return " ".join(w for w in words if w) or tr("USB device")


def _pci_list(root, classes, ready):
    return [{"name": _pci_name(root, vendor_id, device_id), "bus": "pci", "driver": driver,
             "ready": bool(driver) and ready(dev), "path": os.path.realpath(dev)}
            for _slot, dev, vendor_id, device_id, driver
            in gpu.pci_devices(_at(root, gpu.PCI), classes)]


def wifi(root="/"):
    """Wi-Fi devices: [{"name", "bus" (pci, usb, other), "driver", "ready"
    (it has a network interface)}]."""
    found = _pci_list(root, WIFI_CLASSES, lambda dev: bool(_listdir(os.path.join(dev, "net"))))
    known = {w["path"] for w in found}
    net = _at(root, SYS_NET)
    for iface in _listdir(net):
        base = os.path.join(net, iface)
        if not (os.path.exists(os.path.join(base, "wireless"))
                or os.path.exists(os.path.join(base, "phy80211"))):
            continue
        device = os.path.realpath(os.path.join(base, "device"))
        if device in known:
            continue
        known.add(device)
        usb = "/usb" in device
        found.append({"name": _usb_name(device) if usb else iface, "bus": "usb" if usb else "other",
                      "driver": _driver(device), "ready": True, "path": device})
    return found


def _has_card(dev):
    return bool(glob.glob(os.path.join(dev, "sound", "card*")) or
                glob.glob(os.path.join(dev, "*", "sound", "card*")))


def sound(root="/"):
    """Sound devices: [{"name", "bus", "driver", "ready" (a sound card was
    made)}]. A USB device counts once, by its audio control interface."""
    found = _pci_list(root, SOUND_CLASSES, _has_card)
    for link in sorted(glob.glob(os.path.join(_at(root, USB_DEVICES), "*:*"))):
        iface = os.path.realpath(link)
        kind = (_read(os.path.join(iface, "bInterfaceClass")),
                _read(os.path.join(iface, "bInterfaceSubClass")))
        if kind != USB_AUDIO_CONTROL:
            continue
        driver = _driver(iface)
        found.append({"name": _usb_name(iface), "bus": "usb", "driver": driver,
                      "ready": bool(driver) and _has_card(iface), "path": iface})
    return found


# --- everything --------------------------------------------------------------------

def gather(root="/"):
    """The facts verdict() needs, read now. About two seconds: planner's
    RAM speed test (cached until the next boot)."""
    hw = planner.hardware(measure=True)
    graphics = gpu.info(root)
    return {"arch": hw["arch"], "cpu": hw["cpu"], "cores": hw["cores"], "threads": hw["threads"],
            "vector": hw["vector"], "ram_gb": hw["ram_gb"], "disks": disks(root),
            "uefi": os.path.isdir(_at(root, EFI)), "secure_boot": gpu.secure_boot(root),
            "cards": graphics["cards"], "usable": graphics["usable"],
            "wifi": wifi(root), "sound": sound(root), "zeta": planner.forecast(hw)}


def size_text(n_bytes):
    """A disk size the way disks are sold (1 GB = 10^9 bytes)."""
    if n_bytes >= 10 ** 12:
        return tr("{n} TB").format(n=fmt_number(n_bytes / 10 ** 12))
    return tr("{n} GB").format(n=fmt_number(n_bytes / 10 ** 9, 0))


def device_status(dev):
    """How a Wi-Fi or sound device stands, in a few words."""
    if dev["ready"]:
        return tr("works (driver {driver})").format(driver=dev["driver"] or "?")
    if not dev["driver"]:
        return tr("no driver")
    return tr("driver {driver} loaded but not working (missing firmware?)").format(
        driver=dev["driver"])


def tier_label(tier):
    return {"low-power": tr("light models for low-power processors"),
            "8gb": tr("models for 8 GB of RAM"), "16gb": tr("models for 16 GB of RAM"),
            "32gb": tr("models for 32 GB of RAM"), "64gb": tr("models for 64 GB of RAM"),
            }.get(tier, tier)


# --- the verdict -------------------------------------------------------------------

def verdict(f):
    """{"level": "ready" | "limits" | "no", "reasons": [{"level": "no" |
    "limit" | "note", "text"}]}, the most serious reasons first."""
    reasons = []

    def add(level, text):
        reasons.append({"level": level, "text": text})

    _memory(f, add)
    _disk(f, add)
    _processor(f, add)
    _graphics(f, add)
    _devices(f["wifi"], add, "note", tr("No Wi-Fi was found: a network cable works."),
             tr("The Wi-Fi does not work yet ({name}: {status}). Use a network cable or a "
                "USB Wi-Fi adapter that works with Linux."))
    _devices(f["sound"], add, "limit",
             tr("No sound device was found: ZETA's voice and every other sound stay silent."),
             tr("The sound does not work yet ({name}: {status})."))
    order = {"no": 0, "limit": 1, "note": 2}
    reasons.sort(key=lambda r: order[r["level"]])
    levels = {r["level"] for r in reasons}
    level = "no" if "no" in levels else ("limits" if "limit" in levels else "ready")
    return {"level": level, "reasons": reasons}


def _memory(f, add):
    ram = f["ram_gb"]
    if ram < MIN_RAM_GB:
        add("no", tr("{ram} GB of RAM: ZETA RAYS needs at least {min} GB.").format(
            ram=fmt_number(ram, 0), min=MIN_RAM_GB))
    elif ram < AI_RAM_GB:
        add("limit", tr("{ram} GB of RAM: the system works, but ZETA's local AI needs {ai} GB "
                        "and may answer slowly or not at all.").format(
            ram=fmt_number(ram, 0), ai=AI_RAM_GB))


def _disk(f, add):
    targets = [d for d in f["disks"] if not d["live"]]
    if not targets:
        add("no", tr("No disk to install on was found (the USB stick ZETA RAYS started from "
                     "does not count)."))
        return
    best = max(targets, key=lambda d: d["bytes"])
    if best["bytes"] < MIN_DISK_GIB * GIB:
        add("no", tr("The largest disk has {size}: ZETA RAYS needs at least {min} GB.").format(
            size=size_text(best["bytes"]), min=MIN_DISK_GIB))
    elif best["bytes"] < GOOD_DISK_GIB * GIB:
        add("limit", tr("The largest disk has {size}: enough to install, but {good} GB or more "
                        "leave room for your files and a larger AI model.").format(
            size=size_text(best["bytes"]), good=GOOD_DISK_GIB))
    elif best["kind"] == "hdd":
        add("note", tr("The disk spins (it is not an SSD): ZETA RAYS starts, and loads ZETA's "
                       "model, more slowly."))


def _processor(f, add):
    zeta = f["zeta"]
    tok_s = zeta["estimate"]["tok_s"]
    if f["ram_gb"] >= AI_RAM_GB and not zeta["placement"]["fits"]:
        add("limit", tr("ZETA's model does not fit in the free memory here: {why}.").format(
            why=zeta["placement"]["why"]))
    if f["vector"] in SLOW_VECTOR:
        add("limit", tr("The processor lacks the newer vector instructions ({vector}): ZETA "
                        "answers more slowly.").format(vector=f["vector"]))
    elif tok_s < planner.USABLE_TPS:
        add("limit", tr("ZETA would answer slowly on this computer: {speed}.").format(
            speed=planner.speed_words(tok_s)))


def _graphics(f, add):
    cards = f["cards"]
    if cards and not any(c["driver"] for c in cards):
        add("limit", tr("The graphics card has no driver ({name}): the desktop may be slow.").format(
            name=cards[0]["name"]))
    if any(c["vendor"] == "nvidia" and c["driver"] != "nvidia" for c in cards):
        text = tr("NVIDIA card: the open driver runs the desktop. After the installation, "
                  "Settings › AI › Graphics card can install NVIDIA's own driver.")
        if f["secure_boot"]:
            text += " " + tr("Secure Boot is on: NVIDIA's driver needs it turned off, or a key "
                             "enrolled by hand.")
        add("note", text)
    dedicated = [c for c in f["usable"] if not c["integrated"]]
    best = max(dedicated, key=lambda c: c["vram_mb"] or 0, default=None)
    tier = gpu.tier_for_vram(best["vram_mb"]) if best else ""
    now = f["zeta"]["tier"]
    if tier and now in models.TIER_ORDER and \
            models.TIER_ORDER.index(tier) > models.TIER_ORDER.index(now):
        add("note", tr("{name} can run larger models: after the installation ZETA can try it "
                       "(Settings › AI › Graphics card, experimental).").format(name=best["name"]))


def _devices(devices, add, none_level, none_text, broken_text):
    """None found: `none_level`; found but none works: a limit."""
    if not devices:
        add(none_level, none_text)
    elif not any(d["ready"] for d in devices):
        add("limit", broken_text.format(name=devices[0]["name"], status=device_status(devices[0])))
