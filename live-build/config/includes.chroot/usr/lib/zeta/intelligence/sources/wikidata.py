# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS Intelligence: facts from Wikidata (6.0).

«What is the capital of France?», «how many people live in Italy?», «when
was Einstein born?», «who directed The Godfather?», «where is the Mona
Lisa?»: a small local model asked from memory mixes up numbers and dates.
Wikidata (www.wikidata.org, data under CC0, no key) holds them as
statements with their dates, so the answer can say «68,605,616 (as of
January 1, 2025), according to Wikidata».

What is sent: the name of the subject as the user said it, and the two
letter language of the question (to find it by its name in that language
and to have the values named in it); then the identifiers of the items
found and of the properties asked (their class, P31, included). Requests go one after the other through
websearch._wiki_json (sources/keyless.py): the Wikimedia rules (User-Agent,
three at a time across Wikipedia and Wikidata, Retry-After), 5 seconds each,
1 MB each, at most MAX_REQUESTS for one question.

How an item is chosen: a name is often shared («The Godfather» is a film, a
novel, a video game and an album). For the kinds of question in TYPES, the
class of each candidate (its «instance of», P31) is read, one small request
each, until one of the classes the question is about is found: that item
is tried first. The others follow in the order of the search, the ones of
a class the question is clearly not about (a video game for «who directed»)
last, so a question about a game's director can still be answered.

