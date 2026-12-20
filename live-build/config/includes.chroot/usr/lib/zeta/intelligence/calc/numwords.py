# SPDX-License-Identifier: GPL-3.0-or-later
"""Numbers in words, both ways, and roman numerals (pure: tested in
tools/tests/test_compute.py).

The words are language data (i18n-data/compute.json, "number_words"), one
table per language with the units (0-9), teens (10-19), tens (20-90), the
hundred, thousand, million and billion words ([singular, plural]), "minus",
"point" and "and". Two ways of joining them, the table's "style":

  joined   one word below a million ("2023" is a single word); a tens word
           loses its last vowel before a unit that starts with a vowel, the
           hundred word before the words listed in "hundred_elision"; a
           unit at the end of a longer word may take another spelling
           ("final"); the plural thousand word is glued after the count,
           the singular one stands for 1000 alone
  spaced   one word per part, tens and units joined by a hyphen

Reading accepts both the spellings with and without accents (the text is
folded first) and is strict: "two three" is not a number, and a word that
is also an everyday word ("ambiguous") is read as a number only when the
caller says so.
"""
from __future__ import annotations

import re

MAX_VALUE = 10 ** 12 - 1
_ROMAN = ((1000, "M"), (900, "CM"), (500, "D"), (400, "CD"), (100, "C"), (90, "XC"), (50, "L"),
          (40, "XL"), (10, "X"), (9, "IX"), (5, "V"), (4, "IV"), (1, "I"))
_ROMAN_FORM = re.compile(r"^M{0,3}(?:CM|CD|D?C{0,3})(?:XC|XL|L?X{0,3})(?:IX|IV|V?I{0,3})$")
_VOWELS = "aeiou"


# ------------------------------------------------------------------ roman numerals
def to_roman(n: int) -> str | None:
    """1..3999 as a roman numeral; None outside that range."""
    if not isinstance(n, int) or not 1 <= n <= 3999:
        return None
    out = []
    for value, letters in _ROMAN:
        count, n = divmod(n, value)
        out.append(letters * count)
    return "".join(out)


def from_roman(text: str) -> int | None:
    """The value of a roman numeral written the standard way ("MCMXC");
    None for anything else ("IIII", "MIM", "")."""
    s = (text or "").strip().upper()
    if not s or not _ROMAN_FORM.match(s):
        return None
    total, at = 0, 0
    for value, letters in _ROMAN:
        while s.startswith(letters, at):
            total += value
            at += len(letters)
    return total


