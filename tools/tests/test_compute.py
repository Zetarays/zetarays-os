#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for ZETA's exact answers (agent/cap_compute.py, 6.0) and their
engines: calc/numwords.py, calc/physics.py, calc/symbolic.py (+ the
worker, when python3-sympy is installed), sources/rates.py (with a
recorded-format ECB file, tools/tests/data/ecb-eurofxref-daily.xml: no
network), the password that is never kept, and the routing of
understanding().

The clock is fixed (Friday 18 December 2026, 12:00, Europe/Rome).

    python3 tools/tests/test_compute.py
"""
import datetime
import json
import os
import random
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(HERE, "data", "compute_cases.json"), encoding="utf-8") as f:
    CASES = json.load(f)               # the questions: Italian lives in data, not in code
CHROOT = os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot")
sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))
os.environ.setdefault("ZETA_I18N_DATA", os.path.join(CHROOT, "usr", "share", "zeta", "i18n-data"))
TMP = os.path.realpath(tempfile.mkdtemp(prefix="zeta-compute-test-"))
os.environ["HOME"] = TMP
os.environ["XDG_RUNTIME_DIR"] = TMP
for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LC_TIME", "LC_MONETARY"):
    os.environ.pop(name, None)
os.environ["LANG"] = "C"
os.environ["TZ"] = "Europe/Rome"
time.tzset()

from i18n import speaking  # noqa: E402
from intelligence.agent import capabilities as C  # noqa: E402
from intelligence.agent import cap_compute as K  # noqa: E402
from intelligence.calc import numwords, physics, symbolic  # noqa: E402
from intelligence.sources import net, rates  # noqa: E402

NOON = datetime.datetime(2026, 12, 18, 12, 0).timestamp()
K.NOW = lambda: NOON
K.RANDOM = random.Random(7)
passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
    else:
        failed += 1
        print("FAIL", name, detail)


def answer(question, lang="en"):
    with speaking(lang):
        return K.solve(question)


def expect(lang, question, *pieces, ok=True):
    """The answer contains every piece (and is ok / not ok)."""
    got = answer(question, lang)
    good = got is not None and got.ok == ok and all(p in got.message for p in pieces)
    check("%s %r" % (lang, question), good, None if got is None else got.message)


def not_ours(lang, question):
    with speaking(lang):
        got = K.solve(question, live=False)
    check("not ours %s %r" % (lang, question), got is None, None if got is None else got.message)


check("registered as «compute», read-only", C.REGISTRY["compute"].risk == "read")

# ================================================================ arithmetic (IT/EN, the tricky numbers)
for lang, q, pieces in CASES["arithmetic"]:
    expect(lang, q, *pieces)
for lang, q in CASES["not_ours"]:
    not_ours(lang, q)
check("division by zero is no answer", K.compute({"question": "1/0"}).ok is False)
es = K.compute({"question": "what is love"})
check("no answer: a failure, never a guess", not es.ok and "15 times 23" in es.message, es.message)

# ================================================================ percentages, VAT, discount, tip, split
os.environ["LANG"] = "it_IT.UTF-8"
for lang, q, pieces in CASES["percentages"]:
    expect(lang, q, *pieces)
os.environ["LANG"] = "C"
expect("en", "add vat to 100", "Which VAT rate", ok=False)      # no country: the rate is asked
expect("en", "tip on 50", "10%", "55")
os.environ["LANG"] = "en_US.UTF-8"
expect("en", "tip on 50", "18%", "59")
os.environ["LANG"] = "C"

# ================================================================ units
for lang, q, pieces in CASES["units"]:
    expect(lang, q, *pieces)

# ================================================================ dates
for lang, q, pieces in CASES["dates"]:
    expect(lang, q, *pieces)
expect("en", "how old is someone born on 25 december 2030", "hasn't come yet", ok=False)
check("date words", K.date_words(datetime.date(2026, 12, 25)) == "Friday 25 December 2026")

# ================================================================ time zones (local tzdata)
for lang, q, pieces in CASES["time"]:
    expect(lang, q, *pieces)

# ================================================================ numbers in words, roman numerals
for lang, q, pieces in CASES["numbers"]:
    expect(lang, q, *pieces)
expect("en", "5000 in roman numerals", "1 to 3999", ok=False)

IT, EN = (numwords.Words(K._W["number_words"][k]) for k in ("it", "en"))
for words, samples in ((IT, {int(n): text for n, text in CASES["words_it"].items()}),
                       (EN, {0: "zero", 15: "fifteen", 21: "twenty-one", 100: "one hundred",
                             115: "one hundred fifteen", 2005: "two thousand five",
                             1000000: "one million", 1234567: "one million two hundred thirty-four thousand "
                                                             "five hundred sixty-seven", -3: "minus three"})):
    for n, text in samples.items():
        check("write %d" % n, words.write(n) == text, words.write(n))
# every number from 0 to 3000 and a few large ones, both ways, in both languages
rng = random.Random(3)
for words in (IT, EN):
    sample = list(range(0, 3001)) + [rng.randint(3000, 10 ** 12 - 1) for _ in range(300)]
    bad = [n for n in sample if words.read(K._fold(words.write(n)).split()) != n]
    check("numbers read back (%s): %d values" % (words.t["style"], len(sample)), not bad, bad[:5])
for text in CASES["not_numbers"]:
    value = IT.read(text.split()) if IT.read(text.split()) is not None else EN.read(text.split())
    check("not a number: %r" % text, value is None, value)
for text, loose, digits in CASES["digits_in"]:      # an ambiguous word only when loose
    check("digits in %r" % text, numwords.digits_in(text, [IT, EN], loose=loose) == digits)
for n in range(1, 4000):
    if numwords.from_roman(numwords.to_roman(n)) != n:
        check("roman %d" % n, False)
        break
else:
    check("roman numerals 1..3999 both ways", True)
check("roman: not standard", numwords.from_roman("IIII") is None and numwords.from_roman("MIM") is None
      and numwords.from_roman("") is None and numwords.to_roman(0) is None and numwords.to_roman(4000) is None)

# ================================================================ chance (seeded) and the password
for lang, q, pieces in CASES["chance"]:
    expect(lang, q, *pieces)
for _ in range(200):
    got = K.solve("random number between 1 and 6")
    value = got.data["value"]
    if not 1 <= value <= 6:
        check("random in range", False, value)
        break
else:
    check("random numbers stay in range", True)
coins = {K.solve("flip a coin").message for _ in range(50)}
check("a coin has two faces", coins == {"Heads!", "Tails!"}, coins)

pw = K.solve("generate a password")
secret = pw.message.split(": ", 1)[1].split("\n")[0]
check("password: 16 characters, letters, digits, symbols", len(secret) == 16
      and any(c.isdigit() for c in secret) and any(c.isalpha() for c in secret)
      and any(c in K._SYMBOLS for c in secret), secret)
check("password: content-free log line", secret not in pw.data["log"])
pw2 = answer(CASES["password_24_plain"][1], CASES["password_24_plain"][0])
s2 = pw2.message.split(": ", 1)[1].split("\n")[0]
check("password: length and no symbols", len(s2) == 24 and s2.isalnum(), s2)
pin = answer(CASES["pin"][1], CASES["pin"][0])
check("pin: six digits", pin.message.split(": ", 1)[1].split("\n")[0].isdigit())
expect("en", "generate a password of 300 characters", "8 to 128", ok=False)

from intelligence import memory  # noqa: E402
from intelligence.agent import agent  # noqa: E402
out = agent.execute("compute", {"question": "generate a strong password"}, origin="local")
made = out.message.split(": ", 1)[1].split("\n")[0]
log = open(agent.LOG, encoding="utf-8").read()
check("password never in the action log", made not in log and "compute" in log)
check("password masked for the history", made not in memory.without_shown_once("x " + made + " y"))
m = memory.Memory()
m.save_turn("generate a strong password", out.message, operation=True)
from intelligence import store  # noqa: E402
kept = " ".join(content for _role, content, _a in store.recent_turns(5))
check("password never in the conversation history", made not in kept and "***" in kept, kept[:120])
journal = os.path.join(TMP, ".local", "share", "zeta", "journal.jsonl")
check("password never in the journal", not os.path.exists(journal) or made not in open(journal).read())

# ================================================================ currencies (ECB file, no network)
with open(os.path.join(HERE, "data", "ecb-eurofxref-daily.xml"), "rb") as f:
    ECB = f.read()
fetches = []


def fake_fetch(url, **kw):
    fetches.append(url)
    return net.Fetched(url, "text/xml", "utf-8", ECB)


day, per_euro = rates.parse(ECB)
check("ECB file read", day == datetime.date(2026, 12, 17) and per_euro["USD"] == 1.1723 and per_euro["EUR"] == 1.0
      and len(per_euro) == 30, (day, len(per_euro)))
for bad in (b"", b"<html>maintenance</html>", b"<Cube time='2026-12-17'><Cube currency='USD' rate='1'/>"):
    try:
        rates.parse(bad)
        check("bad ECB file refused", False, bad)
    except ValueError:
        check("bad ECB file refused", True)
import intelligence.sources as SRC  # noqa: E402
real_fetch, real_online = net.fetch, SRC.online
net.fetch = fake_fetch
SRC.online = lambda settings=None: False
expect(*CASES["currency_off"], "Looking online is turned off", ok=False)
check("switch off: nothing fetched", not fetches)
SRC.online = lambda settings=None: True
for lang, q, pieces in CASES["currency"]:
    expect(lang, q, *pieces)
check("one request, to the ECB address", fetches == [rates.URL], fetches)
check("cached for a day: still one request", len(fetches) == 1, fetches)
cache = json.load(open(rates.CACHE_FILE))
check("cache written, private", cache["day"] == "2026-12-17" and os.stat(rates.CACHE_FILE).st_mode & 0o077 == 0)
rates._memory.clear()
expect("en", "100 eur in usd", "117.23")
check("disk cache used", len(fetches) == 1)


def offline(url, **kw):
    raise net.FetchError("offline", "I can't reach ecb.europa.eu: there seems to be no internet connection "
                                    "right now.")


net.fetch = offline
rates._memory.clear()
old = rates.get(now=time.time() + 2 * 86400)
check("offline: an older copy, marked stale", old.stale and old.day == datetime.date(2026, 12, 17))
rates._failed["at"] = None
try:
    rates.get(now=time.time() + 30 * 86400)
    check("offline, nothing recent: an error", False)
except rates.RatesError as e:
    check("offline, nothing recent: an error", "internet" in str(e), str(e))
online, offline_q = CASES["needs_network"]
check("currency questions need the network", K.needs_network(online) and not K.needs_network(offline_q))
net.fetch, SRC.online = real_fetch, real_online

# ================================================================ physics
for lang, q, pieces in CASES["physics"]:
    expect(lang, q, *pieces)
UNITS = K._physics_units()
qs = physics.quantities(CASES["physics_quantities"], UNITS, lambda t: float(t))
check("quantities found", [q.dimension for q in qs] == ["mass", "speed", "time"], qs)
check("no formula without its measures", physics.solve("kinetic_energy", qs[:1]) is None
      and physics.solve("ohm", []) is None and physics.solve("density", []) is None)
check("constants: exact ones exact", physics.CONSTANTS["c"][1] == 299792458 and physics.CONSTANTS["g"][1] == 9.80665)

# ================================================================ algebra: the parser (no SymPy needed)
P = symbolic.parse
check("parse: precedence", P("2+3*x^2") == ["add", ["num", "2"], ["mul", ["num", "3"], ["pow", ["sym", "x"], ["num", "2"]]]])
check("parse: implicit product", P("2x(x+1)") == ["mul", ["mul", ["num", "2"], ["sym", "x"]],
                                                ["add", ["sym", "x"], ["num", "1"]]])
check("parse: equation", P("2x + 3 = 7")[0] == "eq")
check("parse: functions and constants", P("sin(pi/6) + e^2")[1] == ["fn", "sin", ["div", ["const", "pi"], ["num", "6"]]])
check("parse: a name of the language data", P(CASES["symbolic_words"]["sin_word"], words=K._W["symbolic_words"])
      == ["fn", "sin", ["sym", "x"]])
check("parse: decimal comma", P("2,5x", decimal=",") == ["mul", ["num", "2.5"], ["sym", "x"]])
check("parse: xy is x times y", P("xy") == ["mul", ["sym", "x"], ["sym", "y"]])
check("parse: |x|", P("|x - 1|") == ["fn", "abs", ["sub", ["sym", "x"], ["num", "1"]]])
check("parse: factorial", P("5!") == ["fact", ["num", "5"]])
check("symbols", symbolic.symbols(P("x^2 + y = z")) == {"x", "y", "z"})
for evil in CASES["unreadable"] + ["a" * 300, "(" * 60 + "x" + ")" * 60, "x" + "+x" * 200, "1" * 40]:
    try:
        P(evil)
        check("refused: %r" % evil[:30], False)
    except symbolic.Unreadable:
        check("refused: %r" % evil[:30], True)

req = K._symbolic_request("symbolic_solve", {"e": "x^2 - 5x + 6 = 0"}, "")
check("solve request", req["op"] == "solve" and req["trees"][0][0] == "eq")
req = K._symbolic_request("symbolic_integrate", {"e": "x^2", "lo": "0", "hi": "1"}, "")
check("definite integral request", req["low"] == ["num", "0"] and req["high"] == ["num", "1"] and req["var"] == "x")
req = K._symbolic_request("symbolic_limit", {"e": "sin(x)/x", "v": "x", "to": "0"}, "")
check("limit request", req["to"] == ["num", "0"] and req["side"] is None)
req = K._symbolic_request("symbolic_limit", {"e": "1/x", "v": "x", "to": "0+"}, "")
check("one-sided limit request", req["side"] == "+")
req = K._symbolic_request("symbolic_diff", {"e": "x^3 sin(x)", "order": CASES["symbolic_words"]["order_word"]}, "")
check("second derivative request", req["order"] == 2 and req["var"] == "x")
check("not an equation: not solved", K._symbolic_request("symbolic_solve", {"e": "x^2"}, "") is None)
check("prose is not algebra", K._symbolic_request("symbolic_simplify", {"e": CASES["symbolic_words"]["prose"]}, "") is None)
check("system split", len(K._symbolic_request("symbolic_solve", {"e": "x + y = 10, x - y = 2"}, "")["trees"]) == 2)
check("text of a result", K._symbolic_text({"op": "solve", "said": "x^2-4=0"}, {
    "result": "solved", "vars": ["x"], "steps": [["factor", "(x - 2)*(x + 2)"]],
    "solutions": [{"x": {"exact": "-2", "approx": None}}, {"x": {"exact": "2", "approx": None}}]}).endswith(
    "x = -2 or x = 2."))
with speaking("it"):
    check("decimal mark in algebra results", K._value_text({"exact": "sqrt(2)", "approx": "1.414213562"})
          == "sqrt(2) ≈ 1,414213562")

if symbolic.available():
    for lang, q, pieces in CASES["sympy"]:
        expect(lang, q, *pieces)
    started = time.monotonic()
    try:
        symbolic.run({"op": "integrate", "trees": [P("e^(x^5)*sin(x^7)*tan(x^3)")], "var": "x"}, timeout=3)
        check("hard integral: an answer or a refusal", True)
    except symbolic.Failed as e:
        check("hard integral stopped in time", e.kind in ("timeout", "no_closed_form", "failed")
              and time.monotonic() - started < 6, (e.kind, time.monotonic() - started))
else:
    print("SKIP SymPy cases: python3-sympy is not installed here (it is in the image)")
    check("no SymPy: algebra is not claimed", K.understand(CASES["no_sympy"]) is None)
    out = K.compute({"question": CASES["no_sympy"]})
    check("no SymPy: said honestly", not out.ok and "python3-sympy" in out.message, out.message)

# ================================================================ routing through understanding()
from intelligence.agent.understanding import understanding  # noqa: E402
for said, name in CASES["routes"]:
    got = understanding(said)
    check("route %r" % said, bool(got) and len(got) == 1 and got[0][0] == name, got)
for said in CASES["not_compute"]:
    got = understanding(said)
    check("not compute: %r" % said, not got or all(a[0] != "compute" for a in got), got)

print("OK compute: %d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
