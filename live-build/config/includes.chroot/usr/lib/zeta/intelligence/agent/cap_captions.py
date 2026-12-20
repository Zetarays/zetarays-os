# SPDX-License-Identifier: GPL-3.0-or-later
"""Live captions by voice (5.0; intelligence/captions.py explains them).

  captions_on(translate?, language?)
        «turn on the captions»: the bar of usr/libexec/zeta-captions, as
        Super + C. translate: a language code, "auto" (the system language)
        or "off"; it is saved, so Settings › Accessibility shows the same.
        language: the language of the audio (one of the speech models);
        naming it turns the translation off.
  captions_off()
        «turn off the captions».

A bar already on screen reads the new settings at once (--reload). The
words are recognized and translated on this computer (Vosk and the local
model); nothing is recorded or sent.

Words: the "voice" part of i18n-data/captions.json, read by understand(),
which understanding.py consults right after guest mode. Language names:
texts.json.
"""
from __future__ import annotations

import re
import subprocess
import time

from i18n import system_language, tr
from i18n_data import load

from .. import texts as T
from ..lazy import lazy_module
from . import state
from .capabilities import Outcome, capabilities

C = lazy_module("..captions", __package__)  # loaded at the first use
_V = load("captions")["voice"]
_NAMES = {}
for _lang in load("texts")["languages_order"]:
    _NAMES.update(load("texts")[_lang]["languages"])
_LANG = "|".join(sorted((re.escape(n) for n in _NAMES), key=len, reverse=True))


def _pattern(key: str):
    p = _V[key]
    for piece, value in (("{ON}", _V["on_verb"]), ("{OFF}", _V["off_verb"]),
                         ("{NOUN}", _V["noun"]), ("{LANG}", "(?:%s)" % _LANG)):
        p = p.replace(piece, value)
    return re.compile(p)


_OFF, _ON, _TRANSLATE = _pattern("off"), _pattern("on"), _pattern("translate")
_TRANSLATED, _TARGET = _pattern("translated"), _pattern("target")
_LANGUAGE, _ORIGINAL = _pattern("language"), _pattern("original")


# ================================================================ by voice
def _code(name) -> str | None:
    return _NAMES.get(name or "")


def _rest(rest: str, verb: bool):
    """The arguments said after «the captions», or None when the sentence is
    not about turning them on."""
    rest = rest.strip()
    if not rest:
        return {} if verb else None
    if _ORIGINAL.fullmatch(rest):
        return {"translate": "off"}
    m = _TRANSLATED.fullmatch(rest)
    if m:
        return {"translate": _code(m.group("lang")) or "auto"}
    m = _LANGUAGE.fullmatch(rest)
    if m:
        return {"language": _code(m.group("lang"))}
    return None


def understand(t: str):
    """(capability, arguments) for the captions sentences; None otherwise.
    `t` as understanding.py gives it (lowercase, no accents)."""
    t = " ".join((t or "").replace("’", "'").split()).strip(" .,:;!?")
    if not t:
        return None
    if _OFF.fullmatch(t):
        return "captions_off", {}
    m = _TRANSLATE.fullmatch(t)
    if m:
        rest = m.group("rest").strip()
        if not rest:
            return "captions_on", {"translate": "auto"}
        mt = _TARGET.fullmatch(rest)
        return ("captions_on", {"translate": _code(mt.group("lang"))}) if mt else None
    m = _ON.fullmatch(t)
    if m:
        if m.group("rest2") is not None:
            args = _rest(m.group("rest2"), True)
        else:
            args = _rest(m.group("rest"), bool(m.group("verb")))
        return ("captions_on", args) if args is not None else None
    return None


# ================================================================ the actions
def _run(*args) -> None:
    try:
        subprocess.run([C.EXE, *args], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        pass


def _running() -> bool:
    return bool(T.Single("captions").holder())


def apply(cfg: dict, args: dict, available: list, system: str):
    """The settings with the request applied: (cfg, None) or (None, the
    Outcome that refuses). No side effects (tests)."""
    cfg = dict(cfg)
    lang = args.get("language")
    if lang:
        if lang not in available:
            return None, Outcome(False, tr("I can only make captions of audio in {languages}.").format(
                languages=", ".join(T.language_label(x) for x in available)))
        cfg["language"], cfg["translate"] = lang, False
    want = args.get("translate")
    if want == "off":
        cfg["translate"] = False
    elif want:
        if want != "auto" and want not in C.LANGUAGE_NAMES:
            return None, Outcome(False, tr("I can't translate the captions into that language."))
        cfg["translate"], cfg["target"] = True, want
        target = want if want != "auto" else system
        if cfg["language"] == target:
            cfg["language"] = "auto"          # the other model: Italian into Italian is no translation
        source = C.source_language(cfg, system, available)
        if C.translation_target(cfg, source, system) is None:
            return None, Outcome(False, tr("There's nothing to translate: the captions can only be in "
                                           "{language} here.").format(language=T.language_label(source)))
    return cfg, None


def on_text(cfg: dict, available: list, system: str) -> str:
    source = C.source_language(cfg, system, available)
    target = C.translation_target(cfg, source, system)
    if target:
        return tr("Live captions are on: from {source} into {target}, translated by the AI model on this "
                  "computer. Each line arrives a few seconds after the words.").format(
            source=T.language_label(source), target=T.language_label(target))
    return tr("Live captions are on, in {language}. Super + C turns them off.").format(
        language=T.language_label(source))


@capabilities("captions_on", "Turns on live captions of what the computer plays (optionally translated).",
              {"translate": "optional: language code to translate into, 'auto' or 'off'",
               "language": "optional: language code of the audio"}, [], risk="normal")
def captions_on(args):
    available = C.available_languages()
    if not available:
        return Outcome(False, tr("Live captions aren't available: the speech models aren't installed."))
    system = system_language()
    cfg, stop = apply(C.load_config(), args, available, system)
    if stop:
        return stop
    try:
        C.save_config(cfg)
    except OSError:
        return Outcome(False, tr("I couldn't save the settings of the captions."))
    if _running():
        _run("--reload")
    else:
        state.launch([C.EXE, "--on"])
        for _ in range(20):                   # the bar takes the lock in a moment
            if _running():
                break
            time.sleep(0.1)
    return Outcome(True, on_text(cfg, available, system), {"log": "captions on"})


@capabilities("captions_off", "Turns off the live captions.", {}, [], risk="normal")
def captions_off(args):
    if not _running():
        return Outcome(True, tr("The live captions are already off."))
    _run("--off")
    return Outcome(True, tr("Live captions are off."), {"log": "captions off"})