How a statement is chosen: deprecated ones never; the preferred ones when
there are some; of those, the ones without an end date (a former capital or
CEO is history); for a population the most recent count; for a date the
earliest (a film's first release); for a web site the one in the language
of the question, else the shortest address.
"""
from __future__ import annotations

import re
import urllib.parse
from dataclasses import dataclass, field
from datetime import date

from i18n import fmt_number, tr

from .. import websearch
from ..websearch import Source
from . import keyless

API = "https://www.wikidata.org/w/api.php"
SITE = "wikidata.org"
PAGE = "https://www.wikidata.org/wiki/"
MAX_BYTES = 1024 * 1024
CANDIDATES = 3          # items of the search tried, best first
MAX_REQUESTS = 10       # for one question, classes and labels included
CAST = 3                # actors told for a film
MANY = 5                # founders, authors... told at most

# What each question asks: groups of properties tried in order; the first
# group with a value is told, all of its properties together.
FACTS = {
    "capital": [("P36",)],
    "population": [("P1082",)],
    "born": [("P569",)],
    "died": [("P570",)],
    "height": [("P2048",), ("P2044",)],
    "area": [("P2046",)],
    "founder": [("P112",)],
    "ceo": [("P169",)],
    "inception": [("P571",)],
    "website": [("P856",)],
    "film": [("P57", "P577", "P161", "P2047")],
    "artwork": [("P170", "P571", "P195", "P276")],
    "discoverer": [("P61", "P575")],
    "creator": [("P50",), ("P86",), ("P170",), ("P84",)],
    "event": [("P585",), ("P580", "P582"), ("P571",)],
    "where": [("P276", "P195"), ("P131", "P17")],
    "symbol": [("P246",)],
    "atomic_number": [("P1086",)],
    "formula": [("P274",), ("P2534",)],
    "boiling": [("P2102",)],
    "melting": [("P2101",)],
}
# What each kind of question is about, by the classes an item is an instance
# of (P31, direct classes only: no request for the class tree). WANTED: tried
# first. AVOID: tried last. A kind without an entry reads no class: its
# property alone tells the items apart (a fruit has no CEO).
_NAMES = {"Q4167410", "Q202444", "Q12308941", "Q11879590", "Q3409032", "Q101352", "Q13406463",
          "Q4167836", "Q13442814"}    # disambiguation, given and family names, lists, categories, papers
_WORKS = {"Q11424", "Q5398426", "Q7889", "Q7058673", "Q8261", "Q7725634", "Q47461344", "Q571",
          "Q482994", "Q134556", "Q7366", "Q105543609", "Q1004", "Q14406742", "Q25379"}
_FILMS = {"Q11424", "Q24869", "Q202866", "Q29168811", "Q506240", "Q93204", "Q24862", "Q226730",
          "Q5398426", "Q581714", "Q1259759", "Q526877", "Q63952888", "Q21191270", "Q15416",
          "Q117467246"}
_PEOPLE = {"Q5", "Q15632617", "Q95074"}
_PLACES = {"Q6256", "Q3624078", "Q7275", "Q515", "Q1549591", "Q5119", "Q1637706", "Q200250", "Q3957",
           "Q532", "Q486972", "Q747074", "Q484170", "Q15284", "Q35657", "Q107390", "Q1221156",
           "Q16110", "Q10864048", "Q23442", "Q5107", "Q22865", "Q3336843", "Q1048835", "Q56061"}
_ARTWORKS = {"Q3305213", "Q860861", "Q179700", "Q22669139", "Q219423", "Q838948", "Q4502142",
             "Q93184", "Q11060274", "Q125191"}
_CREATED = {"Q7725634", "Q8261", "Q571", "Q47461344", "Q49084", "Q5185279", "Q105543609", "Q207628",
            "Q7366", "Q482994", "Q134556", "Q41176", "Q811979", "Q12518", "Q11303", "Q16970",
            "Q2977", "Q23413", "Q16560", "Q12280"}
TYPES = {
    "film": (_FILMS, _NAMES | (_WORKS - _FILMS)),
    "born": (_PEOPLE, _NAMES | _WORKS),
    "died": (_PEOPLE, _NAMES | _WORKS),
    "artwork": (_ARTWORKS, _NAMES | _WORKS),
    "creator": (_CREATED, _NAMES | {"Q5"}),
    "capital": (_PLACES, _NAMES | _WORKS | _PEOPLE),
    "population": (_PLACES, _NAMES | _WORKS | _PEOPLE),
    "area": (_PLACES, _NAMES | _WORKS | _PEOPLE),
}
MULTI = {"P112", "P161", "P61", "P50", "P86", "P170", "P84"}     # all values are told
EARLIEST = {"P569", "P570", "P571", "P577", "P575", "P580", "P585"}
SINCE = {"P36", "P169"}        # offices and capitals: told with the date they started
# languages of a web site (P407 qualifier), by the language of the question
LANGUAGE_ITEMS = {"it": "Q652", "en": "Q1860", "fr": "Q150", "de": "Q188", "es": "Q1321", "pt": "Q5146"}
# units written as symbols (any other is named by its label)
UNITS = {"Q11573": "m", "Q174728": "cm", "Q828224": "km", "Q712226": "km²", "Q25343": "m²", "Q35852": "ha",
         "Q3710": "ft", "Q232291": "sq mi", "Q7727": "min", "Q11574": "s", "Q25235": "h", "Q11570": "kg",
         "Q218593": "in", "Q253276": "mi", "Q25267": "°C", "Q11579": "K", "Q42289": "°F"}
_QID = re.compile(r"^Q\d{1,12}$")
_TIME = re.compile(r"^([+-])(\d{1,16})-(\d\d)-(\d\d)T")


def property_name(prop: str) -> str:
    return {
        "P36": tr("capital"), "P1082": tr("population"), "P569": tr("date of birth"),
        "P570": tr("date of death"), "P2048": tr("height"), "P2044": tr("elevation above sea level"),
        "P2046": tr("area"), "P112": tr("founded by"), "P169": tr("chief executive officer"),
        "P571": tr("made or founded"), "P856": tr("official website"), "P57": tr("director"),
        "P577": tr("first released"), "P161": tr("cast"), "P2047": tr("duration"), "P170": tr("creator"),
        "P195": tr("collection"), "P276": tr("location"), "P61": tr("discovered or invented by"),
        "P575": tr("date of discovery"), "P50": tr("author"), "P86": tr("composer"), "P84": tr("architect"),
        "P585": tr("date"), "P580": tr("start date"), "P582": tr("end date"), "P131": tr("located in"),
        "P17": tr("country"), "P246": tr("chemical symbol"), "P1086": tr("atomic number"),
        "P274": tr("chemical formula"), "P2534": tr("formula"), "P2102": tr("boiling point"),
        "P2101": tr("melting point"),
    }.get(prop, prop)


# ---------------------------------------------------------------- values
@dataclass
class Value:
    kind: str                     # "item", "time", "quantity", "text"
    raw: object                   # Q-id, the time dict, (amount, unit Q-id), the text
    note: str = ""                # "as of …", "since …"


@dataclass
class Fact:
    item: str                     # Q-id
    label: str
    description: str
    values: dict = field(default_factory=dict)    # property -> [Value]


def _qualifier(claim: dict, prop: str):
    for snak in (claim.get("qualifiers") or {}).get(prop, []):
        value = (snak.get("datavalue") or {}).get("value")
        if snak.get("snaktype") == "value" and value is not None:
            return value
    return None


def _time_key(value) -> tuple:
    """A sortable form of a Wikidata time («+1879-03-14T…», «-0753-…»):
    (1, year, month, day) with the year signed, so 753 BC comes before
    44 BC; (0,) when it cannot be read."""
    m = _TIME.match(value.get("time", "")) if isinstance(value, dict) else None
    if not m:
        return (0,)
    year = int(m.group(2)) * (-1 if m.group(1) == "-" else 1)
    return (1, year, int(m.group(3)), int(m.group(4)))


def format_time(value) -> str:
    """«March 14, 1879», «April 1976», «1879», «44 BC», «around 1503», by
    the precision of the statement; "" when it cannot be read."""
    m = _TIME.match(value.get("time", "")) if isinstance(value, dict) else None
    if not m:
        return ""
    year, month, day = int(m.group(2)), int(m.group(3)), int(m.group(4))
    precision = value.get("precision", 9) if isinstance(value.get("precision"), int) else 9
    year_text = tr("{year} BC").format(year=year) if m.group(1) == "-" else str(year)
    from ..timeparse import month_name
    if precision >= 11 and 1 <= month <= 12 and day:
        return tr("{month} {day}, {year}").format(month=month_name(date(2000, month, 1)), day=day, year=year_text)
    if precision == 10 and 1 <= month <= 12:
        return tr("{month} {year}").format(month=month_name(date(2000, month, 1)), year=year_text)
    if precision < 9:                          # a decade or a century: the year given, roughly
        return tr("around {year}").format(year=year_text)
    return year_text


def format_number(amount: str) -> str:
    """«68,605,616» or «68.605.616» (the separators of the language), up to
    two decimals."""
    try:
        number = float(amount)
    except (TypeError, ValueError):
        return ""
    whole = abs(number - round(number)) < 1e-9
    if not whole:
        return fmt_number(number, 2 if abs(number * 10 - round(number * 10)) > 1e-9 else 1)
    text = "{:,}".format(int(round(number)))
    return text.replace(",", ".") if fmt_number(1.5, 1) == "1,5" else text


def _value(claim: dict) -> Value | None:
    snak = claim.get("mainsnak") or {}
    data = (snak.get("datavalue") or {}).get("value")
    if snak.get("snaktype") != "value" or data is None:
        return None
    if isinstance(data, dict) and _QID.match(str(data.get("id", ""))):
        return Value("item", data["id"])
    if isinstance(data, dict) and "time" in data:
        return Value("time", data) if format_time(data) else None
    if isinstance(data, dict) and "amount" in data:
        unit = str(data.get("unit", "")).rsplit("/", 1)[-1]
        return Value("quantity", (str(data["amount"]), unit if _QID.match(unit) else ""))
    if isinstance(data, dict) and "text" in data:
        return Value("text", str(data["text"])[:200])
    if isinstance(data, str):
        return Value("text", data[:300])
    return None


def _usable(claims: list) -> list:
    """The statements to tell: not deprecated, preferred first, without an
    end date when some have none."""
    good = [c for c in claims if isinstance(c, dict) and c.get("rank") != "deprecated" and _value(c)]
    preferred = [c for c in good if c.get("rank") == "preferred"]
    pool = preferred or good
    current = [c for c in pool if _qualifier(c, "P582") is None]
    return current or pool


def choose(prop: str, claims: list, lang: str = "en") -> list:
    """The values of `prop` worth telling, as [Value], best first."""
    pool = _usable(claims)
    if not pool:
        return []
    if prop == "P856":
        wanted = LANGUAGE_ITEMS.get(lang, "")
        mine = [c for c in pool if wanted and (_qualifier(c, "P407") or {}).get("id") == wanted]
        pool = sorted(mine or pool, key=lambda c: len(_value(c).raw))
    elif prop in EARLIEST:
        pool = sorted(pool, key=lambda c: _time_key((c.get("mainsnak") or {}).get("datavalue", {}).get("value")))
    else:
        # the most recent statement first (a population count, a CEO)
        def when(c):
            return _time_key(_qualifier(c, "P585") or _qualifier(c, "P580") or {})
        if prop not in MULTI:
            pool = sorted(pool, key=when, reverse=True)
    pool = pool[:CAST] if prop == "P161" else pool[:MANY] if prop in MULTI else pool[:1]
    out = []
    for claim in pool:
        value = _value(claim)
        point, start = _qualifier(claim, "P585"), _qualifier(claim, "P580")
        if point and format_time(point):
            value.note = tr("as of {date}").format(date=format_time(point))
        elif start and format_time(start) and _qualifier(claim, "P582") is None and prop in SINCE:
            value.note = tr("since {date}").format(date=format_time(start))
        out.append(value)
    return out


# --------------------------------------------------------------- requests
class _Spent(OSError):
    """The requests of one question are used up."""


class _Budget:
    """MAX_REQUESTS for one question; the search and the statements leave
    the last one for the labels, so a value found is never lost for want of
    its name."""

    def __init__(self, token):
        self.left, self.token = MAX_REQUESTS, token

    def get(self, params: dict, keep: int = 1):
        if self.left <= keep:
            raise _Spent("too many requests for one question")
        self.left -= 1
        url = API + "?" + urllib.parse.urlencode(dict(params, format="json"))
        return keyless.wikimedia(SITE, url, self.token, MAX_BYTES)


def search(subject: str, lang: str, budget: _Budget) -> list:
    """[(Q-id, label, description)] of the items called `subject`, best first."""
    data = budget.get({"action": "wbsearchentities", "search": subject[:100], "language": lang,
                       "uselang": lang, "type": "item", "limit": str(CANDIDATES + 2)})
    out = []
    for hit in (data.get("search") if isinstance(data, dict) else None) or []:
        if isinstance(hit, dict) and _QID.match(str(hit.get("id", ""))):
            out.append((hit["id"], str(hit.get("label") or hit["id"])[:120],
                        str(hit.get("description") or "")[:160]))
    return out[:CANDIDATES]


def claims(item: str, prop: str, budget: _Budget) -> list:
    data = budget.get({"action": "wbgetclaims", "entity": item, "property": prop})
    found = data.get("claims") if isinstance(data, dict) else None
    values = found.get(prop) if isinstance(found, dict) else None
    return values if isinstance(values, list) else []


def labels(ids, lang: str, budget: _Budget) -> dict:
    """{Q-id: label in the language (or its fallback)}."""
    ids = sorted({i for i in ids if _QID.match(i)})[:50]
    if not ids:
        return {}
    data = budget.get({"action": "wbgetentities", "ids": "|".join(ids), "props": "labels",
                       "languages": lang, "languagefallback": "1"}, keep=0)
    out = {}
    for qid, entity in ((data.get("entities") if isinstance(data, dict) else None) or {}).items():
        names = (entity or {}).get("labels") or {}
        label = next((v.get("value") for v in names.values() if isinstance(v, dict) and v.get("value")), "")
        if label:
            out[qid] = str(label)[:120]
    return out


def find(kind: str, subject: str, lang: str, budget: _Budget, articles=None) -> Fact | None:
    """The item called `subject` that has the property asked, with the
    values. None when no candidate has it within the question's requests.
    Raises OSError/ValueError. articles: a pattern of leading articles,
    tried without them when the name as said finds nothing («il Colosseo»)."""
    try:
        return _find(kind, subject, lang, budget, articles)
    except _Spent:
        return None


def classes(item: str, budget: _Budget) -> set:
    """The classes `item` is an instance of (P31), deprecated ones left out."""
    out = set()
    for claim in claims(item, "P31", budget):
        value = _value(claim) if isinstance(claim, dict) and claim.get("rank") != "deprecated" else None
        if value is not None and value.kind == "item":
            out.add(value.raw)
    return out


def _facts(kind, hit, lang, budget) -> Fact | None:
    """The first group of FACTS[kind] that `hit` has a value for."""
    qid, label, description = hit
    for group in FACTS[kind]:
        values = {}
        for prop in group:
            chosen = choose(prop, claims(qid, prop, budget), lang)
            if chosen:
                values[prop] = chosen
        if values:
            return Fact(qid, label, description, values)
    return None


def _find(kind, subject, lang, budget, articles):
    hits = search(subject, lang, budget)
    if not hits and articles is not None:
        bare = articles.sub("", subject).strip()
        if bare and bare != subject:
            hits = search(bare, lang, budget)
    wanted, avoid = TYPES.get(kind, (None, None))
    if wanted is None:
        for hit in hits:
            fact = _facts(kind, hit, lang, budget)
            if fact is not None:
                return fact
        return None
    # an item of the class asked is tried as soon as it is seen; the
    # others wait, those of a class not asked for at the very end
    other, unlikely = [], []
    for hit in hits:
        found = classes(hit[0], budget)
        if found & wanted:
            fact = _facts(kind, hit, lang, budget)
            if fact is not None:
                return fact
        elif found & avoid:
            unlikely.append(hit)
        else:
            other.append(hit)
    for hit in other + unlikely:
        fact = _facts(kind, hit, lang, budget)
        if fact is not None:
            return fact
    return None


def _render(value: Value, names: dict) -> str:
    if value.kind == "item":
        text = names.get(value.raw, "")
    elif value.kind == "time":
        text = format_time(value.raw)
    elif value.kind == "quantity":
        amount, unit = value.raw
        number = format_number(amount)
        unit_text = UNITS.get(unit) or names.get(unit, "")
        text = "%s %s" % (number, unit_text) if number and unit_text and unit != "Q199" else number
    else:
        text = str(value.raw)
    if text and value.note:
        text = "%s (%s)" % (text, value.note)
    return text


def as_source(fact: Fact, names: dict, today: date | None = None) -> Source | None:
    """The fact as a Source: «According to Wikidata, France (country in
    Western Europe): capital: Paris (since October 5, 1789).», with the
    item's page."""
    lines = []
    for prop, values in fact.values.items():
        told = [t for t in (_render(v, names) for v in values) if t]
        if told:
            lines.append("%s: %s" % (property_name(prop), ", ".join(told)))
    if not lines:
        return None
    head = "%s (%s)" % (fact.label, fact.description) if fact.description else fact.label
    snippet = tr("According to Wikidata, {subject}: {facts}.").format(subject=head, facts="; ".join(lines))
    return Source(title="Wikidata: %s (%s)" % (fact.label, fact.item), url=PAGE + fact.item,
                  snippet=snippet[:700], retrieved=(today or date.today()).isoformat(), site=SITE)


def lookup(kind: str, subject: str, lang: str, token=None, articles=None) -> Source | None:
    """The Source answering the question `kind` about `subject`, or None."""
    if kind not in FACTS or not subject:
        return None
    lang, budget = websearch.language_code(lang) or "en", _Budget(token)
    fact = find(kind, subject, lang, budget, articles)
    if fact is None:
        return None
    wanted = [v.raw for vs in fact.values.values() for v in vs if v.kind == "item"]
    wanted += [v.raw[1] for vs in fact.values.values() for v in vs if v.kind == "quantity"
               and v.raw[1] and v.raw[1] not in UNITS and v.raw[1] != "Q199"]
    return as_source(fact, labels(wanted, lang, budget) if wanted else {})
