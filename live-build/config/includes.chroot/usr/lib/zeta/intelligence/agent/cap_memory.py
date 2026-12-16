# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA capabilities: what ZETA knows about the user (intelligence/memory.py
and store.py do the work; everything stays in the local store).

  remember_fact(text)        "remember that I prefer short answers"
  list_memories()            "what do you know about me?" (short)
  forget_memory(which?)      "forget that I live in Turin"; with nothing
                             after it ("don't remember it") the fact saved
                             last, when it was saved a few minutes ago
  forget_everything()        "forget everything" (asks first)
  set_user_name(name)        "call me Fra"
  recall_conversation(day?, about?)   5.1 "what did we talk about
                             yesterday?", "what did I tell you about the
                             mortgage last week?": from the saved turns
                             (store.turns_fts), with the day
  remember_birthday(text)    5.1 "my daughter's birthday is May 5": kept,
                             and once per person "Shall I remind you every
                             year?"; a yes makes a yearly reminder
  call_contact(who)          5.1 "call my daughter": her name (memory),
                             her number (Thunderbird's address book), the
                             dialer opened on the paired phone (asks first)

5.1 also takes, before anything else: "write to my wife that I'll be
late" (the name memory knows goes into an email draft, agent/cap_mail.py:
never sent), "forget this correction" (agent/cap_learn.py) and the yes or
no to "Shall I remind you every year?".

understand() holds the local rules (language data: i18n-data/memory.json).
Assistant.memory_command() calls run() first thing in a turn, so these
sentences never wait for the model. Two sentences are handed to the
reminders (agent/cap_reminders.py, unchanged): "remember to call Marco at 5"
("remember to…" in the sense of a thing to do, not a fact) and "remind me that I have the
dentist" with no time, which then asks "When?".

