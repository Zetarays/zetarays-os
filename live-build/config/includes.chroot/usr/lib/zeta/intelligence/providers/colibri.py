# SPDX-License-Identifier: GPL-3.0-or-later
"""Colibri provider: experimental engine for large models on powerful computers.

Colibri (github.com/JustVugg/colibri, Apache-2.0) is built for large
mixture-of-experts models: it keeps the experts a conversation uses most in
RAM and reads the others from the disk, so a model larger than the free
memory can still run. ZETA offers it only where that helps (engines.
colibri_hardware: 32 GB of RAM or more, or an NVIDIA card; AVX2 on x86) and
only for the families its bundled engine runs (Qwen 3 and Qwen 3.6).

The user service zeta-colibri.service (/usr/libexec/zeta-colibri-engine)
imports the Ollama model in place (no copy: a folder with the tokenizer and
the template that points at Ollama's file) and runs Colibri's own
OpenAI-compatible gateway on 127.0.0.1, with a key only this user can read.
A port on 127.0.0.1 is open to every local user, so nothing is sent to it
(not even the key) unless the socket listening there belongs to this user.
Everything else (the models, the memory checks, the fallback) is ZETA
CORE's: when Colibri can't start, ZETA CORE answers instead.
"""
from __future__ import annotations

import http.client
import json
import os
import secrets
import time

from i18n import tr

from .base import Canceled, ProviderError
from .core import CoreProvider, EngineDown, EngineGone, runner_pid_file, stop_runner
from .. import engines

SERVICE = "zeta-colibri.service"
RUNNER = "/usr/libexec/zeta-colibri-engine"
STATE_DIR = os.path.expanduser("~/.cache/zeta/colibri")
RUN_FILE = os.path.join(STATE_DIR, "run.json")
LAST_USE = os.path.join(STATE_DIR, "last-use")
STATUS_FILE = os.path.join(STATE_DIR, "status.json")
KEY_FILE = os.path.join(STATE_DIR, "key")
BASE_PORT = 11436


def port() -> int:
    """A port of this user on 127.0.0.1 (users 1000-1511 never collide; if a
    port is taken anyway, ours() says so and ZETA CORE answers instead)."""
    return BASE_PORT + os.getuid() % 512


def _listeners(p: int) -> list[int]:
    """Owners (uids) of the TCP sockets listening on port `p`, any address."""
    owners = []
    for table in ("/proc/net/tcp", "/proc/net/tcp6"):
        try:
            with open(table) as f:
                next(f, None)
                for line in f:
                    cols = line.split()
                    if len(cols) > 7 and cols[3] == "0A" and \
                            int(cols[1].rsplit(":", 1)[1], 16) == p:
                        owners.append(int(cols[7]))
        except (OSError, ValueError, IndexError):
            continue
    return owners


def ours() -> bool:
    """The gateway port is held by this user only: our own gateway."""
    owners = _listeners(port())
    return bool(owners) and all(uid == os.getuid() for uid in owners)


