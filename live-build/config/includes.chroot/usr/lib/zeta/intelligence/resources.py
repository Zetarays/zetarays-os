# SPDX-License-Identifier: GPL-3.0-or-later
"""Machine resources: how much memory there really is.

The default local AI model (qwen3:4b-instruct since 2.1, a 2.5 GB file) takes
about 3.7 GB once loaded (measured with num_ctx 4096 and the q8_0 KV cache of
the ZETA RAYS Ollama service). Keeping it in memory makes replies instant,
but on a computer with little RAM that is exactly what makes everything else
crawl: the desktop starts swapping to disk and the user sees freezes and
slowdowns. This module decides, once and in one place only, how much we can
afford. The goal: the whole system runs well on 8 GB.

  RAM      at login    ZETA opened     after a reply   before loading
  < 6 GB   never       never           2 minutes       check free memory;
                                                       suggest a smaller model
  6-11 GB  never       small model     5 minutes; 10   check free memory
                       only (*)        with a small    (8 GB machines)
                                       model (*)
  12-15    never       yes             10 minutes      check free memory
  16-27    yes (**)    yes             30 minutes      check free memory
  28+ GB   yes (**)    yes             2 hours         check free memory

(*) "small": the model takes at most SMALL_SHARE of the RAM once loaded.
granite4.2:3b, the 3.0 model of 8 GB computers, takes about 2.65 GB: a third
of 8 GB. Holding it ten minutes instead of five spares a reload (seconds on
a slow disk) and the reread of the system prompt (about 300 tokens, several
seconds on an Intel N100) for the next question, and loading it when ZETA
opens hides that wait while the question is typed. The free memory is
checked first in every case. qwen3:4b-instruct (3.4 GB) is not "small" on
8 GB and keeps the 2.5 behaviour.

(**) only when the model takes at most PRELOAD_SHARE of the RAM once loaded:
qwen3:4b-instruct (3.4 GB) on 16 GB and qwen3.6:35b-a3b (about 26 GB) on
64 GB are loaded at login; gemma4:26b (about 18.5 GB) on 32 GB is not (it
would hold more than half of the memory from the first minute), it loads
when ZETA opens.

"Check free memory" = MemAvailable must hold the model plus a margin for the
rest of the system; otherwise ZETA answers with a smaller installed model
(models.fallback) or says so, instead of loading it and pushing the computer
into swap.
The Ollama service keeps at most one model loaded (OLLAMA_MAX_LOADED_MODELS=1,
set by the build hook).
"""
from __future__ import annotations

import json
import math
import os

from i18n import tr

# Read by the functions below; the tests point it to synthetic files.
MEMINFO = "/proc/meminfo"

# Thresholds in GB of nominal memory (see nominal_memory_gb).
# Loading the model at login kept gigabytes busy on every boot even if ZETA
# was never opened: we only do it where memory is truly plentiful. Elsewhere
# it loads when ZETA is opened or asked (zeta-core starts it while the user
# types) and is released after keep_alive().
PRELOAD_THRESHOLD = 16.0    # below: the model is not loaded at login
PRELOAD_SHARE = 0.45        # ... nor when it takes more than this share of the RAM
LARGE_THRESHOLD = 28.0      # from here: kept warm for two hours
COMFORTABLE_THRESHOLD = 16.0  # from here: thirty minutes
ROOMY_THRESHOLD = 12.0      # from here: ten minutes

# The tiers of models.py (nominal GB where each one starts). A 32 GB computer
# whose integrated graphics keep 4 GB reports about 28; one that keeps 8 GB
# (some AMD APUs) reports 24 and gets the 16 GB tier: its 26B model would
# leave too little for the desktop. The same values are written in the
# systemd generator /usr/lib/systemd/system-generators/zeta-ai-tier (memory
# limits of ollama.service); tools/tests/test_ai_tiers.py keeps them equal.
TIER_16GB = 12.0
TIER_32GB = 28.0
TIER_64GB = 56.0
# Below this much RAM a model like the default one (3.7 GB loaded) leaves too
# little for the desktop: it is unloaded almost right after use, and Settings
# suggests a smaller model.
LOW_RAM_THRESHOLD = 6.0
SHORT_NOW_GB = 0.6          # free memory below this: unload soon, on any machine
# A model that takes at most this share of the RAM once loaded is "small" for
# the computer: on 6-11 GB it is kept longer and loaded when ZETA opens.
SMALL_SHARE = 0.36


def smaller_model() -> str:
    """A smaller model that still answers well (shipped in the image:
    granite4.2:3b since 3.0)."""
    from .models import SMALL_MODEL
    return SMALL_MODEL


def _meminfo(field: str) -> float:
    """A /proc/meminfo field in GB (0.0 if unreadable); MEMINFO for the tests."""
    from system import meminfo_gb
    return meminfo_gb(field, MEMINFO)


