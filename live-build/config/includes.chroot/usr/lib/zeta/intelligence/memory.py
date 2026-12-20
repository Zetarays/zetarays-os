# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS Intelligence — what ZETA remembers, and what it sends back.

Everything is stored on this computer, in the local store (store.py: one
SQLite file readable by the user only). Controls: Settings › AI › Memory
(on/off, how long the conversation is kept) and its page "What I know about
you" (every long-term memory, edit, delete, export, forget everything, the
switch "Remember by herself"), and `zeta --forget`.

Three kinds of memory, kept apart on purpose:
  - the conversation: the latest turns go back to the model with each
    question (a bounded window, see history_budget); older turns stay in the
    store for the retention period, then are deleted;
  - long-term memories: what the user asked ZETA to remember and, since 5.0,
    the durable facts the user stated about themselves ("my daughter is
    called Giulia", "I'm allergic to nuts"), found after the turn by local
    rules (extract below: no model, a fraction of a millisecond). Each
    question gets the two or three that match it, never the whole list;
  - reference knowledge: verified facts and web sources, with provenance.

What is never saved by itself: passwords, codes, numbers that look like a
card, an IBAN or a document, contact details (phone numbers, e-mail and
street addresses), health details other than an allergy, anything in a
request to translate, write or read something (the words are not about the
person), questions and hypotheses, and anything while memory is paused
(paused(): ZETA's guest mode, guest.py). While paused, the conversation
history is neither read nor saved and long-term memories are not recalled.

The user's first name (what they said, "call me Fra", else the first word
of the account's full name) goes into the system prompt (registry.py), and
so does the way they like their answers ("I prefer short answers": a fact
of slot "style", reply_style below), which is never recalled as a fact.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from i18n_data import load

from . import store
from .providers.base import Message

PREFS_FILE = Path(os.path.expanduser("~/.config/zeta/memory.json"))
MAX_TURNS = 20     # how many user/assistant pairs to keep in context

# Automatic memory: a longer message is most likely a pasted text, not the
# person speaking about themselves
LEARN_MAX_CHARS = 300
MAX_NAME_CHARS = 30
PAUSE_FLAG = "memory-paused"      # in $XDG_RUNTIME_DIR/zeta (also pauses; guest mode: guest.py)
_turn_error_logged = False        # save_turn says it failed once per process, not per turn
_SHOWN_ONCE: list = []            # secrets ZETA made for the user (a new password): never kept
SHOWN_ONCE_MAX = 8


def shown_once(secret: str) -> None:
    """A secret ZETA shows only once (a password it generated): whatever
    reply carries it is written to the conversation history as ***."""
    if secret and secret not in _SHOWN_ONCE:
        _SHOWN_ONCE.append(secret)
        del _SHOWN_ONCE[:-SHOWN_ONCE_MAX]


def without_shown_once(text: str) -> str:
    for secret in _SHOWN_ONCE:
        text = text.replace(secret, "***")
    return text

# History sent with each question: the most recent turns that fit in an
# approximate token budget (and never more than the turn limit). A small local
# model with a long history slows down and loses track.
HISTORY_BUDGET = 1500
HISTORY_TURNS = 6

# A local model rereads the whole history only now and then (after loading,
# or when the window is cut): that reread must stay short on a slow processor.
# The budget follows the speed measured on this computer (resources.py):
# about REREAD_SECONDS of reading, between LOCAL_MIN and HISTORY_BUDGET.
REREAD_SECONDS = 12
LOCAL_MIN = 400
LOCAL_UNKNOWN = 900            # before the first measurement


def history_budget() -> int:
    """Token budget of the history sent to the local model."""
    from .resources import prompt_speed
    rate = prompt_speed()
    if rate <= 0:
        return LOCAL_UNKNOWN
    return int(max(LOCAL_MIN, min(HISTORY_BUDGET, rate * REREAD_SECONDS)))


def approx_tokens(text: str) -> int:
    """About 4 characters per token (English and Italian), plus the
    per-message overhead. Approximate on purpose: no tokenizer needed."""
    return (len(text or "") + 3) // 4 + 4


def trim_history(messages: list, max_turns: int, max_tokens: int) -> list:
    """The latest messages that fit both limits, starting with a user message.

    The newest message (the question being asked) is always kept, even when
    it alone exceeds the budget: dropping it would make no sense.
    """
    kept: list = []
    used = 0
    users = 0
    for m in reversed(messages):
        cost = approx_tokens(m.content)
        if kept and used + cost > max_tokens:
            break
        if m.role == "user":
            if users >= max_turns:
                break
            users += 1
        kept.append(m)
        used += cost
    kept.reverse()
    while len(kept) > 1 and kept[0].role != "user":
        kept.pop(0)
    return kept


class Memory:
    def __init__(self):
        prefs = self._prefs()
        self.enabled = bool(prefs.get("enabled", True))
        self.long_term = bool(prefs.get("long_term", True))
        # 5.0: durable personal facts are saved without being asked
        self.auto = bool(prefs.get("auto", True))
        days = prefs.get("retention_days", store.RETENTION_DAYS)
        self.retention_days = days if days in store.RETENTION_CHOICES else store.RETENTION_DAYS
        self._pruned = False

    @staticmethod
    def _prefs() -> dict:
        try:
            with open(PREFS_FILE) as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save_pref(self, key: str, value) -> None:
        data = self._prefs()
        data[key] = value
        self._write_prefs(data)

    def set_enabled(self, value: bool) -> None:
        self.enabled = value
        self._save_pref("enabled", value)

    def set_long_term(self, value: bool) -> None:
        self.long_term = value
        self._save_pref("long_term", value)

    def set_auto(self, value: bool) -> None:
        """Settings › AI › What I know about you › "Remember by herself"."""
        self.auto = value
        self._save_pref("auto", value)

    def set_name(self, name: str) -> str:
        """The name the user wants to be called ("" = the account's). Returns
        the name saved ("" when it is not a name)."""
        name = valid_name(name) if name else ""
        data = self._prefs()
        if name:
            data["name"], data["name_set"] = name, time.time()
        else:
            data.pop("name", None)
            data.pop("name_set", None)
        self._write_prefs(data)
        return name

    def _write_prefs(self, data: dict) -> None:
        PREFS_FILE.parent.mkdir(parents=True, exist_ok=True)
        from system import atomic_file
        with atomic_file(PREFS_FILE) as f:
            json.dump(data, f)

    def set_retention(self, days: int) -> None:
        if days not in store.RETENTION_CHOICES:
            raise ValueError(days)
        self.retention_days = days
        self._save_pref("retention_days", days)
        store.prune(days)

    def load_history(self) -> list[Message]:
        if not self.enabled or paused():          # guest mode: not the owner's conversation
            return []
        try:
            if not self._pruned:
                store.prune(self.retention_days)
                self._pruned = True
            rows = store.recent_turns(MAX_TURNS)
        except Exception:  # noqa: BLE001 - memory must never stop ZETA from answering
            return []
        # executed commands stay in the store but not in the context: a small
        # model would reread them and answer by imitating them ("Screenshot
        # saved…" in reply to any question; actually seen)
        return [Message(role, content) for role, content, action in rows if not action]

    @staticmethod
    def _without_secrets(text: str) -> str:
        """"connect to Home with password abc123" -> "... password ***":
        a password spoken to ZETA is never left written in the history."""
        import re
        # the words that introduce a secret, in Italian and English
        return re.sub(load("memory")["secret"], r"\1\2***", text)

    def save_turn(self, user_text: str, assistant_text: str, operation: bool = False) -> None:
        if not self.enabled or paused():          # guest mode: nothing is kept
            return
        try:
            store.save_turn(self._without_secrets(user_text), without_shown_once(assistant_text), operation)
        except Exception as e:  # noqa: BLE001 - an answer is not lost because the disk is full
            # but it is logged (once): else the history stops being saved
            # and nothing tells why
            global _turn_error_logged
            if not _turn_error_logged:
                _turn_error_logged = True
                import sys
                print("zeta memory: the conversation history could not be saved: %s" % e,
                      file=sys.stderr)

    # --- long-term memories ------------------------------------------------
    def remember(self, text: str, slot: str = "") -> tuple[str, str]:
        """Store what the user asked to remember: (outcome, stored text)."""
        fact, outcome = store.add_fact(self._without_secrets(text), slot=slot)
        return outcome, fact.text if fact else ""

    def learn(self, text: str, lang: str = "") -> list:
        """After a turn: the durable personal facts the user stated in `text`,
        saved without being asked (the switches of Settings are read again
        here, so a change there counts at once). Returns the facts saved or
        changed (store.Fact; the name as a Fact with slot "name"); empty when
        nothing new was learned. Never raises."""
        prefs = self._prefs()
        if not (prefs.get("enabled", True) and prefs.get("long_term", True)
                and prefs.get("auto", True)) or paused():
            return []
        try:
            found = extract(text)
        except Exception:  # noqa: BLE001 - learning is a bonus: the turn goes on
            return []
        saved = []
        for item in found:
            try:
                if item.kind == "name":
                    if prefs.get("name") != item.value and self.set_name(item.value):
                        saved.append(store.Fact(0, item.text, time.time(), 0.0, "name", True))
                    continue
                fact, outcome = store.add_fact(item.text, slot=item.slot, auto=True)
            except Exception:  # noqa: BLE001 - the store is a file: it can fail
                continue
            if fact is not None and outcome in ("added", "updated"):
                saved.append(fact)
                if item.town:
                    TOWN(item.value, lang)
        return saved

    def forget(self, text: str) -> list[str]:
        return store.forget_matching(text)

    def recall(self, question: str, limit: int = 3) -> list[str]:
        """The long-term memories that match a question (empty when off),
        best first; the ones kept are counted as used (store.touch_facts)."""
        if not (self.enabled and self.long_term) or paused():
            return []
        try:
            found = [f for f in store.search_facts(question, limit * 2, touch=False) if f.slot != "style"]
            ids = {f.id for f in found}
            # "what can I eat tonight?" shares no word with "I'm allergic
            # to nuts": a fact with a slot also comes when the question
            # talks about its subject (character.json, slot_words)
            for f in store.slot_facts():
                if f.id not in ids and slot_matches(f.slot, question):
                    found.append(f)
                    ids.add(f.id)
            chosen = best_fit(found, question)[:limit]
            store.touch_facts([f.id for f in chosen])
            return [f.text for f in chosen]
        except Exception:  # noqa: BLE001
            return []

    def facts(self) -> list:
        return store.list_facts()

    def clear(self, what: str = "conversation") -> None:
        store.clear(what)
        if what in ("facts", "everything"):
            self.set_name("")              # the name said to ZETA is a memory too
            if "yearly_asked" in self._prefs():
                self._save_pref("yearly_asked", [])   # 5.1: the birthdays she offered to remind

    def export(self, dest: str) -> bool:
        return store.export(dest)


# --------------------------------------------------------------- the name
def paused() -> bool:
    """True while ZETA's guest mode is on (guest.py), or the flag file
    PAUSE_FLAG exists: nothing is remembered or recalled, automatic memory
    saves nothing and the owner's name is not used."""
    from . import guest
    if guest.active():
        return True
    runtime = os.environ.get("XDG_RUNTIME_DIR", "")
    return bool(runtime) and os.path.exists(os.path.join(runtime, "zeta", PAUSE_FLAG))


def valid_name(text: str) -> str:
    """The name in "call me Fra" ("Fra"), or "" when the words are not a
    name ("call me tomorrow", "chiamami un taxi")."""
    words = " ".join((text or "").replace("’", "'").split()).strip(" .,;:!?\"“”«»").split()
    if not words or len(words) > 2:
        return ""
    reject = _data()["not_names"]
    if " ".join(words).casefold() in reject or any(w.casefold() in reject for w in words):
        return ""
    if not all(re.fullmatch(r"[^\W\d_][\w'-]*", w) for w in words):
        return ""
    name = " ".join(w[:1].upper() + w[1:] for w in words)
    return name if len(name) <= MAX_NAME_CHARS else ""


def account_name() -> str:
    """The first word of the account's full name, unless it is a generic
    one ("Debian Live user", "Administrator")."""
    try:
        import pwd
        full = pwd.getpwuid(os.getuid()).pw_gecos.split(",")[0].strip()
    except (ImportError, KeyError, OSError):
        return ""
    first = full.split()[0] if full.split() else ""
    if not first or first.casefold() in _data()["account_not_names"]:
        return ""
    return valid_name(first)


def user_name() -> str:
    """How ZETA calls the user: the name they said, else the account's;
    "" while memory is paused (a guest is not called by the owner's name)."""
    if paused():
        return ""
    said = Memory._prefs().get("name")
    if isinstance(said, str) and valid_name(said):
        return valid_name(said)
    return account_name()


def said_name() -> tuple[str, float]:
    """(the name the user asked to be called, when), or ("", 0)."""
    prefs = Memory._prefs()
    name = prefs.get("name")
    if isinstance(name, str) and valid_name(name):
        return valid_name(name), float(prefs.get("name_set") or 0)
    return "", 0.0


# --------------------------------------------------------------- automatic memory
@dataclass
class Learned:
    kind: str           # name | relation | allergy | job | birthday | home | origin |
                        # diet | like | team | languages | style | relbirthday
    slot: str           # "home", "rel:daughter", "allergy:nuts", "birthday:daughter"...: one fact per slot
    text: str           # what is stored: the clause, as the user said it
    value: str          # the name, the town, the job, the date...
    town: bool = False  # a town that may become the weather's (sources/places.py)
    rel: str = ""       # relbirthday: whose birthday ("daughter")
    who: str = ""       # relbirthday: that person as said ("mia figlia", "my daughter")


_compiled: dict = {}


def _data() -> dict:
    return load("character")


def _rules() -> dict:
    """The rules of i18n-data/character.json, compiled once."""
    if _compiled:
        return _compiled
    d = _data()
    word = r"[^\W\d_][\w'’-]*"
    connectors = "|".join(re.escape(c) for c in sorted(set(d["connectors"]), key=len, reverse=True))
    months = "|".join(sorted(d["months"], key=len, reverse=True))
    first = "|".join(re.escape(w) for w in d["date_first"])
    of = "|".join(re.escape(w) for w in d["date_of"])
    date = (r"(?:\d{1,2}|%s)(?:°|º|st|nd|rd|th)?(?: (?:%s))? (?:%s)(?: \d{4})?"
            r"|(?:%s) \d{1,2}(?:st|nd|rd|th)?(?:,? \d{4})?" % (first, of, months, months))
    rels = "|".join(re.escape(r) for r in sorted(d["relations"], key=len, reverse=True))
    jobs = "|".join(re.escape(j) for j in sorted(d.get("jobs", ()), key=len, reverse=True)) or "(?!)"

    def alt(words):
        return "|".join(re.escape(w) for w in sorted(words, key=len, reverse=True)) or "(?!)"
    lang = r"(?:(?:l'|il |lo |the )?(?:%s))" % alt(d.get("languages", ()))
    parts = {
        "{NAME}": r"(?P<v>%s(?: %s)??)" % (word, word),
        "{PLACE}": r"(?P<v>%s(?: %s){0,3}?)" % (word, word),
        "{VALUE}": r"(?P<v>%s(?: %s){0,4}?)" % (word, word),
        "{LIST}": r"(?P<v>%s(?:,? %s){0,7}?)" % (word, r"[\w'’-]+"),
        "{DATE}": r"(?P<v>%s)" % date,
        "{DATE_RAW}": date,
        "{REL}": r"(?P<rel>%s)" % rels,
        "{JOB}": r"(?:%s)" % jobs,
        # a town starts with a capital letter: "I'm from Naples", never "I'm from a good mood"
        "{TOWN}": r"(?P<v>(?-i:[A-ZÀ-Þ])[\w'’-]*(?: [\w'’-]+){0,3}?)",
        "{DIET}": r"(?:%s)" % alt(d.get("diets", {})),
        "{FOOD}": r"(?:%s)" % alt(d.get("foods", ())),
        "{FOOD_END}": d.get("food_end", "(?=\\s*$)"),
        "{LANGS}": r"(?P<v>%s(?:(?:,\s*|\s+(?:e|ed|and)\s+|,\s*(?:e|and)\s+)%s){0,5})" % (lang, lang),
        "{STYLE}": r"(?:%s)" % alt(d.get("styles", {})),
        "{LIKE_END}": d.get("like_end", "(?=\\s*$)"),
        "{END}": r"(?=\s*$|\s*[,;:!.?]|\s+(?:%s)\b)" % connectors,
        "{LIST_END}": d["list_end"],
    }
    rules = []
    for rule in d["rules"]:
        pattern = rule["re"]
        for key, value in parts.items():
            pattern = pattern.replace(key, value)
        rules.append((rule["kind"], re.compile(pattern, re.I), bool(rule.get("town"))))
    _compiled.update(
        rules=rules, lead=re.compile(d["lead"], re.I), split=re.compile(d["split"], re.I),
        skip=re.compile(d["skip"], re.I), hypothetical=re.compile(d["hypothetical"], re.I),
        quotes=re.compile(d["quotes"], re.I), never=[re.compile(p, re.I) for p in d["never"]],
        health=re.compile(d["health"], re.I), relations=d["relations"],
        not_places={w.casefold() for w in d["not_places"]}, months={m.casefold() for m in d["months"]},
        not_like=re.compile(d.get("not_like", "(?!)"), re.I), diets=d.get("diets", {}),
        styles=d.get("styles", {}), articles=re.compile(d.get("articles", "(?!)"), re.I))
    return _compiled


_slot_rx: dict = {}


def slot_matches(slot: str, question: str) -> bool:
    """True when a question talks about the subject of a fact's slot
    ("home", "allergy:nuts", "rel:daughter")."""
    kind, _sep, rest = (slot or "").partition(":")
    key = slot if kind == "rel" else kind
    rx = _slot_rx.get(key)
    if rx is None:
        words = _data().get("slot_words", {})
        pattern = words.get(kind)
        if not pattern or kind == "comment":
            return False
        if kind == "rel":
            who = rest.partition(":")[0]
            names = [k for k, v in _data()["relations"].items() if v == who]
            pattern += "|\\b(?:%s)\\b" % "|".join(re.escape(n) for n in names) if names else ""
        rx = _slot_rx[key] = re.compile(pattern, re.I)
    return bool(rx.search((question or "").replace("’", "'")))


def names_slot(slot: str, text: str) -> bool:
    """True when a description («the name of my daughter», «where I live»)
    names the subject of a fact's slot: forget_memory uses it when the words
    of the fact are not in the description. A relation only by the words
    naming that person, never by the family words of recall."""
    kind, _sep, rest = (slot or "").partition(":")
    if kind != "rel":
        return slot_matches(slot, text) and relation_fit(slot, text) >= 0
    who = rest.partition(":")[0]
    names = [k for k, v in _data()["relations"].items() if v == who]
    return bool(names) and bool(re.search(r"\b(?:%s)\b" % "|".join(re.escape(n) for n in names),
                                          (text or "").replace("’", "'"), re.I))


def slot_relation(slot: str) -> str:
    """Whose fact it is: "daughter" for "rel:daughter" and
    "birthday:daughter", "" for the user's own ("home", "birthday")."""
    kind, _sep, rest = (slot or "").partition(":")
    return rest.partition(":")[0] if kind in ("rel", "birthday") and rest else ""


_named_rx: dict = {}


def named_relations(text: str) -> set:
    """The relatives a sentence names ("my daughter's birthday": {"daughter"})."""
    rx = _named_rx.get("rx")
    if rx is None:
        rels = _data()["relations"]
        rx = _named_rx["rx"] = re.compile(r"\b(%s)\b" % "|".join(
            re.escape(r) for r in sorted(rels, key=len, reverse=True)), re.I)
    rels = _data()["relations"]
    return {rels.get(m.group(1).casefold(), m.group(1).casefold())
            for m in rx.finditer((text or "").replace("’", "'"))}


def relation_fit(slot: str, text: str) -> int:
    """How well a fact fits a question about someone: 1 the fact is about
    the relative the question names, -1 it is about someone else (another
    relative, or the user when the question names a relative), 0 no
    relative either way."""
    who = slot_relation(slot)
    named = named_relations(text)
    if who:
        return 1 if who in named else -1
    if slot and named:
        return -1
    return 0


def best_fit(facts, question: str) -> list:
    """The facts in the order they fit the question (recall, forget): the
    relative it names first, then the facts whose subject it talks about,
    then the rest as found. A fact about another relative never stays, nor
    one about the user when a better one is there ("when is my
    daughter's birthday?" is not answered with the user's own)."""
    scored = []
    for i, f in enumerate(facts):
        fit = relation_fit(f.slot, question)
        subject = 1 if f.slot and slot_matches(f.slot, question) else 0
        scored.append((-fit, -subject, i, f))
    scored.sort(key=lambda x: x[:3])
    good = any(-x[0] >= 0 for x in scored)
    return [f for fit, _s, _i, f in scored
            if -fit >= 0 or not (slot_relation(f.slot) or good)]


def relation_names(rel: str) -> list:
    """The names of a relative ("daughter") in the facts, newest first
    (two daughters: both)."""
    names = []
    for f in store.slot_facts(limit=200):
        if f.slot.partition(":")[0] != "rel" or slot_relation(f.slot) != rel:
            continue
        for item in extract(f.text):
            if item.kind == "relation" and slot_relation(item.slot) == rel and item.value not in names:
                names.append(item.value)
    return names


# the line of the system prompt for each way of answering (English, as the
# rest of the prompt: context.py)
STYLE_LINES = {
    "short": "The user prefers short answers: keep replies brief unless they ask for more.",
    "detailed": "The user prefers detailed answers: explain fully, with the reasons.",
    "simple": "The user prefers simple words: explain plainly, without jargon.",
}


def reply_style() -> str:
    """The line the system prompt gets from a fact of slot "style" ("I
    prefer short answers"), or "" (none, memory off, guest mode)."""
    if paused():
        return ""
    prefs = Memory._prefs()
    if not (prefs.get("enabled", True) and prefs.get("long_term", True)):
        return ""
    try:
        facts = [f for f in store.slot_facts(limit=200) if f.slot == "style"]
    except Exception:  # noqa: BLE001 - a style is a courtesy, never a reason to fail
        return ""
    for f in facts[:1]:
        for item in extract(f.text):
            if item.kind == "style":
                return STYLE_LINES.get(item.value, "")
    return ""


def sensitive(text: str) -> bool:
    """True when the text holds what ZETA never keeps: a password or a code,
    a number that looks like a card, an IBAN, a phone or a document, an
    e-mail or street address, words about contact details."""
    t = (text or "").replace("’", "'")
    return any(rx.search(t) for rx in _rules()["never"])


def _slot_key(text: str) -> str:
    return " ".join(re.findall(r"\w+", text.casefold()))


def _place_ok(value: str) -> bool:
    r = _rules()
    low = value.casefold()
    words = low.split()
    return bool(words) and low not in r["not_places"] and words[0] not in r["not_places"] \
        and not any(w in r["months"] for w in words) and not any(c.isdigit() for c in value)


def extract(text: str) -> list:
    """The durable personal facts the user states about themselves in a
    message: [Learned]. Pure function of the text (no store, no model)."""
    t = " ".join((text or "").replace("’", "'").split())
    r = _rules()
    if not t or len(t) > LEARN_MAX_CHARS or r["quotes"].search(t) or r["skip"].match(t):
        return []
    if sensitive(t) or r["health"].search(t):
        return []
    found: dict = {}
    for sentence in re.findall(r"[^.!?;\n]+[.!?;\n]*", t):
        body = sentence.rstrip(" .!?;\n")
        starts = [0] + [m.end() for m in r["split"].finditer(body)]
        if sentence.rstrip().endswith("?"):
            # the question is the last part ("I'm allergic to nuts, what can
            # I eat?"); a sentence that is only a question tells nothing
            starts = starts[:-1]
        for start in starts:
            clause = body[start:]
            lead = r["lead"].match(clause)
            if lead:
                clause = clause[lead.end():]
            if not clause or r["hypothetical"].match(clause):
                continue
            for kind, rx, town in r["rules"]:
                m = rx.match(clause)
                if not m:
                    continue
                item = _learned(kind, m, town)
                if item is not None and item.slot not in found:
                    found[item.slot] = item
    return list(found.values())


def _learned(kind: str, m, town: bool):
    value = " ".join(m.group("v").split()).strip(" ,'")
    said = m.group(0).strip(" ,")
    said = said[:1].upper() + said[1:]
    if kind == "name":
        name = valid_name(value)
        return Learned("name", "name", said, name) if name else None
    if kind == "relation":
        name = valid_name(value)
        if not name:
            return None
        rel = _rules()["relations"].get(m.group("rel").casefold(), m.group("rel").casefold())
        which = (m.groupdict().get("which") or "").strip().casefold()
        slot = "rel:%s%s" % (rel, ":" + which if which else "")
        return Learned("relation", slot, said, name)
    if kind in ("home", "origin"):
        if not _place_ok(value):
            return None
        return Learned(kind, kind, said, value, town)
    if kind == "job":
        if len(value.split()) > 5:
            return None
        return Learned("job", "job", said, value)
    if kind == "allergy":
        if len(value.split()) > 8:
            return None
        return Learned("allergy", "allergy:" + _slot_key(value), said, value)
    if kind == "birthday":
        return Learned("birthday", "birthday", said, value)
    if kind == "relbirthday":
        word = m.group("rel")
        rel = _rules()["relations"].get(word.casefold(), word.casefold())
        which = (m.groupdict().get("which") or "").strip().casefold()
        poss = (m.groupdict().get("poss") or "").strip()
        return Learned("relbirthday", "birthday:%s%s" % (rel, ":" + which if which else ""), said, value,
                       rel=rel, who=("%s %s" % (poss, word)).strip())
    r = _rules()
    if kind == "diet":
        diet = r["diets"].get(value.casefold(), "")
        return Learned("diet", "diet", said, diet) if diet else None
    if kind == "nofood":
        food = r["articles"].sub("", value).strip()
        return Learned("diet", "diet:no-" + _slot_key(food).replace(" ", "-"), said, food) if food else None
    if kind == "like":
        thing = r["articles"].sub("", value).strip(" ,'")
        if not thing or r["not_like"].search(thing) or len(thing.split()) > 4:
            return None
        return Learned("like", "like:" + _slot_key(thing), said, thing)
    if kind == "team":
        team = r["articles"].sub("", value).strip(" ,'")
        if not team or r["not_like"].search(team) or len(team.split()) > 3:
            return None
        return Learned("team", "team", said, team)
    if kind == "languages":
        return Learned("languages", "languages", said, value)
    if kind == "style":
        style = r["styles"].get(value.casefold(), "")
        return Learned("style", "style", said, style) if style else None
    return None


# --------------------------------------------------------------- the weather town
def set_town(name: str, lang: str = "") -> None:
    """"I live in Turin": Turin becomes the town of the weather when none is
    set yet and looking online is allowed (only the name goes to the
    place-name service, sources/places.py). In the background, once: the
    turn never waits for it."""
    try:
        from .sources import online, places
        if places.load() is not None or not online():
            return
    except Exception:  # noqa: BLE001 - no place service: the weather asks later
        return

    def job():
        try:
            from i18n import language
            found = places.geocode(name, lang or language())
        except Exception:  # noqa: BLE001 - offline, unknown: the weather asks later
            return
        best = found[0] if found else None
        if best is not None and best.name.casefold() == name.casefold() and places.load() is None:
            try:
                places.save(best)
            except OSError:
                pass
    threading.Thread(target=job, name="zeta-town", daemon=True).start()


TOWN = set_town                    # the tests replace it