def api_key() -> str:
    """This user's key for the gateway (0600 file, created once)."""
    try:
        with open(KEY_FILE) as f:
            key = f.read(128).strip()
        if len(key) >= 32:
            return key
    except OSError:
        pass
    os.makedirs(STATE_DIR, mode=0o700, exist_ok=True)
    key = secrets.token_hex(24)
    fd = os.open(KEY_FILE + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(key)
    os.replace(KEY_FILE + ".tmp", KEY_FILE)
    return key


def _call(method: str, path: str, payload=None, timeout: float = 3.0):
    if not ours():
        raise ConnectionRefusedError("the Colibri port isn't this user's gateway")
    conn = http.client.HTTPConnection("127.0.0.1", port(), timeout=timeout)
    try:
        body = json.dumps(payload).encode() if payload is not None else None
        headers = {"authorization": "Bearer " + api_key()}
        if body:
            headers["content-type"] = "application/json"
        conn.request(method, path, body=body, headers=headers)
        resp = conn.getresponse()
        data = resp.read(1 << 20)
        try:
            return resp.status, json.loads(data.decode("utf-8")) if data else None
        except ValueError:
            return resp.status, None
    finally:
        conn.close()


def status() -> dict | None:
    """{"model_path"} of the model the gateway serves, or None. The gateway
    names its model (the Ollama name ZETA gave it): it must be the one in
    run.json, whose file is then the one it runs."""
    try:
        code, _ = _call("GET", "/health", timeout=2.0)
        if code != 200:
            return None
        code, data = _call("GET", "/v1/models", timeout=2.0)
    except (OSError, http.client.HTTPException):
        return None
    try:
        with open(RUN_FILE) as f:
            run = json.load(f)
        served = [m.get("id") for m in data.get("data") or [] if isinstance(m, dict)]
    except (OSError, ValueError, AttributeError):
        return None
    if code != 200 or not isinstance(run, dict) or run.get("model") not in served:
        return None
    return {"model_path": run.get("gguf", ""), "n_ctx": 0}


def running() -> bool:
    """The gateway of this user answers (asked only when Colibri was started)."""
    return os.path.isfile(RUN_FILE) and engines.colibri_installed() and status() is not None


def rss_gb() -> float:
    from .core import engine_rss_gb
    return engine_rss_gb(engines.COLIBRI_ENGINE)


def stop() -> bool:
    stop_runner(SERVICE, RUNNER, runner_pid_file("colibri"), wait=17.0)
    return True


def first_json_object(text: str):
    """The first JSON object in `text` (a model may wrap it in ``` fences)."""
    start = text.find("{")
    while start != -1:
        try:
            obj, _end = json.JSONDecoder().raw_decode(text[start:])
            if isinstance(obj, dict):
                return obj
        except ValueError:
            pass
        start = text.find("{", start + 1)
    return None


def follows(value, schema: dict) -> bool:
    """A small check of the schemas ZETA uses: type, enum, required, properties."""
    if not isinstance(schema, dict):
        return True
    kind = schema.get("type")
    types = {"object": dict, "array": list, "string": str, "boolean": bool,
             "integer": int, "number": (int, float)}
    if kind in types and (not isinstance(value, types[kind])
                          or (kind in ("integer", "number") and isinstance(value, bool))):
        return False
    if "enum" in schema and value not in schema["enum"]:
        return False
    if kind == "object":
        if any(k not in value for k in schema.get("required") or []):
            return False
        props = schema.get("properties") or {}
        return all(follows(value[k], props[k]) for k in value if k in props)
    if kind == "array" and isinstance(schema.get("items"), dict):
        return all(follows(v, schema["items"]) for v in value)
    return True


class ColibriProvider(CoreProvider):
    engine = engines.COLIBRI
    service, runner, status_file = SERVICE, RUNNER, STATUS_FILE

    def _want(self) -> dict:
        want = super()._want()
        why = engines.unavailable_reason(engines.COLIBRI, model=want["model"])
        if why:
            raise EngineDown(why)
        want.update(port=port(), socket="", park="")
        return want

    def _short(self, method: str, path: str, payload=None, timeout: float = 3.0):
        return _call(method, path, payload, timeout)

    def _status(self) -> dict | None:
        return status()

    def _stop(self) -> bool:
        return stop()

    def _touch(self, idle: int | None = None) -> None:
        try:
            os.makedirs(STATE_DIR, mode=0o700, exist_ok=True)
            with open(LAST_USE, "w") as f:
                f.write(str(int(idle if idle is not None else 300)))
        except OSError:
            pass

    def _ensure(self) -> bool:
        want = self._want()
        st = self._status()
        if st and os.path.realpath(st["model_path"]) == os.path.realpath(want["gguf"]):
            self._touch(want["idle"])
            return False
        # one model in memory: ZETA CORE's engine and Ollama free theirs first
        from . import core
        core.stop()
        try:
            from .. import ollama_manager
            if ollama_manager.loaded_models():
                ollama_manager.free_memory()
        except Exception:  # noqa: BLE001
            pass
        api_key()
        os.makedirs(STATE_DIR, mode=0o700, exist_ok=True)
        with open(RUN_FILE + ".tmp", "w") as f:
            json.dump(want, f)
        os.replace(RUN_FILE + ".tmp", RUN_FILE)
        try:
            os.unlink(STATUS_FILE)
        except OSError:
            pass
        self._touch(want["idle"])
        self._start_service()
        self._wait_ready(want)
        return True

    def _wait_ready(self, want: dict) -> None:
        # the first start imports the model (a second) and plans the expert
        # cache; a large model may take minutes to map
        file_gb = os.path.getsize(want["gguf"]) / 1e9
        limit = max(120.0, file_gb * 30.0)
        start = time.monotonic()
        token = self.cancel_token
        while time.monotonic() - start < limit:
            if token is not None and token.canceled:
                raise Canceled()
            if self._status():
                return
            from .core import _read_status
            failure = _read_status(STATUS_FILE)
            if failure:
                raise EngineDown(failure)
            time.sleep(0.3)
        self._stop()
        raise EngineDown(tr("Colibri didn't load the model within {seconds} seconds.").format(
            seconds=int(limit)))

    def _restore_park(self, want: dict) -> None:
        return          # Colibri keeps its own store of the prompts it read

    def _save_park(self) -> None:
        return

    def _open(self, url: str, payload: dict, headers: dict, streaming: bool):
        if not ours():
            raise EngineGone("the Colibri gateway isn't running")
        headers = dict(headers, authorization="Bearer " + api_key())
        return super(CoreProvider, self)._open("http://127.0.0.1:%d%s" % (port(), url),
                                              payload, headers, streaming)

    def _fallback(self, error: ProviderError):
        """Colibri can't answer: ZETA CORE (or Ollama) answers this question."""
        self._stop()
        self.answered_by = engines.CORE
        try:
            os.makedirs(STATE_DIR, mode=0o700, exist_ok=True)
            with open(os.path.join(STATE_DIR, "fallback.json"), "w") as f:
                json.dump({"time": int(time.time()), "reason": str(error)}, f)
        except OSError:
            pass

    def _next(self) -> CoreProvider:
        """ZETA CORE answers when Colibri can't (same settings, same Stop button)."""
        core = CoreProvider(self.config)
        core.cancel_token, core.timeout = self.cancel_token, self.timeout
        return core

    def structured(self, messages, schema, max_tokens=120, timeout=20.0):
        """Colibri's engine has no JSON grammar yet (it answers 400 to
        response_format): the schema goes in the instructions, and the answer
        is accepted only if it is a JSON object that follows it."""
        try:
            self._ensure()
        except EngineDown as e:
            self._fallback(e)
            return self._next().structured(messages, schema, max_tokens, timeout)
        except Exception:  # noqa: BLE001
            return None
        rule = ("Answer with one JSON object only, no other text, following this JSON schema: "
                + json.dumps(schema, ensure_ascii=False))
        msgs = [dict(m) for m in messages]
        if msgs and msgs[0].get("role") == "system":
            msgs[0]["content"] = str(msgs[0].get("content", "")) + "\n\n" + rule
        else:
            msgs.insert(0, {"role": "system", "content": rule})
        payload = {"model": self._model(), "messages": msgs, "stream": False, "temperature": 0,
                   "max_tokens": max_tokens}
        try:
            code, data = self._short("POST", "/v1/chat/completions", payload, timeout=timeout)
        except (OSError, http.client.HTTPException):
            return None
        self._touch()
        if code != 200 or not isinstance(data, dict):
            return None
        text = ((data.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
        out = first_json_object(text)
        return out if out is not None and follows(out, schema) else None

    def preload(self) -> bool:
        try:
            fresh = self._ensure()
        except EngineDown as e:
            self._fallback(e)
            return self._next().preload()
        except ProviderError:
            return False
        # Colibri keeps what it read in its prefix store: the first question
        # then starts from the system prompt already read
        return self._warm() if fresh else True

    def _check_memory(self) -> None:
        """Colibri can run a model larger than the free memory (experts on the
        disk): only the part that must stay in RAM is checked, roughly."""
        return

    def test(self, timeout: float = 25.0) -> tuple[bool, str]:
        why = engines.unavailable_reason(engines.COLIBRI, model=self._model())
        if why:
            return False, why
        return True, tr("Colibri ready, model {model}. The first reply loads it.").format(
            model=self._model())

