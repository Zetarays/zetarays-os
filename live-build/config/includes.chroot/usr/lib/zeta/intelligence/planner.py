# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA CORE planner: what this computer can run, how fast, and why.

The ideas come from the "plan" and "doctor" tools of the Colibri engine
(github.com/JustVugg/colibri, Apache-2.0, model_fit.py): a model's writing
speed on a processor is set by the bytes each word reads from memory over
the bandwidth of the RAM, so it can be estimated before the model is ever
loaded. The code here is ZETA's own, simpler and limited to what ZETA runs:

  - hardware(): RAM, free memory, the AI service's memory limit, processor
    and its vector extensions, graphics cards, the kind of disk the models
    are on and, when asked (measure=True), the RAM's read bandwidth (a short
    test, cached until the next boot).
  - estimate(): words per second of a model here. A speed ZETA measured on
    this computer always wins; another model's measured speed calibrates
    the estimate; the bandwidth test is the last resort.
  - placement(): where the model lives, in three tiers:
      HOT   video memory (a graphics card with its own memory)
      WARM  RAM (the whole model is loaded)
      COLD  disk (the model file, read into RAM when loaded; a large
            mixture-of-experts model may keep part of its experts there)
  - plan(): the full decision (engine, model, context, memory, speed)
    with the reasons, in the user's language: Settings › AI and `zeta --plan`.
  - doctor(): checks with a fix for each problem: Settings › AI and
    `zeta --doctor`.

Nothing here runs in the background: everything is computed when asked.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time

from i18n import fmt_number, tr

from . import models, resources

GB = 1_000_000_000

# Hardware facts measured once per boot (the bandwidth test takes ~1 s).
HW_CACHE = os.path.expanduser("~/.cache/zeta/hardware.json")
BOOT_ID = "/proc/sys/kernel/random/boot_id"
CPUINFO = "/proc/cpuinfo"
SYS_PCI = "/sys/bus/pci/devices"

# The processor's share of the RAM's measured read bandwidth that a decode
# reaches (Colibri's CPU_EFF, fitted on desktops; a mini PC with one memory
# channel lands near it as well).
CPU_EFF = 0.8
# Assumed bandwidth when nothing was measured: a low-power mini PC (one
# channel of DDR4/DDR5) and a desktop or laptop with two channels.
DEFAULT_GBS_LOW_POWER = 12.0
DEFAULT_GBS = 25.0
# Reading the prompt is this many times faster than writing on a processor
# (the same figure resources.READ_PER_WRITE uses).
READ_PER_WRITE = resources.READ_PER_WRITE
# Below these speeds a reply feels slow / is hard to use (words per second).
SMOOTH_TPS = 8.0
USABLE_TPS = 3.0
# Rough load speed from disk, GB/s, by kind (sequential read of the model file).
DISK_LOAD_GBS = {"nvme": 1.5, "ssd": 0.45, "hdd": 0.12, "": 0.4}
# A model loaded by Ollama takes this many times its file (models.LOADED_GB).
LOADED_PER_FILE = 1.074

# Mixture-of-experts models read only part of their weights for each word:
# active parameters / total parameters (vendor figures).
ACTIVE_SHARE = {
    models.MODEL_32GB: 3.8 / 25.2,
    models.MODEL_64GB: 3.0 / 35.0,
    "qwen3:30b-a3b": 3.3 / 30.5,
    "qwen3.6:35b-a3b": 3.0 / 35.0,
    "granite4.2:3b": 1.0,
}


# --- hardware -----------------------------------------------------------------

def _read(path: str, limit: int = 65536) -> str:
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read(limit)
    except OSError:
        return ""


def cpu_flags(text: str | None = None) -> set:
    """The processor's feature flags (x86 "flags", arm64 "Features")."""
    text = _read(CPUINFO, 1 << 20) if text is None else text
    for line in text.splitlines():
        key = line.split(":", 1)[0].strip().lower()
        if key in ("flags", "features"):
            return set(line.split(":", 1)[1].split())
    return set()


