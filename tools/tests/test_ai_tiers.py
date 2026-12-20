#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for the 4.0 AI tiers (usr/lib/zeta/intelligence: models.py,
resources.py, ollama_manager.py, registry.py, agent/agent.py) and for the
systemd generator usr/lib/systemd/system-generators/zeta-ai-tier, which must
write the same memory limits and KV cache type as models.service_limits.

No Ollama, no network, no systemd: every outside answer is a fake.

    python3 tools/tests/test_ai_tiers.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

# never the real home: the agent below writes ZETA's journal
os.environ["HOME"] = tempfile.mkdtemp(prefix="zeta-ai-tiers-home-")
for _v in ("XDG_DATA_HOME", "XDG_CONFIG_HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME"):
    os.environ.pop(_v, None)

HERE = os.path.dirname(os.path.abspath(__file__))
CHROOT = os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot")
sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))
GENERATOR = os.path.join(CHROOT, "usr", "lib", "systemd", "system-generators", "zeta-ai-tier")
HOOK = os.path.join(HERE, "..", "..", "live-build", "config", "hooks", "normal",
                    "0300-zeta-ollama.hook.chroot")

from intelligence import models, resources  # noqa: E402
from intelligence import ollama_manager as og  # noqa: E402

passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
    else:
        failed += 1
        print("FAIL", name, detail)


TMP = tempfile.mkdtemp(prefix="zeta-ai-tiers-")
MEMINFO = os.path.join(TMP, "meminfo")


