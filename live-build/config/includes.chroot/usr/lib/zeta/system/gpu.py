# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS: the graphics card, one source of truth (6.0, experimental).

  - info(): the display controllers on the PCI bus (vendor, PCI id, name,
    integrated or not, video memory, Linux driver), whether Vulkan can reach
    a real card, whether Ollama's Vulkan back-end is installed (amd64 only)
    and how the local model runs: "cpu", or "vulkan" when the line
    `gpu=vulkan` is in /etc/zeta/ai.conf (the same rule as the systemd
    generator zeta-ai-tier, which then opens /dev/dri to ollama.service).
    "info()["usable"]" lists the cards ZETA may try: NVIDIA, AMD or Intel
    with their own driver (nvidia, amdgpu, i915, xe), never a virtual card,
    nouveau or the software Vulkan driver.
  - vram_tier(): the model tier the card's own memory allows while ZETA runs
    on it (models.card_tier).
  - ZETA CORE on the card (zeta-ai-engine): whether the llama-server Ollama
    ships sees a Vulkan device (asked once per boot), how many layers fit in
    the card's free memory (-ngl), and the trial of each user: when the
    first answer on the card fails or is slower than the processor was,
    ZETA goes back to the processor and says so once.
  - The NVIDIA driver (/usr/libexec/zeta-gpu-driver): Secure Boot, the live
    session, the package sources, the driver packages, the GRUB and Hyprland
    files it writes and the boot-time check.

CUDA and ROCm are not used: the image deletes their libraries (hook
0300-zeta-ollama). Only Vulkan.