The memory actions run here directly, not through agent.execute: the action
log (actions.log) must not become a second copy of the person's facts. Only
forget_everything (it needs consent, and carries no text) and the reminders
go through the agent.
"""
from __future__ import annotations

import re
import time
from datetime import datetime, timedelta

from i18n import ntr, tr
from i18n_data import load

from .. import memory as M
from .. import store
from .. import timeparse as T
from .capabilities import REGISTRY, Outcome, capabilities

_D = load("memory")
_COMMANDS = {kind: [re.compile(p, re.I) for p in patterns] for kind, patterns in _D["commands"].items()}
_NAME_WORDS = re.compile(_D["name_words"])
# "remind me that what…" is a question, not a reminder: the same words as
# the reminders' own rule (i18n-data/reminders.json)
_QUESTION = re.compile(load("reminders")["question_lead"], re.I)

LISTED = 10                   # facts said in the answer to "what do you know about me?"
RECENT = 30 * 60              # "don't remember it" deletes the last fact if saved this recently
NOW = datetime.now            # the tests put a fixed clock here
OFFER_SECONDS = 180           # "Shall I remind you every year?" waits this long for its answer
RECALLED = 8                  # exchanges listed for "what did we talk about yesterday?"
RECALLED_ABOUT = 3            # ... and for "what did I tell you about the mortgage?"
SHORT = 100                   # characters of a turn quoted back
BIRTHDAY_TIME = "09:00"       # when a yearly birthday reminder rings

# the question asked after a relative's birthday, in memory only
_OFFER: dict = {}

# the order matters: "forget it" before "forget <something>", "remember to"
# before "remember"
_ORDER = ("list", "forget_all", "forget_last", "forget_correction", "forget", "ask_name", "name",
          "remind_to", "remember", "remind_that")


def _text(m) -> str:
    return " ".join((m.groupdict().get("text") or "").split()).strip(" .!")


def understand(text: str):
    """[(capability, arguments)] for the sentences about ZETA's memory of
    the user, None otherwise (and whenever anything goes wrong)."""
    try:
        return _understand(text or "")
    except Exception:  # noqa: BLE001 - this must never get in the way of other commands
        return None


def _understand(text: str):
    t = " ".join(text.replace("’", "'").split()).rstrip(" .!")
    if not t:
        return None
    answer = _offer_answer(t)
    if answer:
        return [("yearly_birthday", {"answer": answer})]
    for kind in _ORDER:
        for rx in _COMMANDS.get(kind, []):
            m = rx.match(t)
            if not m:
                continue
            if kind == "list":
                return [("list_memories", {})]
            if kind == "forget_all":
                return [("forget_everything", {})]
            if kind == "forget_last":
                return [("forget_memory", {"which": ""})]
            if kind == "forget_correction":
                return [("forget_correction", {})]
            if kind == "forget":
                return [("forget_memory", {"which": _text(m)})]
            if kind == "ask_name":
                return [("user_name", {})]
            if kind == "name":
                name = M.valid_name(m.group("name"))
                if name:
                    return [("set_user_name", {"name": name})]
                break                             # "call me tomorrow": not a name
            if kind == "remind_to":
                return [("add_reminder", {"text": _text(m), "when": ""})]
            if kind == "remember":
                return [("remember_fact", {"text": _text(m)})]
            if kind == "remind_that":
                said = _text(m)
                if t.endswith("?") or _QUESTION.match(said) or _QUESTION.match(t[m.start("lead"):]):
                    return None
                from . import cap_reminders
                if cap_reminders.understand(text):
                    return None                   # with a time: the reminders' own rules
                return [("add_reminder", {"text": said, "when": ""})]
    return _recall_request(t) or _contact_request(t) or _birthday_statement(t)


# ---------------------------------------------------------------- 5.1 rules
def _rel_words() -> str:
    """The people of character.json relations (no pets), in lowercase
    without accents, as regex alternatives."""
    rels = load("character")["relations"]
    words = {T.normalize(k)[0] for k, v in rels.items() if v not in ("dog", "cat")}
    return "|".join(re.escape(w) for w in sorted(words, key=len, reverse=True))


def _when_words() -> str:
    periods = "|".join("(?:%s)" % p["re"] for p in _D.get("periods", ()))
    weekdays = "|".join(re.escape(w) for w in sorted(T._WEEKDAYS, key=len, reverse=True))
    last = _D.get("weekday_last", "(?!)").replace("{WEEKDAY}", weekdays).replace("?P<wd>", "?:")
    return "(?:%s|%s)" % (periods, last)


_compiled: dict = {}


def _rx(key: str):
    """The 5.1 patterns of memory.json, with their placeholders filled."""
    if key not in _compiled:
        if key == "recall":
            when = _when_words()
            _compiled[key] = [re.compile(p.replace("{WHEN}", when))
                              for lang in _D.get("recall", {}).values() for p in lang]
        elif key == "contacts":
            rel = _rel_words()
            _compiled[key] = [(lang, kind, re.compile(p.replace("{REL}", rel)))
                              for lang, kinds in _D.get("contacts", {}).items()
                              for kind, patterns in kinds.items() for p in patterns]
        elif key == "offer":
            _compiled[key] = (re.compile(_D["offer_yes"], re.I), re.compile(_D["offer_no"], re.I))
    return _compiled[key]


def _orig(t: str, index, m, group: str) -> str:
    """The words of a group found in the normalized text, as written."""
    if group not in m.re.groupindex or m.group(group) is None or m.start(group) == m.end(group):
        return ""
    return t[index[m.start(group)]:index[m.end(group) - 1] + 1].strip(" ,;:")


def _recall_request(t: str):
    norm, index = T.normalize(t)
    for rx in _rx("recall"):
        m = rx.fullmatch(norm)
        if m:
            return [("recall_conversation", {"about": _orig(t, index, m, "about").strip(" ?"),
                                             "day": (m.groupdict().get("when") or "").strip()})]
    return None


def _contact_request(t: str):
    norm, index = T.normalize(t)
    for lang, kind, rx in _rx("contacts"):
        m = rx.fullmatch(norm)
        if not m:
            continue
        rel = load("character")["relations"]
        word = m.group("rel")
        canon = next((v for k, v in rel.items() if T.normalize(k)[0] == word), word)
        who = "%s %s" % (_orig(t, index, m, "poss"), _orig(t, index, m, "rel"))
        if kind == "call":
            return [("call_contact", {"who": who, "rel": canon})]
        return [("contact_mail", {"who": who, "rel": canon, "rest": _orig(t, index, m, "rest"),
                                  "lang": lang})]
    return None


def _birthday_statement(t: str):
    """"my daughter's birthday is May 5" said alone: kept here,
    so that ZETA can offer the yearly reminder (a birthday said inside a
    longer message is still learned after the turn, memory.learn)."""
    if t.endswith("?") or M.paused() or not M.Memory().auto:
        return None                     # paused, or "Remember by herself" off: not taken by itself
    found = M.extract(t)
    if len(found) != 1 or found[0].kind != "relbirthday":
        return None
    said, whole = M._slot_key(found[0].text), M._slot_key(t)
    if not whole.endswith(said) or len(whole) - len(said) > 25:
        return None
    return [("remember_birthday", {"text": t})]


def _offer_answer(t: str) -> str:
    """"yes" or "no" when the sentence answers "Shall I remind you every
    year?" asked a moment ago, else ""."""
    if not _OFFER or time.time() - _OFFER.get("at", 0) > OFFER_SECONDS:
        return ""
    yes, no = _rx("offer")
    plain = t.strip(" .!,")
    if no.fullmatch(plain):
        return "no"
    if yes.fullmatch(plain):
        return "yes"
    return ""