def total_memory_gb() -> float:
    """Total memory as seen by the kernel, in GB (0.0 if unreadable)."""
    return _meminfo("MemTotal")


def nominal_memory_gb() -> float:
    """The machine's nominal RAM: the value compared against the thresholds.

    The kernel never sees all of the installed memory: part of it goes to the
    firmware, the integrated graphics and the kernel's own structures. An 8 GB
    computer (or virtual machine) reports about 7.7 GB, a 4 GB one about 3.8.
    Comparing that value with "8 GB", the thresholds never matched on 8 GB
    machines. Rounding up to the next integer recovers the real size.
    """
    gb = total_memory_gb()
    if gb <= 0:
        return 0.0
    return float(math.ceil(gb - 0.05))


def available_memory_gb() -> float:
    """Memory actually available now, not counting reclaimable cache."""
    return _meminfo("MemAvailable")


def small_for_machine(model_gb: float) -> bool:
    """The model (GB once loaded) is a small share of this computer's RAM."""
    gb = nominal_memory_gb()
    return gb > 0 and 0 < model_gb <= gb * SMALL_SHARE


def keep_alive(model_gb: float = 0.0) -> str:
    """How long to keep the model in memory after the last question.

    On a roomy machine it pays to keep it warm for a long time: reloading it
    costs seconds. On a small machine the opposite holds: 3.7 GB held for half
    an hour is worth less than a desktop that stays smooth. `model_gb`: what
    the model in use takes once loaded (0 = unknown, the default model's).
    """
    gb = nominal_memory_gb()
    if gb <= 0:
        return "5m"
    # Memory short right now (other apps grew while the model was loaded):
    # release it soon after this reply, whatever the size of the machine.
    free = available_memory_gb()
    if 0 < free < SHORT_NOW_GB:
        return "1m"
    if gb < LOW_RAM_THRESHOLD:
        return "2m"
    if gb < ROOMY_THRESHOLD:
        return "10m" if small_for_machine(model_gb) else "5m"
    if gb < COMFORTABLE_THRESHOLD:
        return "10m"
    if gb < LARGE_THRESHOLD:
        # 16 GB: 3.4 GB are a small share, and a reload costs seconds of disk
        # plus rereading the conversation; half an hour covers a working
        # session without holding the memory all afternoon
        return "30m"
    # 32 GB and more: the larger models take tens of seconds to load
    return "2h"


# --- speed of the local model on this computer ------------------------------
# Measured from Ollama's own timings of real questions (prompt tokens read
# per second), averaged, kept in the user's cache folder.
SPEED_FILE = os.path.expanduser("~/.cache/zeta/ai-speed.json")


# Reading a prompt on a processor is about this many times faster than
# writing the reply (llama.cpp on CPU; measured 4-5x on the test machines).
# Ollama's prompt count includes the tokens it took from its cache, so the
# reading speed it implies is inflated whenever the cache worked: the writing
# speed, always measured on real work, is the reliable figure.
READ_PER_WRITE = 4.0
# Words the user reads per token the model writes (Italian and English).
WORDS_PER_TOKEN = 0.75


def prompt_speed() -> float:
    """Prompt tokens per second this computer reads (0.0 = not measured yet)."""
    try:
        with open(SPEED_FILE) as f:
            return float(json.load(f).get("gen_tps", 0.0)) * READ_PER_WRITE
    except (OSError, ValueError, TypeError, AttributeError):
        return 0.0


def record_speed(prompt_tokens: int, prompt_seconds: float,
                 gen_tokens: int = 0, gen_seconds: float = 0.0, model: str = "") -> None:
    """Remember the writing speed of a real request (and, for reference,
    the apparent reading speed), overall and for the model that answered
    (the ZETA CORE planner estimates the other models from it). Only replies
    of some length count: short ones are dominated by overhead. The answer
    also counts for the speed review of the model choice (models.review)."""
    if gen_tokens < 16 or gen_seconds <= 0:
        return
    try:
        with open(SPEED_FILE) as f:
            data = json.load(f)
        if not isinstance(data, dict):
            data = {}
    except (OSError, ValueError):
        data = {}
    for key, rate in (("prompt_tps", prompt_tokens / prompt_seconds if prompt_seconds > 0 else 0),
                      ("gen_tps", gen_tokens / gen_seconds)):
        if rate > 0:
            old = float(data.get(key, 0) or 0)
            data[key] = round(rate if old <= 0 else old * 0.7 + rate * 0.3, 2)
    if model:
        per = data.get("models") if isinstance(data.get("models"), dict) else {}
        rate = gen_tokens / gen_seconds
        old = float(per.get(model, 0) or 0) if isinstance(per.get(model, 0), (int, float)) else 0.0
        per[model] = round(rate if old <= 0 else old * 0.7 + rate * 0.3, 2)
        # a bounded list: the most recent models only
        data["models"] = dict(list(per.items())[-12:])
        from .models import review
        data["review"] = review(data.get("review"), model, per[model])
    try:
        os.makedirs(os.path.dirname(SPEED_FILE), exist_ok=True)
        from system import atomic_file
        with atomic_file(SPEED_FILE) as f:
            json.dump(data, f)
    except OSError:
        pass