Every reader takes root= (the root of the file system), so the tests run
on fake trees (tools/tests/test_gpu.py). Nothing here runs in the
background: everything is read when asked.
"""
import functools
import glob
import json
import os
import re
import subprocess
import time

from i18n import tr
from system import load_json
from system.root_helper import lock_held

# --- where things are (relative to root) ---------------------------------------
PCI = "sys/bus/pci/devices"
PCI_IDS = ("usr/share/misc/pci.ids", "usr/share/hwdata/pci.ids")
ICD_DIRS = ("usr/share/vulkan/icd.d", "etc/vulkan/icd.d")
DRI = "dev/dri"
AI_CONF = "etc/zeta/ai.conf"
OLLAMA_LIBS = "usr/lib/ollama"
VULKAN_BACKEND = "usr/lib/ollama/vulkan/libggml-vulkan.so"
LLAMA_SERVER = "usr/lib/ollama/llama-server"
EFI_SECURE_BOOT = "sys/firmware/efi/efivars/SecureBoot-8be4df61-93ca-11d2-aa0d-00e098032b8c"
LIVE_MEDIUM = "run/live/medium"
DPKG_STATUS = "var/lib/dpkg/status"
BOOT_ID = "proc/sys/kernel/random/boot_id"
NVIDIA_MODESET = "sys/module/nvidia_drm/parameters/modeset"

# what zeta-gpu-driver writes (and removes with the driver)
HELPER = "/usr/libexec/zeta-gpu-driver"
DRIVER_DIR = "var/lib/zeta/gpu-driver"
MARKER = DRIVER_DIR + "/installed"
NOTICE = DRIVER_DIR + "/notice.json"
LOG = "var/log/zeta-gpu-driver.log"
HYPR_INCLUDE = "etc/zeta/hypr/nvidia.lua"
GRUB_DROPIN = "etc/default/grub.d/zeta-nvidia.cfg"
# install and remove run in their own system unit (never inside Settings),
# until the next boot: its state is readable by everyone, its lock is
# root's only (whether a job holds it is read from the kernel's PROC_LOCKS)
JOB_UNIT = "zeta-gpu-driver-job"
JOB_STATE = "run/zeta-gpu-driver.json"
JOB_LOCK = "run/zeta-gpu-driver.lock"
PROC_LOCKS = "proc/locks"
JOB_GRACE = 15                            # seconds a new job has to take its lock
# the longest a job may run (the unit's RuntimeMaxSec): a slow download of
# about 400 MB and a DKMS build fit well inside; a hung step does not hold
# the computer for ever
JOB_LIMIT = 2 * 3600

# the user's side: probe cache and trial (in ZETA CORE's private folder)
USER_STATE = os.path.expanduser("~/.cache/zeta/engine/gpu.json")

VENDORS = {"0x10de": "nvidia", "0x1002": "amd", "0x8086": "intel"}
VENDOR_LABELS = {"nvidia": "NVIDIA", "amd": "AMD", "intel": "Intel"}
# virtio, VMware, VirtualBox, QEMU (bochs), QXL, Hyper-V
VIRTUAL_VENDORS = ("0x1af4", "0x15ad", "0x80ee", "0x1234", "0x1b36", "0x1414")
DRIVERS = ("nvidia", "amdgpu", "i915", "xe")
# Intel cards with their own memory: DG1, Arc A (Alchemist), Arc B (Battlemage)
INTEL_DISCRETE = re.compile(r"0x(490[5-8]|56[0-9a-f]{2}|e2[0-9a-f]{2})")
# amdgpu reports the processor's graphics as "VRAM" too: a carve-out this
# small is a processor with graphics, not a card
APU_VRAM_MB = 2048
SOFTWARE_ICD = ("lvp_icd",)               # lavapipe: Vulkan on the processor

# The card's memory that a tier's first model needs while it runs on the card
# (the model loaded plus about 1 GB for the conversation and the work
# buffers): qwen3:4b-instruct 3.4 GB, gemma4:26b about 18.5, qwen3.6:35b
# about 26.5 (models.PROFILES).
VRAM_TIERS = ((30_000, "64gb"), (20_000, "32gb"), (4_500, "16gb"))
# Kept free on the card for the conversation cache and llama.cpp's buffers.
RESERVE_MB = 1024
RESERVE_SHARE = 0.10

# The NVIDIA driver from Debian (contrib, non-free), built by DKMS for the
# running kernel (install_packages adds its headers); the Vulkan driver is
# named because Recommends may be off.
DRIVER_PACKAGES = ("nvidia-driver", "nvidia-vulkan-icd", "firmware-misc-nonfree")
# what "remove" purges: the driver stack, never the firmware or the headers
DRIVER_PACKAGE = re.compile(r"nvidia-.+|libnvidia-.+|libcuda1|libnvcuvid1|libgl1-nvidia-glvnd-glx|"
                            r"libegl-nvidia0|libgles-nvidia[12]|libglx-nvidia0|firmware-nvidia-gsp|"
                            r"xserver-xorg-video-nvidia")

GRUB_TEXT = (
    "# ZETA RAYS: written by /usr/libexec/zeta-gpu-driver with the NVIDIA driver\n"
    "# (Settings > AI > Graphics card) and removed with it. The recovery entries\n"
    "# of the boot menu do not get these options.\n"
    'GRUB_CMDLINE_LINUX_DEFAULT="$GRUB_CMDLINE_LINUX_DEFAULT nvidia-drm.modeset=1 nvidia-drm.fbdev=1"\n')

HYPR_TEXT = (
    "-- ZETA RAYS: written by /usr/libexec/zeta-gpu-driver with the NVIDIA driver.\n"
    "-- hyprland.lua reads it only while nvidia_drm runs with modesetting; the\n"
    "-- check at boot (zeta-gpu-check.service) removes it when the driver does not start.\n"
    'hl.env("LIBVA_DRIVER_NAME", "nvidia")\n'
    'hl.env("__GLX_VENDOR_LIBRARY_NAME", "nvidia")\n'
    'hl.env("NVD_BACKEND", "direct")\n'
    "hl.config({ cursor = { no_hardware_cursors = true } })\n")


def _at(root, rel):
    return os.path.join(root or "/", rel)


def _read(path, limit=4096):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read(limit).strip()
    except OSError:
        return ""


def _int(text):
    return int(text) if text.isdigit() else None


# --- the cards ----------------------------------------------------------------------

@functools.lru_cache(maxsize=32)
def pci_name(root, vendor_id, device_id):
    """The device's name in pci.ids ("" when unknown): the vendor's section
    is read, nothing more."""
    vendor, device = vendor_id[2:].lower(), device_id[2:].lower()
    for rel in PCI_IDS:
        try:
            with open(_at(root, rel), encoding="utf-8", errors="replace") as f:
                inside = False
                for line in f:
                    if line[:1] in ("#", "\n"):
                        continue
                    if not line.startswith("\t"):
                        if inside:
                            return ""
                        inside = line.startswith(vendor + "  ")
                    elif inside and line.startswith("\t" + device + "  "):
                        return line.strip()[len(device):].strip()
        except OSError:
            continue
    return ""


def nvidia_memory(text):
    """{"0000:01:00.0": (total MB, free MB)} from
    `nvidia-smi --query-gpu=pci.bus_id,memory.total,memory.free --format=csv,noheader,nounits`."""
    out = {}
    for line in (text or "").splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) != 3 or not parts[1].isdigit() or not parts[2].isdigit():
            continue
        m = re.fullmatch(r"([0-9A-Fa-f]+):([0-9A-Fa-f]{2}):([0-9A-Fa-f]{2}\.[0-7])", parts[0])
        if m:
            slot = "%04x:%s:%s" % (int(m.group(1), 16), m.group(2).lower(), m.group(3).lower())
            out[slot] = (int(parts[1]), int(parts[2]))
    return out


def _nvidia_smi():
    from system import run
    return run(["nvidia-smi", "--query-gpu=pci.bus_id,memory.total,memory.free",
                "--format=csv,noheader,nounits"], timeout=5)


def pci_devices(pci_dir, classes):
    """The PCI devices under `pci_dir` whose class starts with one of
    `classes` ("0x03" display, "0x0280" Wi-Fi, "0x0401"/"0x0403" sound),
    sorted by slot: [(slot, folder, vendor_id, device_id, driver or None)]."""
    out = []
    try:
        entries = sorted(os.listdir(pci_dir))
    except OSError:
        return out
    for slot in entries:
        dev = os.path.join(pci_dir, slot)
        if not _read(os.path.join(dev, "class")).startswith(tuple(classes)):
            continue
        try:
            driver = os.path.basename(os.readlink(os.path.join(dev, "driver")))
        except OSError:
            driver = None
        out.append((slot, dev, _read(os.path.join(dev, "vendor")).lower(),
                    _read(os.path.join(dev, "device")).lower(), driver))
    return out


def pci_cards(pci_dir, root="/", details=True, smi=None):
    """The display controllers (PCI class 0x03) under `pci_dir`, sorted:
    [{"vendor": nvidia|amd|intel|other, "vendor_id", "pci_id" ("10de:2504"),
    "slot", "name", "integrated", "vram_mb", "vram_free_mb", "driver"}].
    details=False skips the names and the memory (no pci.ids, no
    nvidia-smi). smi: the output of nvidia-smi (tests); read from the
    driver when it runs and details are asked."""
    out = []
    for slot, dev, vendor_id, device_id, driver in pci_devices(pci_dir, ("0x03",)):
        vendor = VENDORS.get(vendor_id, "other")
        total = _int(_read(os.path.join(dev, "mem_info_vram_total")))
        used = _int(_read(os.path.join(dev, "mem_info_vram_used")))
        vram = total // (1 << 20) if total else None
        free = (total - used) // (1 << 20) if total and used is not None else None
        bus = slot.split(":")[1] if slot.count(":") >= 2 else ""
        if vendor == "intel":
            integrated = not INTEL_DISCRETE.fullmatch(device_id)
        elif vendor == "amd":
            integrated = bus == "00" or (vram is not None and vram <= APU_VRAM_MB)
        else:
            integrated = vendor_id in VIRTUAL_VENDORS
        out.append({"vendor": vendor, "vendor_id": vendor_id,
                    "pci_id": "%s:%s" % (vendor_id[2:], device_id[2:]), "slot": slot,
                    "name": "", "integrated": integrated, "vram_mb": vram if details else None,
                    "vram_free_mb": free if details else None, "driver": driver})
    if not details:
        return out
    if any(c["driver"] == "nvidia" for c in out):
        memory = nvidia_memory(_nvidia_smi() if smi is None else smi)
        for c in out:
            if c["slot"] in memory:
                c["vram_mb"], c["vram_free_mb"] = memory[c["slot"]]
    for c in out:
        c["name"] = pci_name(root, c["vendor_id"], "0x" + c["pci_id"].split(":")[1]) or \
            VENDOR_LABELS.get(c["vendor"], c["vendor_id"])
    return out


def cards(root="/", details=True, smi=None):
    return pci_cards(_at(root, PCI), root, details, smi)


def vulkan_available(root="/"):
    """A Vulkan driver that is not the software one, and a render node."""
    icds = [os.path.basename(p) for d in ICD_DIRS for p in glob.glob(os.path.join(_at(root, d), "*.json"))]
    hardware = [n for n in icds if not n.startswith(SOFTWARE_ICD)]
    return bool(hardware) and bool(glob.glob(os.path.join(_at(root, DRI), "renderD*")))


def backend_present(root="/"):
    """Ollama's Vulkan back-end (the amd64 runtime has it, arm64 does not)."""
    return os.path.isfile(_at(root, VULKAN_BACKEND))