def run(text: str, confirm=None) -> str | None:
    """Answer a sentence about the memory, or None when it is not one."""
    actions = understand(text)
    if not actions or actions[0][0] != "yearly_birthday":
        _OFFER.clear()                            # the question was not answered: it is gone
    if not actions:
        return None
    name, args = actions[0]
    if name in _RUN:
        try:
            return _RUN[name](args, confirm)
        except Exception as e:  # noqa: BLE001 - the store is a file: it can fail
            return tr("I couldn't use the memory: {error}").format(error=e)
    cap = _CAPS.get(name)
    if cap is not None:
        try:
            return cap(args).message
        except Exception as e:  # noqa: BLE001 - the store is a file: it can fail
            return tr("I couldn't use the memory: {error}").format(error=e)
    from . import agent
    return agent.run_all(actions, confirm, origin="local")


# ================================================================ helpers
def _off() -> Outcome | None:
    mem = M.Memory()
    if not mem.enabled or not mem.long_term:
        return Outcome(False, tr("Long-term memory is off. You can turn it on in Settings › AI › Memory."))
    return None


def _never(text: str) -> Outcome | None:
    if M.sensitive(text):
        return Outcome(False, tr("I don't keep passwords, codes, card or document numbers, or "
                                 "contact details in my memory. For a code you need to find "
                                 "again, a password manager is the safe place."),
                       {"log": "refused"})
    return None


def _log(kind: str, n: int = 1) -> dict:
    """A content-free line for any log: never the fact itself."""
    return {"log": "%s %d" % (kind, n)}


# ================================================================ capabilities
@capabilities("remember_fact", "Remembers a fact about the user, for later conversations.",
              {"text": "the fact to remember, in the user's words"}, ["text"])
def remember_fact(args):
    off = _off()
    if off:
        return off
    what = " ".join(str(args.get("text") or "").split()).strip(" .")
    if not store.terms(what):                  # «remember that» with nothing after it
        return Outcome(False, tr("Tell me what to remember, for example: “remember that I live in Bologna”."))
    never = _never(what)
    if never:
        return never
    found = M.extract(what)
    if len(found) == 1 and found[0].kind == "name":
        return set_user_name({"name": found[0].value})
    slot = found[0].slot if len(found) == 1 else ""
    outcome, stored = M.Memory().remember(what, slot=slot)
    if outcome == "added":
        return Outcome(True, tr("I'll remember it: {text}").format(text=stored), _log("added"))
    if outcome == "updated":
        return Outcome(True, tr("Updated: {text}").format(text=stored), _log("updated"))
    if outcome == "duplicate":
        return Outcome(True, tr("I already remember it: {text}").format(text=stored), _log("duplicate"))
    if outcome == "full":
        return Outcome(False, tr("The memory is full. Remove something in Settings › AI › Memory."))
    return Outcome(False, tr("Tell me what to remember, for example: “remember that I live in Bologna”."))


