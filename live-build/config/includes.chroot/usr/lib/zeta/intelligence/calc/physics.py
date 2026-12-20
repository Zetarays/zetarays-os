# SPDX-License-Identifier: GPL-3.0-or-later
"""School physics with units: the formula, the numbers put in, the result
(pure: tested in tools/tests/test_compute.py).

The constants are the CODATA 2022 recommended values published by NIST
(https://physics.nist.gov/cuu/Constants/, May 2024); since the 2019 SI the
speed of light, Planck's constant, the elementary charge, Boltzmann's and
Avogadro's constants are exact, and standard gravity g = 9.80665 m/s² is
exact by convention (3rd CGPM, 1901). Python has no scipy.constants on
ZETA, so the few that are needed are written here.

quantities() finds "3 s", "2 kg", "10 m/s", "220 V" in a sentence (the
unit words are language data: compute.json "physics" > "units", plus the
length, weight, speed and volume words of search/answers.py) and turns them
into SI values. solve() applies one formula (chosen by the capability from
the words of the question) to them. The model never computes anything.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass

SOURCE = "CODATA 2022, NIST"

# id: (symbol, value, unit, exact)
CONSTANTS = {
    "c": ("c", 299792458.0, "m/s", True),
    "g": ("g", 9.80665, "m/s²", True),
    "G": ("G", 6.67430e-11, "m³/(kg·s²)", False),
    "h": ("h", 6.62607015e-34, "J·s", True),
    "e": ("e", 1.602176634e-19, "C", True),
    "k": ("k", 1.380649e-23, "J/K", True),
    "NA": ("N_A", 6.02214076e23, "1/mol", True),
    "R": ("R", 8.314462618, "J/(mol·K)", True),
    "me": ("m_e", 9.1093837139e-31, "kg", False),
    "mp": ("m_p", 1.67262192595e-27, "kg", False),
    "eps0": ("ε₀", 8.8541878188e-12, "F/m", False),
    "sigma": ("σ", 5.670374419e-8, "W/(m²·K⁴)", True),
}
G = CONSTANTS["g"][1]
C = CONSTANTS["c"][1]
H = CONSTANTS["h"][1]

# the dimensions search/answers.py does not know: symbol -> (dimension, SI factor)
_OWN_UNITS = {
    "s": ("time", 1.0), "ms": ("time", 0.001), "min": ("time", 60.0), "h": ("time", 3600.0),
    "m/s²": ("acceleration", 1.0),
    "V": ("voltage", 1.0), "mV": ("voltage", 0.001), "kV": ("voltage", 1000.0),
    "A": ("current", 1.0), "mA": ("current", 0.001),
    "Ω": ("resistance", 1.0), "kΩ": ("resistance", 1000.0), "MΩ": ("resistance", 1e6),
    "Hz": ("frequency", 1.0), "kHz": ("frequency", 1e3), "MHz": ("frequency", 1e6),
    "GHz": ("frequency", 1e9), "THz": ("frequency", 1e12),
    "N": ("force", 1.0),
}
_FAMILY = {"length": "length", "weight": "mass", "speed": "speed", "volume": "volume"}
_NUMBER = r"(?:\d[\d.,]*\d|\d)"


@dataclass(frozen=True)
class Quantity:
    dimension: str
    value: float                  # in SI units
    said: str                     # as the user wrote it: "3 s"


@dataclass(frozen=True)
class Result:
    symbol: str                   # "v"
    value: float                  # SI
    unit: str                     # "m/s"
    formula: str                  # "v = g·t"
    inputs: tuple                 # (symbol, Quantity or constant id) in the order of the formula
    note: str = ""                # "no_air": a key the capability phrases


def unit_table(answer_units: dict, own_words: dict) -> dict:
    """folded unit name -> (dimension, SI factor, symbol): the words of
    search/answers.py for length, weight, speed and volume, and
    compute.json's for the other dimensions."""
    table = {}
    for name, (family, symbol, factor) in answer_units.items():
        if family in _FAMILY and factor is not None:
            table[name] = (_FAMILY[family], float(factor), symbol)
    for symbol, words in own_words.items():
        if symbol in _OWN_UNITS:
            dimension, factor = _OWN_UNITS[symbol]
            for word in words:
                table[word] = (dimension, factor, symbol)
    return table


def quantities(text: str, units: dict, parse_number) -> list:
    """The measures in a folded sentence, in order. `parse_number` reads a
    number token (the decimal mark of the user's language)."""
    names = sorted(units, key=len, reverse=True)
    rx = re.compile(r"(?<![\w.,])(%s) ?(%s)(?![\w²/])" % (_NUMBER, "|".join(re.escape(n) for n in names)))
    found = []
    for m in rx.finditer(text):
        value = parse_number(m.group(1))
        if value is None:
            continue
        dimension, factor, symbol = units[m.group(2)]
        found.append(Quantity(dimension, float(value) * factor, "%s %s" % (m.group(1), symbol)))
    return found