def model_speeds() -> dict:
    """{model: writing speed in tokens per second} measured on this computer."""
    try:
        with open(SPEED_FILE) as f:
            per = json.load(f).get("models")
    except (OSError, ValueError, AttributeError):
        return {}
    if not isinstance(per, dict):
        return {}
    return {str(k): float(v) for k, v in per.items() if isinstance(v, (int, float)) and v > 0}


def speed_review() -> dict:
    """The speed review of the model choice kept with the speeds
    (models.review), {} before the first measured answer."""
    try:
        with open(SPEED_FILE) as f:
            state = json.load(f).get("review")
    except (OSError, ValueError, AttributeError):
        return {}
    return state if isinstance(state, dict) else {}


def preload_allowed(model_gb: float = 0.0) -> bool:
    """Whether it is worth loading the model into memory right at login.
    `model_gb`: what the model takes once loaded (0 = unknown: decided by
    the RAM alone, as before 4.0)."""
    gb = nominal_memory_gb()
    if gb < PRELOAD_THRESHOLD:
        return False
    return model_gb <= 0 or model_gb <= gb * PRELOAD_SHARE


def preload_on_open(model_gb: float = 0.0) -> bool:
    """Whether to load the model when ZETA's window opens (zeta-core): from
    12 GB, and on 6-11 GB when the model is small for the computer. The
    free memory is checked by the preload itself (OllamaProvider.preload)."""
    gb = nominal_memory_gb()
    if gb >= ROOMY_THRESHOLD:
        return True
    return gb >= LOW_RAM_THRESHOLD and small_for_machine(model_gb)


# How much the default local model takes once loaded, plus the margin the rest
# of the system must be able to keep. Below this threshold loading it doesn't
# just slow things down: it sends the computer into swap and freezes it.
# Measured with Ollama 0.40 (num_ctx 4096, q8_0 KV cache): qwen3:4b-instruct,
# a 2.5 GB file, takes about 3.7 GB loaded, about 1.45 times the file size.
MODEL_GB = 3.7
MARGIN_GB = 0.7
LOADED_PER_FILE_GB = 1.45


def model_memory_gb(file_gb: float = 0.0) -> float:
    """Memory a model needs once loaded, from the size of its file (the
    default model's figure when the size is unknown)."""
    return file_gb * LOADED_PER_FILE_GB if file_gb > 0 else MODEL_GB


def low_ram_advice(model_gb: float = 0.0) -> str:
    """A suggestion for computers with little RAM, or "" when there is room."""
    gb = nominal_memory_gb()
    if gb <= 0 or gb >= LOW_RAM_THRESHOLD or (model_gb or MODEL_GB) < 2.5:
        return ""
    return tr("This computer has {gb} GB of RAM: the local model would leave little for "
              "everything else. Choose a smaller model (for example {model}) in "
              "Settings › AI.").format(gb="%.0f" % gb, model=smaller_model())


def memory_for_model(model_gb: float = 0.0) -> bool:
    """True if there is room to load the model without freezing the computer.

    MemAvailable must hold the model and still leave a margin: below that,
    loading means swapping (or, on the live system without swap, the hang
    the user perceives as "it froze"). Better to tell them.
    """
    available = available_memory_gb()
    if available <= 0:
        return True          # can't measure it: don't forbid anything
    return available >= (model_gb or MODEL_GB) + MARGIN_GB


def memory_reason(model_gb: float = 0.0) -> str:
    """Explanation shown to the user when there isn't enough memory."""
    text = tr("There isn't enough free memory for the local model "
              "(it needs about {needed} GB, {free} GB free). Close some "
              "apps and try again.").format(needed="%.1f" % ((model_gb or MODEL_GB) + MARGIN_GB),
                                            free="%.1f" % available_memory_gb())
    advice = low_ram_advice(model_gb)
    if not advice and (model_gb or MODEL_GB) >= 2.5:
        advice = tr("Or choose a smaller model in Settings › AI (for example {model}).").format(
            model=smaller_model())
    return text + (" " + advice if advice else "")


def plan(model_gb: float = 0.0) -> dict:
    """The whole decision for this machine, now (Settings and the tests)."""
    need = model_gb or MODEL_GB
    return {"nominal_gb": nominal_memory_gb(), "available_gb": available_memory_gb(),
            "preload_at_login": preload_allowed(model_gb),
            "preload_on_open": preload_on_open(model_gb),
            "keep_alive": keep_alive(model_gb),
            "can_load": memory_for_model(need), "advice": low_ram_advice(need)}