def mode_from_conf(text):
    """"vulkan" when a line is exactly `gpu=vulkan` (spaces allowed around
    the words, as the generator's grep -x), else "cpu"."""
    for line in (text or "").splitlines():
        key, sep, value = line.partition("=")
        if sep and key.strip() == "gpu" and value.strip() == "vulkan":
            return "vulkan"
    return "cpu"


def ai_mode(root="/"):
    return mode_from_conf(_read(_at(root, AI_CONF), 65536))


def conf_with_mode(text, mode):
    """ai.conf with its gpu line set to `mode` ("cpu" or "vulkan"); every
    other line is kept as it was."""
    if mode not in ("cpu", "vulkan"):
        raise ValueError("mode must be cpu or vulkan")
    lines = [line for line in (text or "").splitlines() if line.partition("=")[0].strip() != "gpu"]
    if not lines:
        lines = ["# ZETA RAYS: how the local model runs (Settings > AI > Graphics card).",
                 "# Written by /usr/libexec/zeta-gpu-driver; read at boot by zeta-ai-tier."]
    return "\n".join(lines + ["gpu=%s" % mode]) + "\n"


def usable_cards(data):
    """The cards of info() that ZETA may try."""
    if not (data["vulkan"] and data["backend"]):
        return []
    return [c for c in data["cards"] if c["vendor"] in VENDOR_LABELS and c["driver"] in DRIVERS]