def meminfo(total_kb, avail_kb=None):
    with open(MEMINFO, "w") as f:
        f.write("MemTotal: %d kB\nMemFree: 100000 kB\nMemAvailable: %d kB\n"
                % (total_kb, avail_kb if avail_kb is not None else total_kb // 2))


resources.MEMINFO = MEMINFO

# --- profiles -----------------------------------------------------------------
for ram, cpu, want in ((8, "Intel(R) Core(TM) i5-8250U", "8gb"), (16, "Intel(R) N100", "low-power"),
                       (32, "Intel(R) N150", "low-power"), (12, "AMD Ryzen 5", "16gb"),
                       (16, "AMD Ryzen 5", "16gb"), (24, "AMD Ryzen 7", "16gb"),
                       (28, "Apple M2", "32gb"), (32, "Apple M2", "32gb"), (48, "x", "32gb"),
                       (56, "x", "64gb"), (64, "x", "64gb"), (128, "x", "64gb"), (0, "", "16gb")):
    got = models.profile_for(ram, cpu, 4)
    check("profile %s/%d" % (cpu, ram), got == want, got)

# a 32 GB computer with 4 cores is no longer "16gb" (3.5 asked for 8 threads)
check("32 GB with 4 cores", models.profile_for(32, "AMD Ryzen 5 3400G", 4) == "32gb")

for profile in models.PROFILES:
    prefs = models.preferred(profile)
    check("profile %s keeps the bundled models" % profile,
          models.DEFAULT_MODEL in prefs and models.SMALL_MODEL in prefs
          and models.LEGACY_SMALL_MODEL in prefs)
    check("profile %s reply" % profile, models.reply_tokens(profile) >= 220)
check("8 GB and low-power keep granite4.2:3b first",
      models.preferred("8gb")[0] == models.preferred("low-power")[0] == "granite4.2:3b")
check("16 GB keeps qwen3:4b-instruct first", models.preferred("16gb")[0] == "qwen3:4b-instruct")
check("32 GB recommends the Gemma 4 MoE", models.preferred("32gb")[0] == "gemma4:26b-a4b-it-qat")
check("64 GB recommends Qwen3.6 MoE", models.preferred("64gb")[0] == "qwen3.6:35b-a3b")
check("contexts", [models.context_size(p) for p in ("low-power", "8gb", "16gb", "32gb", "64gb")]
      == [2048, 4096, 8192, 16384, 32768])
check("reply caps", [models.reply_tokens(p) for p in ("low-power", "8gb", "16gb", "32gb", "64gb")]
      == [220, 220, 400, 800, 1200])

# nothing downloaded yet on 32 GB: the bundled model answers
check("32 GB before the download", models.choose({"qwen3:4b-instruct": 2.5, "granite4.2:3b": 2.2},
                                                 "32gb") == "qwen3:4b-instruct")
check("32 GB after the download",
      models.choose({"qwen3:4b-instruct": 2.5, "gemma4:26b-a4b-it-qat": 16.0}, "32gb")
      == "gemma4:26b-a4b-it-qat")
check("large models are estimated, not x1.45",
      18 <= models.loaded_gb("gemma4:26b-a4b-it-qat", 16.0) < 16.0 * resources.LOADED_PER_FILE_GB)

# --- KV cache and service limits ---------------------------------------------
check("kv gemma", models.kv_cache_for("gemma4:26b-a4b-it-qat") == "f16")
check("kv hf gemma", models.kv_cache_for("hf.co/unsloth/gemma-3-4b-it-GGUF:Q4_K_M") == "f16")
check("kv qwen", models.kv_cache_for("qwen3:4b-instruct") == "q8_0")
check("kv embeddinggemma is not gemma chat", models.kv_cache_for("embeddinggemma:300m") == "q8_0")
lim = models.service_limits(8)
check("8 GB limits", (lim["memory_high"], lim["memory_max"], lim["kv_cache"], lim["flash_attention"])
      == (45, 60, "q8_0", True), lim)
lim = models.service_limits(8, ["granite4.2:3b", "gemma4:e2b"])
check("8 GB with gemma", lim["kv_cache"] == "f16" and not lim["flash_attention"], lim)
check("32 GB limits", models.service_limits(32)["memory_max"] == 80
      and models.service_limits(32)["kv_cache"] == "f16")
check("64 GB limits", models.service_limits(64)["memory_high"] == 75)
# a model of the tier fits under the limit of its tier
for tier_gb, model in ((8, "granite4.2:3b"), (16, "granite4.1:8b"), (32, "gemma4:26b-a4b-it-qat"),
                       (64, "qwen3.6:35b-a3b")):
    top = tier_gb * models.service_limits(tier_gb)["memory_max"] / 100
    check("%s fits %d GB" % (model, tier_gb), models.loaded_gb(model) < top,
          "%.1f >= %.1f" % (models.loaded_gb(model), top))


# --- the generator writes the same values -------------------------------------
def run_generator(total_kb, gemma=False, conf=""):
    out = tempfile.mkdtemp(dir=TMP)
    mdir = tempfile.mkdtemp(dir=TMP)
    if gemma:
        os.makedirs(os.path.join(mdir, "manifests", "registry.ollama.ai", "library", "gemma4"))
    os.makedirs(os.path.join(mdir, "manifests", "registry.ollama.ai", "library", "qwen3"),
                exist_ok=True)
    conf_file = os.path.join(out, "ai.conf")
    with open(conf_file, "w") as f:
        f.write(conf)
    meminfo(total_kb)
    sh = shutil.which("dash") or "sh"
    env = dict(os.environ, ZETA_MEMINFO=MEMINFO, ZETA_OLLAMA_MODELS=mdir, ZETA_AI_CONF=conf_file)
    p = subprocess.run([sh, GENERATOR, out, out, out], env=env, capture_output=True, text=True)
    path = os.path.join(out, "ollama.service.d", "50-zeta-tier.conf")
    text = open(path).read() if os.path.exists(path) else ""
    epath = os.path.join(out, "zeta-ai-engine.service.d", "50-zeta-tier.conf")
    LAST_ENGINE[0] = open(epath).read() if os.path.exists(epath) else ""
    return p.returncode, text


LAST_ENGINE = [""]


def parse_dropin(text):
    vals = {"env": {}}
    for line in text.splitlines():
        if line.startswith("#") or "=" not in line:
            continue
        k, _, v = line.partition("=")
        if k == "Environment":
            ek, _, ev = v.strip('"').partition("=")
            vals["env"][ek] = ev
        else:
            vals[k] = v
    return vals


# MemTotal as the kernel reports it on real machines (less than the RAM)
for total_kb, gemma in ((7_800_000, False), (7_800_000, True), (11_500_000, False),
                        (15_900_000, False), (24_000_000, True), (28_500_000, False),
                        (32_600_000, False), (49_000_000, False), (57_000_000, False),
                        (65_500_000, False), (131_000_000, False)):
    rc, text = run_generator(total_kb, gemma)
    meminfo(total_kb)
    gb = resources.nominal_memory_gb()
    want = models.service_limits(gb, ["gemma4:e4b"] if gemma else ["qwen3:4b-instruct"])
    got = parse_dropin(text)
    same = (rc == 0 and got.get("MemoryHigh") == "%d%%" % want["memory_high"]
            and got.get("MemoryMax") == "%d%%" % want["memory_max"]
            and got["env"].get("OLLAMA_KV_CACHE_TYPE") == want["kv_cache"]
            and ("OLLAMA_FLASH_ATTENTION" in got["env"]) == want["flash_attention"]
            and "OLLAMA_VULKAN" not in got["env"] and "PrivateDevices" not in got)
    check("generator = models.service_limits for %d kB%s" % (total_kb, " + gemma" if gemma else ""),
          same, "%s / %s" % (got, want))
    eng = parse_dropin(LAST_ENGINE[0])
    ehigh, emax = models.ENGINE_LIMITS[want["tier"]]
    check("generator = models.ENGINE_LIMITS for the engine, %d kB" % total_kb,
          eng.get("MemoryHigh") == "%d%%" % ehigh and eng.get("MemoryMax") == "%d%%" % emax,
          "%s / %s" % (eng, (ehigh, emax)))

rc, text = run_generator(16_000_000, conf="# experimental\ngpu=vulkan\n")
got = parse_dropin(text)
check("generator vulkan hook", got["env"].get("OLLAMA_VULKAN") == "1"
      and got.get("PrivateDevices") == "no" and got.get("DeviceAllow") == "char-drm rw", got)
rc, text = run_generator(16_000_000, conf="gpu=cuda\n")
check("generator ignores other gpu values", "OLLAMA_VULKAN" not in text)
with open(MEMINFO, "w") as f:
    f.write("nothing useful\n")
out = tempfile.mkdtemp(dir=TMP)
p = subprocess.run(["sh", GENERATOR, out], env=dict(os.environ, ZETA_MEMINFO=MEMINFO),
                   capture_output=True, text=True)
check("generator without meminfo writes nothing and succeeds",
      p.returncode == 0 and not os.path.exists(os.path.join(out, "ollama.service.d")))

# the unit of the hook: sandboxed, CPU only, KV left to the generator
unit = open(HOOK, encoding="utf-8").read()
unit = unit[unit.index("cat > /etc/systemd/system/ollama.service"):unit.index("\nUNIT\n")]
for line in ("ProtectSystem=strict", "ReadWritePaths=/usr/share/ollama", "ProtectHome=yes",
             "PrivateTmp=yes", "NoNewPrivileges=yes",
             "RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6",
             "SystemCallFilter=@system-service", "ProtectKernelTunables=yes",
             "ProtectKernelModules=yes", "ProtectControlGroups=yes", 'Environment="OLLAMA_VULKAN=0"',
             'Environment="OLLAMA_NO_CLOUD=1"', 'Environment="OLLAMA_HOST=127.0.0.1:11434"',
             "MemoryHigh=45%", "MemoryMax=60%"):
    check("unit has %s" % line, "\n" + line + "\n" in unit)
check("unit leaves the KV cache to the generator", "OLLAMA_KV_CACHE_TYPE" not in unit)
check("models dir is inside the writable path",
      'OLLAMA_MODELS=/usr/share/ollama/.ollama/models' in unit and 'HOME=/usr/share/ollama"' in unit)

# --- keep-alive and preload per tier ------------------------------------------
cases = [  # MemTotal kB, model GB, keep_alive, preload at login
    (7_800_000, 2.65, "10m", False),
    (15_900_000, 3.4, "30m", True),
    (32_600_000, 18.5, "2h", False),     # 26B model: loads when ZETA opens, not at login
    (65_500_000, 26.5, "2h", True),
    (65_500_000, 0.0, "2h", True),
]
for total, model, keep, login in cases:
    meminfo(total)
    got = (resources.keep_alive(model), resources.preload_allowed(model))
    check("keep/preload %d kB %.1f GB" % (total, model), got == (keep, login), got)
meminfo(32_600_000)
check("32 GB loads when ZETA opens", resources.preload_on_open(18.5))

# --- capabilities from Ollama (/api/show) -------------------------------------
SHOW = {
    "nemotron-3-nano:4b": {"capabilities": ["completion", "tools", "thinking"],
                           "model_info": {"general.architecture": "nemotron_h",
                                          "nemotron_h.context_length": 262144},
                           "details": {"family": "nemotron_h"}},
    "qwen3:4b-instruct": {"capabilities": ["completion", "tools"],
                          "model_info": {"qwen3.context_length": 262144}},
    "tiny:1b": {"capabilities": ["completion"], "model_info": {"llama.context_length": 8192}},
}


def fake(name):
    return SHOW.get(name)


models._INFO.clear()
check("thinking from Ollama", models.thinks("nemotron-3-nano:4b", fake))
check("tools from Ollama", models.model_info("nemotron-3-nano:4b", fake)["tools"])
check("no thinking for an instruct model", not models.thinks("qwen3:4b-instruct", fake))
check("context from Ollama", models.context_limit("tiny:1b", fake) == 8192)
check("no tools from Ollama", not models.model_info("tiny:1b", fake)["tools"])
# the measured list still decides for granite4.2 (no template in its manifest)
check("granite4.2 thinks without asking",
      models.thinks("granite4.2:3b", lambda n: (_ for _ in ()).throw(AssertionError("asked"))))
# Ollama down: the name lists decide
models._INFO.clear()
check("fallback thinking", models.thinks("qwen3.5:4b", lambda n: None))
check("fallback tools", models.model_info("ministral-3:8b", lambda n: None)["tools"])
check("fallback no context", models.context_limit("ministral-3:8b", lambda n: None) == 0)
check("fallback unknown family", not models.thinks("mystery:7b", lambda n: None))
check("parse_show garbage", models.parse_show({"capabilities": "x", "model_info": []})["context"] == 0)

# num_ctx capped by what the model supports
from intelligence.providers.base import ProviderConfig  # noqa: E402
from intelligence.providers.ollama import OllamaProvider  # noqa: E402


class Prov(OllamaProvider):
    def __init__(self, model, ctx):
        super().__init__(ProviderConfig(name="ollama", label="Ollama", context=ctx))
        self.m = model

    def _model(self):
        return self.m


models._INFO.clear()
old_show = models._show
models._show = fake
try:
    check("ctx capped", Prov("tiny:1b", 32768).load_options() == {"num_ctx": 8192})
    check("ctx kept", Prov("qwen3:4b-instruct", 16384).load_options() == {"num_ctx": 16384})
    check("ctx unknown kept", Prov("other:3b", 4096).load_options() == {"num_ctx": 4096})
    check("no ctx", Prov("tiny:1b", 0).load_options() == {})
finally:
    models._show = old_show
    models._INFO.clear()

# reply length per tier, unless the user chose one
from intelligence import registry  # noqa: E402
from pathlib import Path  # noqa: E402

old_file = registry.CONFIG_FILE
try:
    registry.CONFIG_FILE = Path(TMP) / "intelligence.json"
    check("reply from the profile", registry.Registry()._config().max_tokens == models.reply_tokens())
    registry.CONFIG_FILE.write_text(json.dumps({"providers": {"ollama": {"max_tokens": 333}}}))
    check("reply chosen by the user", registry.Registry()._config().max_tokens == 333)
finally:
    registry.CONFIG_FILE = old_file

# --- ollama_manager: processor, service settings, fit -------------------------
check("processor cpu", og.processor(3.4, 0.0) == "CPU")
check("processor gpu", og.processor(3.4, 3.4) == "GPU")
check("processor split", og.processor(4.0, 1.0) == "CPU/GPU 75%/25%")
shown = og.parse_service_show(
    "MemoryHigh=24051816448\nMemoryMax=infinity\n"
    'Environment=HOME=/usr/share/ollama OLLAMA_KV_CACHE_TYPE=q8_0 "OLLAMA_VULKAN=0"\n')
check("service show", abs(shown["memory_high_gb"] - 24.05) < 0.01 and shown["memory_max_gb"] == 0
      and shown["kv_cache"] == "q8_0" and shown["vulkan"] is False, shown)
check("service show default kv", og.parse_service_show("Environment=\n")["kv_cache"] == "f16")
meminfo(15_900_000)
check("fit: over the service limit",
      og._fit_problem(9.1, resources, TMP, 13.2, service_max=11.2) != "")
check("fit: under the service limit", og._fit_problem(5.3, resources, TMP, 6.06, service_max=11.2) == "")
check("fit: no limit known", og._fit_problem(5.3, resources, TMP, 6.06, service_max=0) == "")

# --- confirmation: answered once, or expired ----------------------------------
from intelligence.agent import agent as AG  # noqa: E402

c = AG.Consent()
check("consent answered", c.answer(True) and c.wait(0.01) is True and not c.expired)
c = AG.Consent()
check("consent expires", c.wait(0.01) is False and c.expired)
check("late allow ignored", c.answer(True) is False and c.ok is False)
c = AG.Consent()
c.answer(False)
check("consent refused", c.wait(0.01) is False and not c.expired and c.answer(True) is False)

old_log = AG.LOG
AG.LOG = os.path.join(TMP, "actions.log")
try:
    cap = next(n for n, k in AG.C.REGISTRY.items() if k.risk == "confirm" and not k.required)

    def expire(req):
        req.expired = True
        return False
    out = AG.execute(cap, {}, confirm=expire)
    check("expired outcome", not out.ok and "expired" in out.message, out.message)
    out = AG.execute(cap, {}, confirm=lambda req: False)
    check("canceled outcome", not out.ok and "Canceled" in out.message, out.message)
finally:
    AG.LOG = old_log

# --- the old engine is gone (5.0): the agent is the only way to act ----------
import importlib.util  # noqa: E402

check("old recognizer removed", importlib.util.find_spec("intelligence.intents") is None
      and importlib.util.find_spec("intelligence.actions") is None)
check("agent still installs with confirmation",
      AG.C.REGISTRY["install_package"].risk == "confirm" and AG.C.REGISTRY["remove_package"].risk == "confirm")

shutil.rmtree(TMP, ignore_errors=True)
print("%d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
