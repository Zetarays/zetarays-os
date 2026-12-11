# SPDX-License-Identifier: GPL-3.0-or-later
"""Ollama provider: the local model of ZETA RAYS Intelligence.

The only AI ZETA uses: Ollama (llama.cpp) runs the model on this computer and
listens on 127.0.0.1 only. ZETA refuses any other address, so a changed
setting can never send a conversation to another machine. Works without
Internet. Which model: models.py (by machine profile) unless the user picked
one in Settings › AI.
"""
from __future__ import annotations

import base64
import ipaddress
import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Callable

from i18n import tr

from .base import Message, Provider, ProviderError, Reply, local_urlopen
from .. import models, resources

DEFAULT_ENDPOINT = "http://127.0.0.1:11434"
DEFAULT_MODEL = models.DEFAULT_MODEL


def is_loopback(url: str) -> bool:
    """True only for an address on this computer (127.0.0.0/8, ::1, localhost)."""
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return False
    host = (parts.hostname or "").lower()
    if parts.scheme != "http" or not host:
        return False
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


class InsufficientMemoryError(RuntimeError):
    """Not enough memory to load the model: better to say so than to hang."""


class OllamaProvider(Provider):
    # ZETA recognizes commands by itself (agent/understanding.py, then
    # agent.choose_with_model): replies are always plain, streamed text.

    def _base(self) -> str:
        """The server address: Settings may name another port on this
        computer, never another machine (then the default one is used)."""
        url = (self.config.endpoint or DEFAULT_ENDPOINT).rstrip("/")
        return url if is_loopback(url) else DEFAULT_ENDPOINT

    def available(self) -> bool:
        """Usable only if Ollama responds AND there is memory for the model.

        Claiming to be available without the memory to load the model means
        getting this provider chosen and then freezing the computer the moment
        the user asks the first question.
        """
        models = self._tags()
        if not models:
            return False
        if not resources.memory_for_model(self._model_gb(models)) and not self._already_loaded():
            return False
        return True

    def test(self, timeout: float = 25.0) -> tuple[bool, str]:
        """Test the local connection without making it load the model.

        The generic test asks a real question: for Ollama that would mean
        loading the model, which on a modest machine takes tens of seconds and
        would make the test time out, looking like a failure. Here we check
        what matters: the service responds, the model exists, memory suffices.
        """
        models = self.list_models()
        if not models:
            return False, tr("Ollama isn't responding at {address}. Check that the service "
                             "is running: systemctl status ollama").format(address=self._base())
        wanted = self._model()
        if wanted and wanted not in models:
            return False, tr("The model “{model}” isn't installed. Available: {models}.").format(
                model=wanted, models=", ".join(models))
        if self._already_loaded():
            return True, tr("Connected, model {model} already in memory (instant replies).").format(
                model=wanted)
        if not resources.memory_for_model(self._model_gb()):
            return False, tr("Ollama is responding, but there isn't enough free memory to "
                             "load the model: questions would hang.")
        return True, tr("Connected, model {model} ready. The first reply needs to "
                        "load it into memory.").format(model=wanted)

    def _already_loaded(self) -> bool:
        """Our model is already in memory: using it costs no extra memory.
        (Another model in memory does not count: ours would need room too.)"""
        try:
            with local_urlopen(self._base() + "/api/ps", 2.0) as resp:
                data = json.loads(resp.read(256 * 1024).decode("utf-8"))
            names = {m.get("name") or m.get("model") for m in data.get("models") or []}
            return bool(names) and self._model() in names
        except (urllib.error.URLError, ValueError, OSError, AttributeError):
            return False

    def _tags(self) -> dict:
        """Installed models: {name: file size in GB} (empty if Ollama isn't running)."""
        try:
            with local_urlopen(self._base() + "/api/tags", 2.0) as resp:
                data = json.loads(resp.read(1024 * 1024).decode("utf-8"))
            tags = {m["name"]: (m.get("size") or 0) / 1e9 for m in data.get("models", [])
                    if m.get("name")}
            self._last_tags = tags
            return tags
        except (urllib.error.URLError, ValueError, OSError, KeyError, TypeError, AttributeError):
            return {}

    def _model_gb(self, tags: dict | None = None) -> float:
        """Memory the model in use needs once loaded (measured for the models
        ZETA ships, else estimated from its file)."""
        tags = self._tags() if tags is None else tags
        name = self._model_from(list(tags))
        return models.loaded_gb(name, tags.get(name, 0.0))

    def preload(self) -> bool:
        """Load the model into memory without generating anything.

        This removes the wait on first use: from cold, the model takes tens of
        seconds to load, then answers in fractions of a second. The system
        prompt is read now too (the same text every question starts with):
        the model keeps it in its cache, so the first question only costs
        its own tokens.
        """
        if not resources.memory_for_model(self._model_gb()):
            return False
        try:
            # same options as the questions: a different context size would
            # make Ollama load the model a second time at the first question
            from ..registry import current_system_prompt
            payload = json.dumps(dict(self._think(), model=self._model(), stream=False,
                                      messages=[{"role": "system", "content": current_system_prompt()}],
                                      keep_alive=self.KEEP_ALIVE,
                                      options=dict(self.load_options(), num_predict=1))).encode()
            req = urllib.request.Request(self._base() + "/api/chat", data=payload,
                                         headers={"content-type": "application/json"})
            with local_urlopen(req, 300) as resp:
                resp.read()
            return True
        except (urllib.error.URLError, OSError, ValueError):
            return False

    def list_models(self) -> list[str]:
        """Locally installed models (empty if Ollama isn't running)."""
        return list(self._tags())

    def _model(self) -> str:
        if self.config.model and not models.is_cloud(self.config.model):
            # the user's choice, while it is installed (models.resolve): the
            # list of the last check is enough, no request per call
            tags = getattr(self, "_last_tags", None)
            if tags is None:
                tags = self._tags()
            return models.resolve(self.config.model, tags)
        return self._model_from(self.list_models())

    def _model_from(self, names: list[str]) -> str:
        tags = getattr(self, "_last_tags", None) or {}
        installed = {n: tags.get(n, 0.0) for n in names}
        if self.config.model and not models.is_cloud(self.config.model):
            return models.resolve(self.config.model, installed)
        return models.choose(installed)

    def fallback_model(self) -> str:
        """A smaller installed model that fits in the free memory now, or ""."""
        return models.fallback(self._model(), self._tags())

    def _messages(self, messages: list[Message]) -> list[dict]:
        out = []
        if self.config.system:
            out.append({"role": "system", "content": self.config.system})
        # The history arrives already limited by the assistant (a few turns,
        # cut in blocks: memory.history_budget, Assistant._window). A second
        # sliding limit here (the last 8 messages) moved the start of the
        # prompt at every question and made the model reread everything.
        recent = list(messages)
        while recent and recent[0].role != "user":
            recent = recent[1:]
        for m in recent:
            entry = {"role": m.role, "content": m.content}
            if getattr(m, "images", ()):
                # 5.0 a picture for a model that sees (intelligence/vision.py)
                entry["images"] = [base64.b64encode(i).decode("ascii") for i in m.images]
            out.append(entry)
        return out

    # The longest reply when the profile is unknown. Each profile has its
    # own (models.reply_tokens: 220 on 8 GB and low-power processors, where a
    # small model rambles and the user waits, up to 1200 on 64 GB); the
    # registry passes it in config.max_tokens.
    MAX_TOKEN = 220

    @property
    def KEEP_ALIVE(self) -> str:          # noqa: N802  (historical name)
        """How long the model stays in memory after the last question.

        It isn't a constant: it depends on how much RAM the computer has.
        Keeping 3.7 GB busy for half an hour on an 8 GB machine is the exact
        recipe for the freezes and slowdowns we want to avoid.
        """
        tags = getattr(self, "_last_tags", None) or {}
        name = self._model_from(list(tags)) if tags else ""
        return resources.keep_alive(models.loaded_gb(name, tags.get(name, 0.0)) if name else 0.0)

    def load_options(self) -> dict:
        """The options that decide how the model is loaded (Ollama reloads the
        model when they change): every request must send the same ones.
        The context never goes above what the model supports (Ollama's
        /api/show, models.context_limit): the 64 GB profile asks for 32768
        tokens, a model trained for 8192 would only fill memory with them."""
        ctx = self.config.context
        if not ctx:
            return {}
        limit = models.context_limit(self._model())
        return {"num_ctx": min(ctx, limit) if limit > 0 else ctx}

    def _think(self) -> dict:
        """Models that reason before answering are asked not to: the trace
        costs seconds before the first useful word (models.thinks)."""
        return {"think": False} if models.thinks(self._model()) else {}

    def _options(self) -> dict:
        opts = {"temperature": self.config.temperature,
               "num_predict": self.config.max_tokens or self.MAX_TOKEN}
        opts.update(self.load_options())
        return opts

    def _http_error(self, code: int, body: str, headers=None) -> ProviderError:
        err = super()._http_error(code, body, headers)
        if err.kind == "model" or (code == 404 and "not found" in body.lower()):
            return ProviderError(tr("The local model “{model}” isn't installed. Choose an installed "
                                    "one in Settings › AI.").format(model=self._model()),
                                 status=code, kind="model")
        return err

    def _check_memory(self) -> None:
        if not self._already_loaded():
            need = self._model_gb()
            if not resources.memory_for_model(need):
                raise InsufficientMemoryError(resources.memory_reason(need))

    def chat(self, messages: list[Message]) -> Reply:
        self._check_memory()
        payload = {"model": self._model(), "messages": self._messages(messages),
                   "stream": False, "keep_alive": self.KEEP_ALIVE,
                   "options": self._options(), **self._think()}
        data = self._post(self._base() + "/api/chat", payload, {"content-type": "application/json"})
        reply = Reply(text=data.get("message", {}).get("content", ""))
        reply.input_tokens = data.get("prompt_eval_count", 0)
        reply.output_tokens = data.get("eval_count", 0)
        reply.cut = data.get("done_reason") == "length"
        self._record_speed(data)
        return reply

    def _record_speed(self, ev: dict) -> None:
        """Ollama's timings of this request: the reading speed decides how
        much history the next questions send (memory.history_budget), the
        writing speed of each model feeds the planner's estimates."""
        try:
            resources.record_speed(int(ev.get("prompt_eval_count") or 0),
                                   (ev.get("prompt_eval_duration") or 0) / 1e9,
                                   int(ev.get("eval_count") or 0),
                                   (ev.get("eval_duration") or 0) / 1e9,
                                   model=self._model())
        except (TypeError, ValueError):
            pass

    def structured(self, messages: list[dict], schema: dict, max_tokens: int = 120,
                   timeout: float = 45.0) -> dict | None:
        """A JSON answer that follows `schema` (the agent's model chooser), or
        None. Same load options as the chat, so the model is not reloaded;
        Stop in the ZETA window cancels it like any question."""
        body = {"model": self._model(), "stream": False, "format": schema, **self._think(),
                "keep_alive": self.KEEP_ALIVE,
                "options": {"temperature": 0, "num_predict": max_tokens, **self.load_options()},
                "messages": messages}
        prev = self.timeout
        self.timeout = timeout
        try:
            data = self._post(self._base() + "/api/chat", body, {"content-type": "application/json"})
            out = json.loads((data.get("message") or {}).get("content") or "")
        except (ProviderError, ValueError, AttributeError):
            return None
        finally:
            self.timeout = prev
        return out if isinstance(out, dict) else None

    def unload(self) -> bool:
        """Free the memory the model holds (it stays installed)."""
        try:
            payload = json.dumps({"model": self._model(), "keep_alive": 0}).encode()
            req = urllib.request.Request(self._base() + "/api/generate", data=payload,
                                         headers={"content-type": "application/json"})
            with local_urlopen(req, 20) as resp:
                resp.read()
            return True
        except (urllib.error.URLError, OSError, ValueError):
            return False

    def stream(self, messages: list[Message],
               on_text: Callable[[str], None]) -> Reply:
        self._check_memory()
        payload = {"model": self._model(), "messages": self._messages(messages),
                   "stream": True, "keep_alive": self.KEEP_ALIVE,
                   "options": self._options(), **self._think()}
        reply = Reply()
        for raw in self._post_stream(self._base() + "/api/chat", payload,
                                     {"content-type": "application/json"}):
            line = raw.decode("utf-8", "replace").strip()
            if not line:
                continue
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if ev.get("error"):
                raise self._stream_failed(ev.get("error"))
            chunk = ev.get("message", {}).get("content", "")
            if chunk:
                reply.text += chunk
                on_text(chunk)
            if ev.get("done"):
                reply.input_tokens = ev.get("prompt_eval_count", reply.input_tokens)
                reply.output_tokens = ev.get("eval_count", reply.output_tokens)
                reply.cut = ev.get("done_reason") == "length"
                self._record_speed(ev)
        return reply