@capabilities("list_memories", "Says what ZETA knows about the user (the long-term memories).",
              {}, [], risk="read")
def list_memories(args):
    off = _off()
    if off:
        return off
    facts = store.list_facts()
    name, _when = M.said_name()
    if not facts and not name:
        return Outcome(True, tr("I don't know anything about you yet. You can tell me, for example: "
                                "“remember that I prefer short answers”."), _log("listed", 0))
    lines = [tr("This is what I know about you:")]
    if name:
        lines.append("• " + tr("I call you {name}").format(name=name))
    lines += ["• " + f.text for f in facts[:LISTED]]
    more = len(facts) - LISTED
    if more > 0:
        lines.append(ntr("…and {n} more: you find everything in Settings › AI › What I know about you.",
                         "…and {n} more: you find everything in Settings › AI › What I know about you.",
                         more).format(n=more))
    return Outcome(True, "\n".join(lines), _log("listed", len(facts)))


@capabilities("forget_memory", "Forgets one fact about the user (the one described, or the last one saved).",
              {"which": "what to forget, in the user's words (empty: the last fact saved)"}, [])
def forget_memory(args):
    off = _off()
    if off:
        return off
    which = " ".join(str(args.get("which") or "").split()).strip(" .")
    name, named_at = M.said_name()
    if not which:
        last = store.last_fact()
        newest = max(last.created if last else 0.0, named_at if name else 0.0)
        if not newest or time.time() - newest > RECENT:
            return Outcome(False, tr("I haven't saved anything in the last few minutes. Tell me what "
                                     "to forget, for example: “forget that I live in Turin”."))
        if name and named_at >= (last.created if last else 0.0):
            M.Memory().set_name("")
            return Outcome(True, tr("Forgotten: I won't call you {name} any more.").format(name=name),
                           _log("forgot"))
        store.delete_fact(last.id)
        return Outcome(True, tr("Forgotten: {text}").format(text=last.text), _log("forgot"))
    gone = []
    if name and _NAME_WORDS.search(which):
        M.Memory().set_name("")
        gone.append(tr("I call you {name}").format(name=name))
    gone += store.forget_matching(which)
    if not gone:
        return Outcome(False, tr("I found nothing like that in what I know about you. Say “what do "
                                 "you know about me?” to hear it."))
    return Outcome(True, tr("Forgotten:") + "\n" + "\n".join("• " + g for g in gone), _log("forgot", len(gone)))


def _forget_everything_preview(_args) -> str:
    try:
        n = len(store.list_facts())
    except Exception:  # noqa: BLE001
        n = 0
    return ntr("Forget everything I know about you ({n} memory, and the name I call you)? "
               "It cannot be undone.",
               "Forget everything I know about you ({n} memories, and the name I call you)? "
               "It cannot be undone.", n).format(n=n)


@capabilities("forget_everything", "Forgets everything ZETA knows about the user (asks first).",
              {}, [], risk="confirm", preview=_forget_everything_preview)
def forget_everything(args):
    M.Memory().clear("facts")
    left = len(store.list_facts())
    if left or M.said_name()[0]:
        return Outcome(False, tr("I couldn't forget everything: try again from Settings › AI."))
    return Outcome(True, tr("Done: I forgot everything I knew about you."), _log("forgot all"))


@capabilities("set_user_name", "Remembers how the user wants to be called.",
              {"name": "the first name or nickname"}, ["name"])
def set_user_name(args):
    off = _off()
    if off:
        return off
    name = M.valid_name(str(args.get("name") or ""))
    if not name:
        return Outcome(False, tr("What name should I call you? For example: “call me Fra”."))
    saved = M.Memory().set_name(name)
    if saved != name:
        return Outcome(False, tr("I couldn't use the memory: {error}").format(error=M.PREFS_FILE))
    return Outcome(True, tr("Ok, I'll call you {name}.").format(name=name), _log("name"))


