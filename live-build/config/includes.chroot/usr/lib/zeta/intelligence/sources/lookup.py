# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS Intelligence: which public source answers a question (6.0).

route(text) is the one place that decides it, on this computer, before
anything is sent; the routing tests call it too. The routes:

  sun           sunrise, sunset, daylight: worked out here (sun.py), through
                the weather capability (agent/cap_knowledge.py); nothing sent
  dictionary    «what does X mean», «synonyms of X»: Wiktionary (wiktionary.py)
  holidays      «public holidays in Germany in 2027», «next holiday»: worked
                out here (holidays.py, python3-holidays); nothing sent
  books         «who wrote X», «books by Y», «ISBN of X»: Open Library (books.py),
                then Wikidata for a title it does not know
  wikidata      capital, population, born, died, height, area, founder, CEO,
                founded, web site, film (director, release, cast, duration),
                artwork (author, date, museum), discoverer, creator (also of
                a film's music), when an event happened, where something is,
                a chemical symbol, atomic number, formula, boiling and
                melting point (wikidata.py)
  encyclopedia  «who was X», «what is X», «explain X», «how does X work», «the
                history of X», «why did X happen»: the start of the Wikipedia
                article (websearch.lookup), in the question's language with
                English as a fallback

Each route carries `kind` (which fact, "define"/"synonyms", "title"/"isbn"/
"author", "list"/"next") and `subject`, the only words that are sent. A
sentence about the user, about this computer or about ZETA (my, this, a
file, the Wi-Fi, the screen…) takes no route; arithmetic neither.

local() gives the holidays, also with looking online off. context() is
called by sources.context() for every question that goes to the model,
when looking online is on, twice: first for the structured
sources, then (after the offline encyclopedia, if the user downloaded one)
for the encyclopedia route. It fetches the route's source and gives it to
the model as a Source. A structured source that finds nothing
falls back to the Wikipedia excerpt; a failure (offline, timeout) gives no
source, and the usual flow goes on.
"""
from __future__ import annotations

import difflib
import functools
import re
import threading
from dataclasses import dataclass

from i18n import language
from i18n_data import load

from .. import websearch
from ..providers.base import CancelToken, Canceled

_D = load("lookup")


def _fill(pattern: str) -> str:
    for name, value in _D["placeholders"].items():
        pattern = pattern.replace("{%s}" % name, value)
    return pattern


def _compile(patterns) -> list:
    return [re.compile(_fill(p), re.IGNORECASE) for p in patterns]


_FACTS = {kind: _compile(p) for kind, p in _D["wikidata"].items()}
_WORDS = {kind: _compile(p) for kind, p in _D["dictionary"].items()}
_BOOKS = {kind: _compile(_D["books"][kind]) for kind in ("title", "isbn", "author")}
_BOOK_HINT = re.compile(_D["books"]["book_hint"], re.IGNORECASE)
_MUSIC_HINT = re.compile(_D["books"]["music_hint"], re.IGNORECASE)
_TOPICS = _compile(_D["encyclopedia"])
_PERSONAL_START = re.compile(_D["personal_start"], re.IGNORECASE)
_ITALIAN = re.compile(_fill(_D["italian_question"]), re.IGNORECASE)
_ARTICLE_I = re.compile(r"^i\s+(?=\S)", re.IGNORECASE)
_SYSTEM = re.compile(_D["system"], re.IGNORECASE)
_PUBLIC_BEFORE = re.compile(_D["system_public"]["before"], re.IGNORECASE)
_PUBLIC_AFTER = re.compile(_D["system_public"]["after"], re.IGNORECASE)
_CHAT = re.compile(_D["chat"], re.IGNORECASE)
_MATH = re.compile(_D["math"], re.IGNORECASE)
_LEAD = re.compile(_D["subject_lead"], re.IGNORECASE)
_TAIL = re.compile(_D["subject_tail"], re.IGNORECASE)
# a follow-up's «he born», «its population», «nato», «who»: never a subject;
# the pronoun only first and lowercase (the films «Her» and «It», a title with «this» inside)
_PRONOUN = re.compile(_D["not_subject"]["pronouns"])
_BARE = re.compile(_D["not_subject"]["bare"], re.IGNORECASE)
ARTICLES = re.compile(_D["articles"], re.IGNORECASE)
# facts asked about things a computer also has («where is the file», «how
# big is the disk», «when was it created»): the subject must not be one
_SYSTEM_CHECKED = {"area", "height", "inception", "event", "where", "website"}
# facts about a title (a film, a song): its article is part of the name
_TITLES = {"film", "artwork", "creator"}
MAX_SUBJECT_WORDS = 8
LOOKUP_SECONDS = 15.0     # for all the requests of one question (Wikidata makes up to 10)


@dataclass(frozen=True)
class Route:
    name: str            # sun, dictionary, holidays, books, wikidata, encyclopedia
    kind: str = ""
    subject: str = ""    # the words sent (holidays: the country and the year, read by holidays.parse)


def clean(text: str) -> str:
    """One line, one kind of apostrophe, no question marks at the ends."""
    return " ".join(str(text or "").replace("’", "'").split()).strip(" ?!.¿¡")


# ------------------------------------------------- questions typed or said carelessly
_CARE = _D["careless"]
FILLERS = re.compile(_CARE["fillers"], re.IGNORECASE)
_FIXES = [(re.compile(a, re.IGNORECASE), b) for a, b in _CARE["fix"].items()]
_FIXES_ITALIAN = [(re.compile(a, re.IGNORECASE), b) for a, b in _CARE["fix_italian"].items()]
_TITLE_FILLERS = frozenset(_CARE["title_fillers"])
_NOT_FIRST = frozenset(_CARE["not_first"])
_QUESTION = re.compile(_CARE["question"], re.IGNORECASE)
_DROP = frozenset(_CARE["drop"])
_REORDERED = [(name, kind, re.compile(rx, re.IGNORECASE)) for name, kind, rx in _CARE["reordered"]]
_TOKEN = re.compile(r"(?:l|dell|nell|dall|sull|all|d|un|quell)'|\S+", re.IGNORECASE)
_PLACE_KINDS = {"capital", "population", "area"}
_ITALIAN_WORDS = re.compile(_CARE["italian"], re.IGNORECASE)


def tidy(text: str) -> str:
    """clean(), without the fillers of a spoken question («um, zeta», «so»)
    and with the usual slips fixed («whats», «cos e», «dell australia»)."""
    t = clean(text)
    rest = FILLERS.sub("", t)
    if len(rest.split()) >= 2 and not _title_start(t, rest):
        t = rest
    for rx, plain in _FIXES:
        t = rx.sub(plain, t)
    italian = bool(_ITALIAN_WORDS.search(t))
    for rx, plain in _FIXES_ITALIAN:
        t = rx.sub(lambda m: m.expand(plain) if italian or m.group().islower() else m.group(), t)
    return t


def _title_start(t: str, rest: str) -> bool:
    """«Hey Jude who wrote it»: the filler is the first word of a title (a
    filler that can be one, then a capital, no comma, both cases used)."""
    lead = t[:len(t) - len(rest)]
    mixed = t != t.lower() and t != t.upper()
    return (bool(lead.strip()) and mixed and "," not in lead and rest[:1].isupper()
            and lead.split()[0].lower() in _TITLE_FILLERS)


def _one_slip(a: str, b: str) -> bool:
    """One letter changed, two next to each other swapped, or one left out."""
    if len(b) == len(a) + 1:
        return any(b[:i] + b[i + 1:] == a for i in range(len(b)))
    if len(b) != len(a):
        return False
    diff = [i for i in range(len(a)) if a[i] != b[i]]
    return len(diff) == 1 or (len(diff) == 2 and diff[1] == diff[0] + 1 and a[diff[0]] == b[diff[1]]
                              and a[diff[1]] == b[diff[0]])


def correct(words: frozenset, t: str) -> str:
    """`t` with each misspelled word replaced by the closest one of `words`
    («dirrected» -> «directed»): same first letter, at most about one wrong
    letter in six, words of four letters or more (of four letters: one
    letter changed, two swapped or one left out); t itself when nothing is
    close. A word
    with a capital in a sentence that has small letters too is a name, and
    stays. Shared with agent/cap_compute.py."""
    mixed = t != t.lower() and t != t.upper()
    out = []
    for token in t.split(" "):
        w = token.lower()
        if len(w) >= 4 and w.isalpha() and w not in words and not (mixed and token[:1].isupper()):
            pool = [x for x in words if x[0] == w[0]]
            if len(w) >= 5:
                near = difflib.get_close_matches(w, pool, 3, 0.85)
                # the closest; of two as close, the one with the same letters
                # («captial» is «capital», not «capitol»)
                near = sorted(near, key=lambda x: (-round(difflib.SequenceMatcher(None, w, x).ratio(), 3),
                                                   sorted(x) != sorted(w)))
            else:
                near = [x for x in pool if _one_slip(w, x)]
            if near:
                token = near[0]
        out.append(token)
    return " ".join(out)


def pattern_words(patterns) -> frozenset:
    """The words written in regular expressions («dipint[oa]» gives «dipinto»)."""
    text = re.sub(r"\[([^\]\\])[^\]]*\]", r"\1", " ".join(patterns).lower())
    return frozenset(re.findall(r"[a-zàèéìòù]{4,}", text))


@functools.lru_cache(maxsize=1)
def _vocabulary() -> frozenset:
    rows = [p for kind in ("wikidata", "dictionary") for ps in _D[kind].values() for p in ps]
    rows += [p for kind in ("title", "isbn", "author") for p in _D["books"][kind]]
    rows += _D["encyclopedia"] + list(websearch._DATA["encyclopedic"]) + [rx for _n, _k, rx in _CARE["reordered"]]
    return pattern_words(rows) | pattern_words(_D["placeholders"].values())


@functools.lru_cache(maxsize=1)
def _places() -> list:
    return [name for name in _D["holidays"]["country_aliases"] if len(name) >= 4 and name.replace(" ", "").isalpha()]


@functools.lru_cache(maxsize=1)
def _known_places() -> frozenset:
    """Real names never corrected: the listed countries, the English and Italian
    names of the others, and places one letter away from a listed country
    (Mali and Malta, Columbia and Colombia, Tunis and Tunisia)."""
    return frozenset(_places()) | frozenset(_D["places_kept"])


def _place(r: Route | None) -> Route | None:
    """A misspelled country name corrected («austrlia» -> «Australia»), for the
    facts about countries only. A known name, or a name written with a capital
    (Poland, Cairo, Romagna), is kept as written: a city or a region must never
    become a different country. A correction keeps the first letter and is
    close (0.85), so only a typo of a listed country changes."""
    if r is None or r.kind not in _PLACE_KINDS:
        return r
    subject = r.subject.lower()
    if subject in _known_places() or (r.subject[:1].isupper() and r.subject != r.subject.upper()):
        return r
    near = [p for p in difflib.get_close_matches(subject, _places(), 1, 0.85) if p[0] == subject[:1]]
    return Route(r.name, r.kind, near[0].title()) if near else r


def _trim(tokens: list, end: bool) -> list:
    while tokens and tokens[0][0].lower() in _DROP:
        tokens = tokens[1:]
    while end and tokens and (tokens[-1][0].lower() in _DROP or ARTICLES.fullmatch(tokens[-1][0] + " ")):
        tokens = tokens[:-1]
    return tokens


def _reordered(t: str, asked: bool) -> Route | None:
    """«Australia, the capital which is?», «The Godfather who directed it»: the
    words of a fact in another order. The subject is what stays before or
    after the keyword once the question words around it are taken off, and
    only one side may have one."""
    if not (asked or _QUESTION.search(t)) or websearch.about_the_user(t):
        return None
    italian = bool(_ITALIAN_WORDS.search(t))
    tokens = [(m.group(), m.start(), m.end()) for m in _TOKEN.finditer(t)]
    words = [w.lower() for w, _s, _e in tokens]
    for name, kind, rx in _REORDERED:
        at = next((i for i, w in enumerate(words) if rx.match(w)), None)
        if at is None:
            continue
        sides = [side for side in (_trim(tokens[:at], True), _trim(tokens[at + 1:], True)) if side]
        if len(sides) != 1:
            return None
        raw = t[sides[0][0][1]:sides[0][-1][2]]
        if sides[0][0][0] in _NOT_FIRST:
            return None                # «who died in 2020»: «in 2020» is no subject
        if not subject_of(ARTICLES.sub("", raw).strip(), kind in _SYSTEM_CHECKED, italian):
            return None                # «its capital»: a follow-up, its pronoun is no subject
        subject = subject_of(raw, kind in _SYSTEM_CHECKED, italian)
        if subject and name == "wikidata" and kind not in _TITLES:
            subject = ARTICLES.sub("", subject).strip() or subject
        return Route(name, kind, subject) if subject else None
    return None


def about_system(s: str) -> bool:
    """A word of this computer (file, Wi-Fi, screen, computer…) is what the
    words are about; not inside a public subject: «the first computer
    programmer», «the first email», «computer science»."""
    return any(not (_PUBLIC_BEFORE.search(s[:m.start()]) or _PUBLIC_AFTER.match(s[m.end():]))
               for m in _SYSTEM.finditer(s))


def subject_of(raw: str, system: bool = True, italian: bool = False) -> str:
    """The subject as it is sent, "" when it must not be: about the user or
    ZETA, about this computer (system), a sum, too long to be a name, or a
    follow-up's pronoun, verb or question word («where was he born?»).
    italian: the question is Italian, so a leading «i» is the Italian
    plural article (as in the title of Manzoni's novel), not the English
    pronoun."""
    s = _TAIL.sub("", _LEAD.sub("", raw.strip(" \"“”«»'"))).strip(" ,\"“”«»'")
    if not s or len(s) < 2 or len(s.split()) > MAX_SUBJECT_WORDS:
        return ""
    personal = _ARTICLE_I.sub("", s) if italian else s
    if _PERSONAL_START.search(personal) or websearch.about_the_user(s) or _CHAT.match(s):
        return ""
    if system and about_system(s):
        return ""
    if _PRONOUN.match(s) or _BARE.fullmatch(s):
        return ""                              # a follow-up: websearch.followup and the last topic
    if re.search(r"\d", s) and _MATH.search(s) or re.match(r"\d[\d.,]*\s", s):
        return ""                              # a sum or a quantity («5 km in miles»): compute
    return s


def _match(patterns, text: str, group: str = "s"):
    for rx in patterns:
        m = rx.match(text)
        if m:
            return m.group(group)
    return None


def route(text: str) -> Route | None:
    """The source for the question, None when none of them answers it. A
    question that takes no route, or only the encyclopedia one, is tried
    again with its misspelled words corrected; one that still takes none
    is read as a fact asked with the words in another order. A sentence
    about the user is never read again."""
    t = tidy(text)
    found = _route(t)
    if found is not None and found.name != "encyclopedia":
        return _place(found)
    if websearch.about_the_user(t):
        return found                  # never read again into something to send
    fixed = correct(_vocabulary(), t)
    if fixed != t:
        again = _route(fixed)
        if again is not None and (found is None or again.name != "encyclopedia"):
            return _place(again)
    if found is not None:
        return found
    again = _reordered(fixed, str(text or "").rstrip().endswith("?"))
    return _place(again) if again is not None else None


@functools.lru_cache(maxsize=16)
def _route(t: str) -> Route | None:
    """route() of a cleaned sentence; kept, because one question asks it
    up to five times (assistant, sources.context, local, context)."""
    if len(t) < 4:
        return None
    italian = bool(_ITALIAN.match(t))
    from ..agent.state import norm_request
    from . import holidays, sun
    if sun.request(norm_request(t)) is not None:
        return Route("sun")
    for kind, patterns in _WORDS.items():
        word = _match(patterns, t, "w")
        if word and subject_of(word, system=False):
            return Route("dictionary", kind, word)
    if holidays.request(t) and not websearch.about_the_user(t):
        return Route("holidays", "list")
    for kind, patterns in _BOOKS.items():
        raw = _match(patterns, t)
        subject = subject_of(raw, italian=italian) if raw else ""
        if subject and not (kind == "title" and _MUSIC_HINT.search(raw)):
            return Route("books", kind, subject)
        if subject:
            return Route("wikidata", "creator", subject)
    for kind, patterns in _FACTS.items():
        raw = _match(patterns, t)
        subject = subject_of(raw, kind in _SYSTEM_CHECKED, italian) if raw else ""
        if subject and kind not in _TITLES:
            subject = ARTICLES.sub("", subject).strip() or subject
        if subject:
            return Route("wikidata", kind, subject)
    raw = websearch.encyclopedic_subject(t) or _match(_TOPICS, t)
    subject = subject_of(raw, italian=italian) if raw else ""
    if subject[:1].islower():                  # «il cubismo», not «The Beatles»
        subject = ARTICLES.sub("", subject).strip() or subject
    if subject:
        return Route("encyclopedia", "", subject)
    return None


# ------------------------------------------------------------- the lookup
def _encyclopedia(subject: str, settings: dict, lang: str, token) -> list:
    found, _reachable = websearch.lookup(subject, settings, lang=lang, token=token, compact=True)
    return found


def fetch(r: Route, text: str, settings: dict, lang: str, token=None) -> list:
    """The Sources of a route ([] when it found nothing). Raises OSError,
    ValueError or Canceled."""
    from . import books, wikidata, wiktionary
    if r.name == "dictionary":
        found = wiktionary.lookup(r.kind, r.subject, lang, token)
        return [found] if found else _encyclopedia(r.subject, settings, lang, token)
    if r.name == "books":
        found = books.lookup(r.kind, r.subject, lang, token)
        if found is None and r.kind != "author" and not _BOOK_HINT.search(text):
            found = wikidata.lookup("creator", r.subject, lang, token, ARTICLES)
        return [found] if found else _encyclopedia(r.subject, settings, lang, token)
    if r.name == "wikidata":
        found = wikidata.lookup(r.kind, r.subject, lang, token, ARTICLES)
        return [found] if found else _encyclopedia(r.subject, settings, lang, token)
    if r.name == "encyclopedia":
        return _encyclopedia(r.subject, settings, lang, token)
    return []


def local(text: str):
    """("sources", [Source], []) for a question about public holidays,
    worked out on this computer; None for any other question."""
    r = route(text)
    if r is None or r.name != "holidays":
        return None
    from datetime import date
    from . import holidays
    lang = websearch.question_language(text, language())
    code, year, next_only = holidays.parse(clean(text), lang, date.today())
    try:
        found = holidays.lookup(code, year, next_only, lang) if code else None
    except ImportError:
        return None                          # the package is missing: the model answers
    return ("sources", [found], []) if found else None


def context(text: str, settings: dict, token=None, topics: bool = False):
    """("sources", [Source], []) for a question one of the routes answers,
    None otherwise (also when the lookup failed: the usual flow goes on).
    topics False: the structured sources (facts, words, books);
    topics True: only the encyclopedia route, which sources.context() asks
    after the offline encyclopedia and never for a question about
    something that changes or about Linux (websearch decides those)."""
    r = route(text)
    if r is None or r.name in ("sun", "holidays") or (r.name == "encyclopedia") != topics:
        return None
    lang = websearch.question_language(text, language())
    # one deadline for the whole lookup: a slow Wikidata must not keep the
    # model waiting for a minute before it starts
    own = token.child() if token is not None else CancelToken()
    timer = threading.Timer(LOOKUP_SECONDS, own.cancel, args=("deadline",))
    timer.daemon = True
    timer.start()
    try:
        found = fetch(r, text, settings, lang, own)
    except Canceled:
        if token is not None and token.canceled:
            raise
        return None                          # the deadline: the usual flow goes on
    except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError):
        return None
    finally:
        timer.cancel()
        own.close()
    return ("sources", found, []) if found else None
