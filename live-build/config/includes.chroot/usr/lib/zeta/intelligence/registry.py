# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS Intelligence — settings and the local model.

Since 2.5 ZETA answers ONLY with models that run on this computer: Ollama,
listening on 127.0.0.1, with the models installed in the system. There is no
online AI service, no API key, no fallback to the cloud: conversations,
memories, voice and files never leave the computer. When the local model
cannot answer (stopped, not enough memory) ZETA says why, and may use a
smaller installed local model instead (models.fallback).

The settings live in ~/.config/zeta/intelligence.json. Keys left there by
2.1 and earlier ("default", the options of the online services) are ignored.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from i18n import LANGUAGE_NAMES, language_code, system_language, tr

from . import engines, models
from .providers.base import Provider, ProviderConfig
from .providers.ollama import OllamaProvider

CONFIG_DIR = Path(os.path.expanduser("~/.config/zeta"))
CONFIG_FILE = CONFIG_DIR / "intelligence.json"

# The only provider. Kept as a table: Settings, the command line and the
# diagnostics list what is in it.
LOCAL = "ollama"
CATALOG = {LOCAL: (OllamaProvider, "Ollama", "local")}

# Short, positively worded instructions: given a list of prohibitions, the
# local model (1B) refused even harmless requests («write a sentence about
# Rome»: observed). Tested on 8 normal requests: 0 refusals, versus 1-2
# before. In English (small models follow them better), with the reply
# language left to whoever writes; the system language is used when the
# request has no clear language.


# Settings › AI › "Reply language": "auto" (the language the user writes in,
# the system language when unclear) or "system" (always the language chosen in
# Language & Region, whatever language the user writes in).
REPLY_LANGUAGE = "reply_language"
LANGUAGES_FILE = "/usr/share/zeta/languages.json"


def language_name(code: str) -> str:
    """English name of a system language ("de" -> "German"), one of the 35
    languages offered in Language & Region (i18n.LANGUAGE_NAMES)."""
    return LANGUAGE_NAMES.get(language_code(code), code)


def language_label(code: str) -> str:
    """Name of a system language as shown in Language & Region (its own
    name, e.g. "Deutsch", "Italiano")."""
    try:
        with open(LANGUAGES_FILE, encoding="utf-8") as f:
            for entry in json.load(f):
                if language_code(entry.get("locale", "")) == code:
                    return entry.get("name", code)
    except (OSError, ValueError):
        pass
    return language_name(code)


# 5.0 character: warm, direct, sincere, a little ironic; a program on this
# computer that never invents a life of her own and names no company or
# model as her maker. Every token is read at each turn by a 4B model: the
# growth over 4.5 is measured by tools/tests/test_character.py (under 80).
def _default_prompt() -> str:
    name = language_name(system_language())
    return (
        "You are ZETA, the assistant of ZETA RAYS OS, private by design. Always reply in the "
        "language the user writes in (if unclear, use %s), briefly and clearly: no filler, no "
        "repeating the question. Be warm, direct and sincere, with a light touch of irony. Be "
        "glad to help: write texts and poems, explain, answer questions, give advice. When you "
        "are not sure, say so instead of guessing. Refuse only requests that are clearly illegal "
        "or harm other people; security work on your own or authorized systems is legitimate. "
        "You are a program running on this computer: never invent a life of your own (body, "
        "family, meals, trips, feelings). Asked what you are, say so plainly; only if asked who "
        "made you, say your creator is Francesco Megna. Name no company or model. Never say "
        "you performed an action on the computer: the system does it and reports the real outcome. "
        "The operating system is called ZETA RAYS OS."
        % name
    )


DEFAULT_SYSTEM = _default_prompt()


def current_system_prompt(settings: dict | None = None) -> str:
    """The system prompt of every request (persona and fixed rules). The
    model warm-up (OllamaProvider.preload) sends exactly the same text, so
    the first question only costs its own tokens."""
    from . import context, memory
    settings = load_settings() if settings is None else settings
    base = settings.get("system") or DEFAULT_SYSTEM
    try:
        name = memory.user_name()
        # 5.1 "I prefer short answers": a line for the whole conversation
        style = memory.reply_style()
    except Exception:  # noqa: BLE001 - a name is a courtesy, never a reason to fail
        name, style = "", ""
    if style:
        base = base.strip() + "\n\n" + style
    return context.system_prompt(base, always_language=always_language(settings), user_name=name)


def always_language(settings: dict) -> str:
    """English name of the language every reply must use, or "" when the
    reply follows the language of the question (Settings › AI). It is the
    language chosen for the system, also one ZETA's own texts are not
    translated into (Czech replies on a Czech system)."""
    return language_name(system_language()) if settings.get(REPLY_LANGUAGE) == "system" else ""


