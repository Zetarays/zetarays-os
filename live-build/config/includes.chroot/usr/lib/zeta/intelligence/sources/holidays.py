# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS Intelligence: public holidays, worked out on this computer (6.0).

«What are the public holidays in Germany in 2027?», «when is the next
public holiday?» (in Italian too): the rules of each country's holidays in
the python3-holidays package (Debian main, imported only for such a
question). Nothing is sent, also with looking online off. The names are in
the language of the question when the package has them, else in English,
else in the country's own language. When the package has no names in the
question's language for that country (Germany in Italian), the English names
are put into that language with the package's own data: the same holiday
named in English and in that language by the countries that have both
(for Italian: Italy, San Marino, the Vatican...). A name no such country
has stays in English. The model never has to translate a name itself: a
small model got them wrong (VM-A, COMP-06). Only the national holidays: those of a
single region need the region, which the question does not give.

The country is the one the question names, else the country of the saved
town, else the one of the language setting (it_IT: Italy; a default
install is en_US whatever the user's country). «Next year» is the next
year, not the next holiday. Country names
are matched in English and in the language of the question, from the
iso-codes package and a few common short forms (lookup.json).
"""
from __future__ import annotations

import functools
import json
import os
import re
from datetime import date

from i18n import speaking, tr, trc
from i18n_data import load

from ..agent.state import words_only
from ..websearch import Source

SITE = "python3-holidays"
HOME = "https://github.com/vacanza/holidays"
ISO_CODES = "/usr/share/iso-codes/json/iso_3166-1.json"
_H = load("lookup")["holidays"]
_ASK = [re.compile(p, re.IGNORECASE) for p in _H["ask"]]
_NEXT = re.compile(_H["next"], re.IGNORECASE)
_NEXT_YEAR = re.compile(_H["next_year"], re.IGNORECASE)
_YEAR = re.compile(r"\b(19\d\d|20\d\d|2100)\b")


def _fold(text: str) -> str:
    """How country names and the question are compared: «U.S.» -> «u s»,
    «Côte d'Ivoire» -> «cote d'ivoire»."""
    return words_only(text, "'")


@functools.lru_cache(maxsize=4)
def _tables(lang: str) -> tuple[dict, dict]:
    """({name folded: ISO code}, {ISO code: name in `lang`}): the English
    names of iso-codes, their translation in `lang` (gettext domain
    iso_3166-1) and the short forms of lookup.json."""
    names, labels = {}, {}
    try:
        with open(ISO_CODES, encoding="utf-8") as f:
            countries = json.load(f)["3166-1"]
    except (OSError, ValueError, KeyError, TypeError):
        countries = []
    translate = None
    if lang and lang != "en":
        import gettext
        translate = gettext.translation("iso_3166-1", languages=[lang], fallback=True).gettext
    for c in countries:
        code = c.get("alpha_2") if isinstance(c, dict) else None
        if not code:
            continue
        for key in ("name", "common_name", "official_name"):
            if c.get(key):
                names.setdefault(_fold(c[key]), code)
                if translate:
                    names.setdefault(_fold(translate(c[key])), code)
        shown = c.get("common_name") or c.get("name") or code
        labels[code] = translate(shown) if translate else shown
    for alias, code in _H["country_aliases"].items():
        names[_fold(alias)] = code
    return names, labels


def country_name(code: str, lang: str) -> str:
    """The name of the country in `lang` (iso-codes), else its code."""
    return _tables(lang)[1].get(code, code)


def country_in(text: str, lang: str) -> str:
    """The ISO code of the country the sentence names ("" for none): the
    longest name found as whole words."""
    folded = " %s " % _fold(text)
    best = found = ""
    for name, code in _tables(lang)[0].items():
        if len(name) > len(best) and len(name) >= 2 and " %s " % name in folded:
            best, found = name, code
    return found


def home_country(environ=None) -> str:
    """The country of the language setting (it_IT: IT), "" when unknown."""
    env = os.environ if environ is None else environ
    for var in ("LC_ALL", "LC_TIME", "LANG"):
        m = re.match(r"[a-z]{2,3}_([A-Z]{2})", env.get(var, "") or "")
        if m:
            return m.group(1)
    return ""


def request(text: str) -> bool:
    """True when the sentence asks about public holidays."""
    return any(rx.search(text or "") for rx in _ASK)


def parse(text: str, lang: str, today: date) -> tuple[str, int, bool]:
    """(country code, year, next one only) of a question about holidays."""
    code = country_in(text, lang)
    if not code:
        from . import places
        saved = places.load()
        code = country_in(saved.country, lang) if saved is not None else ""
    if not code:
        code = home_country()
    years = [int(y) for y in _YEAR.findall(text or "")]
    if not years and _NEXT_YEAR.search(text or ""):
        years = [today.year + 1]
    return code, (years[0] if years else today.year), bool(_NEXT.search(text or "")) and not years


def _language(code: str, lang: str, localized: dict) -> str | None:
    """The package's language for the names: the question's, else English,
    None (the country's own) when it has neither."""
    have = localized.get(code) or []
    for want in (lang, "en"):
        for name in have:
            if want and (name == want or name.split("_")[0] == want):
                return name
    return None


# The countries read for the names of one language (translations): those
# whose own language it is first, at most this many.
NAME_SOURCES = 12
ENGLISH = "en_US"


def _exact(code: str, lang: str, localized: dict) -> str | None:
    """The package's language for `lang` in this country, only when it has
    that language itself (no English fallback)."""
    found = _language(code, lang, localized)
    return found if found and found.split("_")[0] == lang.split("_")[0] else None


def _parts(name) -> list:
    """The names of one day: the package joins two holidays on the same date
    with «; »."""
    return [" ".join(p.split()) for p in str(name).split(";") if p.strip()]


@functools.lru_cache(maxsize=8)
def translations(lang: str, year: int) -> dict:
    """{English name: name in `lang`} from the countries the package names in
    both: the same day of the same country in both languages. The countries
    whose own language is `lang` come first (their names win)."""
    import holidays as package
    localized = package.list_localized_countries()

    def own_first(code):
        native = str(getattr(getattr(package, code, None), "default_language", "") or "")
        return (native.split("_")[0] != lang.split("_")[0], code)

    codes = sorted((c for c in localized if ENGLISH in (localized.get(c) or [])
                    and _exact(c, lang, localized)), key=own_first)[:NAME_SOURCES]
    table: dict = {}
    for code in codes:
        try:
            english = package.country_holidays(code, years=year, language=ENGLISH)
            local = package.country_holidays(code, years=year, language=_exact(code, lang, localized))
        except (NotImplementedError, KeyError, ValueError):
            continue
        for day, name in english.items():
            en, there = _parts(name), _parts(local.get(day, ""))
            if len(en) == len(there):
                for a, b in zip(en, there):
                    if a and b and a != b:
                        table.setdefault(a, b)
    return table


def common_name(english: str) -> str:
    """The name of a holiday the package gives only in English, from
    ZETA's own catalog, in the current language; the English name when the
    catalog has none. ANS 20 Dec: the Italian question for Germany 2027 listed
    "Labor Day" and "Whit Monday" among Italian names (VM-F): no country
    with Italian names in the package has them under the same English name
    on that day, so translations() could not pair them."""
    names = {
        "New Year's Day": trc("public holiday", "New Year's Day"),
        "Epiphany": trc("public holiday", "Epiphany"),
        "International Women's Day": trc("public holiday", "International Women's Day"),
        "Maundy Thursday": trc("public holiday", "Maundy Thursday"),
        "Good Friday": trc("public holiday", "Good Friday"),
        "Easter Sunday": trc("public holiday", "Easter Sunday"),
        "Easter Monday": trc("public holiday", "Easter Monday"),
        "Labor Day": trc("public holiday", "Labor Day"),
        "Labour Day": trc("public holiday", "Labour Day"),
        "Ascension Day": trc("public holiday", "Ascension Day"),
        "Whit Sunday": trc("public holiday", "Whit Sunday"),
        "Whit Monday": trc("public holiday", "Whit Monday"),
        "Corpus Christi": trc("public holiday", "Corpus Christi"),
        "Assumption Day": trc("public holiday", "Assumption Day"),
        "Assumption of Mary": trc("public holiday", "Assumption of Mary"),
        "German Unity Day": trc("public holiday", "German Unity Day"),
        "Reformation Day": trc("public holiday", "Reformation Day"),
        "All Saints' Day": trc("public holiday", "All Saints' Day"),
        "Repentance and Prayer Day": trc("public holiday", "Repentance and Prayer Day"),
        "World Children's Day": trc("public holiday", "World Children's Day"),
        "Christmas Eve": trc("public holiday", "Christmas Eve"),
        "Christmas Day": trc("public holiday", "Christmas Day"),
        "Second Day of Christmas": trc("public holiday", "Second Day of Christmas"),
        "Boxing Day": trc("public holiday", "Boxing Day"),
        "New Year's Eve": trc("public holiday", "New Year's Eve"),
    }
    return names.get(english, english)


def _in_language(names: list, lang: str) -> list:
    """common_name() for the names still in English, in `lang`."""
    with speaking(lang.split("_")[0]):
        return [common_name(n) for n in names]


def holidays_of(code: str, year: int, lang: str) -> list:
    """[(date, name)] of the national public holidays, in date order; []
    for a country the package does not know. Names in `lang` when the package
    has them for this country, or for the same holidays of other countries."""
    import holidays as package            # 6.0 only for a question about holidays
    localized = package.list_localized_countries()
    chosen = _language(code, lang, localized)
    try:
        found = package.country_holidays(code, years=year, language=chosen)
    except (NotImplementedError, KeyError, ValueError):
        return []
    if not (lang and lang.split("_")[0] != "en" and (chosen or "").split("_")[0] == "en"):
        return sorted((day, "; ".join(_parts(name))[:80]) for day, name in found.items() if name)
    names = translations(lang, year)
    out = []
    for day, name in found.items():
        if not name:
            continue
        parts = [names.get(p, p) for p in _parts(name)]
        left = [p for p in parts if p not in names.values()]
        if left:                       # still English: ZETA's own names (common_name)
            told = dict(zip(left, _in_language(left, lang)))
            parts = [told.get(p, p) for p in parts]
        out.append((day, "; ".join(parts)[:80]))
    return sorted(out)


def lookup(code: str, year: int, next_only: bool, lang: str = "en",
           today: date | None = None) -> Source | None:
    """The public holidays of a country in a year (or the next one from
    today) as a Source; None when the package knows no holiday for it."""
    today = today or date.today()
    if not re.fullmatch(r"[A-Z]{2}", code or "") or not 1900 <= year <= 2100:
        return None
    found = holidays_of(code, year, lang)
    if next_only:
        coming = [h for h in found if h[0] >= today] or holidays_of(code, year + 1, lang)
        if not coming:
            return None
        snippet = tr("The next public holiday in {country} is on {day}: {name}.").format(
            country=country_name(code, lang), day=coming[0][0].isoformat(), name=coming[0][1])
    else:
        if not found:
            return None
        snippet = tr("Public holidays in {country} in {year}: {list}.").format(
            country=country_name(code, lang), year=year, list="; ".join("%s: %s" % (d.isoformat(), n)
                                                                         for d, n in found))
    return Source(title=tr("Public holidays: {country} {year}").format(country=country_name(code, lang), year=year),
                  url=HOME, snippet=snippet[:900], retrieved=today.isoformat(), site=SITE)
