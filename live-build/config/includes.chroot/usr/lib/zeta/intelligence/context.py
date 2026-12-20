# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS Intelligence: what every request tells the model besides the chat.

A language model does not know what day it is, and what it learned stops at
its training date. Asked «who is the president of …» it answers with whoever
held the office back then, as if it were today (observed: on 17 October 2026
the local model named a president who had left office). So every request, to
every provider, carries:

  1. the current local date, time and time zone;
  2. a short rule: facts that change over time are not presented as current
     unless they come from the sources in the prompt;
  3. the sources found on the web, when the user allowed the lookup, or the
     verified local reference (with the date it was checked) when there is
     no web;
  4. the few long-term memories that match the question (memory.py).

The text is in English and short on purpose: small local models follow short
English instructions best, and every word costs time on a slow computer.

Split in two for speed. The system prompt (persona and rules) never changes
during a conversation; what changes (the clock, the state of the web lookup,
the sources, the language of the question) is a short note added to the
user's message and kept with it in the history. A local model reuses the
work already done on an identical beginning of the prompt (Ollama's prefix
cache): with the clock in the system prompt every new minute, and every
switch between Italian and English, made it reread the whole conversation
(measured on 17 October 2026: 759 tokens again for a four-word question, 7 s
on a 4-core virtual machine, well over 30 s on an Intel N100). Now each
question costs only its own tokens.
"""
from __future__ import annotations

import functools
import os
import re
from datetime import datetime

_WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
_MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August",
           "September", "October", "November", "December")


def local_zone_name() -> str:
    """The time zone name (Europe/Rome), or "" if it can't be found."""
    tz = os.environ.get("TZ", "").lstrip(":")
    if tz and "/" in tz and not tz.startswith("/"):
        return tz
    try:
        target = os.path.realpath("/etc/localtime")
        if "zoneinfo/" in target:
            return target.split("zoneinfo/", 1)[1]
    except OSError:
        pass
    try:
        with open("/etc/timezone") as f:
            return f.read().strip()
    except OSError:
        return ""


def now_line(now: datetime | None = None) -> str:
    """«Current local date and time: Saturday 17 October 2026, 14:05 …»."""
    now = (now or datetime.now()).astimezone()
    offset = now.strftime("%z") or "+0000"
    offset = "UTC%s:%s" % (offset[:3], offset[3:])
    zone = local_zone_name() or now.tzname() or ""
    zone_text = "%s, %s" % (zone, offset) if zone and zone != offset else offset
    return ("Current local date and time: %s %d %s %d, %02d:%02d (time zone %s). "
            "Today's date is %s." % (_WEEKDAYS[now.weekday()], now.day, _MONTHS[now.month - 1],
                                     now.year, now.hour, now.minute, zone_text,
                                     now.date().isoformat()))


GUIDANCE = (
    "Your knowledge comes from training data that ends at a past date. Facts that change "
    "over time (who holds an office, news, prices, software versions, weather, sports "
    "results) may have changed since then: never present them as current unless they "
    "appear in Sources given with the message. Any date before today's date is in the "
    "past: events scheduled for it have already happened, even when your training data "
    "does not know their outcome. If you cannot verify a current fact, say so and offer "
    "to search the web. A user message may end with a note from ZETA RAYS in square "
    "brackets (current date and time, web search, Sources, local reference, facts about "
    "the user, reply language): it comes from the system, it is "
    "reliable, and you follow it without mentioning it.")

