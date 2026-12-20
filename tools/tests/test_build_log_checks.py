#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Every final check of build.sh greps a line some build hook really prints.

build.sh decides whether an image is good by looking for lines in the build
log ("ZETA RAYS: Ollama runtime installed", "zeta-pointer built (...)"). If
a hook's message is reworded and build.sh is not, every build fails at the
very end, after hours; if a check greps a line nobody prints, it can never
pass. Checked here for every `grep -q "..." "$LOG"` of build.sh, including
the ones in for loops, without building anything:

  - each line is printed by an echo, printf or print of a hook in
    live-build/config/hooks/normal, on a line that is not an error or a
    warning; a shell or Python substitution in the hook stands for one word
    (the version, a model, a count);
  - the variables of build.sh's lines take their real values: the VERSION
    file and the chat models of tools/download-ai-model.sh;
  - the lines that do not come from a hook are listed below with their source
    (live-build itself, or the voice data the hook prints).

    python3 tools/tests/test_build_log_checks.py
"""
import glob
import json
import os
import re
import shlex
import sys
from functools import lru_cache

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.realpath(os.path.join(HERE, "..", ".."))
BUILD = os.path.join(ROOT, "build.sh")
HOOKS = os.path.join(ROOT, "live-build", "config", "hooks", "normal")
VOICES = os.path.join(ROOT, "live-build", "config", "includes.chroot", "usr", "share", "zeta", "voices")
WILD = object()          # a substitution in a hook's message: one word
passed = failed = 0

# Lines build.sh greps that no hook prints on its own, and where they come from.
EXTERNAL = {
    "UEFI Secure Boot support enabled": "live-build, when shim is used (binary stage)",
}


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
        print("OK", name)
    else:
        failed += 1
        print("FAIL", name, detail)


# --------------------------------------------------------------- build.sh

def build_vars():
    version = open(os.path.join(ROOT, "VERSION"), encoding="ascii").read().strip()
    dl = open(os.path.join(ROOT, "tools", "download-ai-model.sh"), encoding="utf-8").read()
    models = re.search(r'^MODELS="(.*)"$', dl, re.M).group(1).split()
    return {"ZETA_VERSION": [version], "CHAT_MODELS": models}


def needles(text, values):
    """[(line as build.sh greps it, with its variables filled in)]."""
    loops = {}           # loop variable over a build.sh variable -> its values
    listed = set()       # loop variables over a list of lines (checked above)
    out = []
    for m in re.finditer(r"^\s*for (\w+) in (.*?); do$(.*?)^\s*done$", text, re.S | re.M):
        var, items, body = m.group(1), m.group(2).replace("\\\n", " "), m.group(3)
        words = shlex.split(items)
        if len(words) == 1 and words[0].startswith("$"):
            loops[var] = values.get(words[0][1:].strip("{}"), [])
        elif '"$%s" "$LOG"' % var in body:
            listed.add(var)
            out.extend(words)
    for m in re.finditer(r'grep -q "([^"$]*(?:\$\w+[^"$]*)*)" "\$LOG"', text):
        line = m.group(1)
        if line.startswith("$") and line[1:] in listed:
            continue
        names = re.findall(r"\$(\w+)", line)
        expanded = [line]
        for name in names:
            vals = values.get(name) or loops.get(name)
            check("build.sh: $%s in «%s» has known values" % (name, line), bool(vals))
            expanded = [e.replace("$" + name, v) for e in expanded for v in (vals or [""])]
        out.extend(e for e in expanded if "$" not in e)
    return out


# ------------------------------------------------------------------ hooks

def shell_string(s, i, quote):
    """(tokens, end) of a quoted shell string starting after its quote."""
    tokens = []
    while i < len(s):
        c = s[i]
        if c == quote:
            return tokens, i + 1
        if quote == '"' and c == "\\" and i + 1 < len(s):
            tokens.append(s[i + 1])
            i += 2
        elif quote == '"' and c == "$" and i + 1 < len(s) and s[i + 1] == "(":
            depth, i = 1, i + 2
            while i < len(s) and depth:
                depth += {"(": 1, ")": -1}.get(s[i], 0)
                i += 1
            tokens.append(WILD)
        elif quote == '"' and c == "$" and i + 1 < len(s) and s[i + 1] == "{":
            i = s.index("}", i) + 1
            tokens.append(WILD)
        elif quote == '"' and c == "$" and i + 1 < len(s) and re.match(r"[\w#?@*]", s[i + 1]):
            m = re.match(r"\$(\w+|[#?@*])", s[i:])
            i += m.end()
            tokens.append(WILD)
        else:
            tokens.append(c)
            i += 1
    return None, i


def messages(path):
    """[(source line, tokens)] of every echo, printf and print of a hook."""
    out = []
    for line in open(path, encoding="utf-8"):
        for m in re.finditer(r"\b(echo|printf)\s+(?:-\w+\s+)?([\"'])", line):
            tokens, _ = shell_string(line, m.end(), m.group(2))
            if tokens:
                out.append((line.strip(), tokens))
        for m in re.finditer(r"\bprint\(\s*([\"'])((?:\\.|(?!\1).)*)\1", line):
            parts = re.split(r"(%[sdr])", m.group(2))
            tokens = [t for p in parts for t in ([WILD] if re.fullmatch(r"%[sdr]", p) else list(p))]
            out.append((line.strip(), tokens))
    return out


def literal_match(tokens, needle):
    """The most characters of needle matched by the hook's own text when the
    needle is part of one message (substitutions: one word each), or -1."""
    tokens = tuple(tokens)

    @lru_cache(maxsize=None)
    def best(t, k):
        if k == len(needle):
            return 0
        if t == len(tokens):
            return -1
        if tokens[t] is WILD:
            result, j = -1, k
            while True:
                result = max(result, best(t + 1, j))
                if j < len(needle) and not needle[j].isspace():
                    j += 1
                else:
                    break
            if all(not c.isspace() for c in needle[k:]):
                result = max(result, 0)
            return result
        if tokens[t] != needle[k]:
            return -1
        rest = best(t + 1, k + 1)
        return -1 if rest < 0 else rest + 1

    return max(best(t, 0) for t in range(len(tokens)))


def printed_by(needle, hooks):
    """[hook name] whose success message carries the needle."""
    found = []
    for name, msgs in hooks.items():
        for src, tokens in msgs:
            if re.search(r"\b(ERROR|WARNING)\b|>&2", src):
                continue
            n = literal_match(tokens, needle)
            if n >= min(len(needle), 10):
                found.append(name)
                break
    return found


def kokoro_voice_printed(needle):
    """«if_sara (»: hook 0210 prints «<voice> (<size> bytes)» for every
    Kokoro voice described in usr/share/zeta/voices."""
    m = re.fullmatch(r"(\w+) \(", needle)
    if not m:
        return False
    voices = set()
    for path in glob.glob(os.path.join(VOICES, "*-kokoro.onnx.json")):
        with open(path, encoding="utf-8") as f:
            voices.add(json.load(f).get("kokoro", {}).get("voice"))
    hook = open(os.path.join(HOOKS, "0210-zeta-voice.hook.chroot"), encoding="utf-8").read()
    return (m.group(1) in voices and 'kvoices="$kvoices $1 ($size bytes)"' in hook
            and re.search(r'^echo "ZETA RAYS: natural voices \(Kokoro, Kitten\) installed:\$kvoices"$', hook, re.M)
            is not None)


def main():
    text = open(BUILD, encoding="utf-8").read()
    hooks = {os.path.basename(p): messages(p) for p in sorted(glob.glob(os.path.join(HOOKS, "*.hook.*")))}
    check("hooks: messages read", sum(len(v) for v in hooks.values()) > 50)
    lines = needles(text, build_vars())
    check("build.sh: final log checks found", len(lines) >= 15, len(lines))
    for needle in lines:
        if not needle.strip():
            check("build.sh: an empty line is never a check", False)
            continue
        if needle in EXTERNAL:
            check("«%s»: from %s" % (needle, EXTERNAL[needle]), True)
            continue
        where = printed_by(needle, hooks)
        if not where and kokoro_voice_printed(needle):
            where = ["0210-zeta-voice.hook.chroot (voice data)"]
        check("«%s» printed by %s" % (needle, ", ".join(where) or "no hook"), bool(where))

    # the checker itself: a reworded message must be caught
    toy = {"x": [("echo", list("ZETA RAYS: model ") + [WILD] + list(" present in the image"))]}
    check("self-test: one word fills a substitution",
          printed_by("ZETA RAYS: model qwen3:4b present in the image", toy) == ["x"])
    check("self-test: two words do not", printed_by("ZETA RAYS: model qwen 3 present in the image", toy) == [])
    check("self-test: a reworded line is caught", printed_by("ZETA RAYS: model qwen3 is in the image", toy) == [])
    err = {"x": [('echo "ZETA RAYS: ERROR - x" >&2', list("ZETA RAYS: ERROR - packages upgraded"))]}
    check("self-test: an error line never counts", printed_by("packages upgraded", err) == [])

    print("\n%d passed, %d failed" % (passed, failed))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