def vector_level(flags: set, machine: str = "") -> str:
    """The widest vector extension the inference code can use, as one word."""
    machine = machine or os.uname().machine
    if machine in ("x86_64", "amd64"):
        if "avx512f" in flags and "avx512_vnni" in flags:
            return "AVX-512 VNNI"
        if "avx512f" in flags:
            return "AVX-512"
        if "avx2" in flags and ("avx_vnni" in flags or "avxvnni" in flags):
            return "AVX2 VNNI"
        if "avx2" in flags:
            return "AVX2"
        if "avx" in flags:
            return "AVX"
        return "SSE"
    if "sve2" in flags or "i8mm" in flags:
        return "NEON i8mm"
    if "asimddp" in flags:
        return "NEON dotprod"
    return "NEON"


def physical_cores(text: str | None = None) -> int:
    """Physical cores (llama.cpp writes fastest with one thread each)."""
    text = _read(CPUINFO, 1 << 20) if text is None else text
    pairs = set()
    phys = core = None
    for line in text.splitlines() + [""]:
        if not line.strip():
            if phys is not None and core is not None:
                pairs.add((phys, core))
            phys = core = None
            continue
        key, _, value = line.partition(":")
        key = key.strip().lower()
        if key == "physical id":
            phys = value.strip()
        elif key == "core id":
            core = value.strip()
    return len(pairs) or (os.cpu_count() or 1)


def graphics_cards(root: str = SYS_PCI) -> list:
    """Display controllers on the PCI bus: [{"vendor", "id", "integrated"}]
    ("NVIDIA", "AMD", "Intel" or the PCI vendor id). system/gpu.py reads
    them; this is the planner's short form."""
    from system import gpu
    return [{"vendor": gpu.VENDOR_LABELS.get(c["vendor"], c["vendor_id"]), "id": c["slot"],
             "integrated": c["integrated"]} for c in gpu.pci_cards(root, details=False)]


def disk_kind(path: str) -> str:
    """"nvme", "ssd", "hdd" or "" for the disk that holds `path`."""
    try:
        st = os.stat(path if os.path.exists(path) else "/")
    except OSError:
        return ""
    major, minor = os.major(st.st_dev), os.minor(st.st_dev)
    link = "/sys/dev/block/%d:%d" % (major, minor)
    try:
        real = os.path.realpath(link)
    except OSError:
        return ""
    # a partition's folder sits inside its disk's folder
    for d in (real, os.path.dirname(real)):
        name = os.path.basename(d)
        rot = _read(os.path.join(d, "queue", "rotational")).strip()
        if rot:
            if name.startswith("nvme"):
                return "nvme"
            return "hdd" if rot == "1" else "ssd"
    return ""


_CHILD = r'''
import sys, time
n, secs = int(sys.argv[1]), float(sys.argv[2])
buf = bytearray(n)
buf.find(b"\x01")
print("ready", flush=True)
sys.stdin.readline()
t0 = time.perf_counter(); done = 0
while time.perf_counter() - t0 < secs:
    buf.find(b"\x01")
    done += n
print(done / (time.perf_counter() - t0), flush=True)
'''