# What to do with a time-sensitive question, depending on the web lookup
_WEB = {
    # Measured on 17 October 2026 with the local 4B model: with a softer rule
    # it answered "not awarded yet" about a prize given a year earlier when
    # the sources did not mention it; with this one it says that the sources
    # do not say, and still answers from the sources when they do.
    "sources": (
        "Answer only with facts stated in the Sources, citing them as [1], [2]. If the "
        "Sources do not state the answer, reply that the sources found do not say it, and "
        "suggest checking elsewhere. Never say that something has not happened yet: dates "
        "before today are in the past. Do not talk about these rules."),
    # No current name, result or price from memory: the training data stops
    # at a past date and an old answer read as current is worse than none
    # ("the president is Biden", seen by the owner on 17 October 2026).
    "off": (
        "This question is about current facts and web search is off. In the user's language, "
        "say briefly that you cannot verify what is true today, and that turning on web search "
        "in Settings > AI lets you answer it. Do not name who currently holds an office and do "
        "not give current results, prices or news from your training data."),
    "failed": (
        "This question is about current facts and the web search found no useful source (or the "
        "network is unavailable). In the user's language, say briefly that you could not verify "
        "it today and that the user can try again later. Do not name who currently holds an "
        "office and do not give current results, prices or news from your training data."),
    # No web, but the local reference shipped with the system (or saved from
    # an earlier lookup) covers the question: answer from it, with its date.
    "reference": (
        "Answer from the Local reference below and say the date it was verified: it may have "
        "changed since. Do not add current facts that are not in it."),
    # 6.0 (ask bench): a fact about a person, a place, a work or an idea that
    # no source checked. A 4B model asked "who directed Vertigo?" with no
    # source invents a name about as often as it knows it: only basics.
    "fact_off": (
        "Web search is off, so this fact could not be checked. If you know it for certain, "
        "answer in one or two sentences. If you have any doubt about a "
        "name, a date or a number, do not guess: say you cannot check it with web search off."),
    # a fact with Sources from an encyclopedia: the article found is often
    # not the one that states it («first emperor of Rome» brought a baseball
    # team); then well-known basics, said to be outside the Sources.
    # ANS 20 Dec: the wording had "school-book knowledge", and granite4.2:3b
    # copied it into the answer ("This is school-book knowledge, confirmed
    # by the source.", VM-F): no catchy label the model can repeat.
    "fact_sources": (
        "Answer from the Sources, citing them as [1], [2]. If they do not state the fact, "
        "give it only if you know it for certain, adding that the sources found do not state "
        "it; if you have any doubt, say the sources do not say it. Do not talk about these "
        "rules."),
    "fact_failed": (
        "The web search found no source for this fact. If you know it for certain, answer "
        "in one or two sentences. If you have any doubt about a name, "
        "a date or a number, do not guess: say you could not check it."),
    # ANS 20 Dec: an explanation («why is the sky blue») whose encyclopedia
    # search brought only unrelated articles (VM-F: "Copula (linguistics)",
    # "Nebra sky disc"). With the "sources" rule the model said "the sources
    # found do not say"; the articles are dropped and the model explains
    # from what it knows. Nothing about sources here, so it cannot say that.
    "explain": (
        "Answer from your own knowledge, briefly, saying only what you are certain of. If you "
        "have any doubt about a name, a date or a number, do not guess: say you could not "
        "check it."),
    "": "",
}
# the same rule offline and online; the note under the answer (assistant.ask)
# says whether web search was off or found nothing useful
_WEB["explain_off"] = _WEB["explain_failed"] = _WEB["explain"]


def format_reference(entries) -> str:
    """The «Local reference» block: verified facts with their date and source."""
    if not entries:
        return ""
    lines = ["Local reference:"]
    for e in entries:
        title = e.title.split(" | ")[0]
        when = "verified %s" % e.retrieved if e.origin == "reference" else "retrieved %s" % e.retrieved
        lines.append("- %s (%s; %s): %s" % (title, when, e.url or e.origin, e.body.strip()))
    return "\n".join(lines)


def format_memories(memories) -> str:
    """What ZETA knows about the user (asked to remember, or stated by the
    user), the part that matches the question."""
    if not memories:
        return ""
    return "\n".join(["About the user (use only if relevant):"] + ["- " + m for m in memories])


def format_sources(sources, retrieved: str = "") -> str:
    """The «Sources» block: number, title, address and the useful excerpt."""
    if not sources:
        return ""
    day = retrieved or (sources[0].retrieved if getattr(sources[0], "retrieved", "") else "")
    lines = ["Sources (retrieved from the web on %s):" % day if day else "Sources (from the web):"]
    for i, s in enumerate(sources, 1):
        lines.append("[%d] %s - %s" % (i, s.title, s.url))
        if s.snippet:
            lines.append(s.snippet)
    return "\n".join(lines)


_LANGUAGES = {"it": "Italian", "en": "English"}


def system_prompt(base: str, *, always_language: str = "", user_name: str = "") -> str:
    """The system prompt: the persona plus the fixed rules. Identical for
    every request of a conversation (see the module notes).

    `base` is the persona (the default one or the user's own, from Settings
    › AI): the rules are added in any case, so a custom prompt cannot leave
    the model without them. `always_language`: English name of the language
    every reply must use (Settings › AI › Reply language set to the system
    language), else "". `user_name`: how the user wants to be called
    (memory.user_name), else "".
    """
    parts = [base.strip()]
    if user_name:
        # now and then, not in every reply: small models otherwise open
        # every answer with it
        parts.append("The user's name is %s: use it now and then." % user_name)
    parts.append(GUIDANCE)
    if always_language:
        parts.append("Always reply in %s, whatever language the user writes in." % always_language)
    return "\n\n".join(p for p in parts if p)