@capabilities("user_name", "Says how ZETA calls the user (the name they gave her, else the account's).",
              {}, [], risk="read")
def user_name(_args):
    # answered here, never by the model: it does not know the name and
    # would make one up (seen 10 Dec: «what's my name?» got a made-up answer)
    name = M.user_name()
    if name:
        return Outcome(True, tr("You're {name}. To change it, say “call me” and the new name.").format(name=name))
    return Outcome(True, tr("I don't know your name yet. Say “call me” and your name, and I'll remember it."))


# ================================================================ 5.1: what we said
def _short(text: str, n: int = SHORT) -> str:
    one = " ".join((text or "").split())
    return one if len(one) <= n else one[:n - 1].rstrip() + "…"


def _part_hours(part: str) -> tuple:
    hours = _D.get("part_hours", {}).get(part)
    return (int(hours[0]), int(hours[1])) if hours else (0, 24)


def _day_label(day, now: datetime, part: str = "") -> str:
    words = T.describe_day(day, now)
    if part == "morning":
        return tr("{day}, in the morning").format(day=words)
    if part == "afternoon":
        return tr("{day}, in the afternoon").format(day=words)
    if part == "evening":
        return tr("{day}, in the evening").format(day=words)
    return words


def period(words: str, now: datetime):
    """(start, end, label) of the time words of a question about the
    conversation ("yesterday", "last week", "this morning", "on Monday",
    "on December 3"), or None when they are not understood. start and end
    are datetimes; label says the period in words."""
    w = T.normalize(words or "")[0].strip(" ?")
    w = re.sub(_D.get("period_lead") or "(?!)", "", w)
    today = datetime(now.year, now.month, now.day)
    for p in _D.get("periods", ()):
        if not re.fullmatch("(?:%s)" % p["re"], w):
            continue
        if "day" in p:
            day = today + timedelta(days=int(p["day"]))
            start, end = day, day + timedelta(days=1)
            if p.get("part"):
                a, b = _part_hours(p["part"])
                start, end = day + timedelta(hours=a), day + timedelta(hours=b)
            return start, min(end, now), _day_label(day.date(), now, p.get("part", ""))
        if "week" in p:
            monday = today - timedelta(days=today.weekday()) + timedelta(weeks=int(p["week"]))
            label = tr("last week") if int(p["week"]) < 0 else tr("this week")
            return monday, min(monday + timedelta(days=7), now), label
        if "month" in p:
            first = today.replace(day=1)
            if int(p["month"]) < 0:
                first = (first - timedelta(days=1)).replace(day=1)
                label, end = tr("last month"), today.replace(day=1)
            else:
                label, end = tr("this month"), now
            return first, min(end, now), label
        if "recent" in p:
            return now - timedelta(days=int(p["recent"])), now, tr("in the last few days")
    weekdays = "|".join(re.escape(x) for x in sorted(T._WEEKDAYS, key=len, reverse=True))
    m = re.fullmatch(_D.get("weekday_last", "(?!)").replace("{WEEKDAY}", weekdays), w)
    if m:
        back = (today.weekday() - T._WEEKDAYS[m.group("wd")]) % 7 or 7
        day = today - timedelta(days=back)
        return day, day + timedelta(days=1), _day_label(day.date(), now)
    r = T.parse(words, now, lenient=True)
    day = r.named_day or r.day
    if day is None:
        return None
    if day > now.date():                         # "December 3" asked in the past tense
        try:
            day = day.replace(year=day.year - 1) if (day - now.date()).days > 7 else day - timedelta(days=7)
        except ValueError:
            return None
    start = datetime(day.year, day.month, day.day)
    return start, min(start + timedelta(days=1), now), _day_label(day, now)


def _when_line(t: float, now: datetime, one_day: bool) -> str:
    moment = datetime.fromtimestamp(t)
    if one_day:
        return T.clock(moment)
    return tr("{day} at {time}").format(day=T.describe_day(moment.date(), now), time=T.clock(moment))