def _first(qs, dimension):
    return next((q for q in qs if q.dimension == dimension), None)


def _fall(qs, kind):
    t, h = _first(qs, "time"), _first(qs, "length")
    if kind == "fall_speed" and t:
        return Result("v", G * t.value, "m/s", "v = g·t", (("g", "g"), ("t", t)), "no_air")
    if kind == "fall_speed" and h:
        return Result("v", math.sqrt(2 * G * h.value), "m/s", "v = √(2·g·h)", (("g", "g"), ("h", h)), "no_air")
    if kind == "fall_distance" and t:
        return Result("d", G * t.value ** 2 / 2, "m", "d = ½·g·t²", (("g", "g"), ("t", t)), "no_air")
    if kind == "fall_time" and h:
        return Result("t", math.sqrt(2 * h.value / G), "s", "t = √(2·h/g)", (("h", h), ("g", "g")), "no_air")
    return None


def _ohm(qs):
    v, i, r = _first(qs, "voltage"), _first(qs, "current"), _first(qs, "resistance")
    if i and r and not v:
        return Result("V", i.value * r.value, "V", "V = R·I", (("R", r), ("I", i)))
    if v and r and not i:
        if r.value == 0:
            return None
        return Result("I", v.value / r.value, "A", "I = V/R", (("V", v), ("R", r)))
    if v and i and not r:
        if i.value == 0:
            return None
        return Result("R", v.value / i.value, "Ω", "R = V/I", (("V", v), ("I", i)))
    return None


def _power(qs):
    v, i, r = _first(qs, "voltage"), _first(qs, "current"), _first(qs, "resistance")
    if v and i:
        return Result("P", v.value * i.value, "W", "P = V·I", (("V", v), ("I", i)))
    if i and r:
        return Result("P", i.value ** 2 * r.value, "W", "P = R·I²", (("R", r), ("I", i)))
    if v and r and r.value:
        return Result("P", v.value ** 2 / r.value, "W", "P = V²/R", (("V", v), ("R", r)))
    return None


def _two(qs, a, b):
    first, second = _first(qs, a), _first(qs, b)
    return (first, second) if first and second else (None, None)


def solve(kind: str, qs) -> Result | None:
    """The formula `kind` applied to the quantities; None when a needed
    quantity is missing (or a division by zero)."""
    if kind in ("fall_speed", "fall_distance", "fall_time"):
        return _fall(qs, kind)
    if kind == "ohm":
        return _ohm(qs)
    if kind == "electric_power":
        return _power(qs)
    m = _first(qs, "mass")
    if kind == "kinetic_energy":
        m, v = _two(qs, "mass", "speed")
        return Result("E", m.value * v.value ** 2 / 2, "J", "E = ½·m·v²", (("m", m), ("v", v))) if m else None
    if kind == "potential_energy":
        m, h = _two(qs, "mass", "length")
        return Result("E", m.value * G * h.value, "J", "E = m·g·h", (("m", m), ("g", "g"), ("h", h))) if m else None
    if kind == "force":
        m, a = _two(qs, "mass", "acceleration")
        return Result("F", m.value * a.value, "N", "F = m·a", (("m", m), ("a", a))) if m else None
    if kind == "weight" and m:
        return Result("F", m.value * G, "N", "F = m·g", (("m", m), ("g", "g")))
    if kind == "momentum":
        m, v = _two(qs, "mass", "speed")
        return Result("p", m.value * v.value, "kg·m/s", "p = m·v", (("m", m), ("v", v))) if m else None
    if kind == "mass_energy" and m:
        return Result("E", m.value * C ** 2, "J", "E = m·c²", (("m", m), ("c", "c")))
    if kind == "average_speed":
        d, t = _two(qs, "length", "time")
        return Result("v", d.value / t.value, "m/s", "v = d/t", (("d", d), ("t", t))) if d and t.value else None
    if kind == "travel_time":
        d, v = _two(qs, "length", "speed")
        return Result("t", d.value / v.value, "s", "t = d/v", (("d", d), ("v", v))) if d and v.value else None
    if kind == "travel_distance":
        v, t = _two(qs, "speed", "time")
        return Result("d", v.value * t.value, "m", "d = v·t", (("v", v), ("t", t))) if v else None
    if kind == "density":
        m, vol = _two(qs, "mass", "volume")
        return Result("ρ", m.value / vol.value, "kg/m³", "ρ = m/V", (("m", m), ("V", vol))) \
            if m and vol.value else None
    f = _first(qs, "frequency")
    if kind == "wavelength" and f and f.value:
        return Result("λ", C / f.value, "m", "λ = c/f", (("c", "c"), ("f", f)))
    if kind == "photon_energy" and f:
        return Result("E", H * f.value, "J", "E = h·f", (("h", "h"), ("f", f)))
    return None
