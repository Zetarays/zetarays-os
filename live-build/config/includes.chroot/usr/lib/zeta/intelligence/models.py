# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS Intelligence — which local model, on which computer.

ZETA RAYS answers only with models that run on this computer (Ollama, which
uses llama.cpp and listens on 127.0.0.1). One model does not fit every
machine: an 8 GB computer needs room for the desktop and the voice, an Intel
N-series mini PC (N100, N150, N200, N97) has four slow cores and one memory
channel, a 16 GB computer can afford more context, a 32 or 64 GB computer a
much larger model. This module looks at the machine once and decides:

  profile     RAM / CPU                      preferred models (first installed wins)
  low-power   Intel N-series, any RAM        PROFILES["low-power"]
  8gb         below 12 GB                    PROFILES["8gb"]
  16gb        12 to 27 GB                    PROFILES["16gb"]
  32gb        28 to 55 GB                    PROFILES["32gb"]
  64gb        56 GB and more                 PROFILES["64gb"]

Each profile also sets the context (num_ctx), the longest reply (num_predict)
and, through the systemd generator zeta-ai-tier, the memory limits and the KV
cache type of the Ollama service (service_limits). The models of the 32 and
64 GB profiles are not in the image: Settings › AI recommends them and
downloads them only on the user's click; until then the bundled models
answer.

The choice in Settings › AI (a model the user picked) always wins. When the
chosen model cannot be loaded (not enough free memory, file damaged), a
smaller installed model answers that question instead, and ZETA says so: the
fallback is always another local model, never an online service.

What a model can do (reasoning, tools, vision, longest context) is asked to
Ollama (/api/show, model_info); the name lists below are the fallback when
Ollama cannot say.

