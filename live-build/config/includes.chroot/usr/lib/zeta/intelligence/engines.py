# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA CORE: the engines that can run the local model, and which one answers.

  core     ZETA CORE. The llama.cpp server that Ollama itself ships
           (/usr/lib/ollama/llama-server), run directly by ZETA as a user
           service (zeta-ai-engine.service) on a private socket. It runs with
           the same settings Ollama uses, so speed and memory are the same.
           It also saves the conversation's start (the system prompt, already
           read) to disk and restores it when the model reloads: measured on
           6 Dec 2026, the first reply after a pause came in 2.4-2.5 s
           instead of 7-8 s (an idea of the Colibri engine: "parked"
           conversations).
  ollama   Ollama, as in every release since 2.5. It also stays the place
           where models are downloaded, listed and removed, and the automatic
           fallback whenever ZETA CORE cannot start.
  colibri  The Colibri engine (Apache-2.0), experimental, off by default.
           Built for large mixture-of-experts models on powerful computers:
           it keeps the most used experts in RAM and reads the others from
           the disk. Offered only where it can help (enough RAM or an NVIDIA
           card, and AVX2 on x86) and only for the model families it runs.

The models are always Ollama's files: no engine downloads anything, and no
model is stored twice. "auto" (the default) means ZETA CORE when its runtime
is there, else Ollama.
"""
from __future__ import annotations

import json
import os
import struct

from i18n import tr

ENGINE_KEY = "engine"
AUTO, CORE, OLLAMA, COLIBRI = "auto", "core", "ollama", "colibri"
CHOICES = (AUTO, CORE, OLLAMA, COLIBRI)

LLAMA_SERVER = "/usr/lib/ollama/llama-server"
COLIBRI_DIR = "/usr/lib/zeta-colibri"
COLIBRI_ENGINE = COLIBRI_DIR + "/qwen36"
MODELS_DIR = "/usr/share/ollama/.ollama/models"
REGISTRY = "registry.ollama.ai"

# GGUF architectures the bundled Colibri engine (qwen36) runs.
COLIBRI_ARCHES = ("qwen3", "qwen3moe", "qwen35", "qwen35moe")
# Colibri is offered from this much nominal RAM (the 32 GB tier), or with an
# NVIDIA card; on x86 it needs AVX2 (its fast kernels).
COLIBRI_MIN_RAM_GB = 28.0


def choice(settings: dict) -> str:
    value = (settings or {}).get(ENGINE_KEY, AUTO)
    return value if value in CHOICES else AUTO


def label(engine: str) -> str:
    return {AUTO: tr("Automatic"), CORE: "ZETA CORE", OLLAMA: "Ollama",
            COLIBRI: tr("Colibri (experimental)")}.get(engine, engine)


def core_runtime() -> bool:
    """The llama.cpp server shipped with Ollama is there."""
    return os.access(LLAMA_SERVER, os.X_OK)


def colibri_installed() -> bool:
    return os.access(COLIBRI_ENGINE, os.X_OK) and os.path.isfile(COLIBRI_DIR + "/openai_server.py")


def colibri_hardware(hw: dict) -> tuple[bool, str]:
    """Whether this computer is one Colibri can help: (ok, reason if not)."""
    arch = hw.get("arch") or os.uname().machine
    flags = hw.get("flags") or set()
    if arch in ("x86_64", "amd64") and "avx2" not in flags:
        return False, tr("Colibri needs a processor with AVX2.")
    if arch in ("aarch64", "arm64") and "asimddp" not in flags:
        return False, tr("Colibri needs an ARM processor with dot-product instructions (ARMv8.2 or newer).")
    # ZETA_COLIBRI_ANY_HARDWARE=1 lifts the memory rule (not the processor
    # one): for testing on small virtual machines, never set by the system.
    if (hw.get("ram_gb", 0) >= COLIBRI_MIN_RAM_GB or hw.get("nvidia")
            or os.environ.get("ZETA_COLIBRI_ANY_HARDWARE") == "1"):
        return True, ""
    return False, tr("Colibri helps with large models on computers with 32 GB of RAM or more, "
                     "or with an NVIDIA card. On this computer ZETA CORE is faster.")


def unavailable_reason(engine: str, hw: dict | None = None, model: str = "") -> str:
    """Why `engine` cannot answer here, or ""."""
    if engine == CORE and not core_runtime():
        return tr("The ZETA CORE runtime is missing: reinstall Ollama with the system update.")
    if engine == COLIBRI:
        if not colibri_installed():
            return tr("Colibri isn't installed on this system.")
        if hw is None:
            from . import planner
            hw = planner.hardware()
        ok, why = colibri_hardware(hw)
        if not ok:
            return why
        if model:
            arch = model_architecture(model)
            if arch and arch not in COLIBRI_ARCHES:
                return tr("Colibri can't run {model} (only the Qwen 3 and Qwen 3.6 families).").format(
                    model=model)
    return ""


def resolve(settings: dict, hw: dict | None = None) -> tuple[str, str]:
    """(engine that answers, reason in the user's language)."""
    wanted = choice(settings)
    if wanted == OLLAMA:
        return OLLAMA, tr("chosen in Settings")
    if wanted == COLIBRI:
        model = ((settings or {}).get("providers", {}).get("ollama", {}) or {}).get("model", "")
        if not model:
            # no model picked: the one ZETA will use (models.choose), read
            # from Ollama's files, so a model Colibri can't run is caught here
            from . import models
            model = models.choose(installed_on_disk())
        why = unavailable_reason(COLIBRI, hw, model)
        if not why:
            return COLIBRI, tr("chosen in Settings")
        if core_runtime():
            return CORE, why
        return OLLAMA, why
    if core_runtime():
        if wanted == CORE:
            return CORE, tr("chosen in Settings")
        return CORE, tr("as fast as Ollama, and it keeps the start of the conversation on disk: "
                        "after a pause the first reply comes about three times sooner")
    return OLLAMA, tr("the ZETA CORE engine isn't available")


# --- Ollama's model files ------------------------------------------------------

def _split(name: str) -> tuple[str, str, str]:
    """"qwen3:4b" -> (registry host, "library/qwen3", "4b"); "user/m:t" too."""
    name = (name or "").strip()
    if ":" in name.rsplit("/", 1)[-1]:
        repo, tag = name.rsplit(":", 1)
    else:
        repo, tag = name, "latest"
    host = REGISTRY
    parts = repo.split("/")
    if len(parts) >= 3 or (len(parts) == 2 and "." in parts[0]):
        host, repo = parts[0], "/".join(parts[1:])
    if "/" not in repo:
        repo = "library/" + repo
    return host, repo, tag


def manifest(name: str, models_dir: str = MODELS_DIR) -> dict:
    """The Ollama manifest of an installed model ({} if not found)."""
    host, repo, tag = _split(name)
    segments = [host] + repo.split("/")
    if any(p in ("", ".", "..") for p in segments) or "/" in tag or tag in ("", ".", ".."):
        return {}
    path = os.path.join(models_dir, "manifests", host, repo, tag)
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _layer(name: str, kind: str, models_dir: str = MODELS_DIR) -> tuple[str, int]:
    for layer in manifest(name, models_dir).get("layers") or []:
        if isinstance(layer, dict) and layer.get("mediaType") == "application/vnd.ollama.image." + kind:
            digest = str(layer.get("digest", ""))
            if digest.startswith("sha256:") and len(digest) == 71 and digest[7:].isalnum():
                return os.path.join(models_dir, "blobs", digest.replace(":", "-")), int(layer.get("size") or 0)
    return "", 0


def installed_on_disk(models_dir: str = MODELS_DIR) -> dict:
    """{model name: file size in GB} from Ollama's manifests (no request to
    Ollama, which may be stopped)."""
    out = {}
    root = os.path.join(models_dir, "manifests")
    for dirpath, _dirs, files in os.walk(root):
        rel = os.path.relpath(dirpath, root).split(os.sep)
        if len(rel) < 2:
            continue
        host, repo = rel[0], "/".join(rel[1:])
        for tag in files:
            if host == REGISTRY and repo.startswith("library/"):
                name = repo[len("library/"):] + ":" + tag
            elif host == REGISTRY:
                name = repo + ":" + tag
            else:
                name = host + "/" + repo + ":" + tag
            _path, size = _layer(name, "model", models_dir)
            if size:
                out[name] = size / 1e9
    return out


def gguf_path(name: str, models_dir: str = MODELS_DIR) -> str:
    """The GGUF file of an installed Ollama model, or ""."""
    path, _size = _layer(name, "model", models_dir)
    return path if path and os.path.isfile(path) else ""


def projector_path(name: str, models_dir: str = MODELS_DIR) -> str:
    """The image part ("projector") of an installed model that sees, or ""
    (5.0: ZETA CORE loads it only for a question about a picture)."""
    path, _size = _layer(name, "projector", models_dir)
    return path if path and os.path.isfile(path) else ""


def model_params(name: str, models_dir: str = MODELS_DIR) -> dict:
    """The sampling defaults Ollama ships with the model (top_k, top_p,
    stop...): ZETA CORE sends the same ones, so the answers match."""
    path, size = _layer(name, "params", models_dir)
    if not path or size > 65536:
        return {}
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def model_file_problem(name: str, models_dir: str = MODELS_DIR) -> str:
    """Why the model's file is not usable ("" when it is complete)."""
    path, size = _layer(name, "model", models_dir)
    if not path:
        return tr("{model}: its files can't be found.").format(model=name)
    try:
        have = os.path.getsize(path)
    except OSError:
        return tr("{model}: the model file is missing.").format(model=name)
    if size and have != size:
        return tr("{model}: the model file is incomplete ({have} of {size} MB).").format(
            model=name, have=have // 1_000_000, size=size // 1_000_000)
    return ""


def name_for_file(path: str, models_dir: str = MODELS_DIR) -> str:
    """The Ollama name of the model whose GGUF is `path` ("" if none)."""
    blob = os.path.basename(path or "")
    root = os.path.join(models_dir, "manifests")
    try:
        for host in sorted(os.listdir(root)):
            for dirpath, _dirs, files in os.walk(os.path.join(root, host)):
                for tag in files:
                    rel = os.path.relpath(os.path.join(dirpath, tag), os.path.join(root, host))
                    repo = os.path.dirname(rel)
                    name = (repo[len("library/"):] if repo.startswith("library/") else repo) + ":" + tag
                    if host != REGISTRY:
                        name = host + "/" + name
                    p, _size = _layer(name, "model", models_dir)
                    if p and os.path.basename(p) == blob:
                        return name
    except OSError:
        pass
    return ""


# --- GGUF header: the architecture and the layer count ----------------------------

_SCALAR = {0: 1, 1: 1, 2: 2, 3: 2, 4: 4, 5: 4, 6: 4, 7: 1, 10: 8, 11: 8, 12: 8}


def gguf_info(path: str) -> dict:
    """{"architecture": general.architecture, "block_count": the layers
    (<architecture>.block_count)} of a GGUF file, "" and 0 for what can't be
    read. Reads only the first key/value pairs of the header (both come
    before the tokenizer)."""
    found = {"architecture": "", "block_count": 0}
    try:
        with open(path, "rb") as f:
            if f.read(4) != b"GGUF":
                return found
            version = struct.unpack("<I", f.read(4))[0]
            if version < 2:
                return found
            _tensors, kvs = struct.unpack("<QQ", f.read(16))
            for _ in range(min(kvs, 64)):
                klen = struct.unpack("<Q", f.read(8))[0]
                if klen > 1024:
                    return found
                key = f.read(klen).decode("utf-8", "replace")
                vtype = struct.unpack("<I", f.read(4))[0]
                if vtype == 8:                                   # string
                    slen = struct.unpack("<Q", f.read(8))[0]
                    if slen > 1 << 20:
                        return found
                    value = f.read(slen)
                    if key == "general.architecture":
                        found["architecture"] = value.decode("utf-8", "replace")
                elif vtype == 4 and key.endswith(".block_count"):  # uint32
                    found["block_count"] = struct.unpack("<I", f.read(4))[0]
                elif vtype in _SCALAR:
                    f.seek(_SCALAR[vtype], 1)
                elif vtype == 9:                                 # array
                    atype, count = struct.unpack("<IQ", f.read(12))
                    if atype in _SCALAR:
                        f.seek(_SCALAR[atype] * count, 1)
                    elif atype == 8:
                        for _ in range(count):
                            slen = struct.unpack("<Q", f.read(8))[0]
                            f.seek(slen, 1)
                    else:
                        return found
                else:
                    return found
                if found["architecture"] and found["block_count"]:
                    return found
    except (OSError, struct.error):
        pass
    return found


def gguf_architecture(path: str) -> str:
    """general.architecture of a GGUF file ("" if it can't be read)."""
    return gguf_info(path)["architecture"]


def model_architecture(name: str, models_dir: str = MODELS_DIR) -> str:
    path = gguf_path(name, models_dir)
    return gguf_architecture(path) if path else ""