@capabilities("recall_conversation", "Says what the user and ZETA talked about on a day, or about a "
              "subject, from the saved conversation.",
              {"day": "when, in the user's words (yesterday, this morning, last week; optional)",
               "about": "what it was about (optional)"}, [], risk="read")
def recall_conversation(args):
    if M.paused():
        from .. import guest
        return Outcome(False, guest.refusal(), {"log": "guest mode"})
    mem = M.Memory()
    if not mem.enabled:
        return Outcome(False, tr("I don't keep our conversations: memory is off in Settings › AI › Memory."))
    now = NOW().replace(microsecond=0)
    about = " ".join(str(args.get("about") or "").split()).strip(" ?.")
    day = str(args.get("day") or "").strip()
    days = mem.retention_days
    if day:
        found = period(day, now)
        if found is None:
            return Outcome(False, tr("I didn't understand which day. Say, for example: “what did we talk "
                                     "about yesterday?”."))
        start, end, label = found
    elif about:
        start, end, label = now - timedelta(days=days), now, ""
    else:
        # no day: today, or the last day we talked
        last = store.last_turn_time(now.timestamp())
        if not last:
            return Outcome(True, tr("We haven't talked yet, or I no longer keep it: I keep the "
                                    "conversation for {days} days.").format(days=days), {"log": "recalled 0"})
        moment = datetime.fromtimestamp(last)
        start = datetime(moment.year, moment.month, moment.day)
        end, label = min(start + timedelta(days=1), now), _day_label(start.date(), now)
    if end >= now:
        # `now` is cut to the second: what was said in this same second
        # (a fast exchange) is still part of "today"
        end = now + timedelta(seconds=1)
    one_day = (end - start) <= timedelta(days=1) and start.date() == (end - timedelta(seconds=1)).date()
    if about:
        found = store.search_turns(about, start.timestamp(), end.timestamp(), RECALLED_ABOUT)
        if not found:
            where = (" " + label) if label else ""
            return Outcome(True, tr("I found nothing about “{about}” in what we said{when}. I keep the "
                                    "conversation for {days} days.").format(about=about, when=where, days=days),
                           {"log": "recalled 0"})
        head = (tr("What we said about “{about}” {when}:").format(about=about, when=label) if label
                else tr("What we said about “{about}”:").format(about=about))
        lines = [head]
        for x in found:
            lines.append("• " + tr("{when}, you said: “{text}”").format(
                when=_when_line(x.t, now, False), text=_short(x.asked)))
            if x.answered:
                lines.append("  " + tr("I answered: “{text}”").format(text=_short(x.answered)))
        return Outcome(True, "\n".join(lines), {"log": "recalled %d" % len(found)})
    # one more than shown: when there are more, the answer says these are
    # only the last ones, never that this was the whole day
    found = store.turns_between(start.timestamp(), end.timestamp(), RECALLED + 1)
    asked = [x for x in found if x.asked.strip()]
    if not asked:
        return Outcome(True, tr("We didn't talk {when}, or I no longer keep it: I keep the conversation "
                                "for {days} days.").format(when=label, days=days), {"log": "recalled 0"})
    if len(found) > RECALLED:
        asked = asked[-RECALLED:]
        lines = [tr("The last {n} things you asked me {when}:").format(n=len(asked), when=label)]
    else:
        lines = [tr("You asked me {when}:").format(when=label)]
    lines += ["• %s%s %s" % (_when_line(x.t, now, one_day), "" if one_day else ":", _short(x.asked))
              for x in asked]
    return Outcome(True, "\n".join(lines), {"log": "recalled %d" % len(asked)})


# ================================================================ 5.1: family birthdays
def _your(who: str) -> str:
    """«mia figlia» said by the user is «tua figlia» said by ZETA."""
    words = (who or "").split()
    if words:
        words[0] = _D.get("your", {}).get(words[0].casefold(), words[0])
    return " ".join(words)


def _asked(slot: str) -> bool:
    return slot in (M.Memory._prefs().get("yearly_asked") or [])