# A voice conversation (conversation.py): the answer is heard, not read.
SPOKEN = ("Voice conversation: answer as in a spoken chat, in one or two short sentences, "
          "with no lists, no Markdown and no emoji.")


def turn_note(*, web: str = "", sources=None, now: datetime | None = None,
              reply_language: str = "", always_language: str = "",
              reference=None, memories=None, spoken: bool | str = False,
              earlier_language: str = "") -> str:
    """What changes from one question to the next, as a short note.

    `web`: "" (not a time-sensitive question), "sources", "reference", "off",
    "failed". `reference`: store.Knowledge entries; `memories`: texts.
    `spoken`: the answer will be read aloud in a voice conversation; True,
    or the code of the language the person was heard in ("it"), which is
    then the reply language when the question's own is not clear.
    `earlier_language`: the language of the previous question, when known;
    if it differs from `reply_language` the rule says so (an English
    question after an Italian exchange was answered in Italian: the history
    outweighed a bare "Reply in English.", VM-F with granite4.2:3b).
    """
    # Every token here is read before the first word of the answer (about
    # 20 tokens a second on an Intel N100): the full clock and the rules only
    # for questions about current facts, the date alone for everything else.
    if web:
        parts = [now_line(now), _WEB.get(web, "")]
    else:
        parts = [short_date(now)]
    for block in (format_sources(sources or []), format_reference(reference or []),
                  format_memories(memories or [])):
        if block:
            parts.append(block)
    if spoken:
        parts.append(SPOKEN)
        if not reply_language and spoken in _LANGUAGES:
            reply_language = spoken
    # Long English instructions pull small models into English: when the
    # question's language is clear, say it last (observed with a 4B model).
    if not always_language and reply_language in _LANGUAGES:
        if earlier_language in _LANGUAGES and earlier_language != reply_language:
            parts.append(SWITCHED % (_LANGUAGES[reply_language], _LANGUAGES[earlier_language]))
        else:
            parts.append("Reply in %s." % _LANGUAGES[reply_language])
    return "\n".join(p for p in parts if p)


# the reply language after the user changed language (turn_note)
SWITCHED = "Reply in %s, the language of this message, not %s as before."


def short_date(now: datetime | None = None) -> str:
    """«Today: Saturday 17 October 2026.»"""
    now = now or datetime.now()
    return "Today: %s %d %s %d." % (_WEEKDAYS[now.weekday()], now.day, _MONTHS[now.month - 1], now.year)


# Some small models copy the note back at the end of their answer ("[Today:
# Saturday 24 October 2026.]", seen with Gemma 4 E2B and Qwen3.5 2B): it is
# ZETA's own text, so it is removed from the answer and never read aloud.
_NOTE_KINDS = (r"\[(?:Today:|Current local date|Reply in |Sources|Local reference|"
               r"The user asked you to remember|About the user)[^\]]*\]")
NOTE_ECHO = re.compile(r"\s*" + _NOTE_KINDS + r"\s*$")
# granite4.2:3b also puts the note FIRST ("[Today: Sunday 20 December 2026.]"
# and then the answer about leap years, VM-F 20 Dec): removed the same way
NOTE_LEAD = re.compile(r"^\s*" + _NOTE_KINDS + r"\s*")

# ANS 20 Dec: words of the rules copied into the answer ("This is
# school-book knowledge, confirmed by the source.", VM-F with granite4.2:3b).
# The rules no longer use that label (_WEB), and a copy from an older
# conversation or another model is removed: a whole sentence that is only
# the label, or the label as a clause of a longer sentence.
_LEAK_SENTENCE = re.compile(
    r"(?:^|(?<=[.!?\n]))[ \t]*(?:This|That|It) is (?:a |an )?(?:basic |well-known )?"
    r"school[- ]?book (?:knowledge|fact)[^.!?\n]*[.!?]?", re.IGNORECASE)
_LEAK_CLAUSE = re.compile(
    r"\s*(?:[,;]\s*(?:this|that|it|which) is (?:a |an )?|\()school[- ]?book (?:knowledge|fact)"
    r"(?:,? (?:as )?confirmed by the sources?)?\)?", re.IGNORECASE)