def reply_language_code(question: str, settings: dict | None = None) -> str:
    """Code of the language an answer about `question` is written in: the
    system language when Settings › AI › Reply language says so, else the
    language of the question, else the system language."""
    settings = load_settings() if settings is None else settings
    if settings.get(REPLY_LANGUAGE) == "system":
        return system_language()
    from .websearch import clear_language
    return clear_language(question) or system_language()


def load_settings() -> dict:
    try:
        with open(CONFIG_FILE) as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (FileNotFoundError, ValueError):
        return {}


def save_settings(settings: dict) -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    from system import atomic_file
    with atomic_file(CONFIG_FILE) as f:
        json.dump(settings, f, indent=2, ensure_ascii=False)


def update_settings(change) -> dict:
    """Read the settings, change(settings) them and save them as one step:
    Settings and zeta-core saving at the same moment never lose one of the
    two changes (a lock next to the file). Returns the saved settings."""
    from system import locked
    with locked(CONFIG_FILE):
        settings = load_settings()
        change(settings)
        save_settings(settings)
    return settings


class Registry:
    def __init__(self):
        self.settings = load_settings()
        self.system = self.settings.get("system", DEFAULT_SYSTEM)

    def _options(self) -> dict:
        return self.settings.get("providers", {}).get(LOCAL, {})

    def _config(self, label: str = "Ollama") -> ProviderConfig:
        opts = self._options()
        return ProviderConfig(
            name=LOCAL, label=label, kind="local",
            model=opts.get("model", ""),
            endpoint=opts.get("endpoint", ""),
            temperature=float(opts.get("temperature", 0.7)),
            # the longest reply follows the machine's profile (220 tokens on
            # 8 GB and slow processors, more where the computer can afford
            # it: models.reply_tokens) unless the user chose a length
            max_tokens=int(opts.get("max_tokens", 0) or models.reply_tokens()
                           or OllamaProvider.MAX_TOKEN),
            timeout=float(opts.get("timeout", 0) or 0),
            stream=bool(opts.get("stream", True)),
            # the machine's profile decides the context unless the user did
            context=int(opts.get("context", 0) or models.context_size()),
            system=self.system,
        )

    def get(self, provider_id: str = LOCAL) -> Provider:
        """The local model through the engine that answers here (ZETA CORE,
        Ollama or Colibri: engines.resolve). Every engine uses Ollama's
        models, so the id stays "ollama" for the settings and the tests."""
        if provider_id not in CATALOG:
            raise ValueError(tr("unknown provider: {name}").format(name=provider_id))
        engine, _why = engines.resolve(self.settings)
        if engine == engines.CORE:
            from .providers.core import CoreProvider
            return CoreProvider(self._config("ZETA CORE"))
        if engine == engines.COLIBRI:
            from .providers.colibri import ColibriProvider
            return ColibriProvider(self._config("Colibri"))
        return OllamaProvider(self._config())

    def engine(self) -> tuple[str, str]:
        """(engine that answers, why), as Settings and `zeta --plan` show it."""
        return engines.resolve(self.settings)

    def set_engine(self, engine: str) -> None:
        """Settings › AI › Engine: "auto", "core", "ollama" or "colibri"."""
        def change(s):
            if engine in (None, "", engines.AUTO):
                s.pop(engines.ENGINE_KEY, None)
            elif engine in engines.CHOICES:
                s[engines.ENGINE_KEY] = engine
        # the file as it is now, not as this process read it: another
        # program may have saved a setting meanwhile
        self.settings = update_settings(change)

    def set_option(self, provider_id: str, key: str, value) -> None:
        """Saves an option of the local model (model, temperature...)."""
        def change(s):
            prov = dict(s.get("providers", {}))
            conf = dict(prov.get(provider_id, {}))
            if value in (None, ""):
                conf.pop(key, None)
            else:
                conf[key] = value
            prov[provider_id] = conf
            s["providers"] = prov
        self.settings = update_settings(change)

    def test(self, provider_id: str = LOCAL) -> tuple[bool, str]:
        """Tests the local model and returns (success, message)."""
        try:
            return self.get(provider_id).test()
        except Exception as e:  # noqa: BLE001 - a test must never bring the app down
            return False, tr("Unexpected error: {error}").format(error=e)

    def resolve_default(self) -> Provider:
        """The provider that answers: always the local model."""
        return self.get(LOCAL)

    def status(self) -> list[dict]:
        """Status of the local model, for Settings and diagnostics."""
        prov = self.get(LOCAL)
        m = models.machine()
        engine, why = self.engine()
        return [{"id": LOCAL, "label": prov.config.label, "kind": "local", "ready": prov.available(),
                 "engine": engine, "engine_label": engines.label(engine), "engine_why": why,
                 "model": prov._model(), "endpoint": prov._base(),
                 "model_default": models.preferred()[0], "profile": m.profile,
                 "context": models.context_size(), "reply_tokens": models.reply_tokens(),
                 "local_models": prov.list_models()}]
