#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for ZETA CORE 4.5 (usr/lib/zeta/intelligence: engines.py, planner.py,
providers/core.py, providers/colibri.py; usr/libexec/zeta-ai-engine and
zeta-colibri-engine; the new local commands of agent/understanding.py).

No model, no Ollama, no systemd: model files are tiny fakes written here.
The engines themselves are tested end to end in a container (see
docs/AI.md, "ZETA CORE").

    python3 tools/tests/test_zeta_core.py
"""
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
CHROOT = os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot")
sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))
os.environ.setdefault("ZETA_I18N_DATA", os.path.join(CHROOT, "usr", "share", "zeta", "i18n-data"))
TMP = tempfile.mkdtemp(prefix="zeta-core-test-")
os.environ["HOME"] = TMP                       # nothing of the user's is read or written

from intelligence import engines, planner  # noqa: E402
from intelligence.providers import colibri  # noqa: E402
from intelligence.agent.understanding import understanding  # noqa: E402

passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
    else:
        failed += 1
        print("FAIL", name, detail)


# --- a tiny GGUF file and an Ollama models folder ------------------------------

def gguf(path, arch, extra_first=True):
    """A GGUF v3 header: a few key/values, general.architecture among them."""
    def s(text):
        b = text.encode()
        return struct.pack("<Q", len(b)) + b
    kvs = []
    if extra_first:
        kvs.append(s("general.alignment") + struct.pack("<I", 4) + struct.pack("<I", 32))
        kvs.append(s("tokenizer.ggml.tokens") + struct.pack("<I", 9) +
                   struct.pack("<IQ", 8, 2) + s("a") + s("bb"))
        kvs.append(s("general.size") + struct.pack("<I", 10) + struct.pack("<Q", 7))
    kvs.append(s("general.architecture") + struct.pack("<I", 8) + s(arch))
    with open(path, "wb") as f:
        f.write(b"GGUF" + struct.pack("<I", 3) + struct.pack("<QQ", 0, len(kvs)) + b"".join(kvs))


def ollama_model(root, name, arch, params=None, size_ok=True):
    host, repo, tag = engines._split(name)
    blobs = os.path.join(root, "blobs")
    os.makedirs(blobs, exist_ok=True)
    digest = "sha256-" + ("%064x" % abs(hash(name)))[:64]
    path = os.path.join(blobs, digest)
    gguf(path, arch)
    layers = [{"mediaType": "application/vnd.ollama.image.model", "digest": digest.replace("-", ":"),
               "size": os.path.getsize(path) + (0 if size_ok else 100)}]
    if params is not None:
        pdig = "sha256-" + ("%064x" % abs(hash(name + "p")))[:64]
        with open(os.path.join(blobs, pdig), "w") as f:
            json.dump(params, f)
        layers.append({"mediaType": "application/vnd.ollama.image.params",
                       "digest": pdig.replace("-", ":"), "size": 40})
    mdir = os.path.join(root, "manifests", host, repo)
    os.makedirs(mdir, exist_ok=True)
    with open(os.path.join(mdir, tag), "w") as f:
        json.dump({"layers": layers}, f)
    return path


M = os.path.join(TMP, "models")
q3 = ollama_model(M, "qwen3:4b-instruct", "qwen3", {"top_k": 20, "stop": ["<|im_end|>"]})
gr = ollama_model(M, "granite4.2:3b", "granitehybrid")
br = ollama_model(M, "user/broken:latest", "llama", size_ok=False)

# --- engines.py: Ollama's files --------------------------------------------------
check("split library", engines._split("qwen3:4b") == ("registry.ollama.ai", "library/qwen3", "4b"))
check("split latest", engines._split("gemma3") == ("registry.ollama.ai", "library/gemma3", "latest"))
check("split user", engines._split("user/m:t") == ("registry.ollama.ai", "user/m", "t"))
check("split host", engines._split("hf.co/org/m:q4") == ("hf.co", "org/m", "q4"))
check("manifest path traversal", engines.manifest("../../etc:passwd", M) == {})
check("manifest bad tag", engines.manifest("qwen3:..", M) == {})
check("manifest empty segment", engines.manifest("x.y//etc:passwd", M) == {})
check("manifest leading slash", engines.manifest("/etc:passwd", M) == {})
disk = engines.installed_on_disk(M)
check("installed on disk", set(disk) == {"qwen3:4b-instruct", "granite4.2:3b", "user/broken:latest"}, disk)
check("gguf path", engines.gguf_path("qwen3:4b-instruct", M) == q3)
check("gguf path missing", engines.gguf_path("nope:1b", M) == "")
check("params", engines.model_params("qwen3:4b-instruct", M).get("top_k") == 20)
check("params none", engines.model_params("granite4.2:3b", M) == {})
check("file complete", engines.model_file_problem("qwen3:4b-instruct", M) == "")
check("file incomplete", "incomplete" in engines.model_file_problem("user/broken", M) or
      engines.model_file_problem("user/broken", M) != "")
check("file unknown", engines.model_file_problem("nope:1b", M) != "")
check("name for file", engines.name_for_file(q3, M) == "qwen3:4b-instruct")
check("name for user file", engines.name_for_file(br, M) == "user/broken:latest")
check("name for unknown file", engines.name_for_file("/x/sha256-0", M) == "")

# --- engines.py: GGUF header -------------------------------------------------------
check("arch qwen3", engines.gguf_architecture(q3) == "qwen3")
check("arch granite", engines.gguf_architecture(gr) == "granitehybrid")
check("arch via name", engines.model_architecture("qwen3:4b-instruct", M) == "qwen3")
first = os.path.join(TMP, "first.gguf")
gguf(first, "qwen35moe", extra_first=False)
check("arch first key", engines.gguf_architecture(first) == "qwen35moe")
bad = os.path.join(TMP, "bad.gguf")
with open(bad, "wb") as f:
    f.write(b"NOPE" + b"\0" * 64)
check("arch not gguf", engines.gguf_architecture(bad) == "")
with open(bad, "wb") as f:
    f.write(b"GGUF" + struct.pack("<I", 3) + struct.pack("<QQ", 0, 1) + struct.pack("<Q", 1 << 40))
check("arch huge key refused", engines.gguf_architecture(bad) == "")
with open(bad, "wb") as f:
    f.write(b"GGUF" + struct.pack("<I", 3))
check("arch truncated", engines.gguf_architecture(bad) == "")
check("arch missing file", engines.gguf_architecture(os.path.join(TMP, "none")) == "")

# --- engines.py: which engine answers ----------------------------------------------
check("choice default", engines.choice({}) == engines.AUTO)
check("choice invalid", engines.choice({"engine": "cloud"}) == engines.AUTO)
check("choice ollama", engines.choice({"engine": "ollama"}) == engines.OLLAMA)
check("resolve ollama", engines.resolve({"engine": "ollama"})[0] == engines.OLLAMA)
auto = engines.resolve({})[0]
check("resolve auto", auto == (engines.CORE if engines.core_runtime() else engines.OLLAMA))
x86 = {"arch": "x86_64", "flags": {"avx2"}, "ram_gb": 64}
check("colibri x86 big", engines.colibri_hardware(x86)[0])
check("colibri x86 no avx2", not engines.colibri_hardware(dict(x86, flags=set()))[0])
check("colibri x86 small", not engines.colibri_hardware(dict(x86, ram_gb=16))[0])
check("colibri nvidia", engines.colibri_hardware(dict(x86, ram_gb=16, nvidia=True))[0])
arm = {"arch": "aarch64", "flags": {"asimd", "asimddp"}, "ram_gb": 32}
check("colibri arm dotprod", engines.colibri_hardware(arm)[0])
check("colibri arm no dotprod", not engines.colibri_hardware(dict(arm, flags={"asimd"}))[0])
os.environ["ZETA_COLIBRI_ANY_HARDWARE"] = "1"
check("colibri test override: memory", engines.colibri_hardware(dict(x86, ram_gb=8))[0])
check("colibri test override: not the processor",
      not engines.colibri_hardware(dict(x86, ram_gb=8, flags=set()))[0])
del os.environ["ZETA_COLIBRI_ANY_HARDWARE"]
if not engines.colibri_installed():
    r = engines.resolve({"engine": "colibri"}, x86)
    check("colibri missing -> other engine", r[0] in (engines.CORE, engines.OLLAMA) and r[1])

# --- planner.py ----------------------------------------------------------------------
check("flags x86", planner.cpu_flags("processor: 0\nflags\t: fpu avx2 fma\n") == {"fpu", "avx2", "fma"})
check("flags arm", "asimddp" in planner.cpu_flags("Features\t: fp asimd asimddp\n"))
check("vector avx2", planner.vector_level({"avx2"}, "x86_64") == "AVX2")
check("vector avx512", planner.vector_level({"avx512f", "avx2"}, "x86_64") == "AVX-512")
check("vector neon dot", planner.vector_level({"asimddp"}, "aarch64") == "NEON dotprod")
cpuinfo = "".join("processor: %d\nphysical id: 0\ncore id: %d\n\n" % (i, i // 2) for i in range(8))
check("physical cores (SMT)", planner.physical_cores(cpuinfo) == 4)
pci = os.path.join(TMP, "pci")
for dev, cls, vendor in (("0000:00:02.0", "0x030000", "0x8086"), ("0000:01:00.0", "0x030000", "0x10de"),
                         ("0000:00:1f.3", "0x040300", "0x8086")):
    os.makedirs(os.path.join(pci, dev))
    for k, v in (("class", cls), ("vendor", vendor)):
        with open(os.path.join(pci, dev, k), "w") as f:
            f.write(v + "\n")
cards = planner.graphics_cards(pci)
check("cards: two displays", len(cards) == 2, cards)
check("cards: nvidia discrete", any(c["vendor"] == "NVIDIA" and not c["integrated"] for c in cards))
check("cards: intel integrated", any(c["vendor"] == "Intel" and c["integrated"] for c in cards))
check("moe share by name", abs(planner.active_share("someone/x:30b-a3b") - 0.1) < 1e-9)
check("dense share", planner.active_share("qwen3:4b-instruct") == 1.0)
check("bytes per token", abs(planner.bytes_per_token("qwen3:4b-instruct", 2.5) - 2.5) < 1e-9)
check("bytes per token floor", planner.bytes_per_token("x:300b-a1b", 0.1) == 0.05)
planner.measured_speeds = lambda: {}
planner._SIZES.update({"none": 0})
hw = {"ram_gb": 16, "ram_gbs": 50.0, "disk": "nvme", "profile": "standard"}
est = planner.estimate("qwen3:4b-instruct", 2.5, hw)
check("estimate bandwidth", est["source"] == "bandwidth" and abs(est["tok_s"] - 16.0) < 0.1, est)
check("estimate load", abs(est["load_s"] - 2.5 / 1.5) < 0.1, est)
planner.measured_speeds = lambda: {"qwen3:4b-instruct": 15.5}
check("estimate measured", planner.estimate("qwen3:4b-instruct", 2.5, hw)["source"] == "measured")
check("placement fits", planner.placement("qwen3:4b-instruct", 3.4, hw)["tier"] == "warm")
check("placement too big", not planner.placement("x:70b", 40, hw)["fits"])
check("placement colibri moe", planner.placement("x:235b-a22b", 40, hw, "colibri")["tier"] == "cold")
check("placement colibri dense", not planner.placement("x:70b", 40, hw, "colibri")["fits"])
check("speed words", planner.speed_words(12) != planner.speed_words(1))

# --- Colibri: JSON without a grammar -------------------------------------------------
schema = {"type": "object", "properties": {"action": {"type": "string", "enum": ["a", "b", "none"]},
                                           "arguments": {"type": "object"}}, "required": ["action"]}
check("json plain", colibri.first_json_object('{"action": "a"}') == {"action": "a"})
check("json fenced", colibri.first_json_object('```json\n{"action": "b"}\n```') == {"action": "b"})
check("json after text", colibri.first_json_object('ok {x} {"action": "a"} end') == {"action": "a"})
check("json none", colibri.first_json_object("no json here") is None)
check("follows ok", colibri.follows({"action": "a", "arguments": {}}, schema))
check("follows enum", not colibri.follows({"action": "rm -rf"}, schema))
check("follows required", not colibri.follows({"arguments": {}}, schema))
check("follows type", not colibri.follows({"action": "a", "arguments": []}, schema))
check("follows bool not int", not colibri.follows(True, {"type": "integer"}))
check("port per user", 11436 <= colibri.port() < 11436 + 512)
# a port nobody of this user listens on is never talked to (no key sent)
check("port not ours", not colibri.ours())
try:
    colibri._call("GET", "/health")
    check("no call to a foreign port", False)
except ConnectionRefusedError:
    check("no call to a foreign port", True)
check("status of a foreign port", colibri.status() is None)
key = colibri.api_key()
check("key length", len(key) >= 32)
check("key private", os.stat(colibri.KEY_FILE).st_mode & 0o077 == 0)
check("key stable", colibri.api_key() == key)

# --- the runners refuse what isn't theirs -----------------------------------------------
def runner(path, run):
    home = tempfile.mkdtemp(dir=TMP)
    state = os.path.join(home, ".cache", "zeta", "engine" if "ai-engine" in path else "colibri")
    os.makedirs(state)
    with open(os.path.join(state, "run.json"), "w") as f:
        json.dump(run, f)
    env = dict(os.environ, HOME=home, XDG_RUNTIME_DIR=home,
               PYTHONPATH=os.path.join(CHROOT, "usr", "lib", "zeta"))     # the runners import system
    p = subprocess.run([sys.executable, path], env=env, capture_output=True, text=True, timeout=30)
    try:
        status = json.load(open(os.path.join(state, "status.json")))
    except (OSError, ValueError):
        status = {}
    return p.returncode, status.get("error", "")


ENGINE = os.path.join(CHROOT, "usr", "libexec", "zeta-ai-engine")
COLI = os.path.join(CHROOT, "usr", "libexec", "zeta-colibri-engine")
for path in (ENGINE, COLI):
    rc, err = runner(path, {"gguf": "/etc/passwd", "ctx": 4096, "kv": "q8_0", "threads": 4,
                            "port": 11440, "model": "x"})
    check("runner refuses a foreign file: " + os.path.basename(path), rc != 0 and err, err)
    rc, err = runner(path, {"gguf": "/usr/share/ollama/.ollama/models/blobs/../../../../../etc/passwd"})
    check("runner refuses traversal: " + os.path.basename(path), rc != 0 and err, err)
src = open(ENGINE).read()
check("engine socket only", '"--host", path' in src and "--port" not in src)
check("engine no web page", "--no-webui" in src and "--offline" in src)
check("engine ollama flags", all(f in src for f in ('"--load-mode", "none"', '"-ub", "512"', '"--context-shift"')))
src = open(COLI).read()
check("colibri loopback only", '"--host", "127.0.0.1"' in src)
check("colibri key not on the command line", "COLI_API_KEY=k" in src and '"--api-key"' not in src)
check("colibri gateway keeps its folder", '"-E", "-s", GATEWAY' in src)
for unit, family in (("zeta-ai-engine.service", "AF_UNIX"), ("zeta-colibri.service", "AF_INET")):
    text = open(os.path.join(CHROOT, "usr", "lib", "systemd", "user", unit)).read()
    check(unit + " limits", "MemoryMax=" in text and "NoNewPrivileges=yes" in text and family in text)
check("user generator link", os.readlink(os.path.join(CHROOT, "usr", "lib", "systemd", "user-generators",
                                                      "zeta-ai-tier")) == "../system-generators/zeta-ai-tier")

# --- the new local commands (4.5) --------------------------------------------------------
PHRASES = json.load(open(os.path.join(HERE, "data", "zeta-core-phrases.json"), encoding="utf-8"))
for phrase, name, args in PHRASES["understood"]:
    got = understanding(phrase)
    check("understands: " + phrase, got and got[0] == (name, args), got)
for phrase in PHRASES["open_application"]:
    check("opens: " + phrase, (understanding(phrase) or [[None]])[0][0] == "open_application")
for phrase in PHRASES["not_commands"]:
    check("not a command: " + phrase, not understanding(phrase), understanding(phrase))

# --- empty_trash keeps the restore information of what stays -----------------
from intelligence.agent import capabilities as C  # noqa: E402
trash = os.path.join(TMP, ".local", "share", "Trash")
for sub in ("files", "info"):
    os.makedirs(os.path.join(trash, sub), exist_ok=True)
for name in ("a.txt", "b.txt"):
    open(os.path.join(trash, "files", name), "w").close()
    open(os.path.join(trash, "info", name + ".trashinfo"), "w").close()
open(os.path.join(trash, "info", "orphan.trashinfo"), "w").close()
real_remove = os.remove


def keep_b(path, *a, **k):
    if path.endswith(os.path.join("files", "b.txt")):
        raise PermissionError(path)
    return real_remove(path, *a, **k)


os.remove = keep_b
try:
    out = C.empty_trash({})
finally:
    os.remove = real_remove
check("trash: one left", not out.ok and sorted(os.listdir(os.path.join(trash, "files"))) == ["b.txt"])
check("trash: its info kept", sorted(os.listdir(os.path.join(trash, "info"))) == ["b.txt.trashinfo"])

shutil.rmtree(TMP, ignore_errors=True)
print("%d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