The model lists and the reasons for them are in docs/AI.md ("Choosing the
model"), with the measurements and the sources they come from.
"""
from __future__ import annotations

import functools
import os
import re
import time
from dataclasses import dataclass

from . import resources

# Ollama names. Every profile lists its models best first; a model that is
# not installed is skipped. The image ships DEFAULT_MODEL and SMALL_MODEL;
# the others are only recommended (download on click).
# Measured on the same prompts, options and 4-core container (docs/AI.md,
# November 2026, Ollama 0.40.16):
#   qwen3:4b-instruct  3.1 GiB loaded, 15.1 tokens/s, the best Italian
#   granite4.2:3b      2.5 GiB loaded, 16.7 tokens/s, good Italian, 10/10
#                      commands; it thinks unless told not to (think: false)
#   granite4.1:8b      5.6 GiB loaded, 6.9 tokens/s, the most fluent Italian of
#                      the larger models, 10/10 commands (download on click)
# Not measured here yet (vendor figures, docs/AI.md "4.0 tiers"; to be
# confirmed by the bench before they are trusted):
#   gemma4:26b-a4b-it-qat  mixture of experts, 25.2B total / 3.8B active,
#                      16 GB file, Apache-2.0: CPU speed near a 4B model
#   qwen3.6:35b-a3b    mixture of experts, 35B total / 3B active, 24 GB file,
#                      Apache-2.0, the best tool-use scores that fit 64 GB
DEFAULT_MODEL = "qwen3:4b-instruct"
SMALL_MODEL = "granite4.2:3b"
HIGH_MODEL = "granite4.1:8b"
MODEL_32GB = "gemma4:26b-a4b-it-qat"
MODEL_64GB = "qwen3.6:35b-a3b"
# The small model of 2.5 (9/10 commands). Not in the 3.0 image any more, but
# a computer that has it keeps using it until SMALL_MODEL is downloaded
# (Settings › AI offers the download): it stays in every list, after the
# models that replace it, so ZETA never goes silent after an upgrade.
LEGACY_SMALL_MODEL = "granite4:micro-h"

# context: num_ctx sent with every request (capped by what the model
#   supports, context_size); reply: the longest reply in tokens (num_predict;
#   Settings › AI › Maximum Reply Length overrides it).
PROFILES = {
    # Intel N-series: speed matters most (4 slow cores, one memory channel);
    # short context, the faster and lighter model first
    "low-power": {"models": [SMALL_MODEL, LEGACY_SMALL_MODEL, DEFAULT_MODEL],
                  "context": 2048, "reply": 220},
    # 8 GB: room for the desktop, the browser and the voice first
    "8gb": {"models": [SMALL_MODEL, LEGACY_SMALL_MODEL, DEFAULT_MODEL],
            "context": 4096, "reply": 220},
    # 12 GB and more: the best Italian and English among the measured models;
    # a 9B dense model writes about 7 words per second on a processor, too
    # slow to be the default (granite4.1:8b stays a download for who wants it)
    "16gb": {"models": [DEFAULT_MODEL, HIGH_MODEL, SMALL_MODEL, LEGACY_SMALL_MODEL],
             "context": 8192, "reply": 400},
    # 28 GB and more: a mixture-of-experts model (few active parameters, so
    # close to a 4B model in speed) with far more knowledge
    "32gb": {"models": [MODEL_32GB, HIGH_MODEL, "ministral-3:14b", DEFAULT_MODEL,
                        SMALL_MODEL, LEGACY_SMALL_MODEL],
             "context": 16384, "reply": 800},
    # 56 GB and more: the strongest open model for tools that still leaves
    # half of the memory to the rest of the computer
    "64gb": {"models": [MODEL_64GB, MODEL_32GB, HIGH_MODEL, DEFAULT_MODEL,
                        SMALL_MODEL, LEGACY_SMALL_MODEL],
             "context": 32768, "reply": 1200},
}

# Memory limits of ollama.service (cgroup v2, percent of the RAM) and its KV
# cache, per profile tier. Written at boot by the systemd generator
# /usr/lib/systemd/system-generators/zeta-ai-tier, which repeats these values
# (tools/tests/test_ai_tiers.py checks that they agree). MemoryHigh is where
# the kernel starts reclaiming the service's memory (the model file mapped in
# memory counts too, so a model above it is reread from disk), MemoryMax where
# it is stopped; the rest stays for the desktop. Before 4.0 every computer got
# 45 % / 60 %: a 32 GB computer could not load a 24 GB model at all.
SERVICE_LIMITS = {
    "8gb": (45, 60),     # 8 GB: 3.6 / 4.8 GB; granite4.2:3b takes 2.65
    "16gb": (55, 70),    # 16 GB: 8.8 / 11.2 GB; granite4.1:8b takes about 6
    "32gb": (70, 80),    # 32 GB: 22.4 / 25.6 GB; gemma4:26b about 18.5
    "64gb": (75, 85),    # 64 GB: 48 / 54 GB; qwen3.6:35b-a3b about 26.5
}

# The same limits for ZETA CORE's engine (zeta-ai-engine, zeta-colibri),
# except on 8 GB: the engine also runs the optional vision model (4.0-4.3 GB
# with its projector), which 45 % of an 8 GB computer (about 3.5 GiB) would
# throttle into swap. It holds one model at a time, so 55 % / 65 % still
# leave the desktop a third of the RAM. The generator repeats these values.
ENGINE_LIMITS = dict(SERVICE_LIMITS, **{"8gb": (55, 65)})

# KV cache (the model's memory of the conversation). q8_0 halves it with no
# measurable loss on Qwen 3 and Granite (docs/AI.md: same speed, about 60 MB
# less at 4096 tokens), but on Gemma 4 it hurts the answers (measured by a
# third party: KL divergence 0.377 on Gemma-4-26B against 0.02-0.04 on
# Qwen3.6, localbench, April 2026). Ollama has one KV type for the whole
# service, so: f16 from 32 GB (the memory is there), and f16 on smaller
# computers as soon as a model of these families is installed.
F16_KV_FAMILIES = ("gemma",)

# Models that think aloud unless asked not to: ZETA always asks them not to
# (a reasoning trace costs seconds before the first useful word). Granite 4.2
# thinks by default (Granite 4.0 and 4.1 do not). Used together with what
# Ollama reports (model_info): a listed model is asked not to think even if
# its manifest does not declare it (granite4.2:3b ships without a template).
THINKING_FAMILIES = ("qwen3.5:", "qwen3.6:", "qwen3:", "gemma4:", "deepseek-r1", "lfm2.5",
                     "lfm3", "granite4.2:", "nemotron-3", "gpt-oss:")

# Fallback when Ollama cannot say whether a model handles tools (function
# calling): the families with the "tools" badge on ollama.com (December 2026).
TOOL_FAMILIES = ("qwen3:", "qwen3.5:", "qwen3.6:", "granite4.1:", "granite4:", "ministral-3:",
                 "gemma4:", "nemotron-3", "phi4-mini", "gpt-oss:", "llama3.1:", "llama3.2:",
                 "mistral-small")

# Memory a model really takes once loaded (GiB reported by `ollama ps`,
# context 4096, q8_0 KV cache, Ollama 0.40.16; docs/AI.md). The estimate
# from the file size (resources.LOADED_PER_FILE_GB) is kept for the others.
# The two large models are ESTIMATES (file + f16 KV cache at the tier's
# context + compute buffers), not measurements: the 1.45 rule of the small
# models would overstate them by several GB.
LOADED_GB = {
    "qwen3:4b-instruct": 3.15 * 1.074,
    "granite4.2:3b": 2.47 * 1.074,
    "granite4:micro-h": 2.29 * 1.074,
    "granite4.1:8b": 5.64 * 1.074,
    # 5.0 the optional model that sees, with its image part loaded and a
    # screenshot being read (ZETA CORE, context 4096, measured 3.98 GB loaded,
    # 4.16-4.34 GB peak; docs/AI.md "ZETA sees")
    "qwen3.5:4b": 4.3,
    MODEL_32GB: 18.5,
    MODEL_64GB: 26.5,
}

# Intel low-power processors: "Intel(R) N100", "N150", "N200", "N97", "N95"
_LOW_POWER_CPU = re.compile(r"\bIntel\b.*\b(?:N\d{2,3}|N\d{3}E?)\b", re.I)

CPUINFO = "/proc/cpuinfo"


@dataclass(frozen=True)
class Machine:
    ram_gb: float           # nominal RAM (resources.nominal_memory_gb)
    cpu: str                # model name, "" if unknown
    cores: int              # logical processors
    profile: str            # a key of PROFILES


def _cpu_name() -> str:
    try:
        with open(CPUINFO, encoding="utf-8", errors="replace") as f:
            for line in f:
                if line.lower().startswith("model name"):
                    return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return ""


def ram_tier(ram_gb: float) -> str:
    """The memory tier alone ("8gb" ... "64gb"), whatever the processor: it
    sets the limits of the Ollama service (service_limits)."""
    if ram_gb < resources.TIER_16GB:
        return "8gb"
    if ram_gb < resources.TIER_32GB:
        return "16gb"
    if ram_gb < resources.TIER_64GB:
        return "32gb"
    return "64gb"


def profile_for(ram_gb: float, cpu: str, cores: int = 0) -> str:
    """The profile of a computer. `cores` is kept for the callers of 3.5: the
    number of threads no longer decides (a mixture-of-experts model runs a
    few billion parameters per word, so 4 cores are enough on 32 GB)."""
    if _LOW_POWER_CPU.search(cpu or ""):
        return "low-power"
    if 0 < ram_gb < resources.TIER_16GB:
        return "8gb"
    if ram_gb <= 0:
        return "16gb"           # unknown memory: the 3.5 default
    return ram_tier(ram_gb)


@functools.lru_cache(maxsize=1)
def machine() -> Machine:
    ram = resources.nominal_memory_gb()
    cpu = _cpu_name()
    cores = os.cpu_count() or 1
    return Machine(ram_gb=ram, cpu=cpu, cores=cores, profile=profile_for(ram, cpu, cores))


def preferred(profile: str | None = None) -> list[str]:
    return list(PROFILES[profile or machine().profile]["models"])


def context_size(profile: str | None = None) -> int:
    return int(PROFILES[profile or machine().profile]["context"])


def reply_tokens(profile: str | None = None) -> int:
    """The longest reply of this profile, in tokens (num_predict). Before 4.0
    every computer stopped at 220, which cut e-mails and explanations short
    even where the computer could afford more."""
    return int(PROFILES[profile or machine().profile]["reply"])


def kv_cache_for(name: str) -> str:
    """The KV cache type a model needs: "f16" for the families that lose
    quality with q8_0 (F16_KV_FAMILIES), else "q8_0"."""
    base = (name or "").split("/")[-1].lower()
    return "f16" if base.startswith(F16_KV_FAMILIES) else "q8_0"


def service_limits(ram_gb: float, installed=()) -> dict:
    """What the systemd generator zeta-ai-tier writes for ollama.service on a
    computer with this much (nominal) RAM and these models installed:
    {"tier", "memory_high", "memory_max" (percent), "kv_cache", "flash_attention"}.
    The flash attention is required by a quantized KV cache; with f16 it is
    left to Ollama ("auto")."""
    tier = ram_tier(ram_gb)
    high, top = SERVICE_LIMITS[tier]
    kv = "f16" if tier in ("32gb", "64gb") else "q8_0"
    if any(kv_cache_for(n) == "f16" for n in installed):
        kv = "f16"
    return {"tier": tier, "memory_high": high, "memory_max": top, "kv_cache": kv,
            "flash_attention": kv != "f16"}


# --- what a model can do: asked to Ollama (/api/show) ------------------------
# {name: (time, info)}; a failed answer (Ollama stopped, model not installed)
# is asked again after NEGATIVE_TTL seconds, a good one is kept.
_INFO: dict = {}
NEGATIVE_TTL = 60.0


def parse_show(data: dict) -> dict:
    """The parts of Ollama's /api/show answer ZETA uses: capabilities
    ("completion", "tools", "thinking", "vision", "embedding"...), the
    longest context the model was trained for (model_info
    "<architecture>.context_length") and the family."""
    caps = data.get("capabilities") if isinstance(data, dict) else None
    info = data.get("model_info") if isinstance(data, dict) else None
    details = data.get("details") if isinstance(data, dict) else None
    context = 0
    if isinstance(info, dict):
        for key, value in info.items():
            if str(key).endswith(".context_length"):
                try:
                    context = int(value)
                except (TypeError, ValueError):
                    pass
                break
    return {"capabilities": frozenset(str(c) for c in caps) if isinstance(caps, list) else None,
            "context": max(context, 0),
            "family": str((details or {}).get("family", "")) if isinstance(details, dict) else ""}


def _show(name: str):
    from . import ollama_manager
    return ollama_manager.show(name)


def model_info(name: str, fetch=None) -> dict:
    """What `name` can do: {"thinking", "tools", "vision" (bool), "context"
    (int, 0 = unknown), "source" ("ollama" or "names")}. Asked to Ollama once
    per model; when Ollama cannot answer, the name lists above decide.
    `fetch(name)` returns the /api/show answer or None (the tests pass one)."""
    if not name:
        return {"thinking": False, "tools": False, "vision": False, "context": 0, "source": "names"}
    now = time.monotonic()
    hit = _INFO.get(name)
    if hit and (hit[1]["source"] == "ollama" or now - hit[0] < NEGATIVE_TTL) and fetch is None:
        return hit[1]
    try:
        data = (fetch or _show)(name)
    except Exception:  # noqa: BLE001 - Ollama unreachable: the name lists decide
        data = None
    parsed = parse_show(data) if isinstance(data, dict) else None
    if parsed and parsed["capabilities"] is not None:
        caps = parsed["capabilities"]
        info = {"thinking": "thinking" in caps, "tools": "tools" in caps,
                "vision": "vision" in caps, "context": parsed["context"], "source": "ollama"}
    else:
        info = {"thinking": _thinks_by_name(name), "tools": _tools_by_name(name),
                "vision": False, "context": parsed["context"] if parsed else 0, "source": "names"}
    _INFO[name] = (now, info)
    return info


def _thinks_by_name(model: str) -> bool:
    return any(model.startswith(f) for f in THINKING_FAMILIES) and "instruct" not in model


def _tools_by_name(model: str) -> bool:
    return any(model.startswith(f) for f in TOOL_FAMILIES)


def thinks(model: str, fetch=None) -> bool:
    """A model that reasons before answering unless told not to. The measured
    list answers first (no request for the models ZETA ships); any other
    model is asked to Ollama, so a new reasoning family (nemotron, mimo, a
    future qwen) is told not to think without a new release of ZETA."""
    if not model:
        return False
    # a family on the measured list: the list decides (Ollama reports a
    # "thinking" capability for some instruct variants that never reason,
    # like qwen3:4b-instruct)
    if any(model.startswith(f) for f in THINKING_FAMILIES):
        return _thinks_by_name(model)
    return bool(model_info(model, fetch)["thinking"])


def supports_tools(model: str, fetch=None) -> bool:
    """The model handles tools (function calling), as Ollama reports it."""
    return bool(model and model_info(model, fetch)["tools"])


def context_limit(model: str, fetch=None) -> int:
    """The longest context the model supports (0 = unknown): num_ctx is never
    sent above it (Ollama would fill the extra memory for nothing)."""
    return int(model_info(model, fetch)["context"]) if model else 0


def _base_name(name: str) -> str:
    """"qwen3:4b-instruct" and "qwen3:4b-instruct-2507-q4_K_M" are the same model."""
    return name.split("@")[0]


def installed_as(want: str, names) -> str:
    """The installed name of a model ("qwen3:4b-instruct" may be installed as
    "qwen3:4b-instruct-2507-q4_K_M"), or ""."""
    for have in names:
        if _base_name(have) == want or have.startswith(want + "-"):
            return have
    return ""


def loaded_gb(name: str, file_gb: float = 0.0) -> float:
    """Memory the model needs once loaded: measured when known, else
    estimated from its file (resources.model_memory_gb)."""
    for known, gb in LOADED_GB.items():
        if name and installed_as(known, [name]):
            return gb
    return resources.model_memory_gb(file_gb)


def resolve(chosen: str, installed: dict, profile: str | None = None) -> str:
    """The model that will really answer.

    The user's choice (Settings › AI) wins while it is installed. A choice
    that is not installed any more (the 2.5 small model granite4:micro-h is
    not in the 3.0 image: a home folder kept across the upgrade still names
    it) gives way to the best installed model for this computer, instead of
    an error at every question. When the list of installed models is unknown
    (Ollama not running), the choice is kept: there is nothing better to say.
    """
    chosen = "" if is_cloud(chosen or "") else (chosen or "")
    if chosen and (not installed or installed_as(chosen, list(installed)) or chosen in installed):
        return installed_as(chosen, list(installed)) or chosen
    return choose(installed or {}, profile)


def stale_choice(chosen: str, installed: dict) -> bool:
    """The user picked a model that is not installed (any more)."""
    return bool(chosen and installed and not is_cloud(chosen)
                and not installed_as(chosen, list(installed)) and chosen not in installed)


def choose(installed: dict, profile: str | None = None) -> str:
    """The model to use when the user has not picked one.

    `installed`: {name: file size in GB} as Ollama lists them. The first
    preferred model that is installed; else the smallest installed model
    whose loaded size fits the machine; else the profile's first choice
    (Ollama then says it is missing, and Settings offers to download it).
    """
    installed = {n: gb for n, gb in installed.items() if not is_cloud(n)}
    names = list(installed)
    for want in preferred(profile):
        have = installed_as(want, names)
        if have:
            return have
    room = resources.nominal_memory_gb() - resources.MARGIN_GB - 2.0   # the desktop's share
    fitting = sorted((gb, n) for n, gb in installed.items()
                     if gb > 0 and loaded_gb(n, gb) <= max(room, 1.0)
                     and not is_embedding(n))
    if fitting:
        return fitting[-1][1]                  # the largest that fits
    chat = [n for n in names if not is_embedding(n)]
    return chat[0] if chat else preferred(profile)[0]


def fallback(current: str, installed: dict) -> str:
    """A smaller installed model that fits in the free memory now, or ""."""
    size = installed.get(current, 0.0)
    smaller = sorted((gb, n) for n, gb in installed.items()
                     if n != current and 0 < gb < (size or 99) and not is_embedding(n)
                     and not is_cloud(n)
                     and resources.memory_for_model(loaded_gb(n, gb)))
    return smaller[-1][1] if smaller else ""


def reason(profile: str) -> str:
    """Why the profile's first model suits this computer (Settings › AI)."""
    from i18n import tr
    return {
        "low-power": tr("faster on low-power processors and lighter on memory, with good "
                        "answers in Italian and English"),
        "8gb": tr("good answers in Italian and English with room left for the desktop and the voice"),
        "16gb": tr("the best answers in Italian and English among the models tested"),
        "32gb": tr("a much larger model that stays fast on a processor (it uses a few billion "
                   "parameters per word): better answers and actions; about 16 GB to download"),
        "64gb": tr("the strongest open model for actions and long texts that fits this "
                   "computer, with half of the memory left free; about 24 GB to download"),
    }.get(profile, "")


def is_cloud(name: str) -> bool:
    """An Ollama "cloud" model ("gpt-oss:120b-cloud", "x:cloud"): it would run
    on ollama.com, not here. ZETA never uses one (and the service has its
    cloud features off: OLLAMA_NO_CLOUD=1)."""
    tag = name.split(":", 1)[1] if ":" in name else ""
    return tag == "cloud" or tag.endswith("-cloud") or name.endswith("-cloud")


def is_embedding(name: str) -> bool:
    return any(k in name for k in ("embed", "bge-", "minilm", "nomic-embed"))
