#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for the 6.0 model choice (usr/lib/zeta/intelligence/models.py,
resources.py): the graphics card's tier, the speed review after five real
answers, and what Settings › AI › Recommended for this computer says.

No Ollama, no graphics card, no network: the memory, the processor, the
speed file and system/gpu.py are fakes.

    python3 tools/tests/test_model_choice.py
"""
import os
import sys
import tempfile
import types

# never the real home: the speed file lives in the user's cache folder
os.environ["HOME"] = tempfile.mkdtemp(prefix="zeta-model-choice-home-")
os.environ["LANGUAGE"] = "en"

HERE = os.path.dirname(os.path.abspath(__file__))
CHROOT = os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot")
sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))

import system  # noqa: E402
from intelligence import models, resources  # noqa: E402

passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
        print("OK", name)
    else:
        failed += 1
        print("FAIL", name, detail)


TMP = tempfile.mkdtemp(prefix="zeta-model-choice-")
resources.MEMINFO = os.path.join(TMP, "meminfo")
models.CPUINFO = os.path.join(TMP, "cpuinfo")
resources.SPEED_FILE = os.path.join(TMP, "ai-speed.json")
REAL_GPU = sys.modules.get("system.gpu")


def computer(ram_gb, cpu="AMD Ryzen 5 5600U", card=None):
    """A fake computer: RAM, processor, the graphics card's tier (None = no
    gpu.py, "raise" = a gpu.py that fails), and an empty speed file."""
    with open(resources.MEMINFO, "w") as f:
        f.write("MemTotal: %d kB\nMemAvailable: %d kB\n" % (ram_gb * 1024 * 1024 - 300000,
                                                           ram_gb * 512 * 1024))
    with open(models.CPUINFO, "w") as f:
        f.write("model name\t: %s\n" % cpu)
    if card is None:
        sys.modules["system.gpu"] = None          # "from system import gpu" fails
        if hasattr(system, "gpu"):
            delattr(system, "gpu")
    else:
        fake = types.ModuleType("system.gpu")

        def vram_tier():
            if card == "raise":
                raise OSError("no sysfs")
            return card
        fake.vram_tier = vram_tier
        sys.modules["system.gpu"] = system.gpu = fake
    models.machine.cache_clear()
    models.card_tier.cache_clear()
    if os.path.exists(resources.SPEED_FILE):
        os.remove(resources.SPEED_FILE)


def answers(model, tok_s, n):
    """n real answers of `model` at `tok_s` tokens per second."""
    for _ in range(n):
        resources.record_speed(300, 1.0, int(tok_s * 10), 10.0, model=model)


INSTALLED = {"qwen3:4b-instruct": 2.5, "granite4.2:3b": 2.2}

# --- the graphics card's tier ------------------------------------------------
computer(16)
check("no gpu.py: no card tier", models.card_tier() == "")
check("no gpu.py: the RAM decides", models.hardware_tier() == "16gb")
for card, want in (("32gb", "32gb"), ("64gb", "64gb"), ("8gb", "16gb"), ("", "16gb"),
                   ("bogus", "16gb"), ("raise", "16gb")):
    computer(16, card=card)
    check("16 GB with card tier %r -> %s" % (card, want), models.hardware_tier() == want,
          models.hardware_tier())
computer(16, card=None)
sys.modules.pop("system.gpu", None)
if REAL_GPU is not None:
    sys.modules["system.gpu"] = system.gpu = REAL_GPU
models.card_tier.cache_clear()
check("the real gpu.py (if present) gives a known tier or nothing",
      models.card_tier() in ("",) + models.TIER_ORDER, models.card_tier())

computer(16, card="32gb")
check("card: Gemma 4 recommended", models.preferred()[0] == models.MODEL_32GB)
check("card: the context still follows the RAM", models.context_size() == 8192)
rec = models.recommendation()
check("card: the reason names the graphics card", "graphics card" in rec["why"], rec["why"])

# --- the lighter tier ----------------------------------------------------------
for tier, want in (("64gb", "32gb"), ("32gb", "16gb"), ("16gb", "8gb"), ("8gb", "8gb"),
                   ("low-power", "low-power")):
    check("one tier below %s is %s" % (tier, want), models._lighter(tier) == want,
          models._lighter(tier))

# --- the speed review: no change before five answers ----------------------------
computer(16)
answers("qwen3:4b-instruct", 5.0, 4)          # 3.8 words per second
check("4 slow answers: not yet reviewed", "tier" not in resources.speed_review(),
      resources.speed_review())
check("4 slow answers: Qwen still chosen", models.choose(INSTALLED) == "qwen3:4b-instruct")
answers("qwen3:4b-instruct", 5.0, 1)
state = resources.speed_review()
check("5th slow answer: one tier down", state.get("tier") == "8gb", state)
check("the review keeps the measured words", state.get("words_s") == 3.8, state)
check("slow: the lighter model is chosen", models.choose(INSTALLED) == "granite4.2:3b")
check("slow: the lighter model is recommended", models.preferred()[0] == "granite4.2:3b")
check("slow: the context still follows the RAM", models.context_size() == 8192)
rec = models.recommendation()
check("slow: the reason gives the speed",
      rec["why"].startswith("qwen3:4b-instruct wrote only 3.8 words per second"), rec["why"])
check("slow: granite not measured yet", rec["measured"] == "", rec["measured"])
check("the user's pick still wins",
      models.resolve("qwen3:4b-instruct", INSTALLED) == "qwen3:4b-instruct")

# decided once: more answers, faster or slower, change nothing
answers("granite4.2:3b", 4.0, 6)
answers("qwen3:4b-instruct", 40.0, 6)
check("reviewed once only", resources.speed_review().get("tier") == "8gb", resources.speed_review())
rec = models.recommendation()
check("measured speed of the recommended model",
      rec["measured"] == "Measured here: 3.0 words per second", rec["measured"])

# --- a fast computer keeps the tier ----------------------------------------------
computer(16)
answers("qwen3:4b-instruct-2507-q4_K_M", 15.0, 5)     # an installed name with a suffix
state = resources.speed_review()
check("fast: reviewed, same tier", state.get("tier") == "16gb", state)
check("fast: Qwen stays", models.choose(INSTALLED) == "qwen3:4b-instruct")
rec = models.recommendation()
check("fast: the usual reason", rec["why"] == models.reason("16gb"), rec["why"])
check("fast: measured 11 words per second",
      rec["measured"] == "Measured here: 11 words per second", rec["measured"])

# --- what does not count -----------------------------------------------------------
computer(16)
answers("granite4.2:3b", 5.0, 8)             # not the 16 GB tier's first model
check("another model's answers do not count", resources.speed_review().get("answers") == 0,
      resources.speed_review())
for _ in range(8):                           # short replies are not measured at all
    resources.record_speed(300, 1.0, 10, 2.0, model="qwen3:4b-instruct")
check("short replies do not count", resources.speed_review().get("answers") == 0)
resources.record_speed(300, 1.0, 50, 10.0)   # no model named
check("an answer without a model does not count", resources.speed_review().get("answers") == 0)

# the 8 GB model is the lightest: a slow review keeps it
computer(8)
answers("granite4.2:3b", 4.0, 5)
check("8 GB slow: nothing lighter", resources.speed_review().get("tier") == "8gb")
check("8 GB slow: granite stays", models.choose(INSTALLED) == "granite4.2:3b")

# --- new hardware starts a new review ----------------------------------------------
computer(16)
answers("qwen3:4b-instruct", 5.0, 5)
check("before the card: slow, one tier down", models.model_tier() == "8gb")
models.card_tier.cache_clear()
system.gpu = sys.modules["system.gpu"] = types.SimpleNamespace(vram_tier=lambda: "32gb")
check("card switched on: the old review is ignored", models.model_tier() == "32gb")
answers(models.MODEL_32GB, 30.0, 1)
state = resources.speed_review()
check("card switched on: a new review starts", state.get("answers") == 1 and "tier" not in state,
      state)

# --- a damaged speed file ------------------------------------------------------------
computer(16)
with open(resources.SPEED_FILE, "w") as f:
    f.write('{"review": {"hardware": ["16gb", ""], "answers": "x", "tier": "huge"}}')
check("damaged review: the hardware tier", models.model_tier() == "16gb")
with open(resources.SPEED_FILE, "w") as f:
    f.write('{"review": {"hardware": ["16gb", ""], "answers": "x"}}')
answers("qwen3:4b-instruct", 5.0, 1)
check("damaged count: counting starts again", resources.speed_review().get("answers") == 1,
      resources.speed_review())
with open(resources.SPEED_FILE, "w") as f:
    f.write("not json")
check("unreadable speed file: no review", resources.speed_review() == {})
check("unreadable speed file: the hardware tier", models.model_tier() == "16gb")

# --- the four levels (Base, Medium, High, Top) -----------------------------------
for ram, card, level, name in ((8, "", "base", "Base"), (16, "", "medium", "Medium"),
                               (32, "", "high", "High"), (64, "", "top", "Top"),
                               (16, "32gb", "high", "High")):
    computer(ram, card=card) if card else computer(ram)
    rec = models.recommendation()
    check("%d GB%s: level %s" % (ram, " + card " + card if card else "", level),
          (rec["level"], rec["level_name"]) == (level, name), (rec["level"], rec["level_name"]))
check("every tier has a level", all(models.level_name(t) for t in models.TIER_ORDER))

print("%d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
