# SPDX-License-Identifier: GPL-3.0-or-later
"""Algebra and calculus for ZETA: equations and systems, derivatives,
integrals, limits, sums, simplify, expand, factor (SymPy, Debian package
python3-sympy).

Nothing the user typed is ever given to eval(), not even SymPy's own
parser (which uses eval). The text is read HERE by a small parser that
knows numbers, single-letter variables, a fixed list of functions and
constants, + - * / ^ ! ( ) | and implicit products ("2x", "3(x+1)"); it
produces a tree of plain lists. The tree goes, as JSON on its standard
input, to symbolic_worker.py: a separate Python process that builds the
SymPy objects from the tree and nothing else, under a CPU limit, a memory
limit and a time limit (a hard integral can never hang ZETA: the process
is killed). SymPy is imported only there, so it costs nothing until a
question needs it.

  parse(text)            -> tree (raises Unreadable)
  run(request)           -> the worker's answer (raises Failed)
  available()            -> python3-sympy is installed
"""
from __future__ import annotations

import importlib.util
import json
import os
import re
import sys
import time

MAX_CHARS = 200
MAX_TOKENS = 120
MAX_DEPTH = 40
MAX_DIGITS = 30                   # of one number literal
MAX_ANSWER_BYTES = 8192           # the worker answers in at most 2000 characters
TIMEOUT = 15.0                    # seconds for the whole worker, SymPy's import included
WORKER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "symbolic_worker.py")

FUNCTIONS = frozenset(("sin", "cos", "tan", "cot", "sec", "csc", "asin", "acos", "atan", "sinh", "cosh",
                       "tanh", "exp", "ln", "log", "log10", "log2", "sqrt", "cbrt", "abs", "floor",
                       "ceiling"))
CONSTANTS = {"pi": "pi", "π": "pi", "e": "E", "i": "I", "oo": "oo", "∞": "oo", "inf": "oo",
             "infinity": "oo"}
MAX_UNKNOWN_LETTERS = 2           # «xy» is x·y; a longer unknown word is not maths

_TOKEN = re.compile(r"\s*(?:(?P<num>\d+(?:[.,]\d+)?)|(?P<name>log(?:10|2)\b|[a-z∞]+)|(?P<op>[-+*/^()=!|]))")


class Unreadable(ValueError):
    """The text is not an expression this parser reads."""


class Failed(Exception):
    """kind: "missing" (no SymPy), "timeout", "no_closed_form", "too_long",
    "failed"."""

    def __init__(self, kind: str):
        super().__init__(kind)
        self.kind = kind


def available() -> bool:
    """python3-sympy is installed (looked up, not imported)."""
    try:
        return importlib.util.find_spec("sympy") is not None
    except (ImportError, ValueError):
        return False


# ------------------------------------------------------------------ reading
def _tokens(text: str, decimal: str, words: dict, stop) -> list:
    for sign, plain in (("·", "*"), ("×", "*"), ("÷", "/"), ("−", "-"), ("–", "-"), ("**", "^"),
                        ("²", "^2"), ("³", "^3"), ("√", " sqrt "), ("π", " pi ")):
        text = text.replace(sign, plain)
    text = text.lower().strip()
    if not text or len(text) > MAX_CHARS:
        raise Unreadable(text)
    out, at = [], 0
    while at < len(text):
        m = _TOKEN.match(text, at)
        if not m:
            if text[at:].strip() == "":
                break
            raise Unreadable(text[at:])
        at = m.end()
        if m.group("num"):
            number = m.group("num")
            if "," in number:
                if decimal != ",":
                    raise Unreadable(number)
                number = number.replace(",", ".")
            if len(number.replace(".", "")) > MAX_DIGITS:
                raise Unreadable(number)
            out.append(("num", number))
        elif m.group("name"):
            if m.group("name") in stop:
                raise Unreadable(m.group("name"))      # «in», «di», «of»: a sentence, not maths
            out += _names(m.group("name"), words)
        else:
            out.append(("op", m.group("op")))
        if len(out) > MAX_TOKENS:
            raise Unreadable(text)
    return out


def _names(run: str, words: dict) -> list:
    """A run of letters: a function, a constant, a word of the language data
    for one of them («sen»), or single-letter variables multiplied. A
    function glued to letters takes variables only («sinx»): «sine», and an
    Italian word for «so» written without its accent, are words, not sin(e)
    and cos(i)."""
    run = words.get(run, run)
    if run in FUNCTIONS:
        return [("fn", run)]
    if run in CONSTANTS:
        return [("const", CONSTANTS[run])]
    for name in sorted(FUNCTIONS, key=len, reverse=True):
        if run.startswith(name) and len(run) > len(name) and run[len(name):].isalpha() \
                and len(run) - len(name) <= MAX_UNKNOWN_LETTERS:
            return [("fn", name)] + _variables(run[len(name):])
    return [("const", CONSTANTS[c]) if c in ("e", "i") else ("sym", c) for c in _letters(run)]


def _letters(run: str) -> str:
    if not run.isalpha() or len(run) > MAX_UNKNOWN_LETTERS:
        raise Unreadable(run)
    return run


