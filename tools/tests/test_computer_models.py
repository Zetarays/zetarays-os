#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""«ZETA uses the computer» (6.0): the models part and the settings.

  - the pinned models that see (usr/share/zeta/ai-models/qwen3.5): valid, with
    their image part, the sizes read from the Ollama registry; the chat
    models of the lite image's first start are unchanged by them;
  - vision.computer_model: the chat model when it sees, the tier's list,
    another model that sees and fits, else the chat model without sight;
  - vision.computer_download: the download per tier, on the card, nothing
    when the model in use is as good;
  - the memory figures of the new models fit the engine's limits per tier;
  - system/computer_settings.py: defaults, broken files, Drive only after
    its explanation, the apps ZETA never touches, the recent sessions read
    from actions.log without any argument (never the typed text);
  - the words that let the model chooser pick a session (agent.json);
  - the texts of Settings › AI › ZETA uses the computer;
  - docs/AI.md has the section, with freefall's credit.

No Ollama, no network: the model store is faked in a temporary folder.

    python3 tools/tests/test_computer_models.py
"""
import hashlib
import json
import os
import re
import sys
import tempfile

TMP = os.path.realpath(tempfile.mkdtemp(prefix="zeta-computer-models-test-"))
os.environ["HOME"] = TMP                       # nothing of the user's is read or written
os.environ["XDG_CONFIG_HOME"] = os.path.join(TMP, ".config")
os.environ["LANGUAGE"] = "en"
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..", "..")
CHROOT = os.path.join(ROOT, "live-build", "config", "includes.chroot")
sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))
os.environ.setdefault("ZETA_I18N_DATA", os.path.join(CHROOT, "usr", "share", "zeta", "i18n-data"))

from i18n_data import load  # noqa: E402
from intelligence import brain, model_store as S, models, resources, vision as V  # noqa: E402
from intelligence.agent import state as AS  # noqa: E402
from system import computer_settings as CS  # noqa: E402
from ui import computer_use_group as G  # noqa: E402

passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
        print("OK  ", name)
    else:
        failed += 1
        print("FAIL", name, detail)


# ================================================================== the pins
# Read from https://registry.ollama.ai/v2/library/qwen3.5/manifests/<tag> on
# 18 December 2026 (bytes of all the layers and the config).
REGISTRY_BYTES = {"qwen3.5:4b": 3_324_173_934, "qwen3.5:9b": 6_550_825_550,
                  "qwen3.5:27b": 17_478_556_591, "qwen3.5:35b-a3b": 22_069_592_181}
PINNED = S.pinned()
for tier, ranked in V.COMPUTER_MODELS.items():
    check("%s: every model of the tier sees (no duplicates)" % tier, len(set(ranked)) == len(ranked), ranked)
downloads = set(V.COMPUTER_DOWNLOAD.values()) | set(V.CARD_DOWNLOAD.values())
check("every recommended download is pinned", downloads <= set(PINNED), sorted(downloads - set(PINNED)))
for model in sorted(downloads):
    pin = S.load_pin(model)
    kinds = [layer["mediaType"].rsplit(".", 1)[-1] for layer in pin["layers"]]
    check("pin %s: one model file and one image part" % model,
          kinds.count("model") == 1 and kinds.count("projector") == 1, kinds)
    check("pin %s: size as in the registry (%.2f GB)" % (model, S.total_size(pin) / 1e9),
          S.total_size(pin) == REGISTRY_BYTES[model], S.total_size(pin))
    check("pin %s: no path of the computer it came from" % model, "from" not in open(S.pin_path(model)).read())
check("the size shown for «Let ZETA see» matches its pin",
      round(S.total_size(S.load_pin(V.VISION_MODEL)) / 1e9, 1) == V.DOWNLOAD_GB)
check("the chat models of the tiers are not pinned (the lite first start downloads only the small one)",
      not {models.MODEL_32GB, models.MODEL_64GB} & set(PINNED))
real_tier = models.model_tier
for tier in models.PROFILES:
    models.model_tier = lambda t=tier: t
    check("lite first start on %s still downloads a small chat model" % tier,
          brain.target() in ("qwen3:4b-instruct", "granite4.2:3b"), brain.target())
models.model_tier = real_tier


# ================================================================== the model of a session
MD = os.path.join(TMP, "models")


def install(name, projector=True, gb=0.0):
    repo, tag = name.split(":")
    blobs = os.path.join(MD, "blobs")
    os.makedirs(blobs, exist_ok=True)
    layers = []
    for kind in ("model", "projector") if projector else ("model",):
        data = ("GGUF %s %s" % (kind, name)).encode()
        digest = hashlib.sha256(data).hexdigest()
        with open(os.path.join(blobs, "sha256-" + digest), "wb") as f:
            f.write(data)
        size = int(gb * 1e9) if kind == "model" and gb else len(data)
        layers.append({"mediaType": "application/vnd.ollama.image." + kind, "digest": "sha256:" + digest,
                       "size": size})
    folder = os.path.join(MD, "manifests", "registry.ollama.ai", "library", repo)
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, tag), "w") as f:
        json.dump({"layers": layers}, f)


def store():
    from intelligence import engines
    return engines.installed_on_disk(MD)


def pick(tier, chosen=""):
    return V.computer_model(tier, store(), chosen, MD)


models.machine = lambda: models.Machine(ram_gb=16.0, cpu="", cores=8, profile="16gb")
install("granite4.2:3b", projector=False, gb=2.2)
check("no model sees: the chat model, without sight", pick("8gb") == ("granite4.2:3b", False), pick("8gb"))
install("qwen3.5:4b", gb=2.6)
check("8 GB: qwen3.5:4b", pick("8gb") == ("qwen3.5:4b", True), pick("8gb"))
check("Intel N-series: qwen3.5:4b", pick("low-power") == ("qwen3.5:4b", True))
check("16 GB without the 9B: the 4B", pick("16gb") == ("qwen3.5:4b", True))
install("qwen3.5:9b", gb=5.6)
check("16 GB: the 9B first", pick("16gb") == ("qwen3.5:9b", True), pick("16gb"))
check("8 GB keeps the 4B even with the 9B there", pick("8gb") == ("qwen3.5:4b", True))
install("gemma4:26b-a4b-it-qat", gb=14.4)
check("32 GB: its chat model sees, one model in memory", pick("32gb") == ("gemma4:26b-a4b-it-qat", True),
      pick("32gb"))
check("the model the user picked sees: it is the one", pick("16gb", "gemma4:26b-a4b-it-qat")
      == ("gemma4:26b-a4b-it-qat", True))
check("the model the user picked does not see: the tier's list", pick("16gb", "granite4.2:3b")
      == ("qwen3.5:9b", True))
install("qwen3.6:35b-a3b", gb=21.7)
check("64 GB: qwen3.6:35b-a3b, the chat model that sees", pick("64gb") == ("qwen3.6:35b-a3b", True),
      pick("64gb"))
check("an unknown tier: the tier of the models", V.computer_model("?", store(), "", MD)[1] is True)

# another model that sees, downloaded by the user: the largest that fits
MD2 = MD
MD = os.path.join(TMP, "models2")
install("granite4.2:3b", projector=False, gb=2.2)
install("gemma3:4b", gb=3.3)
install("bigvision:90b", gb=60.0)
check("another model that sees and fits", pick("16gb") == ("gemma3:4b", True), pick("16gb"))
models.machine = lambda: models.Machine(ram_gb=128.0, cpu="", cores=8, profile="64gb")
check("on a larger computer the larger one", pick("16gb") == ("bigvision:90b", True), pick("16gb"))
models.machine = lambda: models.Machine(ram_gb=16.0, cpu="", cores=8, profile="16gb")
check("a model with an image part but no model file is not used",
      V.computer_model("8gb", {"ghost:1b": 1.0, "granite4.2:3b": 2.2}, "", MD)[1] is False)
MD = MD2


# ================================================================== the download Settings offers
def offer(tier, current="", card=False):
    return V.computer_download(current, tier, card)


check("8 GB: nothing sees, offer the 4B", offer("8gb") == "qwen3.5:4b")
check("8 GB: the 4B is there, nothing to offer", offer("8gb", "qwen3.5:4b") == "")
check("16 GB: the 4B is there, offer the 9B", offer("16gb", "qwen3.5:4b") == "qwen3.5:9b")
check("16 GB: the 9B is there", offer("16gb", "qwen3.5:9b-q4_K_M") == "")
check("32 GB on a processor: the 9B (a dense 27B is too slow there)", offer("32gb") == "qwen3.5:9b")
check("32 GB on the card: the 27B", offer("32gb", card=True) == "qwen3.5:27b")
check("32 GB on the card with the 9B: still the 27B", offer("32gb", "qwen3.5:9b", card=True) == "qwen3.5:27b")
check("32 GB with its chat model that sees: nothing", offer("32gb", "gemma4:26b-a4b-it-qat") == "")
check("64 GB: the mixture of experts with GUI scores", offer("64gb") == "qwen3.5:35b-a3b")
check("64 GB with qwen3.6: nothing", offer("64gb", "qwen3.6:35b-a3b") == "")
check("64 GB with the 27B: the faster 35B-A3B", offer("64gb", "qwen3.5:27b") == "qwen3.5:35b-a3b")
for tier in V.COMPUTER_MODELS:
    for card in (False, True):
        want = offer(tier, card=card)
        check("%s%s: the offer is one of the tier's models" % (tier, " (card)" if card else ""),
              want in V.COMPUTER_MODELS[tier], want)

# memory: every offer fits the engine's limit on the smallest computer of its tier
SMALLEST = {"low-power": 8.0, "8gb": 8.0, "16gb": resources.TIER_16GB, "32gb": resources.TIER_32GB,
            "64gb": resources.TIER_64GB}
for tier, ram in SMALLEST.items():
    for card in (False, True):
        want = offer(tier, card=card)
        limit = ram * models.ENGINE_LIMITS[models.ram_tier(ram)][1] / 100
        check("%s: %s (%.1f GB loaded) fits the engine's %.1f GB" % (tier, want, models.loaded_gb(want), limit),
              models.loaded_gb(want) <= limit)
for name in ("qwen3.5:9b", "qwen3.5:27b", "qwen3.5:35b-a3b"):
    check("%s: loaded estimate above its files" % name,
          models.loaded_gb(name) > S.total_size(S.load_pin(name)) / 1e9)
check("thinking off for every model of the sessions",
      all(models.thinks(n) for ranked in V.COMPUTER_MODELS.values() for n in ranked))


# ================================================================== the settings
PATH = os.path.join(TMP, "computer.json")
check("no file: the defaults", CS.load(PATH) == CS.DEFAULTS)
check("defaults: on, Background, no confirmation of every step, no app",
      CS.DEFAULTS["enabled"] and CS.DEFAULTS["mode"] == "background" and not CS.DEFAULTS["ask_every_action"])
with open(PATH, "w") as f:
    f.write("{broken")
check("a broken file: the defaults", CS.load(PATH) == CS.DEFAULTS)
with open(PATH, "w") as f:
    json.dump({"enabled": "yes", "mode": "fly", "never_apps": "firefox", "old_key": 1}, f)
check("wrong values: the defaults, unknown keys dropped", CS.load(PATH) == CS.DEFAULTS, CS.load(PATH))
with open(PATH, "w") as f:
    json.dump({"mode": "drive"}, f)
check("Drive without its explanation: Background", CS.load(PATH)["mode"] == "background")
saved = CS.save({"mode": "drive", "drive_explained": True}, PATH)
check("Drive after the explanation", saved["mode"] == "drive" and CS.load(PATH)["mode"] == "drive")
saved = CS.save({"enabled": False}, PATH)
check("a change keeps the others", saved["mode"] == "drive" and saved["enabled"] is False)
saved = CS.save({"never_apps": [" Firefox ", "firefox", "", 3, "org.gnome.Nautilus", "x" * 200]}, PATH)
check("never_apps: trimmed, no duplicates, no empty, strings only, capped",
      saved["never_apps"] == ["Firefox", "org.gnome.Nautilus", "x" * CS.MAX_APP_NAME], saved["never_apps"])
check("never_apps: at most %d" % CS.MAX_APPS,
      len(CS.clean({"never_apps": ["app%d" % i for i in range(99)]})["never_apps"]) == CS.MAX_APPS)
check("settings: countdown seconds default 5, kept in 0..30, wrong types ignored",
      CS.clean({})["countdown_seconds"] == 5 and CS.clean({"countdown_seconds": 99})["countdown_seconds"] == 30
      and CS.clean({"countdown_seconds": -3})["countdown_seconds"] == 0
      and CS.clean({"countdown_seconds": True})["countdown_seconds"] == 5
      and CS.clean({"countdown_seconds": "7"})["countdown_seconds"] == 5)
check("the file is private to the user's folder and valid JSON",
      json.load(open(PATH))["never_apps"][0] == "Firefox")


def line(t, action, ok=True, origin="computer", **args):
    return json.dumps({"t": t, "action": action, "args": args, "ok": ok, "outcome": "x", "origin": origin})


LOG = [
    line("2026-12-18T09:00:00", "computer_step", verb="type", app="Firefox", target="my secret"),
    line("2026-12-18T09:00:05", "computer_step", verb="press", app="Firefox", target="hunter2"),
    "{broken",
    line("2026-12-18T09:00:07", "open_application", origin="user", app="Terminal"),
    line("2026-12-18T09:00:08", "computer_step", verb="press", app="Settings"),
    line("2026-12-18T09:00:09", "computer_session", ok=False, mode="background", steps=3),
    line("2026-12-18T10:00:00", "computer_step", verb="key", app="Files"),
    line("2026-12-18T10:00:02", "computer_session", ok=True, mode="drive", steps=1),
    line("2026-12-18T11:00:00", "computer_session", ok=True, mode="guide", steps=0),
    line("2026-12-18T12:00:00", "computer_step", verb="press", app="Files"),
]
found = CS.recent_sessions(LOG)
check("sessions: newest first, the last one cut off", [(s["steps"], s["ok"]) for s in found]
      == [(1, False), (0, True), (1, True), (3, False)], found)
check("sessions: the apps it worked in, once each", found[-1]["apps"] == ["Firefox", "Settings"], found[-1])
check("sessions: only the computer's lines", "Terminal" not in json.dumps(found))
check("sessions: never a target or typed text", "secret" not in json.dumps(found)
      and "hunter2" not in json.dumps(found))
check("sessions: the time of the first step", found[-1]["t"] == "2026-12-18 09:00")
check("sessions: a limit", len(CS.recent_sessions(LOG, 2)) == 2)
check("sessions: a bogus step count is not trusted",
      CS.recent_sessions([line("2026-12-18T09:00:00", "computer_step", app="A"),
                          line("2026-12-18T09:00:01", "computer_session", steps="9")])[0]["steps"] == 1)
check("sessions: no log", CS.read_sessions(os.path.join(TMP, "none.log")) == [])
with open(os.path.join(TMP, "actions.log"), "w") as f:
    f.write("\n".join(LOG) + "\n")
check("sessions: read from the file", CS.read_sessions(os.path.join(TMP, "actions.log")) == found)


# ================================================================== the words
# The patterns that start and stop a session are W4-A's (i18n-data/computer.json,
# agent/cap_computer.understand); these are the words that let the model
# chooser pick «use_computer» at all (i18n-data/agent.json).
WORDS = json.load(open(os.path.join(HERE, "data", "computer_models.json"), encoding="utf-8"))
AGENT = load("agent")["words"]["use_computer"]
for text in WORDS["plausible"]:
    check("the model may pick the session for %r" % text, re.search(r"\b(?:%s)" % AGENT, AS.norm(text)))
for text in WORDS["not_plausible"]:
    check("the model may not pick the session for %r" % text, not re.search(r"\b(?:%s)" % AGENT, AS.norm(text)))


# ================================================================== Settings texts
for mode in CS.MODES:
    check("mode %s: title and subtitle" % mode, G.mode_title(mode) and G.mode_subtitle(mode).endswith("."))
check("Drive is explained with the way to stop it", "Esc twice" in G.drive_explanation())
check("the model row: sees", "sees the screen" in G.model_subtitle("qwen3.5:9b", True))
check("the model row: without sight", "without looking" in G.model_subtitle("granite4.2:3b", False))
check("the model row: nothing installed", G.model_subtitle("", False) == "No model installed yet.")
check("the download shows its size", "6.6 GB" in G.download_subtitle("qwen3.5:9b", G.download_gb("qwen3.5:9b")),
      G.download_subtitle("qwen3.5:9b", G.download_gb("qwen3.5:9b")))
check("no size for a model without a pin", G.download_gb("gemma4:26b-a4b-it-qat") == 0.0)
check("a session line, plural, with its apps",
      G.session_line({"t": "2026-12-18 09:00", "steps": 3, "ok": True, "apps": ["Firefox", "Files"]})
      == "✓ 2026-12-18 09:00: 3 steps · Firefox, Files")
check("a session line, singular, no app", G.session_line({"t": "x", "steps": 1}) == "✗ x: 1 step")


# ================================================================== docs
doc = open(os.path.join(ROOT, "docs", "AI.md"), encoding="utf-8").read()
part = doc.split("## ZETA uses the computer", 1)[-1].split("\n## ", 1)[0]
check("docs/AI.md: the section", "## ZETA uses the computer" in doc)
check("docs: freefall credited with its license", "freefall" in part and "MIT" in part)
check("docs: every model of the sessions named", all(m in part for r in V.COMPUTER_MODELS.values() for m in r))
check("docs: no em dash", "—" not in part)

print("\n%d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