# ------------------------------------------------------------------ writing
class Words:
    """One language's number words (a "number_words" table)."""

    def __init__(self, table: dict):
        self.t = table
        self.units = list(table["units"])
        self.teens = list(table["teens"])
        self.tens = list(table["tens"])
        self.joined = table.get("style") == "joined"
        self.values = self._values()

    def _values(self) -> dict:
        values = {w: i for i, w in enumerate(self.units)}
        values.update({w: 10 + i for i, w in enumerate(self.teens)})
        values.update({w: 20 + 10 * i for i, w in enumerate(self.tens)})
        for word, spelled in (self.t.get("final") or {}).items():
            values.setdefault(spelled, values.get(word))
        return values

    # --- writing
    def _below_hundred(self, n: int) -> str:
        if n < 10:
            return self.units[n]
        if n < 20:
            return self.teens[n - 10]
        tens, unit = divmod(n, 10)
        word = self.tens[tens - 2]
        if not unit:
            return word
        if not self.joined:
            return word + "-" + self.units[unit]
        piece = self.units[unit]
        return (word[:-1] if piece[0] in _VOWELS else word) + piece

    def _below_thousand(self, n: int) -> str:
        hundreds, rest = divmod(n, 100)
        parts = []
        if hundreds:
            hundred = self.t["hundred"]
            if self.joined:
                head = (self.units[hundreds] if hundreds > 1 else "") + hundred
                tail = self._below_hundred(rest) if rest else ""
                if tail in self.t.get("hundred_elision", ()):
                    head = head[:-1]
                return head + tail
            parts.append(self.units[hundreds] + " " + hundred)
        if rest or not parts:
            parts.append(self._below_hundred(rest))
        return " ".join(parts)

    def _below_million(self, n: int) -> str:
        thousands, rest = divmod(n, 1000)
        if not thousands:
            return self._below_thousand(n)
        single, plural = self.t["thousand"]
        if self.joined:
            head = single if thousands == 1 else self._below_thousand(thousands) + plural
            return head + (self._below_thousand(rest) if rest else "")
        head = self._below_thousand(thousands) + " " + single
        return head + (" " + self._below_thousand(rest) if rest else "")

    def _final(self, word: str) -> str:
        for unit, spelled in (self.t.get("final") or {}).items():
            if word.endswith(unit) and len(word) > len(unit):
                return word[:-len(unit)] + spelled
        return word

    def write(self, n: int) -> str | None:
        """The whole number n in words; None beyond MAX_VALUE."""
        if not isinstance(n, int) or abs(n) > MAX_VALUE:
            return None
        if n < 0:
            return self.t["minus"] + " " + self.write(-n)
        parts = []
        for scale, key in ((10 ** 9, "billion"), (10 ** 6, "million")):
            count, n = divmod(n, scale)
            if count:
                single, plural = self.t[key]
                if count == 1:
                    parts.append(self.t["one"] + " " + single)
                else:
                    parts.append(self.write(count) + " " + (plural if self.joined else single))
        if n or not parts:
            parts.append(self._below_million(n))
        if self.joined:
            parts = [self._final(p) for p in parts]
        return " ".join(parts)

    def write_decimal(self, whole: int, fraction: str) -> str | None:
        """"3.25" as words: the whole part, the "point" word and the
        fraction, read as one number ("fraction_as_number") or digit by
        digit."""
        head = self.write(whole)
        if head is None or not fraction.isdigit():
            return None
        if self.t.get("fraction_as_number") and not fraction.startswith("0") and len(fraction) <= 3:
            tail = self.write(int(fraction))
        else:
            tail = " ".join(self.units[int(d)] for d in fraction)
        return "%s %s %s" % (head, self.t["point"], tail)

    # --- reading
    def _joined_below_hundred(self, s: str):
        if s in self.values:
            return self.values[s]
        for i, word in enumerate(self.tens):
            for stem in (word, word[:-1]):
                rest = s[len(stem):] if s.startswith(stem) else None
                if rest and rest in self.values and 1 <= self.values[rest] <= 9 \
                        and (stem == word) != (rest[0] in _VOWELS):
                    return 20 + 10 * i + self.values[rest]
        return None

    def _joined_below_thousand(self, s: str):
        stem = self.t["hundred"][:-1]
        at = s.find(stem)
        if at < 0:
            return self._joined_below_hundred(s)
        left, rest = s[:at], s[at + len(stem):]
        count = 1 if not left else self.values.get(left)
        if count is None or not 1 <= count <= 9 or (left and count == 1):
            return None
        if rest in ("", self.t["hundred"][-1]):
            return count * 100
        tail = None
        if rest[0] == self.t["hundred"][-1]:
            tail = self._joined_below_hundred(rest[1:])
        if tail is None and rest[0] in _VOWELS:
            tail = self._joined_below_hundred(rest)
        return None if tail is None or tail == 0 else count * 100 + tail

    def _joined(self, s: str):
        """A single joined word below a million ("duemilaventitre")."""
        single, plural = self.t["thousand"]
        if s.startswith(single):
            rest = s[len(single):]
            tail = self._joined_below_thousand(rest) if rest else 0
            return None if tail is None else 1000 + tail
        if plural in s:
            left, rest = s.split(plural, 1)
            count = self._joined_below_thousand(left)
            tail = self._joined_below_thousand(rest) if rest else 0
            if count is None or count < 2 or tail is None:
                return None
            return count * 1000 + tail
        return self._joined_below_thousand(s)

    def _word(self, token: str):
        if self.joined:
            return self._joined(token)
        if token in self.values:
            return self.values[token]
        tens, _dash, unit = token.partition("-")
        if tens in self.values and unit in self.values and self.values[tens] >= 20 \
                and self.values[tens] % 10 == 0 and 1 <= self.values[unit] <= 9:
            return self.values[tens] + self.values[unit]
        return None

    def _scale(self, token: str):
        for scale, key in ((10 ** 9, "billion"), (10 ** 6, "million"), (1000, "thousand")):
            if token in self.t[key] and not (self.joined and scale == 1000):
                return scale
        return None

    def read(self, tokens) -> int | None:
        """The number some folded words say (["two", "thousand",
        "twenty-three"]), None when they are not exactly one number."""
        tokens = list(tokens)
        if not tokens or tokens[0] in self.t.get("and", ()) or tokens[-1] in self.t.get("and", ()):
            return None
        total, current, limit, last_scale, numbers = 0, 0, None, None, 0
        for k, token in enumerate(tokens):
            following = tokens[k + 1] if k + 1 < len(tokens) else ""
            if token in self.t.get("and", ()):
                continue
            if token in self.t.get("article_one", ()):
                if current or not (self._scale(following) or following == self.t["hundred"]):
                    return None
                current, limit = 1, None
                continue
            if not self.joined and token == self.t["hundred"]:
                if current >= 10 or (current == 0 and k and tokens[k - 1] not in self.t.get("article_one", ())):
                    return None
                current, limit = (current or 1) * 100, 100
                continue
            scale = self._scale(token)
            if scale is not None:
                if not current or (last_scale is not None and scale >= last_scale):
                    return None
                total += current * scale
                current, limit, last_scale = 0, scale, scale
                continue
            value = self._word(token)
            if value is None or (limit is not None and value >= limit) or (value == 0 and len(tokens) > 1):
                return None
            current += value
            numbers += 1
            limit = 10 ** (len(str(value)) - len(str(value).rstrip("0"))) if value else 1
        if not numbers and not total and not current:
            return None
        return total + current


def tables(data: dict) -> list:
    """Words for every language of a "number_words" table."""
    return [Words(t) for t in data.values() if isinstance(t, dict)]


def digits_in(text: str, languages, loose: bool = False) -> str:
    """`text` (folded, single spaces) with every run of number words written
    as digits: "twenty five times four" -> "25 times 4". A run that is a
    single ambiguous word ("one", the Italian word that is also "you are")
    stays a word unless `loose`."""
    tokens = text.split(" ")
    out, at = [], 0
    while at < len(tokens):
        found = None
        for end in range(min(len(tokens), at + 12), at, -1):
            for words in languages:
                value = words.read(tokens[at:end])
                if value is not None:
                    ambiguous = end - at == 1 and tokens[at] in words.t.get("ambiguous", ())
                    if loose or not ambiguous:
                        found = (end, value)
                    break
            if found:
                break
        if found:
            out.append(str(found[1]))
            at = found[0]
        else:
            out.append(tokens[at])
            at += 1
    return " ".join(out)
