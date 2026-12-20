# SPDX-License-Identifier: GPL-3.0-or-later
"""The process that runs SymPy for calc/symbolic.py (never imported by
ZETA: started as `python3 -I symbolic_worker.py`, one request each).

It reads one JSON request on its standard input, builds the SymPy objects
from the parsed tree (plain lists made by symbolic.parse: no text is ever
parsed or evaluated here), answers with one JSON line and exits. Limits:
CPU seconds and address space (setrlimit), a lower priority (nice 10); the caller
also kills it after a time limit.

Requests: {"op": ..., "trees": [tree, ...], ...}
  solve      trees: equations (or expressions = 0); "vars": optional names
  diff       trees[0]; "var"; "order"
  integrate  trees[0]; "var"; optional "low", "high" (trees)
  limit      trees[0]; "var"; "to" (tree); optional "side" ("+" or "-")
  sum        trees[0]; "var"; "low", "high" (trees)
  simplify | expand | factor | evaluate    trees[0]

Answer: {"ok": true, "result": text, "approx": text or null, "steps":
[[kind, text], ...], "solutions": [{name: text}, ...], "complex": bool}
or {"ok": false, "error": "no_closed_form" | "bad_input" | "failed" | "too_long"}
("too_long": the answer would be longer than MAX_ANSWER characters, like
the expansion of (x+1)^1000).
Results are written the way people type them: ^ for powers, π, e, i, ∞.
"""
import json
import os
import re
import resource
import sys

CPU_SECONDS = 12
MEMORY = 2 * 1024 ** 3
APPROX_DIGITS = 10
MAX_ANSWER = 2000                 # characters of the JSON answer: a result to read, not a file


def _limits():
    resource.setrlimit(resource.RLIMIT_CPU, (CPU_SECONDS, CPU_SECONDS + 1))
    resource.setrlimit(resource.RLIMIT_AS, (MEMORY, MEMORY))
    try:
        os.nice(10)
    except OSError:
        pass


def _builder(sp):
    functions = {
        "sin": sp.sin, "cos": sp.cos, "tan": sp.tan, "cot": sp.cot, "sec": sp.sec, "csc": sp.csc,
        "asin": sp.asin, "acos": sp.acos, "atan": sp.atan, "sinh": sp.sinh, "cosh": sp.cosh,
        "tanh": sp.tanh, "exp": sp.exp, "ln": sp.log, "log": sp.log, "sqrt": sp.sqrt,
        "cbrt": sp.cbrt, "abs": sp.Abs, "floor": sp.floor, "ceiling": sp.ceiling,
        "log10": lambda x: sp.log(x, 10), "log2": lambda x: sp.log(x, 2),
    }
    constants = {"pi": sp.pi, "E": sp.E, "I": sp.I, "oo": sp.oo}
    binary = {"add": lambda a, b: a + b, "sub": lambda a, b: a - b, "mul": lambda a, b: a * b,
              "div": lambda a, b: a / b, "pow": lambda a, b: a ** b}

    def build(node):
        kind = node[0]
        if kind == "num":
            return sp.Rational(node[1]) if "." in node[1] else sp.Integer(node[1])
        if kind == "sym":
            return sp.Symbol(node[1])
        if kind == "const":
            return constants[node[1]]
        if kind == "neg":
            return -build(node[1])
        if kind == "fact":
            return sp.factorial(build(node[1]))
        if kind == "fn":
            return functions[node[1]](build(node[2]))
        if kind in binary:
            return binary[kind](build(node[1]), build(node[2]))
        if kind == "eq":
            return sp.Eq(build(node[1]), build(node[2]), evaluate=False)
        raise KeyError(kind)
    return build


def _text(sp, value) -> str:
    text = sp.sstr(value).replace("**", "^")
    for pattern, plain in ((r"\blog\(", "ln("), (r"\bpi\b", "π"), (r"\bE\b", "e"), (r"\bI\b", "i"),
                           (r"\boo\b", "∞"), (r"\bAbs\(", "abs(")):
        text = re.sub(pattern, plain, text)
    return text


def _approx(sp, value):
    """A decimal value when the exact one is not a plain number."""
    try:
        if value.free_symbols or value.is_Integer or value.is_Rational or value.has(sp.oo, -sp.oo, sp.zoo):
            return None
        number = sp.N(value, APPROX_DIGITS)
        return _text(sp, number) if number.is_number else None
    except (TypeError, ValueError, AttributeError):
        return None


def _as_zero(sp, eq):
    """lhs - rhs of an equation; an expression stays as it is (= 0)."""
    return eq.lhs - eq.rhs if isinstance(eq, sp.Equality) else eq


