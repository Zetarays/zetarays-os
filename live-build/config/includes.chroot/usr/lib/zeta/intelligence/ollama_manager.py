# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS — Ollama management (the local AI model).

Everything goes through Ollama's local API (http://127.0.0.1:11434): no
terminal commands, no special permissions, except starting and stopping the
service, which ask for the password (pkexec). Every function has a timeout:
if Ollama does not respond, the interface says so instead of hanging.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import urllib.error
import urllib.request

from i18n import tr

from .providers.base import local_urlopen
from .providers.ollama import DEFAULT_ENDPOINT, is_loopback

# OLLAMA_HOST may name another port on this computer; another machine is
# never used (the model, and what is asked of it, stay here)
BASE = os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434")
if not BASE.startswith("http"):
    BASE = "http://" + BASE
if not is_loopback(BASE):
    BASE = DEFAULT_ENDPOINT


def _get(path: str, timeout: float = 3.0):
    with local_urlopen(BASE + path, timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def _request(method: str, path: str, data: dict, timeout: float = 30.0):
    req = urllib.request.Request(BASE + path, data=json.dumps(data).encode(),
                                 headers={"Content-Type": "application/json"}, method=method)
    return local_urlopen(req, timeout)


def installed() -> bool:
    return bool(shutil.which("ollama"))


def service_active() -> bool:
    try:
        return subprocess.run(["systemctl", "is-active", "--quiet", "ollama"],
                              timeout=3).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def version() -> str:
    try:
        return _get("/api/version").get("version", "")
    except (OSError, ValueError):
        return ""


def models() -> list[dict]:
    """Installed models: name, size (GB), family, parameters."""
    try:
        data = _get("/api/tags").get("models", [])
    except (OSError, ValueError):
        return []
    out = []
    for m in data:
        d = m.get("details") or {}
        out.append({"name": m.get("name", ""), "gb": (m.get("size") or 0) / 1e9,
                    "family": d.get("family", ""), "parameters": d.get("parameter_size", ""),
                    "quantization": d.get("quantization_level", "")})
    return sorted(out, key=lambda m: m["name"])


def processor(gb: float, vram_gb: float) -> str:
    """Where a loaded model runs, from Ollama's own figures (size and
    size_vram of /api/ps), the way `ollama ps` says it: "CPU" when nothing is
    in video memory. ZETA RAYS ships no GPU backend switched on (the service
    has OLLAMA_VULKAN=0 and no access to /dev/dri unless the experimental
    switch of the zeta-ai-tier generator is used), so this says "CPU"; it
    reads the real figures so that it stays true if that changes."""
    if vram_gb <= 0.01:
        return "CPU"
    if gb <= 0 or vram_gb >= gb * 0.99:
        return "GPU"
    return "CPU/GPU %d%%/%d%%" % (round(100 * (gb - vram_gb) / gb), round(100 * vram_gb / gb))


def loaded_models() -> list[dict]:
    """Models currently in memory: name, RAM/VRAM used (GB), where they run
    ("processor"), expiry, and "engine" ("ollama", or "core" / "colibri" for
    the model ZETA CORE's engine or Colibri holds for this user)."""
    out = []
    try:
        from .providers import core
        st = core.engine_status()
        if st:
            from . import engines
            out.append({"name": engines.name_for_file(st["model_path"]) or
                        os.path.basename(st["model_path"]), "gb": core.engine_rss_gb(),
                        "vram_gb": 0.0, "processor": "CPU", "expires": "", "engine": "core"})
    except Exception:  # noqa: BLE001 - the engine's state is a nice-to-have here
        pass
    try:
        from .providers import colibri
        st = colibri.status() if os.path.isfile(colibri.RUN_FILE) else None
        if st:
            from . import engines
            out.append({"name": engines.name_for_file(st["model_path"]) or
                        os.path.basename(st["model_path"]), "gb": colibri.rss_gb(),
                        "vram_gb": 0.0, "processor": "CPU", "expires": "", "engine": "colibri"})
    except Exception:  # noqa: BLE001
        pass
    try:
        data = _get("/api/ps").get("models", [])
    except (OSError, ValueError):
        return out
    for m in data:
        gb, vram = (m.get("size") or 0) / 1e9, (m.get("size_vram") or 0) / 1e9
        out.append({"name": m.get("name", ""), "gb": gb, "vram_gb": vram,
                    "processor": processor(gb, vram), "expires": m.get("expires_at", ""),
                    "engine": "ollama"})
    return out


def show(name: str, timeout: float = 2.0):
    """Ollama's description of an installed model (/api/show): capabilities,
    model_info (context length...), details. None when Ollama does not
    answer or the model is not installed (models.model_info then falls back
    to its name lists)."""
    try:
        with _request("POST", "/api/show", {"model": name}, timeout) as r:
            data = json.loads(r.read(4 * 1024 * 1024).decode("utf-8"))
    except (OSError, ValueError):            # urllib's HTTPError is an OSError
        return None
    return data if isinstance(data, dict) else None


def service_settings() -> dict:
    """What ollama.service runs with now (systemd's view, no password
    needed): {"memory_high_gb", "memory_max_gb" (0 = no limit or unknown),
    "kv_cache" ("f16" when Ollama's default), "vulkan" (bool)}. The values
    come from the unit and from the zeta-ai-tier generator's drop-in."""
    out = {"memory_high_gb": 0.0, "memory_max_gb": 0.0, "kv_cache": "f16", "vulkan": False}
    try:
        p = subprocess.run(["systemctl", "show", "ollama", "-p", "MemoryHigh", "-p", "MemoryMax",
                            "-p", "Environment"], capture_output=True, text=True, timeout=3)
    except (OSError, subprocess.SubprocessError):
        return out
    return parse_service_show(p.stdout, out)


def parse_service_show(text: str, out: dict | None = None) -> dict:
    """The fields of `systemctl show ollama -p MemoryHigh -p MemoryMax -p
    Environment` (see service_settings)."""
    out = dict(out or {"memory_high_gb": 0.0, "memory_max_gb": 0.0, "kv_cache": "f16",
                       "vulkan": False})
    for line in (text or "").splitlines():
        key, _, value = line.partition("=")
        if key in ("MemoryHigh", "MemoryMax"):
            name = "memory_high_gb" if key == "MemoryHigh" else "memory_max_gb"
            out[name] = int(value) / 1e9 if value.isdigit() else 0.0
        elif key == "Environment":
            for item in value.split():
                k, _, v = item.strip('"').partition("=")
                if k == "OLLAMA_KV_CACHE_TYPE" and v:
                    out["kv_cache"] = v
                elif k == "OLLAMA_VULKAN":
                    out["vulkan"] = v not in ("", "0", "false")
    return out


def process_resources() -> dict:
    """Memory and CPU of the Ollama processes (server and model runner)."""
    tot_rss, cpu = 0, 0.0
    try:
        import psutil
        for p in psutil.process_iter(["name", "memory_info", "cpu_percent"]):
            n = (p.info.get("name") or "").lower()
            if n.startswith("ollama") or n in ("llama-server", "ollama_llama_server"):
                tot_rss += getattr(p.info.get("memory_info"), "rss", 0) or 0
                cpu += p.info.get("cpu_percent") or 0.0
    except Exception:  # noqa: BLE001 - nice-to-have figure: if missing, zero
        pass
    return {"ram_gb": tot_rss / 1e9, "cpu": cpu}


def free_memory() -> int:
    """Unload the loaded models from memory (they stay installed), in Ollama,
    in ZETA CORE's engine and in Colibri."""
    n = 0
    for m in loaded_models():
        if m.get("engine") == "core":
            from .providers import core
            n += 1 if core.stop() else 0
            continue
        if m.get("engine") == "colibri":
            from .providers import colibri
            n += 1 if colibri.stop() else 0
            continue
        try:
            _request("POST", "/api/generate", {"model": m["name"], "keep_alive": 0}, 20).read()
            n += 1
        except (OSError, ValueError):
            pass
    return n


def free_others(engine: str) -> None:
    """After a change of engine: the engines that stop answering free their
    memory now (the new one loads with the next question)."""
    from .providers import colibri, core
    if engine != "core":
        core.stop()
    if engine != "colibri":
        colibri.stop()
    if engine != "ollama":
        for m in loaded_models():
            if m.get("engine") not in ("core", "colibri"):
                try:
                    _request("POST", "/api/generate", {"model": m["name"], "keep_alive": 0}, 20).read()
                except (OSError, ValueError):
                    pass


def remove(name: str) -> tuple[bool, str]:
    try:
        _request("DELETE", "/api/delete", {"model": name}, 60).read()
        return True, tr("Model {name} removed.").format(name=name)
    except urllib.error.HTTPError as e:
        return False, tr("Ollama refused: {reason}").format(
            reason=e.read().decode("utf-8", "replace")[:200])
    except OSError as e:
        return False, tr("Ollama isn't responding ({error}).").format(error=e)


def download(name: str, progress=None, should_stop=None) -> tuple[bool, str]:
    """Download a model from the Ollama library (ollama.com/library).

    progress(text, fraction 0..1 or None) is called as it progresses;
    should_stop() -> True stops the download (the rest is resumed next time:
    Ollama keeps the parts already downloaded).
    """
    from . import models, resources
    name = name.strip()
    if not name or any(c.isspace() for c in name):
        return False, tr("Invalid model name (example: qwen3:1.7b).")
    if models.is_cloud(name):
        return False, tr("“{name}” is a cloud model: it would run on ollama.com, not on this "
                         "computer. ZETA RAYS uses local models only.").format(name=name)
    try:
        resp = _request("POST", "/api/pull", {"model": name, "stream": True}, 3600)
    except urllib.error.HTTPError as e:
        return False, tr("Ollama refused: {reason}").format(
            reason=e.read().decode("utf-8", "replace")[:200])
    except OSError as e:
        return False, tr("Ollama isn't responding ({error}).").format(error=e)
    checked = False
    try:
        for line in resp:
            if should_stop and should_stop():
                resp.close()
                return False, tr("Download stopped: resuming it picks up where it left off.")
            try:
                d = json.loads(line.decode("utf-8"))
            except ValueError:
                continue
            if d.get("error"):
                return False, tr("Error: {error}").format(error=d["error"])
            tot, done = d.get("total"), d.get("completed")
            if tot and tot > 200e6 and not checked:
                # the weights: check disk and memory before downloading them
                checked = True
                problem = _fit_problem(tot / 1e9, resources, MODELS_DIR,
                                       models.loaded_gb(name, tot / 1e9))
                if problem:
                    resp.close()
                    return False, problem
            fraction = (done / tot) if tot and done is not None else None
            if progress:
                text = d.get("status", "")
                if fraction is not None:
                    text = tr("{status}  {percent} of {size} GB").format(
                        status=text, percent="%.0f%%" % (fraction * 100), size="%.1f" % (tot / 1e9))
                progress(text, fraction)
            if d.get("status") == "success":
                done = tr("Model {name} downloaded.").format(name=name)
                if models.kv_cache_for(name) == "f16" and service_settings()["kv_cache"] != "f16":
                    # Ollama has one cache type for all models; the
                    # generator zeta-ai-tier picks f16 at the next start
                    done += " " + tr("It gives its best answers after the computer restarts: "
                                     "ZETA RAYS then adapts the AI service to this model.")
                return True, done
    except OSError as e:
        return False, tr("Download interrupted ({error}).").format(error=e)
    finally:
        resp.close()
    return False, tr("Download not completed.")


MODELS_DIR = "/usr/share/ollama/.ollama/models"


def _fit_problem(gb: float, resources, folder: str, loaded: float = 0.0,
                 service_max: float | None = None) -> str:
    """Why a model of this size should not be downloaded here, or "".
    `loaded`: what it takes once loaded (0 = estimated from the file);
    `service_max`: the memory limit of ollama.service in GB (None = ask
    systemd, 0 = none): a model above it would be stopped at every load."""
    try:
        free = shutil.disk_usage(folder if os.path.isdir(folder) else "/").free / 1e9
    except OSError:
        free = 0.0
    if free and free < gb + 2.0:
        return tr("Not enough disk space for this model: it needs {need} GB, {free} GB are "
                  "free.").format(need="%.1f" % (gb + 2.0), free="%.1f" % free)
    ram = resources.nominal_memory_gb()
    need = loaded or resources.model_memory_gb(gb)
    if ram and need > ram - 2.5:
        return tr("This model is too large for this computer: it needs about {need} GB of "
                  "memory, the computer has {ram} GB.").format(
            need="%.1f" % need, ram="%.0f" % ram)
    if service_max is None:
        service_max = service_settings()["memory_max_gb"]
    if service_max and need > service_max:
        return tr("This model is too large for this computer: it needs about {need} GB of "
                  "memory, and the AI service may use at most {limit} GB here, so that the "
                  "desktop stays responsive.").format(need="%.1f" % need,
                                                      limit="%.1f" % service_max)
    return ""


def service(operation: str) -> tuple[bool, str]:
    """Start, stop or restart the service (asks for the password: pkexec)."""
    if operation not in ("start", "stop", "restart"):
        return False, tr("Unknown action.")
    try:
        p = subprocess.run(["pkexec", "systemctl", operation, "ollama"],
                           capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.SubprocessError) as e:
        return False, str(e)
    if p.returncode == 0:
        return True, {"start": tr("Ollama started."), "stop": tr("Ollama stopped."),
                      "restart": tr("Ollama restarted.")}[operation]
    if p.returncode in (126, 127):
        return False, tr("Operation canceled.")
    return False, (p.stderr or tr("Error")).strip()[:200]