def measure_ram_gbs(cpus: int = 0, available_gb: float = 0.0, mb: int = 128,
                    seconds: float = 0.4, runs: int = 2) -> float:
    """The RAM's read bandwidth in GB/s: one process per core, each scanning
    its own buffer (past every cache) with memchr, started together; the
    best of `runs`. The same method as Colibri's measure_ram_bandwidth. 0.0
    when it cannot run. Uses at most a quarter of the free memory."""
    cpus = cpus or os.cpu_count() or 2
    procs = cpus
    if available_gb > 0:
        procs = max(1, min(cpus, int(available_gb * 0.25 * 1024 // mb)))
    best = 0.0
    for _ in range(runs):
        children = []
        try:
            for _ in range(procs):
                children.append(subprocess.Popen(
                    [sys.executable, "-I", "-c", _CHILD, str(mb << 20), str(seconds)],
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True))
            for c in children:
                if (c.stdout.readline() or "").strip() != "ready":
                    raise OSError("probe did not start")
            for c in children:
                c.stdin.write("go\n")
                c.stdin.flush()
            total = sum(float(c.communicate(timeout=20)[0]) for c in children)
            best = max(best, total / GB)
        except (OSError, ValueError, subprocess.SubprocessError):
            for c in children:
                try:
                    c.kill()
                    c.wait(timeout=2)
                except (OSError, subprocess.SubprocessError):
                    pass
    return round(best, 1)


def _boot_id() -> str:
    return _read(BOOT_ID).strip()


def _cached_bandwidth() -> float:
    try:
        with open(HW_CACHE) as f:
            data = json.load(f)
        if isinstance(data, dict) and data.get("boot") == _boot_id():
            return float(data.get("ram_gbs") or 0.0)
    except (OSError, ValueError, TypeError):
        pass
    return 0.0


def _save_bandwidth(gbs: float) -> None:
    try:
        os.makedirs(os.path.dirname(HW_CACHE), exist_ok=True)
        from system import atomic_file
        with atomic_file(HW_CACHE) as f:
            json.dump({"boot": _boot_id(), "ram_gbs": gbs, "time": int(time.time())}, f)
    except OSError:
        pass


def hardware(measure: bool = False) -> dict:
    """Everything the plan needs about this computer. `measure`: run the
    bandwidth test if it has not run since the last boot."""
    flags = cpu_flags()
    m = models.machine()
    gbs = _cached_bandwidth()
    if not gbs and measure:
        gbs = measure_ram_gbs(available_gb=resources.available_memory_gb())
        if gbs:
            _save_bandwidth(gbs)
    cards = graphics_cards()
    return {
        "ram_gb": m.ram_gb, "available_gb": round(resources.available_memory_gb(), 1),
        "cpu": m.cpu, "threads": m.cores, "cores": physical_cores(),
        "vector": vector_level(flags), "flags": flags, "arch": os.uname().machine,
        "profile": m.profile, "cards": cards,
        "dedicated_gpu": [c for c in cards if not c["integrated"]],
        "nvidia": any(c["vendor"] == "NVIDIA" for c in cards),
        "disk": disk_kind(_models_dir()), "ram_gbs": gbs,
    }


def _models_dir() -> str:
    from . import ollama_manager
    return ollama_manager.MODELS_DIR


# --- speed estimates -------------------------------------------------------------

def active_share(name: str) -> float:
    """The share of its weights a model reads for each word (1.0 = dense)."""
    for known, share in ACTIVE_SHARE.items():
        if name == known or models.installed_as(known, [name]):
            return share
    low = (name or "").lower()
    # "a3b" in a name like qwen3:30b-a3b: total and active billions
    m = re.search(r"(\d+(?:\.\d+)?)b-a(\d+(?:\.\d+)?)b", low)
    if m:
        total, active = float(m.group(1)), float(m.group(2))
        if total > 0:
            return min(1.0, active / total)
    return 1.0


def bytes_per_token(name: str, file_gb: float) -> float:
    """Bytes of weights read for each word written, in GB."""
    return max(0.05, file_gb * active_share(name))


def measured_speeds() -> dict:
    """{model: words per second} measured on this computer (resources)."""
    return resources.model_speeds()


def estimate(name: str, file_gb: float, hw: dict | None = None) -> dict:
    """How fast `name` (a file of `file_gb` GB) writes on this computer:
    {"tok_s", "prompt_tok_s", "source" ("measured", "calibrated",
    "bandwidth", "default"), "load_s"}."""
    hw = hw if hw is not None else hardware()
    per_token = bytes_per_token(name, file_gb)
    speeds = measured_speeds()
    tok, source = 0.0, "default"
    if speeds.get(name):
        tok, source = float(speeds[name]), "measured"
    else:
        # another model measured here: the effective bandwidth it implies
        sizes = _installed_sizes()
        ref = [(m, tps) for m, tps in speeds.items() if tps and sizes.get(m)]
        if ref:
            m, tps = max(ref, key=lambda x: sizes.get(x[0], 0))
            eff = tps * bytes_per_token(m, sizes[m])
            tok, source = eff / per_token, "calibrated"
        elif hw.get("ram_gbs"):
            tok, source = hw["ram_gbs"] * CPU_EFF / per_token, "bandwidth"
        else:
            base = DEFAULT_GBS_LOW_POWER if hw.get("profile") == "low-power" else DEFAULT_GBS
            tok = base * CPU_EFF / per_token
    load = file_gb / DISK_LOAD_GBS.get(hw.get("disk") or "", DISK_LOAD_GBS[""])
    return {"tok_s": round(tok, 1), "prompt_tok_s": round(tok * READ_PER_WRITE, 1),
            "source": source, "load_s": round(load, 1)}


_SIZES: dict = {}


def _installed_sizes() -> dict:
    """{installed model: file GB}, from Ollama (cached for the process)."""
    if not _SIZES:
        try:
            from . import ollama_manager
            for m in ollama_manager.models():
                _SIZES[m["name"]] = m["gb"]
        except Exception:  # noqa: BLE001 - Ollama not running: no sizes
            pass
    return _SIZES


def placement(name: str, loaded_gb: float, hw: dict, engine: str = "") -> dict:
    """Where the model lives: {"tier": "hot"|"warm"|"cold"|"", "fits": bool,
    "why": text}. ZETA runs models on the processor, so WARM is the usual
    tier; COLD (part on disk) only with the Colibri engine on a large
    mixture-of-experts model."""
    room = max(0.0, hw["ram_gb"] - resources.MARGIN_GB - 2.0)
    if loaded_gb <= room:
        return {"tier": "warm", "fits": True,
                "why": tr("the whole model fits in RAM ({need} GB of {ram} GB)").format(
                    need=fmt_number(loaded_gb), ram=fmt_number(hw["ram_gb"], 0))}
    if engine == "colibri" and active_share(name) < 0.5:
        return {"tier": "cold", "fits": True,
                "why": tr("too large for the RAM: Colibri keeps the most used parts in RAM and "
                          "reads the others from the disk (slower)")}
    return {"tier": "", "fits": False,
            "why": tr("too large for this computer: it needs about {need} GB of memory").format(
                need=fmt_number(loaded_gb))}


def tier_label(tier: str) -> str:
    return {"hot": tr("HOT · video memory"), "warm": tr("WARM · RAM"),
            "cold": tr("COLD · disk")}.get(tier, tr("does not fit"))


def speed_words(tok_s: float) -> str:
    """A speed as the user reads it."""
    if tok_s >= SMOOTH_TPS:
        feel = tr("smooth")
    elif tok_s >= USABLE_TPS:
        feel = tr("usable")
    else:
        feel = tr("slow")
    words = tok_s * resources.WORDS_PER_TOKEN
    return tr("about {n} words per second ({feel})").format(n=fmt_number(max(words, 0.1), 0)
                                                            if tok_s >= 1.4 else fmt_number(words),
                                                            feel=feel)


# --- the plan -------------------------------------------------------------------

def plan(measure: bool = False) -> dict:
    """The whole decision for this computer, with the reasons."""
    from . import engines
    from .registry import Registry
    hw = hardware(measure=measure)
    reg = Registry()
    engine, engine_why = engines.resolve(reg.settings, hw)
    prov = reg.resolve_default()
    try:
        tags = prov._tags()
    except Exception:  # noqa: BLE001
        tags = {}
    model = prov._model() if tags else (prov.config.model or models.preferred()[0])
    file_gb = tags.get(model, 0.0)
    loaded = models.loaded_gb(model, file_gb)
    est = estimate(model, file_gb or loaded / LOADED_PER_FILE, hw)
    place = placement(model, loaded, hw, engine)
    keep = resources.keep_alive(loaded)
    reasons = [
        tr("Engine: {engine}, {why}.").format(engine=engines.label(engine), why=engine_why),
        tr("Model: {model}, {why}.").format(model=model, why=_model_why(reg, model)),
        tr("Memory: {where}; {tier}.").format(where=place["why"], tier=tier_label(place["tier"])),
        tr("Speed: {speed}, {source}.").format(speed=speed_words(est["tok_s"]),
                                               source=_source_words(est["source"])),
        tr("It stays in memory {keep} after the last question, then frees the RAM.").format(
            keep=keep),
    ]
    if hw["dedicated_gpu"]:
        from system import gpu
        vendor = ", ".join(c["vendor"] for c in hw["dedicated_gpu"])
        if gpu.ai_mode() == "vulkan":
            reasons.append(tr("Graphics card found ({vendor}): ZETA tries it first (experimental, "
                              "Settings › AI › Graphics card).").format(vendor=vendor))
        else:
            reasons.append(tr("Graphics card found ({vendor}): ZETA uses the processor, which is "
                              "the tested path; the card stays free for games and video.").format(
                vendor=vendor))
    return {"engine": engine, "model": model, "file_gb": file_gb, "loaded_gb": round(loaded, 2),
            "context": models.context_size(), "reply_tokens": models.reply_tokens(),
            "keep_alive": keep, "estimate": est, "placement": place, "hardware": _public(hw),
            "engine_why": engine_why,
            "reasons": reasons}


def forecast(hw: dict) -> dict:
    """The model ZETA would answer with on this computer and how it would
    run, before any model is installed or measured (zeta-check on the USB
    stick): {"tier", "model", "loaded_gb", "estimate", "placement"}."""
    tier = models.model_tier()
    model = models.preferred(tier)[0]
    loaded = models.loaded_gb(model)
    return {"tier": tier, "model": model, "loaded_gb": round(loaded, 2),
            "estimate": estimate(model, loaded / LOADED_PER_FILE, hw),
            "placement": placement(model, loaded, hw)}


def _public(hw: dict) -> dict:
    out = dict(hw)
    out.pop("flags", None)
    return out


def _model_why(reg, model: str) -> str:
    chosen = reg._options().get("model", "")
    if chosen and models.installed_as(chosen, [model]) or chosen == model:
        return tr("chosen by you in Settings")
    rec = models.recommendation()
    if models.installed_as(rec["model"], [model]):
        return rec["why"]
    return tr("the best installed model for this computer")


def _source_words(source: str) -> str:
    return {"measured": tr("measured on this computer"),
            "calibrated": tr("estimated from another model measured here"),
            "bandwidth": tr("estimated from the speed of the RAM"),
            }.get(source, tr("a rough estimate until ZETA has answered a few questions"))


# --- the doctor -------------------------------------------------------------------

def doctor() -> list:
    """Checks with a fix for each problem: [{"ok": True|False|None (warning),
    "title", "detail", "fix"}]."""
    from . import engines, ollama_manager as og
    from .registry import Registry
    out = []

    def add(ok, title, detail="", fix=""):
        out.append({"ok": ok, "title": title, "detail": detail, "fix": fix})

    reg = Registry()
    hw = hardware()
    engine, why = engines.resolve(reg.settings, hw)
    add(True, tr("Engine"), "%s: %s" % (engines.label(engine), why))
    chosen = engines.choice(reg.settings)
    if chosen not in ("auto", engine):
        add(None, tr("Engine chosen in Settings"),
            tr("{chosen} can't be used here, so {engine} answers.").format(
                chosen=engines.label(chosen), engine=engines.label(engine)),
            engines.unavailable_reason(chosen, hw))

    if not og.installed():
        add(False, tr("AI service"), tr("Ollama isn't installed."),
            tr("Reinstall the system or the zeta-rays upgrade."))
        return out
    if not og.service_active() and not og.version():
        add(False, tr("AI service"), tr("The Ollama service isn't running."),
            tr("Settings › AI › Local Model: click Start."))
        return out
    add(True, tr("AI service"), tr("running, version {version}").format(version=og.version() or "?"))

    # No chat model on the disk (the lite image before its download): one
    # line that says so, not the model, memory and limit errors of a model
    # that isn't there. On a computer no model fits (4 GB) it says that the
    # AI needs more memory, and offers no download.
    from . import brain
    if brain.needed():
        if brain.too_small():
            add(None, tr("ZETA's Brain"), brain.too_small_text())
        else:
            info = brain.offer()
            add(None, tr("ZETA's Brain"),
                tr("not downloaded yet: ZETA opens apps, changes settings and gives exact "
                   "answers, but can't chat or write."),
                tr("Settings › AI › ZETA's Brain: click Download ({size} GB).").format(
                    size=brain.gb(info.get("left", 0) if info else 0)))
        return out

    installed = og.models()
    if not installed:
        add(False, tr("Models"), tr("No model is installed."),
            tr("Settings › AI: download the recommended model."))
        return out
    prov = reg.resolve_default()
    model = prov._model()
    sizes = {m["name"]: m["gb"] for m in installed}
    if model not in sizes:
        add(False, tr("Model in use"), tr("{model} isn't installed.").format(model=model),
            tr("Settings › AI › Installed Models: click Use on another model."))
    else:
        broken = engines.model_file_problem(model)
        if broken:
            add(False, tr("Model file"), broken,
                tr("Remove the model and download it again in Settings › AI."))
        else:
            add(True, tr("Model file"), tr("{model}: complete").format(model=model))

    loaded = models.loaded_gb(model, sizes.get(model, 0.0))
    if prov._already_loaded() if hasattr(prov, "_already_loaded") else False:
        add(True, tr("Memory"), tr("the model is already in memory"))
    elif resources.memory_for_model(loaded):
        add(True, tr("Memory"), tr("{free} GB free, the model needs about {need} GB").format(
            free=fmt_number(resources.available_memory_gb()), need=fmt_number(loaded)))
    else:
        add(False, tr("Memory"), resources.memory_reason(loaded),
            tr("Close some apps, or choose a smaller model in Settings › AI."))

    limit = og.service_settings().get("memory_max_gb") or 0.0
    if limit and loaded > limit:
        add(False, tr("AI service limit"),
            tr("The service may use {limit} GB, the model needs {need} GB.").format(
                limit=fmt_number(limit), need=fmt_number(loaded)),
            tr("Choose a smaller model: this limit keeps the desktop responsive."))

    try:
        import shutil
        free = shutil.disk_usage(og.MODELS_DIR if os.path.isdir(og.MODELS_DIR) else "/").free / GB
    except OSError:
        free = 0.0
    if free and free < 2.0:
        add(None, tr("Disk"), tr("only {free} GB free on the disk").format(free=fmt_number(free)),
            tr("Free some space: the AI needs room for its cache and updates."))

    speeds = measured_speeds()
    if speeds.get(model):
        hw_m = hardware(measure=True)
        expect = estimate_from_bandwidth(model, sizes.get(model, 0.0), hw_m)
        got = speeds[model]
        if expect and got < expect * 0.45:
            add(None, tr("Speed"),
                tr("{got} words per second, this computer could reach about {expect}.").format(
                    got=fmt_number(got * resources.WORDS_PER_TOKEN),
                    expect=fmt_number(expect * resources.WORDS_PER_TOKEN, 0)),
                tr("Check that the power mode isn't on energy saving and that the computer "
                   "isn't too hot; plug in a laptop."))
        else:
            add(True, tr("Speed"), speed_words(got))
    swap = _read("/proc/swaps").strip().splitlines()[1:]
    if hw["ram_gb"] and hw["ram_gb"] < 12 and not swap:
        add(None, tr("Swap"), tr("no swap on a computer with little RAM"),
            tr("A swap file avoids hard freezes when memory runs out."))
    return out


def estimate_from_bandwidth(name: str, file_gb: float, hw: dict) -> float:
    if not hw.get("ram_gbs") or file_gb <= 0:
        return 0.0
    return hw["ram_gbs"] * CPU_EFF / bytes_per_token(name, file_gb)


def plan_text(p: dict) -> str:
    """The plan as plain text lines (zeta --plan)."""
    hw = p["hardware"]
    lines = [tr("ZETA CORE plan for this computer"),
             "  " + tr("{ram} GB of RAM ({free} GB free), {cpu}, {cores} cores, {vector}").format(
                 ram=fmt_number(hw["ram_gb"], 0), free=fmt_number(hw["available_gb"]), cpu=hw["cpu"] or "?",
                 cores=hw["cores"], vector=hw["vector"])]
    if hw.get("ram_gbs"):
        lines.append("  " + tr("RAM bandwidth: {gbs} GB/s").format(gbs=fmt_number(hw["ram_gbs"])))
    lines.append("")
    lines.extend("  · " + r for r in p["reasons"])
    return "\n".join(lines)


def doctor_text(checks: list) -> str:
    out = [tr("ZETA CORE check")]
    for c in checks:
        mark = "✓" if c["ok"] is True else ("!" if c["ok"] is None else "✗")
        out.append("  %s %s: %s" % (mark, c["title"], c["detail"]))
        if c["fix"] and c["ok"] is not True:
            out.append("      → " + c["fix"])
    return "\n".join(out)
