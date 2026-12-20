# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA CORE provider: the local model through ZETA's own engine.

The engine is the llama.cpp server Ollama ships (engines.LLAMA_SERVER), run
by the user service zeta-ai-engine.service (/usr/libexec/zeta-ai-engine)
with the same settings Ollama uses. It listens on a socket in the user's
runtime folder, never on the network: no other user and no web page can
reach it. Models, their list and the downloads stay Ollama's (this class
inherits all of that from OllamaProvider); only the questions go to the
engine.

What it adds:
  - The parked start: after the model has read the system prompt, its state
    (14-24 MB) is saved to ~/.cache/zeta/engine/park and restored the next
    time the engine loads that model. The first reply after a pause comes
    about three times sooner (measured: 7.0 -> 2.4 s, 8.1 -> 2.5 s).
  - One model in memory at a time across both engines: before the engine
    loads a model, any model Ollama holds is unloaded, and when the engine
    can't start, it is stopped and Ollama answers instead.
  - The engine stops by itself after the same idle time Ollama would keep the
    model (resources.keep_alive): nothing stays in memory for nothing.
"""
from __future__ import annotations

import hashlib
import http.client
import json
import os
import socket
import subprocess
import threading
import time
from typing import Callable

from i18n import tr

from .base import (CONNECT_TIMEOUT, Canceled, CancelToken, Message, ProviderError, Reply)
from .ollama import OllamaProvider
from .. import engines, models, planner, resources

SERVICE = "zeta-ai-engine.service"
RUNNER = "/usr/libexec/zeta-ai-engine"
STATE_DIR = os.path.expanduser("~/.cache/zeta/engine")
RUN_FILE = os.path.join(STATE_DIR, "run.json")
LAST_USE = os.path.join(STATE_DIR, "last-use")
STATUS_FILE = os.path.join(STATE_DIR, "status.json")
PARK_DIR = os.path.join(STATE_DIR, "park")
PARK_KEEP = 4
TOUCH_EVERY = 30.0          # seconds: a long answer keeps the engine from its idle stop


def private_dirs(*dirs: str) -> None:
    """Folders only this user can read (the engine's state and its park)."""
    for d in dirs:
        os.makedirs(d, mode=0o700, exist_ok=True)
        try:
            os.chmod(d, 0o700)
        except OSError:
            pass


def socket_path() -> str:
    runtime = os.environ.get("XDG_RUNTIME_DIR") or "/run/user/%d" % os.getuid()
    return os.path.join(runtime, "zeta", "ai-engine.sock")


class EngineDown(ProviderError):
    """The engine could not start: Ollama answers instead."""

    def __init__(self, message: str):
        super().__init__(message, retryable=True, kind="network")


class EngineGone(EngineDown):
    """The engine was there a moment ago and isn't any more (idle stop, Free
    Memory, a crash), before a single word of the reply: start it again."""


class _UnixConnection(http.client.HTTPConnection):
    def __init__(self, path: str, read_timeout: float, token: CancelToken | None):
        super().__init__("localhost", timeout=CONNECT_TIMEOUT)
        self._path = path
        self._read_timeout = read_timeout
        self._token = token

    def connect(self):
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(CONNECT_TIMEOUT)
        try:
            s.connect(self._path)
        except OSError:
            s.close()
            raise
        s.settimeout(self._read_timeout)
        self.sock = s
        if self._token is not None:
            self._token.register(s)


def _call(method: str, path: str, payload=None, timeout: float = 3.0):
    """A short request to the engine: (status, decoded JSON or None)."""
    conn = _UnixConnection(socket_path(), timeout, None)
    try:
        body = json.dumps(payload).encode() if payload is not None else None
        conn.request(method, path, body=body,
                     headers={"content-type": "application/json"} if body else {})
        resp = conn.getresponse()
        data = resp.read(1 << 20)
        try:
            return resp.status, json.loads(data.decode("utf-8")) if data else None
        except ValueError:
            return resp.status, None
    finally:
        conn.close()


def engine_status() -> dict | None:
    """What the running engine holds ({"model_path", "n_ctx"}), or None."""
    try:
        code, data = _call("GET", "/props", timeout=2.0)
    except (OSError, http.client.HTTPException):
        return None
    if code != 200 or not isinstance(data, dict):
        return None
    gen = data.get("default_generation_settings") or {}
    return {"model_path": data.get("model_path", ""),
            "n_ctx": int(gen.get("n_ctx") or data.get("n_ctx") or 0),
            "vision": bool((data.get("modalities") or {}).get("vision"))}


def running() -> bool:
    return engine_status() is not None


def runner_pid_file(name: str = "ai-engine") -> str:
    runtime = os.environ.get("XDG_RUNTIME_DIR") or "/run/user/%d" % os.getuid()
    return os.path.join(runtime, "zeta", name + ".pid")


def stop_runner(unit: str, runner: str, pid_file: str, wait: float = 12.0) -> None:
    """Stop an engine runner: through the user's service manager, and also
    the runner started without one (a session with no `systemctl --user`),
    found by its pid file and checked (this user's, this program) first."""
    try:
        subprocess.run(["systemctl", "--user", "stop", unit], capture_output=True, timeout=15)
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        with open(pid_file) as f:
            pid = int(f.read(16).strip())
        if os.stat("/proc/%d" % pid).st_uid != os.getuid():
            return
        with open("/proc/%d/cmdline" % pid, "rb") as f:
            if runner.encode() not in f.read(512).split(b"\0"):
                return
        os.kill(pid, 15)
    except (OSError, ValueError):
        return
    end = time.monotonic() + wait
    while time.monotonic() < end and os.path.exists("/proc/%d" % pid):
        time.sleep(0.1)


def stop() -> bool:
    """Stop the engine (the model leaves the memory). True if it was running."""
    was = os.path.exists(socket_path())
    stop_runner(SERVICE, RUNNER, runner_pid_file("ai-engine"))
    return was


def engine_rss_gb(program: str = engines.LLAMA_SERVER) -> float:
    """Memory this user's engine (`program`) uses now, in GB; 0.0 when it is
    not running."""
    total = 0
    try:
        for pid in os.listdir("/proc"):
            if not pid.isdigit():
                continue
            try:
                with open("/proc/%s/cmdline" % pid, "rb") as f:
                    cmd = f.read(256)
                if not cmd.startswith(program.encode()) or os.stat("/proc/" + pid).st_uid != os.getuid():
                    continue
                with open("/proc/%s/status" % pid) as f:
                    for line in f:
                        if line.startswith("VmRSS:"):
                            total += int(line.split()[1]) * 1024
            except (OSError, ValueError):
                continue
    except OSError:
        pass
    return total / 1e9


class CoreProvider(OllamaProvider):
    """ZETA CORE: Ollama's models, ZETA's engine."""

    engine = engines.CORE
    _lock = threading.Lock()
    # 5.0 True for a question about a picture (intelligence/vision.py): the
    # engine then loads the model's image part too
    vision = False

    def __init__(self, config):
        super().__init__(config)
        # which engine really answered the last question (Ollama after a failure)
        self.answered_by = self.engine

    # --- what the engine must run ------------------------------------------------
    def _want(self) -> dict:
        name = self._model()
        gguf = engines.gguf_path(name)
        if not gguf:
            raise EngineDown(tr("ZETA CORE can't find the file of {model}.").format(model=name))
        ctx = self.config.context or models.context_size()
        limit = models.context_limit(name)
        if limit > 0:
            ctx = min(ctx, limit)
        from .. import ollama_manager
        import shutil
        # the cache type the AI tier gave Ollama (q8_0 up to 16 GB, f16 above);
        # q8_0 where systemd can't be asked (half the memory, same answers)
        kv = (ollama_manager.service_settings().get("kv_cache") if shutil.which("systemctl")
              else "") or "q8_0"
        if models.kv_cache_for(name) == "f16":
            kv = "f16"
        hw = models.machine()
        threads = planner.physical_cores()
        if hw.profile == "low-power":
            threads = os.cpu_count() or threads
        return {"model": name, "gguf": gguf, "ctx": int(ctx), "kv": kv, "threads": int(threads),
                "socket": socket_path(), "park": PARK_DIR,
                "idle": _seconds(self.KEEP_ALIVE),
                "mmproj": _projector(name) if self.vision else ""}

    def _touch(self, idle: int | None = None) -> None:
        try:
            private_dirs(STATE_DIR)
            with open(LAST_USE, "w") as f:
                f.write(str(int(idle if idle is not None else _seconds(self.KEEP_ALIVE))))
        except OSError:
            pass

    # --- transport (Colibri overrides these three) ---------------------------------
    def _short(self, method: str, path: str, payload=None, timeout: float = 3.0):
        return _call(method, path, payload, timeout)

    def _status(self) -> dict | None:
        return engine_status()

    def _stop(self) -> bool:
        return stop()

    def _already_loaded(self) -> bool:
        st = self._status()
        if not st:
            return False
        try:
            return os.path.realpath(st["model_path"]) == os.path.realpath(
                engines.gguf_path(self._model()))
        except OSError:
            return False

    def _ensure(self) -> bool:
        """Start the engine with the right model if needed. True when it
        was (re)started now (the parked start is then restored)."""
        with CoreProvider._lock:
            want = self._want()
            st = self._status()
            if st and os.path.realpath(st["model_path"]) == os.path.realpath(want["gguf"]) \
                    and (not st["n_ctx"] or st["n_ctx"] == want["ctx"]) \
                    and (not want.get("mmproj") or st.get("vision")):
                self._touch(want["idle"])
                return False
            # one model in memory at a time: whatever Ollama holds goes first
            try:
                from .. import ollama_manager
                if ollama_manager.loaded_models():
                    ollama_manager.free_memory()
            except Exception:  # noqa: BLE001 - Ollama stopped: nothing to free
                pass
            private_dirs(STATE_DIR, PARK_DIR)
            from system import atomic_file
            with atomic_file(RUN_FILE) as f:
                json.dump(want, f)
            try:
                os.unlink(STATUS_FILE)
            except OSError:
                pass
            self._touch(want["idle"])
            self._start_service()
            self._wait_ready(want)
            self._restore_park(want)
            return True

    service, runner, status_file = SERVICE, RUNNER, STATUS_FILE

    def _start_service(self) -> None:
        try:
            p = subprocess.run(["systemctl", "--user", "restart", "--no-block", self.service],
                               capture_output=True, timeout=10)
            started = p.returncode == 0
        except (OSError, subprocess.SubprocessError):
            started = False
        if not started and os.access(self.runner, os.X_OK):
            # no user service manager (a bare SSH or a test session)
            subprocess.Popen([self.runner], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True)

    def _wait_ready(self, want: dict) -> None:
        file_gb = os.path.getsize(want["gguf"]) / 1e9
        limit = max(60.0, file_gb * 25.0)
        start = time.monotonic()
        token = self.cancel_token
        while time.monotonic() - start < limit:
            if token is not None and token.canceled:
                raise Canceled()
            try:
                code, data = self._short("GET", "/health", timeout=2.0)
                if code == 200:
                    return
            except (OSError, http.client.HTTPException):
                pass
            failure = _read_status(self.status_file)
            if failure:
                raise EngineDown(failure)
            time.sleep(0.15)
        self._stop()
        raise EngineDown(tr("ZETA CORE didn't load the model within {seconds} seconds.").format(
            seconds=int(limit)))

    # --- the parked start (system prompt already read) ------------------------
    def _park_name(self, want: dict) -> str:
        from ..registry import current_system_prompt
        key = "\0".join([os.path.basename(want["gguf"]), str(want["ctx"]), want["kv"],
                         current_system_prompt()])
        return hashlib.sha256(key.encode("utf-8")).hexdigest()[:20] + ".bin"

    def _restore_park(self, want: dict) -> None:
        name = self._park_name(want)
        if not os.path.isfile(os.path.join(PARK_DIR, name)):
            return
        try:
            self._short("POST", "/slots/0?action=restore", {"filename": name}, timeout=20.0)
            os.utime(os.path.join(PARK_DIR, name))
        except (OSError, http.client.HTTPException):
            pass

    def _parked(self, want: dict) -> bool:
        return os.path.isfile(os.path.join(PARK_DIR, self._park_name(want)))

    def _save_park(self) -> None:
        """Park the slot right after _warm(): it then holds the system prompt
        only (persona and rules), never a question or an answer of the user."""
        try:
            want = self._want()
        except ProviderError:
            return
        name = self._park_name(want)
        path = os.path.join(PARK_DIR, name)
        if os.path.isfile(path):
            return
        try:
            code, _ = self._short("POST", "/slots/0?action=save", {"filename": name}, timeout=20.0)
        except (OSError, http.client.HTTPException):
            return
        if code == 200:
            try:
                os.chmod(path, 0o600)
            except OSError:
                pass
            _prune_park()

    # --- requests ----------------------------------------------------------------
    def _open(self, url: str, payload: dict, headers: dict, streaming: bool):
        """Like Provider._open, through the engine's socket. `url` is a path."""
        read, total = self._limits(streaming)
        parent = self.cancel_token
        token = parent.child() if parent is not None else CancelToken()
        timer = threading.Timer(total, token.cancel, args=("deadline",))
        timer.daemon = True
        timer.start()
        conn = _UnixConnection(socket_path(), read, token)
        try:
            if token.canceled:
                raise Canceled()
            conn.request("POST", url, body=json.dumps(payload).encode("utf-8"), headers=headers)
            resp = conn.getresponse()
        except Canceled:
            timer.cancel()
            token.close()
            conn.close()
            raise
        except (FileNotFoundError, ConnectionRefusedError) as e:
            # nothing was sent: the engine went away after _ensure() saw it
            timer.cancel()
            token.close()
            conn.close()
            raise EngineGone(str(e)) from None
        except (TimeoutError, OSError, http.client.HTTPException) as e:
            timer.cancel()
            token.close()
            conn.close()
            raise self._interrupted(token, e, False, read, total) from None
        if resp.status >= 400:
            body = resp.read(64 * 1024).decode("utf-8", "replace")
            timer.cancel()
            token.close()
            conn.close()
            raise self._http_error(resp.status, body, resp.headers)
        return resp, token, timer, (read, total)

    def _payload(self, messages: list[Message], stream: bool, max_tokens: int | None = None,
                 temperature: float | None = None) -> dict:
        name = self._model()
        p = {"model": name, "messages": with_images(self._messages(messages)), "stream": stream,
             "cache_prompt": True,
             "temperature": self.config.temperature if temperature is None else temperature,
             "max_tokens": max_tokens or self.config.max_tokens or self.MAX_TOKEN}
        params = engines.model_params(name)
        for key in ("top_k", "top_p", "min_p", "repeat_penalty", "presence_penalty"):
            if isinstance(params.get(key), (int, float)):
                p[key] = params[key]
        if isinstance(params.get("stop"), list):
            p["stop"] = [s for s in params["stop"] if isinstance(s, str)][:8]
        if models.thinks(name):
            p["chat_template_kwargs"] = {"enable_thinking": False}
        if stream:
            p["stream_options"] = {"include_usage": True}
        return p

    def _record(self, timings: dict | None) -> None:
        t = timings or {}
        try:
            if self.service == SERVICE:
                # the graphics card's trial (6.0): judged against the speeds
                # measured before this answer
                from system import gpu
                gpu.judge(self._model(), int(t.get("predicted_n") or 0),
                          (t.get("predicted_ms") or 0) / 1000, resources.model_speeds)
            resources.record_speed(int(t.get("prompt_n") or 0), (t.get("prompt_ms") or 0) / 1000,
                                   int(t.get("predicted_n") or 0), (t.get("predicted_ms") or 0) / 1000,
                                   model=self._model())
        except (TypeError, ValueError):
            pass

    def _ollama(self) -> OllamaProvider:
        """Plain Ollama for this question (same settings, same Stop button)."""
        import dataclasses
        o = OllamaProvider(dataclasses.replace(self.config, label="Ollama"))
        o.cancel_token, o.timeout = self.cancel_token, self.timeout
        return o

    def _next(self) -> OllamaProvider:
        """Who answers when this engine can't (Colibri: ZETA CORE)."""
        return self._ollama()

    def _fallback(self, error: ProviderError):
        """ZETA CORE can't answer: Ollama answers this question."""
        self._stop()
        self.answered_by = engines.OLLAMA
        try:
            private_dirs(os.path.dirname(self.status_file))
            with open(os.path.join(os.path.dirname(self.status_file), "fallback.json"), "w") as f:
                json.dump({"time": int(time.time()), "reason": str(error)}, f)
        except OSError:
            pass

    def _check_memory(self) -> None:
        # a copy of the model Ollama holds is freed by _ensure() before the
        # engine loads it: that memory counts as available
        if OllamaProvider._already_loaded(self):
            return
        # 5.0 the engine's own model, when it is another one, leaves before
        # this one loads (one runner per user): its memory counts as free too
        # (the chat model and the vision model take turns on 8 GB)
        if not self._already_loaded() and running():
            if resources.memory_for_model(max(0.1, self._model_gb() - engine_rss_gb())):
                return
        super()._check_memory()

    def _start(self) -> None:
        """_ensure(), and after a fresh start with no parked prompt yet: read
        the system prompt alone and park it (the next start restores it)."""
        if self._ensure():
            try:
                want = self._want()
                if not self._parked(want) and self._warm():
                    self._save_park()
            except ProviderError:
                pass

    def _run(self, ask: Callable[[], Reply], other: Callable[[OllamaProvider], Reply]) -> Reply:
        """Ask the engine; start it again once if it went away before
        answering; else the next engine answers this question."""
        for attempt in (1, 2):
            try:
                self._start()
                self.answered_by = self.engine
                return ask()
            except EngineGone as e:
                if attempt == 2:
                    error = e
                    break
            except EngineDown as e:
                error = e
                break
        self._fallback(error)
        nxt = self._next()
        out = other(nxt)
        self.answered_by = getattr(nxt, "answered_by", engines.OLLAMA)
        return out

    def chat(self, messages: list[Message]) -> Reply:
        self._check_memory()
        return self._run(lambda: self._chat(messages), lambda p: p.chat(messages))

    def stream(self, messages: list[Message], on_text: Callable[[str], None]) -> Reply:
        self._check_memory()
        return self._run(lambda: self._stream(messages, on_text), lambda p: p.stream(messages, on_text))

    def _chat(self, messages: list[Message]) -> Reply:
        data = self._post("/v1/chat/completions", self._payload(messages, False),
                          {"content-type": "application/json"})
        self._touch()
        choice = (data.get("choices") or [{}])[0]
        reply = Reply(text=(choice.get("message") or {}).get("content") or "")
        usage = data.get("usage") or {}
        reply.input_tokens = int(usage.get("prompt_tokens") or 0)
        reply.output_tokens = int(usage.get("completion_tokens") or 0)
        self._record(data.get("timings"))
        return reply

    def _stream(self, messages: list[Message], on_text: Callable[[str], None]) -> Reply:
        reply = Reply()
        timings = None
        touched = time.monotonic()
        for raw in self._post_stream("/v1/chat/completions", self._payload(messages, True),
                                     {"content-type": "application/json"}):
            if time.monotonic() - touched > TOUCH_EVERY:
                self._touch()
                touched = time.monotonic()
            line = raw.decode("utf-8", "replace").strip()
            if not line.startswith("data:"):
                continue
            line = line[5:].strip()
            if line == "[DONE]":
                break
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if ev.get("error"):
                raise self._stream_failed(ev.get("error"))
            for ch in ev.get("choices") or []:
                chunk = (ch.get("delta") or {}).get("content") or ""
                if chunk:
                    reply.text += chunk
                    on_text(chunk)
            if ev.get("usage"):
                reply.input_tokens = int(ev["usage"].get("prompt_tokens") or reply.input_tokens)
                reply.output_tokens = int(ev["usage"].get("completion_tokens") or reply.output_tokens)
            if ev.get("timings"):
                timings = ev["timings"]
        self._touch()
        self._record(timings)
        return reply

    def structured(self, messages: list[dict], schema: dict, max_tokens: int = 120,
                   timeout: float = 20.0) -> dict | None:
        """A JSON answer that follows `schema` (the agent's model chooser)."""
        try:
            self._check_memory()
            self._start()
        except EngineDown as e:
            self._fallback(e)
            return self._next().structured(messages, schema, max_tokens, timeout)
        except Exception:  # noqa: BLE001 - no room, no answer: the caller decides
            return None
        payload = {"model": self._model(), "messages": messages, "stream": False, "temperature": 0,
                   "cache_prompt": True,
                   "max_tokens": max_tokens,
                   "response_format": {"type": "json_schema",
                                       "json_schema": {"name": "answer", "schema": schema}}}
        if models.thinks(self._model()):
            payload["chat_template_kwargs"] = {"enable_thinking": False}
        try:
            code, data = self._short("POST", "/v1/chat/completions", payload, timeout=timeout)
        except (OSError, http.client.HTTPException):
            return None
        self._touch()
        if code != 200 or not isinstance(data, dict):
            return None
        text = ((data.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
        try:
            out = json.loads(text)
        except ValueError:
            return None
        return out if isinstance(out, dict) else None

    def preload(self) -> bool:
        """Load the model and read the system prompt now (or restore it from
        the parked start), so the first question only costs its own words."""
        if not resources.memory_for_model(self._model_gb()) and not self._already_loaded() \
                and not OllamaProvider._already_loaded(self):
            return False
        try:
            fresh = self._ensure()
        except ProviderError as e:
            if isinstance(e, EngineDown):
                self._fallback(e)
                return self._next().preload()
            return False
        if fresh:
            if not self._warm():
                return False
            self._save_park()
        return True

    def _warm(self) -> bool:
        """Read the system prompt once, so the first question finds it ready."""
        from ..registry import current_system_prompt
        try:
            self._short("POST", "/v1/chat/completions",
                        {"model": self._model(),
                         "messages": [{"role": "system", "content": current_system_prompt()},
                                      {"role": "user", "content": "ok"}],
                         "max_tokens": 1, "temperature": 0, "cache_prompt": True,
                         **({"chat_template_kwargs": {"enable_thinking": False}}
                            if models.thinks(self._model()) else {})}, timeout=300.0)
        except (OSError, http.client.HTTPException):
            return False
        return True

    def unload(self) -> bool:
        return self._stop()

    def test(self, timeout: float = 25.0) -> tuple[bool, str]:
        ok, msg = super().test(timeout)
        if not ok:
            return ok, msg
        if not engines.gguf_path(self._model()):
            return False, tr("ZETA CORE can't find the file of {model}.").format(model=self._model())
        if self._already_loaded():
            return True, tr("ZETA CORE ready, model {model} already in memory (instant "
                            "replies).").format(model=self._model())
        return True, tr("ZETA CORE ready, model {model}. The first reply loads it into "
                        "memory.").format(model=self._model())


def _projector(name: str) -> str:
    """The image part the engine loads (vision.engine_projector: a faster
    copy when Ollama's file holds BF16 weights)."""
    from .. import vision
    return vision.engine_projector(name)


def with_images(messages: list[dict]) -> list[dict]:
    """Ollama's message form ({"images": [base64]}) as the engine reads it:
    the text and the pictures as parts of the content (5.0, vision.py)."""
    out = []
    for m in messages:
        images = m.get("images") if isinstance(m, dict) else None
        if not images:
            out.append(m)
            continue
        parts = [{"type": "image_url", "image_url": {"url": "data:%s;base64,%s" % (_mime(i), i)}}
                 for i in images]
        parts.append({"type": "text", "text": m.get("content", "")})
        out.append({"role": m.get("role", "user"), "content": parts})
    return out


def _mime(b64: str) -> str:
    """The type of a base64 picture, from its first bytes."""
    return "image/png" if b64.startswith("iVBOR") else "image/jpeg"


def _seconds(keep: str) -> int:
    """"5m" -> 300, "2h" -> 7200, "30s" -> 30."""
    try:
        unit = keep[-1]
        n = float(keep[:-1])
        return int(n * {"s": 1, "m": 60, "h": 3600}.get(unit, 60))
    except (ValueError, IndexError):
        return 300


def _read_status(path: str = STATUS_FILE) -> str:
    """The runner's reason when the engine failed to start, or ""."""
    try:
        with open(path) as f:
            data = json.load(f)
        return str(data.get("error") or "") if isinstance(data, dict) else ""
    except (OSError, ValueError):
        return ""


def _prune_park() -> None:
    try:
        files = sorted((os.path.getmtime(os.path.join(PARK_DIR, n)), n)
                       for n in os.listdir(PARK_DIR) if n.endswith(".bin"))
    except OSError:
        return
    for _t, n in files[:-PARK_KEEP]:
        try:
            os.unlink(os.path.join(PARK_DIR, n))
        except OSError:
            pass