def _variables(run: str) -> list:
    if any(c in CONSTANTS for c in _letters(run)):
        raise Unreadable(run)
    return [("sym", c) for c in run]


class _Parser:
    """equation := sum ('=' sum)?
    sum      := product (('+' | '-') product)*
    product  := unary (('*' | '/') unary | <implicit> power)*
    unary    := ('-' | '+') unary | power
    power    := postfix ('^' unary)?
    postfix  := atom '!'*
    atom     := number | variable | constant | function (atom | '(' sum ')')
              | '(' sum ')' | '|' sum '|'"""

    def __init__(self, tokens):
        self.tokens = tokens
        self.at = 0
        self.depth = 0

    def peek(self):
        return self.tokens[self.at] if self.at < len(self.tokens) else (None, None)

    def take(self, value=None):
        token = self.peek()
        if token[0] is None or (value is not None and token != ("op", value)):
            raise Unreadable(str(token))
        self.at += 1
        return token

    def equation(self):
        left = self.sum()
        if self.peek() == ("op", "="):
            self.take()
            return ["eq", left, self.sum()]
        return left

    def sum(self):
        node = self.product()
        while self.peek() in (("op", "+"), ("op", "-")):
            op = self.take()[1]
            node = ["add" if op == "+" else "sub", node, self.product()]
        return node

    def _starts_atom(self) -> bool:
        kind, value = self.peek()
        return kind in ("num", "sym", "const", "fn") or (kind == "op" and value == "(")

    def product(self):
        node = self.unary()
        while True:
            if self.peek() in (("op", "*"), ("op", "/")):
                op = self.take()[1]
                node = ["mul" if op == "*" else "div", node, self.unary()]
            elif self._starts_atom():
                node = ["mul", node, self.power()]
            else:
                return node

    def unary(self):
        if self.peek() in (("op", "-"), ("op", "+")):
            op = self.take()[1]
            inner = self.unary()
            return ["neg", inner] if op == "-" else inner
        return self.power()

    def power(self):
        node = self.postfix()
        if self.peek() == ("op", "^"):
            self.take()
            return ["pow", node, self.unary()]
        return node

    def postfix(self):
        node = self.atom()
        while self.peek() == ("op", "!"):
            self.take()
            node = ["fact", node]
        return node

    def _nested(self, closing):
        self.depth += 1
        if self.depth > MAX_DEPTH:
            raise Unreadable("depth")
        node = self.sum()
        self.take(closing)
        self.depth -= 1
        return node

    def atom(self):
        kind, value = self.take()
        if kind == "num":
            return ["num", value]
        if kind == "sym":
            return ["sym", value]
        if kind == "const":
            return ["const", value]
        if kind == "fn":
            if self.peek() == ("op", "("):
                self.take()
                return ["fn", value, self._nested(")")]
            return ["fn", value, self.power()]
        if (kind, value) == ("op", "("):
            return self._nested(")")
        if (kind, value) == ("op", "|"):
            return ["fn", "abs", self._nested("|")]
        raise Unreadable(str(value))


def parse(text: str, decimal: str = ".", words: dict | None = None, stop=()):
    """The tree of an expression or equation ("2x + 3 = 7"). Raises
    Unreadable for anything else, prose included. `words`: names of the
    language data for functions and constants («sen»); `stop`: short words
    that would otherwise read as two variables multiplied («in»)."""
    parser = _Parser(_tokens(text, decimal, words or {}, frozenset(stop)))
    try:
        tree = parser.equation()
    except RecursionError:
        raise Unreadable(text) from None
    if parser.at != len(parser.tokens):
        raise Unreadable(text)
    return tree


def symbols(tree) -> set:
    """The variables a tree uses."""
    if not isinstance(tree, list):
        return set()
    if tree[0] == "sym":
        return {tree[1]}
    return set().union(*(symbols(part) for part in tree[1:] if isinstance(part, list)))


def has_equation(tree) -> bool:
    return isinstance(tree, list) and tree[0] == "eq"


# ------------------------------------------------------------------ the worker
def run(request: dict, timeout: float = TIMEOUT) -> dict:
    """The worker's answer to a request ({"op": "solve", "trees": [...],
    "vars": [...]}...; see symbolic_worker.py). Raises Failed."""
    if not available():
        raise Failed("missing")
    import system
    started = time.monotonic()
    out = system.run([sys.executable, "-I", WORKER], timeout=timeout, input=json.dumps(request))
    if not out:
        # killed: by the caller's time limit or by its own CPU limit
        raise Failed("timeout" if time.monotonic() - started >= min(timeout - 0.5, 10.0) else "failed")
    if len(out) > MAX_ANSWER_BYTES:
        raise Failed("too_long")
    try:
        answer = json.loads(out.strip().splitlines()[-1])
    except (ValueError, IndexError):
        raise Failed("failed") from None
    if not isinstance(answer, dict):
        raise Failed("failed")
    if not answer.get("ok"):
        raise Failed(str(answer.get("error") or "failed"))
    return answer