def info(root="/", smi=None):
    """Everything about the graphics of this computer (see the module text)."""
    data = {"cards": cards(root, smi=smi), "vulkan": vulkan_available(root),
            "backend": backend_present(root), "ai_mode": ai_mode(root), "experimental": True}
    data["usable"] = usable_cards(data)
    return data


def vram_tier(root="/", data=None, state=None):
    """The model tier ("16gb", "32gb", "64gb") the memory of the card allows
    while ZETA runs on it, or "": the card is not used (processor mode, the
    trial sent ZETA back to the processor), integrated graphics (they share
    the RAM, so the RAM tier stands) or too little video memory."""
    if ai_mode(root) != "vulkan":
        return ""
    state = load_state() if state is None else state
    if state.get("trial") == "off":
        return ""
    data = data or info(root)
    dedicated = [c for c in data["usable"] if not c["integrated"]]
    best = max([c["vram_mb"] or 0 for c in dedicated] or [0])
    if dedicated and not best:
        # no reading of the driver (Intel Arc): as Vulkan saw it this boot
        best = max([d.get("total_mb", 0) for d in (state.get("probe") or {}).get("devices") or []] or [0])
    return tier_for_vram(best)


def tier_for_vram(mb):
    """The model tier a card with `mb` MB of its own memory can hold, or ""."""
    for need, tier in VRAM_TIERS:
        if (mb or 0) >= need:
            return tier
    return ""


# --- ZETA CORE on the card -------------------------------------------------------------

def parse_devices(text):
    """The Vulkan devices of `llama-server --list-devices`, without the
    software one: [{"id": "Vulkan0", "name", "total_mb", "free_mb"}]."""
    out = []
    for line in (text or "").splitlines():
        m = re.match(r"\s*(Vulkan\d+):\s*(.+?)\s*\((\d+) MiB, (\d+) MiB free\)\s*$", line)
        if m and not re.search(r"llvmpipe|lavapipe", m.group(2), re.I):
            out.append({"id": m.group(1), "name": m.group(2),
                        "total_mb": int(m.group(3)), "free_mb": int(m.group(4))})
    return out


def backend_env(root="/"):
    """The environment that makes llama-server load the Vulkan back-end."""
    return {"GGML_BACKEND_PATH": _at(root, VULKAN_BACKEND)}


def _probe(root="/"):
    env = dict(os.environ, LD_LIBRARY_PATH=_at(root, OLLAMA_LIBS), **backend_env(root))
    try:
        p = subprocess.run([_at(root, LLAMA_SERVER), "--list-devices"], env=env, timeout=30,
                           stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, text=True, errors="replace")
    except (OSError, subprocess.SubprocessError):
        return ""
    return p.stdout