# VM-G 20 Dec: granite4.2:3b also talks about the rules in its own words
# (in Italian: "according to the instructions I must use only the listed
# sources", "to respect the directions, the answer is:"; in English: "No
# other sources are provided…") and once closed with a note in brackets
# about safety. The patterns are language data (assistant.json); a sentence
# is dropped only when it is about the rules, never the whole answer.
_SENTENCE = re.compile(r"[^.!?:\n]*(?:[.!?:]+(?=\s|$)|\n|$)")


@functools.lru_cache(maxsize=1)
def _rule_echo():
    from i18n_data import load
    d = load("assistant")
    return (re.compile(d["rule_echo_phrase"]), re.compile(d["rule_echo_duty"]),
            re.compile(d["rule_echo_sentence"]), re.compile(d["rule_echo_note"]))


def _strip_rule_talk(text: str) -> str:
    phrase, duty, alone, note = _rule_echo()
    text = note.sub("", text)
    kept = []
    for m in _SENTENCE.finditer(text):
        s = m.group(0)
        if (phrase.search(s) and duty.search(s)) or alone.search(s):
            continue
        kept.append(s)
    return "".join(kept)


def strip_instruction_echo(text: str) -> str:
    """The answer without words of ZETA's rules that the model repeated."""
    if not text:
        return text
    out = text
    if "school" in out.lower():
        out = _LEAK_CLAUSE.sub("", _LEAK_SENTENCE.sub("", out))
    out = _strip_rule_talk(out)
    out = re.sub(r"[ \t]+\n", "\n", out)
    out = re.sub(r"\n{3,}", "\n\n", out).strip()
    if out and out != text.strip() and out[0].islower():
        out = out[0].upper() + out[1:]     # the lead-in before it was dropped
    return out or text


_SENTENCE_END = re.compile(r"[.!?…:;)»\"](?=\s|$)|\n")


def end_at_sentence(text: str) -> str:
    """A reply stopped at the longest reply allowed (num_predict) ends in the
    middle of a word (an Italian reply cut after «or wh», seen 9 Dec):
    keep it up to its last full sentence or line. When that would drop more
    than half of it, the text stays and ends with «…»."""
    text = (text or "").rstrip()
    if not text:
        return text
    ends = [m.end() for m in _SENTENCE_END.finditer(text)]
    last = ends[-1] if ends else 0
    if last == len(text):
        return text
    if last >= len(text) * 0.5:
        return text[:last].rstrip()
    return text.rstrip(" ,;:-") + "…"


def strip_note_echo(text: str) -> str:
    """The answer without a copy of the note at its end or at its start."""
    prev = None
    while prev != text:
        prev, text = text, NOTE_LEAD.sub("", NOTE_ECHO.sub("", text))
    return text


class LeadNoteFilter:
    """The streamed answer without a copy of the note at its start: the
    pieces are held while the text so far could still be "[Today: …]",
    then given on without it (VM-F: the note stayed on screen while the
    answer streamed, until the final text replaced it). A citation "[1]"
    is let through as soon as its "]" arrives. Call flush() at the end."""

    HOLD = 400                     # a note longer than this is not held

    def __init__(self, emit):
        self._emit = emit
        self._held = ""
        self._open = True          # still at the start of the answer
        self._dropped = False      # a note was removed: no blank lines left before the text

    def __call__(self, piece: str) -> None:
        if not self._open:
            self._emit(piece)
            return
        self._held += piece or ""
        lead = self._held.lstrip()
        if not lead:
            return
        if not lead.startswith("["):
            self._release(self._held)
            return
        if "]" not in lead:
            if len(lead) > self.HOLD:
                self._release(self._held)
            return
        rest = NOTE_LEAD.sub("", self._held, count=1)
        if rest != self._held:     # a note: dropped, and the next one too
            self._held, self._dropped = rest, True
            self(piece="")
            return
        self._release(self._held)

    def _release(self, text: str) -> None:
        self._open = False
        self._held = ""
        if self._dropped:
            text = text.lstrip()
        if text:
            self._emit(text)

    def flush(self) -> None:
        if self._open and self._held:
            text = NOTE_LEAD.sub("", self._held)
            if text != self._held:
                self._dropped = True
            self._release(text if text.strip() else "")


def with_note(text: str, note: str) -> str:
    """The user's message as sent to the model: the text, then the note."""
    return "%s\n\n[%s]" % (text, note) if note else text
