#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for the graphics card (6.0, experimental): system/gpu.py, the
helper /usr/libexec/zeta-gpu-driver, its polkit action and boot unit, the
systemd generator zeta-ai-tier (the Vulkan part), ZETA CORE's runner
(zeta-ai-engine: the card and the fall back to the processor), the GGUF
layer count (engines.gguf_info) and planner.graphics_cards.

Nothing of this computer is read or changed: every machine is a fake file
tree (tools/tests/data/gpu/machines.json: NVIDIA desktop, AMD with video
memory, Intel only, hybrid laptop, virtual machines, no card), HOME is a
temporary folder, no command runs as root and nothing is installed. What
needs a real card is listed in .cache/v60/reports/w1-a.md.

    python3 tools/tests/test_gpu.py
"""
import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
CHROOT = os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot")
LIBEXEC = os.path.join(CHROOT, "usr", "libexec")
GENERATOR = os.path.join(CHROOT, "usr", "lib", "systemd", "system-generators", "zeta-ai-tier")
sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))
TMP = os.path.realpath(tempfile.mkdtemp(prefix="zeta-gpu-test-"))
os.environ["HOME"] = os.path.join(TMP, "home")
os.environ.pop("XDG_CACHE_HOME", None)
for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES"):
    os.environ.pop(name, None)
os.environ["LANG"] = "C"

from system import gpu  # noqa: E402
from intelligence import engines, planner  # noqa: E402

passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
        print("OK   " + name)
    else:
        failed += 1
        print("FAIL " + name + ("  -> %s" % (detail,) if detail != "" else ""))


def write(path, text="", mode="w"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, mode) as f:
        f.write(text)


def load_script(name):
    path = os.path.join(LIBEXEC, name)
    loader = importlib.machinery.SourceFileLoader("helper_" + name.replace("-", "_"), path)
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


# --- fake machines --------------------------------------------------------------------
MACHINES = json.load(open(os.path.join(HERE, "data", "gpu", "machines.json")))["machines"]
PCI_IDS = ("10de  NVIDIA Corporation\n\t2504  GA106 [GeForce RTX 3060 Lite Hash Rate]\n"
           "\t\t1462 397d  RTX 3060 Ventus\n# a comment inside the section\n"
           "\t28e0  AD107M [GeForce RTX 4060 Max-Q / Mobile]\n10df  Emulex Corporation\n")


def build(name, conf="", boot="boot-1"):
    """A file tree for one machine; its root."""
    m = MACHINES[name]
    root = os.path.join(TMP, "root-" + name)
    shutil.rmtree(root, ignore_errors=True)
    for d in m["devices"]:
        dev = os.path.join(root, gpu.PCI, d["slot"])
        for key in ("class", "vendor", "device"):
            write(os.path.join(dev, key), d[key] + "\n")
        if "vram_total" in d:
            write(os.path.join(dev, "mem_info_vram_total"), "%d\n" % d["vram_total"])
            write(os.path.join(dev, "mem_info_vram_used"), "%d\n" % d["vram_used"])
        os.symlink("../../../bus/pci/drivers/" + d["driver"], os.path.join(dev, "driver"))
    for icd in m["icd"]:
        write(os.path.join(root, gpu.ICD_DIRS[0], icd), "{}")
    if m["render"]:
        write(os.path.join(root, gpu.DRI, "renderD128"))
    if m["backend"]:
        write(os.path.join(root, gpu.VULKAN_BACKEND))
    write(os.path.join(root, gpu.PCI_IDS[0]), PCI_IDS)
    write(os.path.join(root, gpu.AI_CONF), conf)
    write(os.path.join(root, gpu.BOOT_ID), boot + "\n")
    return root


def fresh_state():
    if os.path.exists(gpu.USER_STATE):
        os.unlink(gpu.USER_STATE)


for name, m in MACHINES.items():
    root = build(name)
    data = gpu.info(root, smi=m.get("smi", ""))
    want = m["expect"]
    cards = data["cards"]
    got = {"vendors": [c["vendor"] for c in cards], "integrated": [c["integrated"] for c in cards],
           "drivers": [c["driver"] for c in cards], "vram": [c["vram_mb"] for c in cards],
           "free": [c["vram_free_mb"] for c in cards], "vulkan": data["vulkan"],
           "usable": len(data["usable"])}
    for key in ("vendors", "integrated", "drivers", "vram", "free", "vulkan", "usable"):
        check("%s: %s" % (name, key), got[key] == want[key], "%s != %s" % (got[key], want[key]))
    check("%s: processor by default" % name, data["ai_mode"] == "cpu" and data["experimental"] is True)
    check("%s: no tier in processor mode" % name, gpu.vram_tier(root, data, {}) == "")
    write(os.path.join(root, gpu.AI_CONF), "gpu=vulkan\n")
    data = gpu.info(root, smi=m.get("smi", ""))
    tier = gpu.vram_tier(root, data, {})
    check("%s: tier with the card on" % name, tier == want["tier"], tier)
    check("%s: no tier after the trial said no" % name, gpu.vram_tier(root, data, {"trial": "off"}) == "")
    if "name" in want:
        check("%s: name from pci.ids" % name, cards[0]["name"] == want["name"], cards[0]["name"])
    if cards:
        check("%s: pci id" % name, cards[0]["pci_id"] == "%s:%s" % (
            m["devices"][0]["vendor"][2:], m["devices"][0]["device"][2:]), cards[0]["pci_id"])

root = build("nvidia-nouveau")
check("unknown device: vendor label", gpu.pci_name(root, "0x10de", "0x9999") == "")
check("name stops at the next vendor", gpu.pci_name(root, "0x10de", "0x1462") == "")
check("hybrid: second name after a comment",
      gpu.pci_name(build("hybrid-laptop"), "0x10de", "0x28e0").startswith("AD107M"))
check("no pci.ids: vendor label", gpu.cards(os.path.join(TMP, "nowhere")) == [])
amd = gpu.cards(build("amd-8gb"))
check("amd without pci.ids entry: vendor label", amd[0]["name"] == "AMD", amd)
check("details=False: no memory, no name",
      gpu.cards(build("amd-8gb"), details=False)[0]["vram_mb"] is None)
with mock.patch.object(gpu, "_nvidia_smi", side_effect=AssertionError("nvidia-smi asked")):
    gpu.cards(build("nvidia-nouveau"))
    check("nvidia-smi never asked without the nvidia driver", True)

# --- nvidia-smi ------------------------------------------------------------------------
mem = gpu.nvidia_memory("00000000:01:00.0, 12288, 11800\n00000000:0A:00.0, 8192, 100\n"
                        "[N/A], 1, 2\nNo devices were found\n")
check("nvidia-smi: two cards", mem == {"0000:01:00.0": (12288, 11800), "0000:0a:00.0": (8192, 100)}, mem)
check("nvidia-smi: failed", gpu.nvidia_memory("") == {} and gpu.nvidia_memory(None) == {})

# --- planner keeps its shape -------------------------------------------------------------
pcs = planner.graphics_cards(os.path.join(build("hybrid-laptop"), gpu.PCI))
check("planner: hybrid", pcs == [{"vendor": "Intel", "id": "0000:00:02.0", "integrated": True},
                                 {"vendor": "NVIDIA", "id": "0000:01:00.0", "integrated": False}], pcs)
pcs = planner.graphics_cards(os.path.join(build("vm-virtio"), gpu.PCI))
check("planner: virtual card by vendor id", pcs == [{"vendor": "0x1af4", "id": "0000:00:01.0",
                                                     "integrated": True}], pcs)
check("planner: no folder", planner.graphics_cards(os.path.join(TMP, "none")) == [])

# --- ai.conf: the same rule as the generator ----------------------------------------------
CONFS = ["", "gpu=vulkan\n", "  gpu = vulkan  \n", "#gpu=vulkan\n", "gpu=cpu\n", "gpu=cuda\n",
         "gpu=vulkan # on\n", "gpu=vulkanx\n", "other=1\ngpu=vulkan\n", "gpu\n", "gpus=vulkan\n"]
MEMINFO = os.path.join(TMP, "meminfo")
write(MEMINFO, "MemTotal:       16000000 kB\n")


def run_generator(conf_text):
    """The drop-in the generator writes for ollama.service (conf_text None:
    no ai.conf at all)."""
    out = tempfile.mkdtemp(dir=TMP)
    conf = os.path.join(out, "ai.conf")
    if conf_text is not None:
        write(conf, conf_text)
    env = dict(os.environ, ZETA_MEMINFO=MEMINFO, ZETA_AI_CONF=conf,
               ZETA_OLLAMA_MODELS=os.path.join(out, "models"))
    p = subprocess.run([shutil.which("dash") or "sh", GENERATOR, out, out, out], env=env,
                       capture_output=True, text=True)
    path = os.path.join(out, "ollama.service.d", "50-zeta-tier.conf")
    return p.returncode, open(path).read() if os.path.exists(path) else ""


VULKAN_LINES = ("PrivateDevices=no", "DeviceAllow=char-drm rw", "DeviceAllow=/dev/nvidiactl rw",
                "DeviceAllow=/dev/nvidia0 rw", "DeviceAllow=/dev/nvidia-uvm rw",
                "SupplementaryGroups=render video", 'Environment="OLLAMA_VULKAN=1"')
for conf in CONFS:
    rc, text = run_generator(conf)
    lines = text.splitlines()
    vulkan = gpu.mode_from_conf(conf) == "vulkan"
    gen = all(line in lines for line in VULKAN_LINES)
    check("generator and gpu.py agree on %r" % conf, rc == 0 and gen == vulkan
          and (vulkan or not any(line in lines for line in VULKAN_LINES)), text)
rc, text = run_generator(None)
check("generator without ai.conf: processor", rc == 0 and "MemoryHigh=" in text and "OLLAMA_VULKAN" not in text)

text = gpu.conf_with_mode("# mine\nother=1\ngpu=cpu\n  gpu = vulkan\n", "vulkan")
check("conf: one gpu line, the rest kept", text == "# mine\nother=1\ngpu=vulkan\n", text)
check("conf: back to cpu", gpu.mode_from_conf(gpu.conf_with_mode(text, "cpu")) == "cpu")
check("conf: new file has a header", gpu.conf_with_mode("", "vulkan").startswith("# ZETA RAYS")
      and gpu.mode_from_conf(gpu.conf_with_mode("", "vulkan")) == "vulkan")
check("conf: idempotent", gpu.conf_with_mode(text, "vulkan") == text)
try:
    gpu.conf_with_mode("", "cuda")
    check("conf: cuda refused", False)
except ValueError:
    check("conf: cuda refused", True)

# --- llama-server's devices, layers -----------------------------------------------------
LIST = ("ggml_vulkan: Found 2 Vulkan devices:\nAvailable devices:\n"
        "  Vulkan0: NVIDIA GeForce RTX 3060 (12288 MiB, 11520 MiB free)\n"
        "  Vulkan1: llvmpipe (LLVM 19.1.7, 256 bits) (15872 MiB, 15872 MiB free)\n"
        "garbage line\n")
devs = gpu.parse_devices(LIST)
check("devices: the card, not llvmpipe", devs == [{"id": "Vulkan0", "name": "NVIDIA GeForce RTX 3060",
                                                    "total_mb": 12288, "free_mb": 11520}], devs)
check("devices: none", gpu.parse_devices("Available devices:\n") == [] and gpu.parse_devices("") == [])
check("layers: all fit", gpu.offload_layers(2400, 36, 11000) == 37)
check("layers: shared memory, all", gpu.offload_layers(2400, 36, None) == 37)
part = gpu.offload_layers(9000, 40, 6000)
check("layers: part", 10 <= part < 41, part)
check("layers: too few is none", gpu.offload_layers(18000, 48, 3000) == 0)
check("layers: no room", gpu.offload_layers(2400, 36, 900) == 0)
check("layers: unknown model", gpu.offload_layers(2400, 0, 11000) == 0 and gpu.offload_layers(0, 36, 11000) == 0)
hybrid = gpu.info(build("hybrid-laptop"), smi=MACHINES["hybrid-laptop"]["smi"])
check("free memory: the dedicated card", gpu.free_video_mb(hybrid, []) == 7900)
check("free memory: integrated only", gpu.free_video_mb(gpu.info(build("intel-only")), devs) is None)
check("free memory: from the probe (Arc)", gpu.free_video_mb(gpu.info(build("intel-arc")), devs) == 11520)

# --- ZETA CORE on the card: offload, probe cache, trial ----------------------------------
fresh_state()
root = build("nvidia-desktop", conf="gpu=vulkan\n")
gguf = os.path.join(TMP, "model.gguf")
write(gguf, "x" * (3 << 20))
probes = []


def probe(_root):
    probes.append(1)
    return LIST


env = {}
with mock.patch.object(gpu, "_nvidia_smi", return_value=MACHINES["nvidia-desktop"]["smi"]):
    args = gpu.engine_offload("qwen3:4b-instruct", gguf, 36, env, root, probe)
    check("offload: all layers", args == ["-ngl", "37"], args)
    check("offload: Vulkan back-end in the environment",
          env.get("GGML_BACKEND_PATH") == os.path.join(root, gpu.VULKAN_BACKEND), env)
    state = gpu.load_state()
    check("offload: trial pending", state.get("trial") == "pending"
          and state.get("offload") == {"model": "qwen3:4b-instruct", "layers": 37, "of": 37}, state)
    gpu.engine_offload("qwen3:4b-instruct", gguf, 36, {}, root, probe)
    check("probe: once per boot", len(probes) == 1, probes)
    write(os.path.join(root, gpu.BOOT_ID), "boot-2\n")
    gpu.engine_offload("qwen3:4b-instruct", gguf, 36, {}, root, probe)
    check("probe: again after a reboot", len(probes) == 2, probes)
    check("state file private", oct(os.stat(gpu.USER_STATE).st_mode & 0o777) == "0o600")
    check("tier from the card", gpu.vram_tier(root) == "16gb")
    gpu.engine_on_processor()
    check("on the processor: nothing to judge", "offload" not in gpu.load_state())

    fresh_state()
    check("processor mode: no offload", gpu.engine_offload("m", gguf, 36, {}, build("nvidia-desktop"), probe) == [])
    check("no back-end: no offload",
          gpu.engine_offload("m", gguf, 36, {}, build("arm64-amd", conf="gpu=vulkan\n"), probe) == [])
    check("nouveau: no offload, no probe", gpu.engine_offload(
        "m", gguf, 36, {}, build("nvidia-nouveau", conf="gpu=vulkan\n"), lambda _r: 1 / 0) == [])
    check("no Vulkan device: no offload",
          gpu.engine_offload("m", gguf, 36, {}, build("amd-8gb", conf="gpu=vulkan\n"), lambda _r: "") == [])
    gpu.update_state(lambda s: s.update(trial="off"))
    check("trial said no: no offload", gpu.engine_offload("m", gguf, 36, {}, root, probe) == [])
    check("missing model file: no offload",
          gpu.engine_offload("m", os.path.join(TMP, "none.gguf"), 36, {}, root, probe) == [])

root = build("nvidia-desktop", conf="gpu=vulkan\n")
speeds = {"qwen3:4b-instruct": 15.0}
notes = []


def judge(tokens, seconds, model="qwen3:4b-instruct", cpu=None):
    gpu.judge(model, tokens, seconds, lambda: speeds if cpu is None else cpu, root)


def pending():
    gpu.reset_trial()
    gpu.update_state(lambda s: s.update(trial="pending", offload={"model": "qwen3:4b-instruct",
                                                                   "layers": 37, "of": 37}))


with mock.patch("system.notify", side_effect=lambda *a, **k: notes.append(a)):
    pending()
    judge(10, 1.0)
    check("judge: short answer ignored", gpu.load_state().get("trial") == "pending")
    judge(100, 2.0, model="granite4.2:3b")
    check("judge: other model ignored", gpu.load_state().get("trial") == "pending")
    judge(300, 10.0)                                 # 30 tokens/s against 15
    check("judge: faster -> card stays", gpu.load_state().get("trial") == "ok" and not notes)
    judge(100, 10.0)
    check("judge: decided once", gpu.load_state().get("trial") == "ok")
    pending()
    judge(100, 10.0)                                 # 10 against 15
    s = gpu.load_state()
    check("judge: slower -> processor", s.get("trial") == "off" and s.get("reason") == "slower"
          and s.get("cpu_tps") == 15.0 and s.get("gpu_tps") == 10.0, s)
    check("judge: told once", len(notes) == 1 and "processor" in notes[0][1], notes)
    gpu.tell_once()
    check("judge: not told twice", len(notes) == 1)
    pending()
    judge(100, 10.0, cpu={})
    check("judge: nothing measured on the processor -> card stays", gpu.load_state().get("trial") == "ok")
    pending()
    write(os.path.join(root, gpu.AI_CONF), "gpu=cpu\n")
    judge(100, 10.0)
    check("judge: card turned off meanwhile -> not judged", gpu.load_state().get("trial") == "pending")
    write(os.path.join(root, gpu.AI_CONF), "gpu=vulkan\n")
    notes.clear()
    pending()
    gpu.mark_failed()
    s = gpu.load_state()
    check("failed on the card -> processor, told", s.get("trial") == "off" and s.get("reason") == "failed"
          and len(notes) == 1 and notes[0][1] == gpu.off_reason("failed"), (s, notes))
    gpu.reset_trial()
    s = gpu.load_state()
    check("reset: a new trial, probe kept", "trial" not in s and "told" not in s and "probe" in s, s)
check("reasons differ", gpu.off_reason("slower") != gpu.off_reason("failed"))
fresh_state()
gpu.judge("m", 100, 1.0, lambda: 1 / 0)
check("judge without a state file: nothing read", not os.path.exists(gpu.USER_STATE))

# --- the NVIDIA driver: firmware, live, packages ---------------------------------------
root = build("nvidia-nouveau")
efi = os.path.join(root, gpu.EFI_SECURE_BOOT)
check("secure boot: no UEFI", gpu.secure_boot(root) is None)
write(efi, b"\x06\x00\x00\x00\x01", "wb")
check("secure boot: on", gpu.secure_boot(root) is True)
write(efi, b"\x06\x00\x00\x00\x00", "wb")
check("secure boot: off", gpu.secure_boot(root) is False)
check("installed system", gpu.live_session(root) is False)
os.makedirs(os.path.join(root, gpu.LIVE_MEDIUM))
check("live session", gpu.live_session(root) is True)
STATUS = """Package: nvidia-driver
Status: install ok installed
Architecture: amd64