def _mark_asked(slot: str) -> None:
    mem = M.Memory()
    asked = [s for s in (mem._prefs().get("yearly_asked") or []) if isinstance(s, str)]
    if slot not in asked:
        mem._save_pref("yearly_asked", (asked + [slot])[-50:])


@capabilities("remember_birthday", "Remembers the birthday of someone in the user's family and offers a "
              "yearly reminder.", {"text": "the sentence, as said"}, ["text"])
def remember_birthday(args):
    off = _off()
    if off:
        return off
    if M.paused():
        from .. import guest
        return Outcome(False, guest.refusal(), {"log": "guest mode"})
    text = " ".join(str(args.get("text") or "").split())
    never = _never(text)
    if never:
        return never
    items = [x for x in M.extract(text) if x.kind == "relbirthday"]
    if not items:
        return Outcome(False, tr("Tell me what to remember, for example: “remember that I live in Bologna”."))
    item = items[0]
    fact, outcome = store.add_fact(item.text, slot=item.slot, auto=True)
    if fact is None:
        if outcome == "full":
            return Outcome(False, tr("The memory is full. Remove something in Settings › AI › Memory."))
        return Outcome(False, tr("Tell me what to remember, for example: “remember that I live in Bologna”."))
    said = (tr("I already remember it: {text}") if outcome == "duplicate"
            else tr("I'll remember it: {text}")).format(text=fact.text)
    if _asked(item.slot) or not REGISTRY.get("add_reminder"):
        return Outcome(True, said, _log(outcome))
    _OFFER.clear()
    _OFFER.update(at=time.time(), slot=item.slot, date=item.value, who=item.who, rel=item.rel)
    _mark_asked(item.slot)
    return Outcome(True, said + "\n" + tr("Shall I remind you every year?"), _log(outcome))


def _yearly_birthday(args, confirm=None) -> str:
    offer = dict(_OFFER)
    _OFFER.clear()
    if args.get("answer") != "yes":
        return tr("Ok, no reminder.")
    names = M.relation_names(offer.get("rel", ""))
    who = names[0] if len(names) == 1 else _your(offer.get("who", ""))
    from . import agent
    return agent.run_all([("add_reminder", {"text": tr("{who}'s birthday").format(who=who),
                                            "when": "%s every year at %s" % (offer.get("date", ""), BIRTHDAY_TIME)})],
                         confirm, origin="local")


# ================================================================ 5.1: contacts through memory
def _names_of(rel: str, who: str):
    """(the name, None) of a relative, or (None, the answer to give)."""
    names = M.relation_names(rel)
    if not names:
        return None, tr("I don't know the name of {who} yet. Tell me (for example “{example}”) and ask "
                        "me again.").format(who=_your(who), example=tr("{relative} is called …").format(
                            relative=who))
    if len(names) > 1:
        return None, tr("Which one: {names}? Say the name instead.").format(names=", ".join(names))
    return names[0], None


def _contact_mail(args, confirm=None) -> str:
    off = _off()
    if off is not None:
        return off.message
    name, why = _names_of(args.get("rel", ""), args.get("who", ""))
    if name is None:
        return why
    lang = args.get("lang") if args.get("lang") in _D.get("mail_request", {}) else "en"
    rest = " ".join(str(args.get("rest") or "").split())
    request = _D["mail_request"][lang].format(name=name, rest=rest).strip()
    if not rest:
        return tr("What should the email to {name} say? For example: “write to {who} that I'll be late”.").format(
            name=name, who=args.get("who", ""))
    mail = {"request": request, "kind": "draft", "reply_language": lang}
    from . import agent
    return agent.run_all([("draft_mail", mail)], confirm, origin="local")


