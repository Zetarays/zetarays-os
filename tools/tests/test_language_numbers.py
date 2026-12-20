#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for the system languages and the numbers in ZETA's texts (6.0):

  - i18n.LANGUAGE_NAMES names every language of Language & Region
    (usr/share/zeta/languages.json); language_code() reads locales, codes
    and English names; system_language() is the chosen language also when
    ZETA has no catalog for it, English only for unknown ones;
  - a translation can go into each of them: the prompt names the language,
    the user sees its name, the words of texts.json lead to valid codes,
    the text action accepts the code, and the text window translates into
    the system language;
  - i18n.fmt_number writes the decimal separator of the text's language,
    and the speed and size texts (planner, recommended model, graphics card,
    Settings › AI) use it.

    python3 tools/tests/test_language_numbers.py
"""
import json
import os
import re
import sys
import tempfile

ROOT = os.path.realpath(tempfile.mkdtemp(prefix="zeta-language-numbers-test-"))
os.environ["HOME"] = os.path.join(ROOT, "home")
os.environ["XDG_RUNTIME_DIR"] = os.path.join(ROOT, "run")
os.makedirs(os.environ["XDG_RUNTIME_DIR"])
for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES"):
    os.environ.pop(name, None)
os.environ["LANG"] = "C"

HERE = os.path.dirname(os.path.abspath(__file__))
CHROOT = os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot")
LIB = os.path.join(CHROOT, "usr", "lib", "zeta")
sys.path.insert(0, LIB)
os.environ.setdefault("ZETA_I18N_DATA", os.path.join(CHROOT, "usr", "share", "zeta", "i18n-data"))

import i18n  # noqa: E402
from i18n import LANGUAGE_NAMES, fmt_number, language_code, speaking, system_language  # noqa: E402
from intelligence import captions, models, planner, registry  # noqa: E402
from intelligence import texts as T  # noqa: E402
from intelligence.agent import cap_texts  # noqa: E402

passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
        print("OK", name)
    else:
        failed += 1
        print("FAIL", name, detail)


def with_env(**env):
    for var in ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG"):
        os.environ.pop(var, None)
    os.environ.update(env)


# ------------------------------------------------------------ the 35 languages
SYSTEM = json.load(open(os.path.join(CHROOT, "usr", "share", "zeta", "languages.json"), encoding="utf-8"))
codes = [language_code(e["locale"]) for e in SYSTEM]
check("every system language has a code", all(codes), [e["locale"] for e, c in zip(SYSTEM, codes) if not c])
check("every system language has an English name", all(c in LANGUAGE_NAMES for c in codes))
check("no name without a system language", set(LANGUAGE_NAMES) == set(codes), set(LANGUAGE_NAMES) ^ set(codes))
check("names are English (ASCII)", all(re.fullmatch(r"[A-Za-z ]+", n) for n in LANGUAGE_NAMES.values()))
for raw, want in (("zh_TW.UTF-8", "zh-TW"), ("zh-tw", "zh-TW"), ("zh_CN.UTF-8", "zh"), ("nb_NO", "nb"),
                  ("no", "nb"), ("cs", "cs"), ("CS", "cs"), ("Czech", "cs"), ("traditional chinese", "zh-TW"),
                  ("sr_RS@latin", "sr"), ("eo", ""), ("", ""), (None, ""), ("xx_YY", "")):
    check("language_code(%r) = %r" % (raw, want), language_code(raw) == want, language_code(raw))

with_env(LANG="cs_CZ.UTF-8")
check("system language: Czech, without a ZETA catalog", system_language() == "cs" and i18n.language() == "en")
with_env(LANGUAGE="eo:fi", LANG="de_DE.UTF-8")
check("system language: the first known one of LANGUAGE", system_language() == "fi")
with_env(LANG="zh_TW.UTF-8")
check("system language: Traditional Chinese", system_language() == "zh-TW")
with_env(LANG="eo.UTF-8")
check("system language: unknown -> English", system_language() == "en")
with_env(LANG="C")
check("system language: C -> English", system_language() == "en")

# ------------------------------------------------------------ translating
for code, name in LANGUAGE_NAMES.items():
    prompt = T.build_prompt("translate", "Hello", language=code)
    if "into %s" % name not in prompt and name not in prompt.splitlines()[0]:
        check("prompt names %s" % name, False, prompt.splitlines()[0])
        break
else:
    check("the translation prompt names each language", True)
check("each language has a name for the user", all(T.language_label(c) != c for c in LANGUAGE_NAMES),
      [c for c in LANGUAGE_NAMES if T.language_label(c) == c])
check("reply language: Korean", T.build_prompt("explain", "x", reply_language="ko").endswith(" in Korean."))
WORDS = json.load(open(os.path.join(os.environ["ZETA_I18N_DATA"], "texts.json"), encoding="utf-8"))
for lang in WORDS["languages_order"]:
    words = WORDS[lang]["languages"]
    bad = {w: c for w, c in words.items() if c not in LANGUAGE_NAMES}
    check("texts.json %s: words lead to system languages" % lang, not bad, bad)
    missing = set(LANGUAGE_NAMES) - set(words.values())
    check("texts.json %s: a word for every system language" % lang, not missing, missing)
SENTENCES = json.load(open(os.path.join(HERE, "data", "translate-languages.json"), encoding="utf-8"))["parse"]
for sentence, want in SENTENCES.items():
    r = T.parse(sentence)
    check("parse: %s" % sentence, r is not None and r.kind == "translate" and r.language == want,
          r and (r.kind, r.language))

# the text action: the code reaches the model, unknown ones are asked about
seen = []
T.selected_text = lambda source="": ("Hello world", "selection")
T.source_window = lambda: None
T.copy = lambda text: True
T.remember = lambda *a, **k: None
T.work = lambda kind, text, language="", reply_language="": (seen.append(language), T.Result("Ahoj", False, 5, 5))[1]
out = cap_texts.rewrite_text({"kind": "translate", "language": "zh-TW"})
check("action: Traditional Chinese reaches the model", out.ok and seen[-1] == "zh-TW", (out.message, seen))
out = cap_texts.rewrite_text({"kind": "translate", "language": "Czech"})
check("action: an English name is understood", out.ok and seen[-1] == "cs", seen)
out = cap_texts.rewrite_text({"kind": "translate", "language": "xx"})
check("action: an unknown language is asked about", not out.ok and seen[-1] == "cs", out.message)
check("registry: English name of a system language", registry.language_name("cs") == "Czech"
      and registry.language_name("it") == "Italian" and registry.language_name("xx") == "xx")

check("captions: the same table", captions.LANGUAGE_NAMES is LANGUAGE_NAMES)
on = dict(captions.DEFAULTS, translate=True)
check("captions: translated into a Czech system's language",
      captions.translation_target(on, "en", "cs") == "cs" and captions.source_language(on, "cs", ["it", "en"]) == "en")
ui = open(os.path.join(LIB, "core", "captions_ui.py"), encoding="utf-8").read()
check("captions: the bar uses the system language", "system_language()" in ui
      and not re.search(r"(?<![\w.])language\(\)", ui))
capture = open(os.path.join(CHROOT, "usr", "local", "bin", "zeta-text-capture"), encoding="utf-8").read()
check("text window: translates into the system language", "target = system_language()" in capture
      and "translation_target" not in capture)

# ------------------------------------------------------------ numbers
with_env(LANG="C")
check("number: English", fmt_number(3.84) == "3.8" and fmt_number(3.84, 2) == "3.84")
check("number: no decimals", fmt_number(12.6, 0) == "13")
with speaking("it"):
    check("number: Italian comma", fmt_number(3.84) == "3,8" and fmt_number(1234.5) == "1234,5")
    check("number: Italian, no decimals", fmt_number(12.6, 0) == "13")
    check("planner speed: comma", "0,9" in planner.speed_words(1.2), planner.speed_words(1.2))
    check("models: measured speed", models._words(3.84) == "3,8" and models._words(12.4) == "12")
with speaking("ja"):
    check("number: Japanese dot", fmt_number(3.84) == "3.8")
with speaking("de"):
    check("number: German comma", fmt_number(0.25, 2) == "0,25")
check("number: back to English after the block", fmt_number(3.84) == "3.8")

# no "%.1f" left in the texts that use the formatter
for rel in ("intelligence/planner.py", "intelligence/models.py", "ui/gpu_settings.py", "ui/ai_page.py"):
    src = open(os.path.join(LIB, rel), encoding="utf-8").read()
    check("%s: numbers through fmt_number" % rel, not re.search(r'"%\.\df', src) and "fmt_number" in src)

print("%d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