Package: libnvidia-glcore
Status: install ok installed
Architecture: i386

Package: nvidia-kernel-dkms
Architecture: amd64
Status: install ok installed

Package: nvidia-settings
Status: deinstall ok config-files
Architecture: amd64

Package: firmware-misc-nonfree
Status: install ok installed
Architecture: all

Package: linux-headers-6.12.48+deb13-amd64
Status: install ok installed
Architecture: amd64

Package: libcuda1
Status: install ok installed
Architecture: amd64
"""
write(os.path.join(root, gpu.DPKG_STATUS), STATUS)
with mock.patch.object(gpu, "_dpkg_arch", return_value="amd64"):
    pk = sorted(gpu.package_states(root))
check("packages: the driver stack only", pk == ["libcuda1", "libnvidia-glcore:i386", "nvidia-driver",
                                               "nvidia-kernel-dkms"], pk)
# a DKMS build that failed (AUD-4b M1): half-configured and unpacked count, so Remove shows
HALF = root + "-half"
write(os.path.join(HALF, gpu.DPKG_STATUS), STATUS.replace(
    "Package: nvidia-kernel-dkms\nArchitecture: amd64\nStatus: install ok installed",
    "Package: nvidia-kernel-dkms\nArchitecture: amd64\nStatus: install ok half-configured").replace(
    "Package: nvidia-driver\nStatus: install ok installed", "Package: nvidia-driver\nStatus: install ok unpacked")
    + "\nPackage: nvidia-old\nStatus: purge ok not-installed\nArchitecture: amd64\n")
with mock.patch.object(gpu, "_dpkg_arch", return_value="amd64"):
    states = gpu.package_states(HALF)
    ds_half = gpu.driver_state(HALF, gpu.info(HALF, smi=""))
check("packages: half-configured and unpacked counted",
      states.get("nvidia-kernel-dkms") == "half-configured" and states.get("nvidia-driver") == "unpacked", states)
check("packages: not-installed and config-files left out",
      "nvidia-old" not in states and "nvidia-settings" not in states, states)
check("driver state: partial -> installed and partial (Remove shows)",
      ds_half["partial"] and ds_half["installed"] and "nvidia-kernel-dkms" in ds_half["packages"], ds_half)
with mock.patch.object(gpu, "_dpkg_arch", return_value="amd64"):
    check("driver state: a complete driver is not partial",
          not gpu.driver_state(root, gpu.info(root, smi=""))["partial"])
ds = gpu.driver_state(root, gpu.info(root, smi=""))
check("driver state", ds["card"] and ds["installed"] and not ds["running"] and ds["live"]
      and ds["notice"] is None and ds["secure_boot"] is False, ds)
write(os.path.join(root, gpu.NVIDIA_MODESET), "Y\n")
write(os.path.join(root, gpu.NOTICE), json.dumps(gpu.make_notice("6.12")))
ds = gpu.driver_state(root, gpu.info(root, smi=""))
check("driver running, notice read", ds["running"] and ds["notice"]["kernel"] == "6.12", ds)
check("no driver: nothing installed", not gpu.driver_state(build("amd-8gb"))["installed"])
check("packages to install", gpu.install_packages("6.12.48+deb13-amd64") == [
    "nvidia-driver", "nvidia-vulkan-icd", "firmware-misc-nonfree", "linux-headers-6.12.48+deb13-amd64"])
write(os.path.join(root, gpu.LOG), "".join("line %d\n" % i for i in range(30)))
check("log tail", gpu.log_tail(root, 3) == "line 27\nline 28\nline 29")
check("log missing", gpu.log_tail(os.path.join(TMP, "none")) == "")

# --- package sources ----------------------------------------------------------------------
DEB822 = """# Debian 13 (trixie)
Types: deb
URIs: http://deb.debian.org/debian
Suites: trixie trixie-updates
Components: main non-free-firmware
Signed-By: /usr/share/keyrings/debian-archive-keyring.gpg