def _solve(sp, exprs, names):
    eqs = [_as_zero(sp, e) for e in exprs]
    free = set().union(*(e.free_symbols for e in eqs))
    if names:
        unknowns = [sp.Symbol(n) for n in names]
    elif len(eqs) == 1 and sp.Symbol("x") in free:
        unknowns = [sp.Symbol("x")]
    else:
        unknowns = sorted(free, key=lambda s: s.name)[:max(1, len(eqs))]
    if not unknowns:
        return {"ok": False, "error": "bad_input"}
    steps = []
    if len(eqs) == 1 and len(unknowns) == 1:
        f = sp.expand(eqs[0])
        x = unknowns[0]
        if f == 0:
            return {"ok": True, "result": "identity", "steps": [], "solutions": [], "complex": False,
                    "vars": [x.name]}
        steps.append(["zero", _text(sp, f)])
        if f.is_polynomial(x):
            factored = sp.factor(f)
            if factored != f and (factored.is_Mul or factored.is_Pow):
                steps.append(["factor", _text(sp, factored)])
            elif sp.degree(f, x) == 2:
                a, b, c = (f.coeff(x, k) for k in (2, 1, 0))
                steps.append(["discriminant", _text(sp, sp.simplify(b ** 2 - 4 * a * c))])
        found = sp.solve(f, x, dict=True)
    else:
        found = sp.solve(eqs, unknowns, dict=True)
    solutions, complex_ = [], False
    for sol in found:
        row = {}
        for k, v in sol.items():
            if v.is_real is False:
                complex_ = True
            row[k.name] = {"exact": _text(sp, v), "approx": _approx(sp, v)}
        solutions.append(row)
    return {"ok": True, "result": "solved" if solutions else "none", "steps": steps,
            "solutions": solutions, "complex": complex_, "vars": [u.name for u in unknowns]}


def _var(sp, request, expr):
    name = request.get("var")
    if name:
        return sp.Symbol(name)
    free = sorted(expr.free_symbols, key=lambda s: s.name)
    return sp.Symbol("x") if sp.Symbol("x") in free or not free else free[0]


def _single(sp, value, unevaluated=None):
    if unevaluated is not None and value.has(unevaluated):
        return {"ok": False, "error": "no_closed_form"}
    return {"ok": True, "result": _text(sp, value), "approx": _approx(sp, value)}


def answer(request: dict) -> dict:
    import sympy as sp
    build = _builder(sp)
    op = request.get("op")
    trees = request.get("trees") or []
    if not trees or len(trees) > 6:
        return {"ok": False, "error": "bad_input"}
    exprs = [build(t) for t in trees]
    if op == "solve":
        return _solve(sp, exprs, request.get("vars") or [])
    expr = exprs[0]
    if isinstance(expr, sp.Equality):
        return {"ok": False, "error": "bad_input"}
    if op == "simplify":
        return _single(sp, sp.simplify(expr))
    if op == "expand":
        return _single(sp, sp.expand(expr))
    if op == "factor":
        return _single(sp, sp.factor(expr))
    if op == "evaluate":
        return _single(sp, sp.simplify(expr))
    x = _var(sp, request, expr)
    if op == "diff":
        order = max(1, min(int(request.get("order") or 1), 10))
        return _single(sp, sp.simplify(sp.diff(expr, x, order)))
    if op == "integrate":
        if request.get("low") is not None and request.get("high") is not None:
            low, high = build(request["low"]), build(request["high"])
            return _single(sp, sp.integrate(expr, (x, low, high)), sp.Integral)
        return _single(sp, sp.integrate(expr, x), sp.Integral)
    if op == "limit":
        to = build(request["to"])
        side = request.get("side")
        if side in ("+", "-") or to in (sp.oo, -sp.oo):
            return _single(sp, sp.limit(expr, x, to, side or "+"), sp.Limit)
        right, left = sp.limit(expr, x, to, "+"), sp.limit(expr, x, to, "-")
        if right != left:
            return {"ok": True, "result": "sides", "left": _text(sp, left), "right": _text(sp, right)}
        return _single(sp, right, sp.Limit)
    if op == "sum":
        low, high = build(request["low"]), build(request["high"])
        return _single(sp, sp.summation(expr, (x, low, high)), sp.Sum)
    return {"ok": False, "error": "bad_input"}


def main() -> int:
    _limits()
    try:
        request = json.loads(sys.stdin.read(64 * 1024))
        out = answer(request if isinstance(request, dict) else {})
    except (KeyError, TypeError, ValueError, IndexError, ZeroDivisionError):
        out = {"ok": False, "error": "bad_input"}
    except (MemoryError, RecursionError):
        out = {"ok": False, "error": "failed"}
    except Exception:  # noqa: BLE001 - SymPy raises many kinds (NotImplementedError, PolynomialError...)
        out = {"ok": False, "error": "no_closed_form"}
    line = json.dumps(out, ensure_ascii=False)
    if len(line) > MAX_ANSWER:
        line = json.dumps({"ok": False, "error": "too_long"})
    sys.stdout.write(line + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