def engine_devices(root="/", probe=None):
    """The Vulkan devices llama-server sees, asked once per boot (starting
    Vulkan takes up to two seconds) and kept in the user's state."""
    boot = _read(_at(root, BOOT_ID))
    cached = load_state().get("probe") or {}
    if boot and cached.get("boot") == boot and isinstance(cached.get("devices"), list):
        return cached["devices"]
    devices = parse_devices((probe or _probe)(root))
    update_state(lambda s: s.update(probe={"boot": boot, "devices": devices}))
    return devices


def offload_layers(model_mb, blocks, free_mb):
    """-ngl: how many layers go to the card. `blocks` is the model's layer
    count (GGUF block_count); the output layer counts as one more. free_mb
    None: the card shares the RAM (integrated graphics), so all of them.
    0 when less than a quarter would fit: so little gains nothing."""
    if blocks <= 0 or model_mb <= 0:
        return 0
    total = blocks + 1
    if free_mb is None:
        return total
    room = free_mb - RESERVE_MB - model_mb * RESERVE_SHARE
    fit = int(room // (model_mb / total)) if room > 0 else 0
    if fit >= total:
        return total
    return fit if fit * 4 >= total else 0


def free_video_mb(data, devices):
    """The free memory to fill: the best dedicated card's (read now from
    the driver, or as Vulkan saw it at the probe), or None when only
    integrated graphics are usable."""
    dedicated = [c for c in data["usable"] if not c["integrated"]]
    if not dedicated:
        return None
    live = [c["vram_free_mb"] for c in dedicated if c["vram_free_mb"] is not None]
    if live:
        return max(live)
    return max([d["free_mb"] for d in devices] or [0])


def engine_offload(model, gguf, blocks, env, root="/", probe=None):
    """The arguments that put ZETA CORE's model on the card, [] to stay on
    the processor. `env` (the engine's environment) gets the back-end.
    Called by zeta-ai-engine at every start; on the processor path it only
    reads ai.conf."""
    if ai_mode(root) != "vulkan" or not backend_present(root):
        return []
    if load_state().get("trial") == "off":
        return []
    data = info(root)
    devices = engine_devices(root, probe) if data["usable"] else []
    if not devices:
        return []
    try:
        model_mb = os.path.getsize(gguf) / (1 << 20)
    except OSError:
        return []
    layers = offload_layers(model_mb, blocks, free_video_mb(data, devices))
    if not layers:
        return []
    env.update(backend_env(root))

    def note(state):
        if state.get("trial") not in ("ok", "off"):
            state["trial"] = "pending"
        state["offload"] = {"model": model, "layers": layers, "of": blocks + 1}
    update_state(note)
    return ["-ngl", str(layers)]


def engine_on_processor():
    """zeta-ai-engine started without the card: no answer is judged."""
    if os.path.exists(USER_STATE):
        update_state(lambda s: s.pop("offload", None))


# --- the trial of each user -------------------------------------------------------

def load_state(path=None):
    return load_json(path or USER_STATE, {})


def update_state(change, path=None):
    """Read, change (change(state) edits it in place) and save the state,
    locked against the engine and Settings doing it at once."""
    from system import atomic_write, locked
    path = path or USER_STATE
    try:
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        with locked(path):
            state = load_state(path)
            change(state)
            atomic_write(path, json.dumps(state), 0o600)
    except OSError:
        pass


def reset_trial(path=None):
    """Settings turned the card on (again): the next answer decides."""
    def clear(state):
        for key in ("trial", "offload", "reason", "cpu_tps", "gpu_tps", "told"):
            state.pop(key, None)
    update_state(clear, path)


def judge(model, tokens, seconds, cpu_speeds, root="/", path=None):
    """After an answer of ZETA CORE: while the trial is pending and the
    model ran on the card, compare its speed with the one measured on the
    processor for the same model (cpu_speeds(): {model: tokens/s}, read only
    here). Slower: back to the processor, said once. No measurement on the
    processor: the card stays. Answers too short to measure don't count."""
    state = load_state(path)
    offload = state.get("offload") or {}
    if state.get("trial") != "pending" or offload.get("model") != model:
        return
    if tokens < 16 or seconds <= 0 or ai_mode(root) != "vulkan":
        return
    speed, cpu = tokens / seconds, cpu_speeds().get(model)

    def decide(s):
        s["gpu_tps"] = round(speed, 1)
        if cpu and speed < cpu:
            s.update(trial="off", reason="slower", cpu_tps=round(cpu, 1))
        else:
            s["trial"] = "ok"
    update_state(decide, path)
    if cpu and speed < cpu:
        tell_once(path)


def mark_failed(path=None):
    """The engine stopped while it ran on the card: back to the processor."""
    update_state(lambda s: s.update(trial="off", reason="failed"), path)
    tell_once(path)


def tell_once(path=None):
    """One notification for each time ZETA goes back to the processor."""
    told = []

    def mark(state):
        if not state.get("told"):
            state["told"] = True
            told.append(state.get("reason"))
    update_state(mark, path)
    if told:
        from system import notify
        notify(tr("ZETA uses the processor again"), off_reason(told[0]))


def off_reason(reason):
    if reason == "slower":
        return tr("On this computer the graphics card answered more slowly than the processor, "
                  "so ZETA went back to the processor. Settings › AI › Graphics card can try again.")
    return tr("The graphics card stopped while ZETA was using it, so ZETA went back to the "
              "processor. Settings › AI › Graphics card can try again.")


# --- the NVIDIA driver (zeta-gpu-driver) ---------------------------------------------
ABSENT_STATES = ("not-installed", "config-files")
# dpkg stopped halfway: the package is there but not usable
PARTIAL_STATES = ("half-installed", "unpacked", "half-configured")


def secure_boot(root="/"):
    """True/False from the firmware variable, None without UEFI (BIOS)."""
    try:
        with open(_at(root, EFI_SECURE_BOOT), "rb") as f:
            data = f.read(8)
    except OSError:
        return None
    return len(data) >= 5 and data[4] == 1


def live_session(root="/"):
    return os.path.isdir(_at(root, LIVE_MEDIUM))


def modeset_running(root="/"):
    """nvidia_drm is loaded with modesetting (what Hyprland needs)."""
    return _read(_at(root, NVIDIA_MODESET)) == "Y"


def package_states(root="/"):
    """{package: dpkg state} of the NVIDIA driver stack present on this
    computer (dpkg's status file): every state but "not-installed" and
    "config-files", so a half-installed driver counts too. Packages of
    another architecture (i386 for games) get ":arch"."""
    found = {}
    try:
        with open(_at(root, DPKG_STATUS), encoding="utf-8", errors="replace") as f:
            fields = {}
            for line in list(f) + [""]:
                if line.strip():
                    key, _, value = line.partition(":")
                    fields[key] = value.strip()
                    continue
                name, arch = fields.get("Package", ""), fields.get("Architecture", "")
                state = (fields.get("Status", "").split() or [""])[-1]
                if state and state not in ABSENT_STATES and DRIVER_PACKAGE.fullmatch(name):
                    found[name if arch in ("", "all", _dpkg_arch()) else "%s:%s" % (name, arch)] = state
                fields = {}
    except OSError:
        pass
    return found


@functools.lru_cache(maxsize=1)
def _dpkg_arch():
    return {"x86_64": "amd64", "aarch64": "arm64"}.get(os.uname().machine, os.uname().machine)


def read_notice(root="/"):
    data = load_json(_at(root, NOTICE))
    return data if isinstance(data, dict) else None


def driver_state(root="/", data=None):
    """What Settings shows about the NVIDIA driver."""
    data = data or info(root)
    states = package_states(root)
    packages = sorted(states)
    return {"card": any(c["vendor"] == "nvidia" for c in data["cards"]),
            "installed": any(p.partition(":")[0] == "nvidia-driver" for p in packages)
            or os.path.exists(_at(root, MARKER)),
            "partial": any(s in PARTIAL_STATES for s in states.values()),
            "packages": packages, "running": modeset_running(root),
            "notice": read_notice(root), "secure_boot": secure_boot(root),
            "live": live_session(root)}


def uptime():
    """Seconds since the computer started (the boot clock: a clock set by
    the network never moves it). The job's times use it: /run lasts one boot."""
    return time.clock_gettime(getattr(time, "CLOCK_BOOTTIME", time.CLOCK_MONOTONIC))


def job_starting(data, now=None):
    """A job started less than JOB_GRACE ago that has no result yet: its
    unit may not have taken the lock so far."""
    age = (uptime() if now is None else now) - float(data.get("started") or 0)
    return "result" not in data and 0 <= age < JOB_GRACE


def job_state(root="/"):
    """The last install or remove of the driver since the computer started,
    as its job left it: {"command", "started" (uptime), "packages" (the
    driver's, before it and once it ended), "step", "percent"} and "result"
    once it ended, plus "running". A job that stopped without a result
    (killed) is not running and has none. None when there was no job."""
    data = load_json(_at(root, JOB_STATE))
    if not isinstance(data, dict) or data.get("command") not in ("install", "remove"):
        return None
    data["running"] = "result" not in data and (
        lock_held(_at(root, JOB_LOCK), _at(root, PROC_LOCKS)) or job_starting(data))
    return data


def job_problem(job, ds):
    """The result of a job that went wrong, to show in Settings, or None.
    Only while the driver's packages are as the job left them: once they
    changed (fixed another way, removed), the old failure is past."""
    if not job or job["running"]:
        return None
    result = job.get("result") or {"error": "interrupted"}
    if result.get("ok") is True or job.get("packages", ds["packages"]) != ds["packages"]:
        return None
    return result


def log_tail(root="/", lines=12):
    """The last lines of the driver's log, for Settings."""
    try:
        with open(_at(root, LOG), encoding="utf-8", errors="replace") as f:
            return "".join(f.readlines()[-lines:]).rstrip()
    except OSError:
        return ""


_DEBIAN_URI = re.compile(r"^(https?|tor\+https?)://[^/\s]*debian\.org/debian(-security)?/?$")
WANTED_COMPONENTS = ("contrib", "non-free")


def _debian_trixie(uris, suites):
    return any(_DEBIAN_URI.match(u) for u in uris) and any(s.startswith("trixie") for s in suites)


def sources_with_nonfree(text, deb822):
    """The text of an APT sources file with contrib and non-free added to
    its Debian 13 (trixie) entries where missing; everything else is kept
    as it was. (new text, changed, has a trixie entry)."""
    changed = found = False
    lines = (text or "").splitlines(keepends=True)
    if deb822:
        stanzas, current = [], []
        for line in lines:
            current.append(line)
            if not line.strip():
                stanzas.append(current)
                current = []
        stanzas.append(current)
        out = []
        for stanza in stanzas:
            fields = {}
            for i, line in enumerate(stanza):
                key, sep, value = line.partition(":")
                if sep and not line[:1].isspace() and not line.startswith("#"):
                    fields[key.strip().lower()] = (i, value.split())
            enabled = fields.get("enabled", (0, ["yes"]))[1][:1] != ["no"]
            types = fields.get("types", (0, []))[1]
            if enabled and "deb" in types and "components" in fields and _debian_trixie(
                    fields.get("uris", (0, []))[1], fields.get("suites", (0, []))[1]):
                found = True
                i, comps = fields["components"]
                missing = [c for c in WANTED_COMPONENTS if c not in comps]
                if missing:
                    end = stanza[i][len(stanza[i].rstrip("\r\n")):]
                    stanza[i] = stanza[i].rstrip("\r\n") + " " + " ".join(missing) + end
                    changed = True
            out.extend(stanza)
        return "".join(out), changed, found
    out = []
    for line in lines:
        end = line[len(line.rstrip("\r\n")):]
        body, hash_, comment = line[:len(line) - len(end)].partition("#")
        m = re.match(r"\s*deb\s+(?:\[[^\]]*\]\s+)?(\S+)\s+(\S+)((?:\s+\S+)*)\s*$", body)
        if m and _debian_trixie([m.group(1)], [m.group(2)]):
            found = True
            missing = [c for c in WANTED_COMPONENTS if c not in m.group(3).split()]
            if missing:
                line = body.rstrip() + " " + " ".join(missing) + \
                    (" " + hash_ + comment if hash_ else "") + end
                changed = True
        out.append(line)
    return "".join(out), changed, found


def apt_status(line):
    """A line of apt's status output (-o APT::Status-Fd=1): ("download" or
    "install", percent) or None for any other line."""
    m = re.match(r"^(dlstatus|pmstatus):[^:]*:([0-9.]+):", line)
    if not m:
        return None
    try:
        percent = max(0, min(100, int(float(m.group(2)))))
    except ValueError:
        return None
    return ("download" if m.group(1) == "dlstatus" else "install"), percent


def install_packages(kernel):
    """What `install` asks apt for on this kernel."""
    return list(DRIVER_PACKAGES) + ["linux-headers-" + kernel]


def make_notice(kernel):
    """The notice the boot check leaves for Settings."""
    return {"reason": "not-running", "kernel": kernel, "time": int(time.time())}