Types: deb
URIs: http://security.debian.org/debian-security
Suites: trixie-security
Components: main contrib non-free non-free-firmware
Signed-By: /usr/share/keyrings/debian-archive-keyring.gpg

Types: deb
URIs: https://zetarays.org/apt
Suites: trixie
Components: main
"""
new, changed, found = gpu.sources_with_nonfree(DEB822, True)
check("deb822: added where missing", changed and found and
      "Components: main non-free-firmware contrib non-free\n" in new, new)
check("deb822: the rest untouched", new.count("Components: main contrib non-free non-free-firmware\n") == 1
      and new.endswith("Components: main\n") and new.replace(" contrib non-free\n", "\n", 1) == DEB822)
again = gpu.sources_with_nonfree(new, True)
check("deb822: idempotent", again == (new, False, True))
off = DEB822.replace("Types: deb\nURIs: http://deb.debian.org", "Enabled: no\nTypes: deb\nURIs: http://deb.debian.org")
check("deb822: disabled entry left alone", gpu.sources_with_nonfree(off, True)[0] == off)
check("deb822: bookworm is not trixie",
      gpu.sources_with_nonfree(DEB822.replace("trixie", "bookworm"), True)[1:] == (False, False))
LIST_FILE = ("# mine\ndeb [arch=amd64] http://ftp.it.debian.org/debian/ trixie main # fast mirror\n"
             "deb-src http://deb.debian.org/debian trixie main\n"
             "deb http://deb.debian.org/debian trixie-backports main contrib non-free non-free-firmware\n"
             "deb http://archive.ubuntu.com/ubuntu noble main\n")
new, changed, found = gpu.sources_with_nonfree(LIST_FILE, False)
check("list: mirror line completed, comment kept", changed and found and
      "deb [arch=amd64] http://ftp.it.debian.org/debian/ trixie main contrib non-free # fast mirror\n" in new, new)
check("list: other lines untouched", new.splitlines()[2:] == LIST_FILE.splitlines()[2:]
      and new.splitlines()[0] == "# mine")
check("list: nothing of Debian 13", gpu.sources_with_nonfree("deb http://x.org/debian trixie main\n",
                                                           False)[1:] == (False, False))
check("apt status: download", gpu.apt_status("dlstatus:1:42.5:Retrieving file 1 of 9") == ("download", 42))
check("apt status: install", gpu.apt_status("pmstatus:nvidia-driver:99.9:Installing") == ("install", 99))
check("apt status: other line", gpu.apt_status("Setting up nvidia-driver") is None)

# --- the helper --------------------------------------------------------------------------
H = load_script("zeta-gpu-driver")
for argv, want in ((["status"], ["status"]), (["--lang=it", "mode", "vulkan"], ["mode", "vulkan"]),
                   (["mode", "cpu"], ["mode", "cpu"]), (["install"], ["install"]), (["remove"], ["remove"]),
                   (["check"], ["check"]), (["mode", "cuda"], None), (["install", "now"], None),
                   (["mode"], None), ([], None), (["status;id"], None), (["--lang=it"], None),
                   (["mode", "vulkan", "x"], None), (["MODE", "cpu"], None)):
    check("helper accepts %s" % argv if want else "helper refuses %s" % argv, H.parse(argv) == want)


def helper_main(argv):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = H.main(argv)
    return code, [json.loads(line) for line in out.getvalue().splitlines()]


code, lines = helper_main(["mode", "rm -rf /"])
check("helper: usage error", code == 2 and lines[-1]["error"] == "usage")
if os.geteuid() != 0:
    code, lines = helper_main(["install"])
    check("helper: install needs root", code == 2 and lines[-1]["error"] == "root")
with mock.patch.object(H.gpu, "live_session", return_value=True):
    for command in ("install", "remove"):
        try:
            H.launch(command)
            check("helper: %s never on the live session" % command, False)
        except H.Failed as e:
            check("helper: %s never on the live session" % command, e.code == "live")
with mock.patch.object(H.gpu, "live_session", return_value=False), \
        mock.patch.object(H.gpu, "cards", return_value=gpu.cards(build("amd-8gb"))):
    try:
        H.launch("install")
        check("helper: no NVIDIA card", False)
    except H.Failed as e:
        check("helper: no NVIDIA card", e.code == "no-card")
with mock.patch.object(H.gpu, "live_session", return_value=False), \
        mock.patch.object(H.gpu, "cards", return_value=gpu.cards(build("nvidia-nouveau"), smi="")), \
        mock.patch.object(H.gpu, "secure_boot", return_value=True), \
        mock.patch.object(H, "start_job", side_effect=AssertionError("went on")):
    try:
        H.launch("install")
        check("helper: Secure Boot stops before anything", False)
    except H.Failed as e:
        check("helper: Secure Boot stops before anything", e.code == "secure-boot")

# sources: only files with Debian 13 entries change
src = os.path.join(TMP, "apt")
write(os.path.join(src, "debian.sources"), DEB822)
write(os.path.join(src, "zeta.list"), "deb https://zetarays.org/apt trixie main\n")
with mock.patch.object(H, "source_files", return_value=[os.path.join(src, "debian.sources"),
                                                         os.path.join(src, "zeta.list")]), \
        mock.patch.object(H, "log", lambda _t: None):
    H.enable_nonfree()
    check("helper: sources completed", "non-free-firmware contrib non-free" in open(
        os.path.join(src, "debian.sources")).read())
    check("helper: other source untouched",
          open(os.path.join(src, "zeta.list")).read() == "deb https://zetarays.org/apt trixie main\n")
with mock.patch.object(H, "source_files", return_value=[os.path.join(src, "zeta.list")]), \
        mock.patch.object(H, "log", lambda _t: None):
    try:
        H.enable_nonfree()
        check("helper: no Debian source", False)
    except H.Failed as e:
        check("helper: no Debian source", e.code == "sources")

# progress from apt's status lines; the rest into the log
logged, shown = [], []
fake = os.path.join(TMP, "fake-apt")
write(fake, "#!/bin/sh\necho 'Reading package lists...'\necho 'dlstatus:1:10:x'\necho 'dlstatus:2:10:y'\n"
            "echo 'pmstatus:nvidia-driver:50:Installing'\nexit 0\n")
os.chmod(fake, 0o755)
with mock.patch.object(H, "log", logged.append):
    H.run([fake], lambda step, percent=None: shown.append({"step": step, "percent": percent}))
    check("helper: apt progress", shown == [{"step": "download", "percent": 10},
                                            {"step": "install", "percent": 50}], shown)
    check("helper: output logged", any("Reading package lists" in x for x in logged), logged)
    shown.clear()
    H.run([fake], lambda step, percent=None: shown.append(step), step="remove")
    check("helper: a purge's progress is the remove step", shown == ["remove", "remove"], shown)
    write(fake, "#!/bin/sh\nexit 100\n")
    try:
        H.run([fake])
        check("helper: failed command", False)
    except H.Failed as e:
        check("helper: failed command", e.code == "command")

# the boot check: driver running -> include back; not running -> include away + notice
files, removed = {}, []
with mock.patch.object(H.os.path, "exists", side_effect=lambda p: p == "/" + gpu.MARKER), \
        mock.patch.object(H.subprocess, "run"), \
        mock.patch.object(H, "write", side_effect=lambda rel, text, perms=0o644: files.__setitem__(rel, text)), \
        mock.patch.object(H, "remove", side_effect=removed.append):
    with mock.patch.object(H.gpu, "modeset_running", return_value=False):
        result = H.check()
        check("boot check: not running -> notice", result == {"ok": True, "running": False}
              and gpu.HYPR_INCLUDE in removed and json.loads(files[gpu.NOTICE])["reason"] == "not-running")
    files.clear()
    removed.clear()
    with mock.patch.object(H.gpu, "modeset_running", return_value=True):
        result = H.check()
        check("boot check: running -> include written, notice gone",
              result["running"] and files.get(gpu.HYPR_INCLUDE) == gpu.HYPR_TEXT and gpu.NOTICE in removed)
with mock.patch.object(H.os.path, "exists", return_value=False), \
        mock.patch.object(H.subprocess, "run", side_effect=AssertionError("waited")):
    check("boot check: nothing to do without the marker", H.check() == {"ok": True})
check("helper executable", os.access(os.path.join(LIBEXEC, "zeta-gpu-driver"), os.X_OK))

# --- install and remove in their own unit (AUD-4b H1, M1) -----------------------------------
from system import root_helper  # noqa: E402

JOBROOT = os.path.join(TMP, "job")
os.makedirs(os.path.join(JOBROOT, "run"))
check("job: none since boot", gpu.job_state(JOBROOT) is None)
write(os.path.join(JOBROOT, gpu.JOB_STATE), json.dumps({"command": "install", "started": 1000, "step": "download",
                                                         "percent": 40}))
with mock.patch.object(gpu, "uptime", return_value=1005):
    check("job: just started, lock not taken yet -> running", gpu.job_state(JOBROOT)["running"])
with mock.patch.object(gpu, "uptime", return_value=2000):
    check("job: no lock, no result, old -> not running (killed)", not gpu.job_state(JOBROOT)["running"])
handle = root_helper.lock(os.path.join(JOBROOT, gpu.JOB_LOCK))
check("job: lock root's only", os.stat(os.path.join(JOBROOT, gpu.JOB_LOCK)).st_mode & 0o777 == 0o600)
try:
    root_helper.lock(os.path.join(JOBROOT, gpu.JOB_LOCK))
    check("job: a second run is refused", False)
except root_helper.Failed as e:
    check("job: a second run is refused", e.code == "busy")
handle.close()
write(os.path.join(JOBROOT, gpu.JOB_STATE), json.dumps({"command": "remove", "started": 1000,
                                                         "result": {"ok": True}}))
with mock.patch.object(gpu, "uptime", return_value=1001):
    check("job: ended with its result", gpu.job_state(JOBROOT) == {
        "command": "remove", "started": 1000, "result": {"ok": True}, "running": False})
write(os.path.join(JOBROOT, gpu.JOB_STATE), json.dumps({"command": "rm -rf", "started": 1000}))
check("job: unknown command ignored", gpu.job_state(JOBROOT) is None)

# follow: the steps once each, then the result; a reader that went away ends only the following
seq = [{"command": "install", "running": True},
       {"command": "install", "running": True, "step": "download", "percent": 10},
       {"command": "install", "running": True, "step": "download", "percent": 10},
       {"command": "install", "running": True, "step": "install", "percent": 50},
       {"command": "install", "running": False, "result": {"ok": True, "restart": True}}]
lines = []
with mock.patch.object(H, "emit", lambda **d: (lines.append(d), True)[1]):
    result = H.follow(lambda: seq.pop(0), sleep=lambda _s: None)
check("follow: each step once", lines == [{"step": "download", "percent": 10},
                                          {"step": "install", "percent": 50}], lines)
check("follow: the job's result", result == {"ok": True, "restart": True}, result)
with mock.patch.object(H, "emit", lambda **d: True):
    check("follow: a job killed without a result", H.follow(
        lambda: {"command": "install", "running": False}, sleep=lambda _s: None)["error"] == "interrupted")
    check("follow: no job", H.follow(lambda: None, sleep=lambda _s: None) == {"error": "none"})
with mock.patch.object(H, "emit", lambda **d: False):
    check("follow: reader gone -> stops, nothing more printed", H.follow(
        lambda: {"command": "install", "running": True, "step": "update"},
        sleep=lambda _s: (_ for _ in ()).throw(AssertionError("kept following"))) is None)

lock_open = []


class FakeLock:
    def __init__(self, *a, **k):
        pass

    def __enter__(self):
        lock_open.append(True)

    def __exit__(self, *a):
        lock_open.append(False)


# start_job: its own unit with a fixed name (busy, limit and inhibitor: test_g2_fixes.py)
saved = []
with mock.patch.object(H, "save_job", lambda **d: saved.append(d)), mock.patch.object(H, "lock", FakeLock), \
        mock.patch.object(H, "load_job", return_value=None), \
        mock.patch.object(H.gpu, "package_states", return_value={}), \
        mock.patch.object(H.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, "", "")) as sr:
    H.start_job("install")
    argv = sr.call_args[0][0]
check("start_job: systemd-run, unit " + gpu.JOB_UNIT, argv[:3] == ["systemd-run", "--unit", gpu.JOB_UNIT]
      and "--collect" in argv and argv[-3:] == [H.SELF, "job", "install"], argv)
check("start_job: the state for the follower's grace", saved and saved[0]["command"] == "install"
      and "result" not in saved[0], saved)

# job: the result written to the state while the lock is held
saved.clear()
def recording(**d):
    saved.append(dict(d, locked=lock_open[-1]))


with mock.patch.object(H, "save_job", recording), mock.patch.object(H, "lock", FakeLock), \
        mock.patch.object(H, "load_job", return_value={"command": "install", "started": 77}), \
        mock.patch.object(H.gpu, "package_states", return_value={}), \
        mock.patch.object(H, "preflight", lambda c: None), \
        mock.patch.object(H, "install", lambda progress: (progress("download", 5), {"ok": True})[1]):
    result = H.job("install")
check("job: progress and result in the state", [d.get("step") for d in saved] == ["download", None]
      and saved[-1]["result"] == {"ok": True} and all(d["started"] == 77 for d in saved), saved)
check("job: result written before the lock goes", saved[-1]["locked"] is True)
saved.clear()
with mock.patch.object(H, "save_job", recording), mock.patch.object(H, "lock", FakeLock), \
        mock.patch.object(H, "load_job", return_value=None), \
        mock.patch.object(H.gpu, "package_states", return_value={}), \
        mock.patch.object(H, "preflight", side_effect=H.Failed("secure-boot")):
    result = H.job("install")
check("job: a failure is its result", result["error"] == "secure-boot" and saved[-1]["result"] == result, result)

# M1: a failed apt install takes out what it half installed, never what was there before
calls, purged = [], []
before = {"libnvidia-ml1": "installed", "nvidia-kernel-common": "installed"}
after = {"libnvidia-ml1": "installed", "nvidia-kernel-common": "half-configured",
         "nvidia-kernel-dkms": "half-configured", "nvidia-driver": "unpacked"}
states = [before, after]


def fake_run(cmd, progress=None, step=None):
    calls.append(cmd)
    if "install" in cmd and cmd[0] == "apt-get":
        raise H.Failed("command", "apt-get")
    if "purge" in cmd:
        purged.extend(cmd[cmd.index("purge") + 1:])


with mock.patch.object(H, "run", fake_run), mock.patch.object(H, "log", lambda _t: None), \
        mock.patch.object(H, "enable_nonfree", lambda: None), mock.patch.object(H, "kernel", lambda: "6.12"), \
        mock.patch.object(H.gpu, "package_states", lambda: states.pop(0)), \
        mock.patch.object(H, "write", side_effect=AssertionError("boot files written")), \
        mock.patch.object(H, "remove", lambda rel: None):
    try:
        H.install(lambda step, percent=None: None)
        check("rollback: install fails", False)
    except H.Failed as e:
        check("rollback: install fails, said rolled back", e.code == "command" and e.extra == {"rolled_back": True},
              e.extra)
check("rollback: purges the new and the broken packages only",
      purged == ["nvidia-driver", "nvidia-kernel-common", "nvidia-kernel-dkms"], purged)
flat = [" ".join(c) for c in calls]
check("rollback: dpkg finished, boot menu and boot image as before",
      any("dpkg --configure -a" in c for c in flat) and "update-grub" in flat
      and "update-initramfs -u -k all" in flat and flat.index("update-grub") > [i for i, c in enumerate(flat)
                                                                            if "purge" in c][0], flat)
calls.clear()


def failing_steps(cmd, progress=None, step=None):
    calls.append(cmd)
    raise H.Failed("command", cmd[0])


with mock.patch.object(H, "run", failing_steps), mock.patch.object(H, "log", lambda _t: None), \
        mock.patch.object(H.gpu, "package_states", lambda: {"nvidia-driver": "unpacked"}), \
        mock.patch.object(H, "remove", lambda rel: None):
    H.take_out(lambda step, percent=None: None, best_effort=True)
    check("rollback: every step tried even when one fails", len(calls) == 4, calls)
    try:
        H.take_out(lambda step, percent=None: None)
        check("remove: a failed purge stops Remove", False)
    except H.Failed:
        check("remove: a failed purge stops Remove", True)

# main: follow needs no root; the job only from its unit
with mock.patch.object(H, "follow", return_value={"ok": True}):
    code, lines = helper_main(["follow"])
check("helper: follow for any user", code == 0 and lines == [{"ok": True}], lines)
with mock.patch.object(H, "follow", return_value=None):
    code, lines = helper_main(["follow"])
check("helper: follow with nobody reading ends quietly", code == 0 and lines == [], lines)
with mock.patch.object(H.os, "geteuid", return_value=0), mock.patch.dict(H.os.environ, {"PKEXEC_UID": "1000"}), \
        mock.patch.object(H, "job", side_effect=AssertionError("ran")):
    code, lines = helper_main(["job", "install"])
check("helper: job refused through pkexec", code == 2 and lines[-1]["error"] == "usage", lines)
with mock.patch.object(H.os, "geteuid", return_value=0), \
        mock.patch.object(H, "launch", return_value={"ok": True, "started": "install"}):
    code, lines = helper_main(["install"])
check("helper: install returns once the job started", code == 0 and lines == [{"ok": True, "started": "install"}],
      lines)

# emit: a reader that went away is no error, the helper goes on (and exits cleanly)
probe = (
    "import os, sys\n"
    "sys.path.insert(0, %r)\n"
    "from system.root_helper import emit\n"
    "r, w = os.pipe(); os.close(r); os.dup2(w, 1)\n"
    "first = emit(step='x'); second = emit(step='y')\n"
    "sys.stderr.write('went on %%s %%s\\n' %% (first, second))\n" % os.path.join(CHROOT, "usr", "lib", "zeta"))
r = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, timeout=30)
check("emit: broken pipe ignored, work goes on", r.returncode == 0 and "went on False False" in r.stderr
      and "Traceback" not in r.stderr and "Exception ignored" not in r.stderr, (r.returncode, r.stderr))

# Settings: the window says it before closing while the driver changes; a reopened page follows
settings_src = open(os.path.join(CHROOT, "usr", "local", "bin", "zeta-settings")).read()
check("settings: close-request asks while busy", 'connect("close-request", self._close_request)' in settings_src
      and "busy_texts()" in settings_src)
gs_src = open(os.path.join(CHROOT, "usr", "lib", "zeta", "ui", "gpu_settings.py")).read()
check("settings: reopened page follows the job without a password",
      '"follow"' in gs_src and "as_root=False" in gs_src and 'job["running"]' in gs_src and "set_busy(" in gs_src)

# --- polkit, unit, Hyprland, GRUB ---------------------------------------------------------
policy = open(os.path.join(CHROOT, "usr", "share", "polkit-1", "actions", "org.zetarays.gpu-driver.policy")).read()
import xml.dom.minidom  # noqa: E402
doc = xml.dom.minidom.parseString(policy)
annot = [a.firstChild.data for a in doc.getElementsByTagName("annotate")]
check("polkit: the helper's path", annot == ["/usr/libexec/zeta-gpu-driver"], annot)
check("polkit: administrator", "<allow_active>auth_admin_keep</allow_active>" in policy
      and "<allow_any>auth_admin</allow_any>" in policy)
brain_policy = open(os.path.join(CHROOT, "usr", "share", "polkit-1", "actions", "org.zetarays.brain.policy")).read()
check("polkit: the brain needs an administrator too (AUD-1 L9)",
      "<allow_active>auth_admin_keep</allow_active>" in brain_policy and ">yes<" not in brain_policy)
unit = open(os.path.join(CHROOT, "etc", "systemd", "system", "zeta-gpu-check.service")).read()
check("unit: only where the driver was installed",
      "ConditionPathExists=/" + gpu.MARKER in unit and "ExecStart=/usr/libexec/zeta-gpu-driver check" in unit
      and "Type=oneshot" in unit and "Before=display-manager.service" in unit)
link = os.path.join(CHROOT, "etc", "systemd", "system", "multi-user.target.wants", "zeta-gpu-check.service")
check("unit: enabled", os.readlink(link) == "/etc/systemd/system/zeta-gpu-check.service")
lua = open(os.path.join(CHROOT, "etc", "skel", ".config", "hypr", "hyprland.lua")).read()
check("hyprland: include read only with modesetting",
      'io.open("/' + gpu.NVIDIA_MODESET + '", "r")' in lua
      and 'pcall(dofile, "/' + gpu.HYPR_INCLUDE + '")' in lua
      and 'modeset == "Y"' in lua)
check("include: NVIDIA settings", all(x in gpu.HYPR_TEXT for x in (
    '"LIBVA_DRIVER_NAME", "nvidia"', '"__GLX_VENDOR_LIBRARY_NAME", "nvidia"', '"NVD_BACKEND", "direct"',
    "no_hardware_cursors = true")))
check("grub: added to the default options only",
      'GRUB_CMDLINE_LINUX_DEFAULT="$GRUB_CMDLINE_LINUX_DEFAULT nvidia-drm.modeset=1 nvidia-drm.fbdev=1"'
      in gpu.GRUB_TEXT and "GRUB_CMDLINE_LINUX=" not in gpu.GRUB_TEXT)

# --- GGUF: layer count ---------------------------------------------------------------------


def gguf_file(path, pairs):
    with open(path, "wb") as f:
        f.write(b"GGUF" + struct.pack("<IQQ", 3, 0, len(pairs)))
        for key, vtype, value in pairs:
            f.write(struct.pack("<Q", len(key)) + key.encode() + struct.pack("<I", vtype))
            if vtype == 8:
                f.write(struct.pack("<Q", len(value)) + value.encode())
            elif vtype == 4:
                f.write(struct.pack("<I", value))
            elif vtype == 9:
                f.write(struct.pack("<IQ", 8, len(value)))
                for s in value:
                    f.write(struct.pack("<Q", len(s)) + s.encode())


g = os.path.join(TMP, "q.gguf")
gguf_file(g, [("general.architecture", 8, "qwen3"), ("general.tags", 9, ["a", "b"]),
              ("qwen3.context_length", 4, 262144), ("qwen3.block_count", 4, 36)])
info = engines.gguf_info(g)
check("gguf: architecture and layers", info == {"architecture": "qwen3", "block_count": 36}, info)
check("gguf: architecture unchanged", engines.gguf_architecture(g) == "qwen3")
gguf_file(g, [("general.architecture", 8, "granitehybrid")])
check("gguf: no layer count", engines.gguf_info(g) == {"architecture": "granitehybrid", "block_count": 0})
write(g, "not a gguf")
check("gguf: not a model", engines.gguf_info(g) == {"architecture": "", "block_count": 0})

# --- the runner: the card, then the processor ------------------------------------------------
R = load_script("zeta-ai-engine")
check("runner: a crash counts, a stop does not",
      signal.SIGABRT in R.CRASH_SIGNALS and signal.SIGSEGV in R.CRASH_SIGNALS
      and signal.SIGTERM not in R.CRASH_SIGNALS and signal.SIGKILL not in R.CRASH_SIGNALS)
with mock.patch.object(gpu, "ai_mode", return_value="cpu"), \
        mock.patch.object(gpu, "engine_offload", side_effect=AssertionError("asked")):
    check("runner: processor mode reads nothing else", R.card_offload({"gguf": g}, {}) == [])
with mock.patch.object(gpu, "ai_mode", return_value="vulkan"), \
        mock.patch.object(gpu, "engine_offload", return_value=["-ngl", "13"]) as eo:
    gguf_file(g, [("general.architecture", 8, "qwen3"), ("qwen3.block_count", 4, 12)])
    out = R.card_offload({"gguf": g, "model": "m"}, {})
    check("runner: card asked with the layer count", out == ["-ngl", "13"] and eo.call_args[0][:3] == ("m", g, 12),
          eo.call_args)
with mock.patch.object(gpu, "ai_mode", side_effect=RuntimeError("broken")), \
        contextlib.redirect_stderr(io.StringIO()):
    check("runner: a problem means the processor", R.card_offload({"gguf": g}, {}) == [])

shutil.rmtree(TMP, ignore_errors=True)
print("\n%d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