def _phone_numbers(name: str) -> list:
    """The phone numbers of the contacts called `name` in Thunderbird's
    address books (read-only; the mobile first). Never stored by ZETA."""
    from .. import maildraft
    import sqlite3
    from urllib.parse import quote
    want = maildraft._norm(name).split()
    books, _history = maildraft.address_books(maildraft.profile_dir())
    found = []
    for path in books:
        cards: dict = {}
        try:
            con = sqlite3.connect("file:%s?mode=ro" % quote(path), uri=True, timeout=1)
            try:
                for card, key, value in con.execute(
                        "SELECT card, name, value FROM properties WHERE name IN ('DisplayName','FirstName',"
                        "'LastName','NickName','CellularNumber','HomePhone','WorkPhone','_vCard')"):
                    if isinstance(value, str) and value.strip():
                        cards.setdefault(card, {})[key] = value.strip()
            finally:
                con.close()
        except sqlite3.Error:
            continue
        for card in cards.values():
            if not want or not all(w in maildraft._card_words(card) for w in want):
                continue
            numbers = [card.get(k, "") for k in ("CellularNumber", "HomePhone", "WorkPhone")]
            vcard = card.get("_vCard", "")
            cells = re.findall(r"(?im)^TEL[^:\n]*(?:cell|mobile)[^:\n]*:(.+)$", vcard)
            numbers = cells + numbers + re.findall(r"(?im)^TEL[^:\n]*:(.+)$", vcard)
            for n in numbers:
                clean = re.sub(r"[^\d+]", "", n.replace("tel:", ""))
                if len(re.sub(r"\D", "", clean)) >= 5 and clean not in found:
                    found.append(clean)
    return found


def _check_call(args):
    off = _off()
    if off:
        return off
    name, why = _names_of(args.get("rel", ""), args.get("who", ""))
    if name is None:
        return Outcome(False, why)
    numbers = _phone_numbers(name)
    if not numbers:
        return Outcome(False, tr("I didn't find a phone number for {name} in your address book. Add it in "
                                 "the contacts of your mail program, then ask me again.").format(name=name))
    from . import cap_phone
    from .. import phone
    stop = cap_phone.not_ready()
    if stop:
        return Outcome(False, stop.message + " " + tr("{name}'s number is {number}.").format(
            name=name, number=numbers[0]))
    dev, why = phone.pick_device(phone.devices())
    if dev is None:
        return Outcome(False, why)
    args["_name"], args["_number"], args["_device"], args["_phone"] = name, numbers[0], dev.id, dev.name
    return None


@capabilities("call_contact", "Opens the phone app of the paired phone on the number of someone in the "
              "user's family (the user presses Call on the phone).",
              {"who": "the relative, as said (my daughter)", "rel": "who it is (daughter)"}, ["rel"],
              risk="confirm", check=_check_call,
              preview=lambda a: tr("Open the dialer on {phone} to call {name} ({number})? You press Call "
                                   "on the phone.").format(phone=a.get("_phone", ""), name=a.get("_name", ""),
                                                           number=a.get("_number", "")))
def call_contact(args):
    if "_number" not in args:
        stop = _check_call(args)
        if stop:
            return stop
    from .. import phone
    code, _out, err = phone.run([phone.CLI, "--device", phone._checked(args["_device"]), "--share",
                                 "tel:" + args["_number"]])
    if code != 0:
        return Outcome(False, tr("I couldn't reach the phone: {error}").format(error=err or code))
    return Outcome(True, tr("The phone shows {name}'s number: press Call on it.").format(name=args["_name"]),
                   {"log": "dialer opened"})


REGISTRY["call_contact"].private = True        # a name and a number: never in the action log
REGISTRY["recall_conversation"].private = True  # the conversation itself: never in the action log


def _forget_correction(args):
    from . import cap_learn
    return cap_learn.forget_correction(args)


# the actions run() answers directly (see the module notes)
_CAPS = {"remember_fact": remember_fact, "list_memories": list_memories,
         "forget_memory": forget_memory, "set_user_name": set_user_name, "user_name": user_name,
         "recall_conversation": recall_conversation, "remember_birthday": remember_birthday,
         "forget_correction": _forget_correction}
# ... and the ones that may hand over to other actions (a reminder, a draft)
_RUN = {"yearly_birthday": _yearly_birthday, "contact_mail": _contact_mail}
