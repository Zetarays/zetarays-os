# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA capabilities: reminders, timers, alarms, notes and the day's agenda.

  add_reminder(text, when)      "remind me at 5 to call Marco"
  add_timer(duration, label?)   "a ten minute timer"
  add_alarm(when, label?)       "wake me up at 7"
  list_reminders(day?, kind?)   "what do I have tomorrow?"
  cancel_reminder(which?, kind?, all?)   "cancel the reminder about Marco"
  snooze_reminder(when?)        "remind me again in 10 minutes"
  add_note(text)                "note that the gate code is 4521"
  list_notes(query?)            "what did I note about the gate?"
  delete_note(which)            asks for confirmation

The store and the systemd timers are in intelligence/reminders.py, the
understanding of times in intelligence/timeparse.py. understand() below
holds the local rules for the common phrasings (the patterns are language
data: i18n-data/reminders.json), so nothing waits for the model; it is
called first by agent/understanding.py, on the sentence as the user wrote
it, because the text of a reminder or of a note is free: it must never be
split at an "and" or rewritten.

Repeats: every day, Monday to Friday, every Monday, the 5th of every month
and, since 5.1, every year on a date ("every year on May 5 at 9": the
family birthdays of cap_memory.py use it; timeparse.next_occurrence).

A time that is missing, ambiguous or already past is asked back. The
request is kept for three minutes (state "pending" in the store): when the
next sentence is only the missing piece ("at 10", "in the afternoon", "20
minutes"), it completes the request instead of starting a new one.
"""
from __future__ import annotations

import os
import re
from datetime import datetime

from i18n import ntr, tr
from i18n_data import load

from .. import reminders as R
from .. import timeparse as T
from .capabilities import REGISTRY, Outcome, capabilities

_W = load("reminders")

NOW = datetime.now               # the tests put a fixed clock here
PENDING_SECONDS = 180            # how long a question waits for its answer
LISTED = 20                      # lines of a list
MAX_TIMER = 30 * 86400

_PREAMBLE = re.compile(_W["preamble"])
_TRAILING = re.compile(_W["trailing"])
_LATER = re.compile(_W["later"])
_LEAD_TEXT = re.compile(_W["lead_text"], re.I)
_LEAD_NOTE = re.compile(_W["lead_note"], re.I)
_LEAD_WHICH = re.compile(_W["lead_which"], re.I)
_LEAD_LABEL = re.compile(_W["lead_label"], re.I)
# «a timer for 5 minutes and play some music»: what follows is another step
# of the request, not the timer's label (understanding.py splits the steps)
_NEXT_STEP = re.compile(load("understanding")["compound"])
_LEAD_DURATION = re.compile(_W["lead_duration"], re.I)
_QUESTION = re.compile(_W["question_lead"])
_EXPLICIT = re.compile(_W["lead_explicit"])
_POLITE = re.compile(_W["polite"])
_RULES = {key: [re.compile(p) for p in _W[key]] for key in (
    "snooze", "snooze_weak", "cancel", "delete_note", "list", "list_weak", "list_notes",
    "add_timer", "add_timer_suffix", "add_alarm", "add_reminder", "add_note")}
_KINDS = _W["kinds"]
_STOP = set(_W["stopwords"])
_FILE_NAME = re.compile(r"\.\w{2,5}$")


def _store() -> R.Store:
    return R.Store()


def _stamp(now: datetime) -> int:
    return int(now.timestamp())


def _clean(text: str, lead=None) -> str:
    text = " ".join((text or "").split()).strip(" ,;:-")
    if lead is not None:
        text = lead.sub("", text, count=1).strip(" ,;:-")
    return text.strip("«»\"“” ")


def _words(text: str) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9]+", T.normalize(text)[0]) if w not in _STOP]


# ================================================================ the question asked back
def _wait_for(store, capability: str, args: dict, need: str, now: datetime) -> None:
    store.set_state("pending", {"capability": capability, "need": need, "at": _stamp(now),
                                "args": {k: v for k, v in args.items() if v}})


def _pending(now: datetime):
    if not os.path.exists(R.DB):
        return None, None
    store = _store()
    p = store.state("pending")
    if not isinstance(p, dict) or _stamp(now) - int(p.get("at", 0)) > PENDING_SECONDS:
        return None, store
    return p, store


# ================================================================ local understanding
def _time_first(rx, core: str, orig, now: datetime):
    """(the match of `rx` after a leading time, those time words) for "in 20
    minutes remind me to…"; (None, "") when the words before the first match
    are not only a time."""
    for pos in [i + 1 for i, ch in enumerate(core) if ch == " "]:
        m = rx.match(core, pos)
        if m:
            head = orig(0, pos).strip(" ,;:")
            r = T.parse(head, now)
            if r.matched and not r.rest.strip(" ,;:"):
                return m, head
            break
    return None, ""


def understand(text: str, now: datetime | None = None):
    """[(capability, arguments)] when the sentence is about reminders,
    timers, alarms or notes; None otherwise (and whenever anything goes
    wrong: this must never get in the way of the other commands)."""
    try:
        found = _understand(text or "", now or NOW())
    except Exception:  # noqa: BLE001 - never in the way of the other commands
        return None
    return [found] if found else None


def _understand(text: str, now: datetime):
    norm, index = T.normalize(text)
    start = 0
    m = _PREAMBLE.match(norm)
    if m:
        start = m.end()
    m = _TRAILING.search(norm, start)
    end = m.start() if m else len(norm)
    start += len(norm[start:end]) - len(norm[start:end].lstrip())
    core = norm[start:end].rstrip()
    if not core:
        return None

    def orig(a: int, b: int | None = None) -> str:
        """The piece core[a:b] as the user wrote it."""
        b = len(core) if b is None else b
        if a is None or a < 0 or a >= b:
            return ""
        return text[index[start + a]:index[start + b - 1] + 1].strip()

    def group(m, name: str) -> str:
        if name not in m.re.groupindex or m.group(name) is None:
            return ""
        return orig(m.start(name), m.end(name))

    # --- "remind me again in 10 minutes" ------------------------------------
    for rx in _RULES["snooze"]:
        m = rx.fullmatch(core)
        if m:
            when = group(m, "when")
            if not when or _LATER.match(T.normalize(when)[0]):
                return "snooze_reminder", {"when": ""}
            r = T.parse(when, now, lenient=True)
            seconds, left, _t = T.duration(when)
            if (r.matched and not r.rest.strip()) or (seconds and not left.strip()):
                return "snooze_reminder", {"when": when}
            # "postpone the update": something else is being postponed
    for rx in _RULES["snooze_weak"]:
        m = rx.fullmatch(core)
        if m and os.path.exists(R.DB) and _store().last_fired(_stamp(now), 900):
            return "snooze_reminder", {"when": group(m, "when")}

    # --- "cancel the reminder about Marco", "stop the timer" ----------------
    for rx in _RULES["cancel"]:
        m = rx.fullmatch(core)
        if m:
            which = group(m, "which")
            if _FILE_NAME.search(which):
                return None                       # a file called so: not ours
            for _ in range(3):
                which = _LEAD_WHICH.sub("", which, count=1).strip()
            return "cancel_reminder", {"which": which, "kind": _KINDS.get(m.group("key"), ""),
                                       "all": "yes" if m.group("all") else ""}
    for rx in _RULES["delete_note"]:
        m = rx.fullmatch(core)
        if m:
            which = group(m, "last") or group(m, "which")
            if _FILE_NAME.search(which):
                return None
            if not group(m, "last"):
                for _ in range(3):
                    which = _LEAD_WHICH.sub("", which, count=1).strip()
            return "delete_note", {"which": which}

    # --- "what do I have tomorrow?", "how long is left on the timer?" -------
    for name in ("list", "list_weak"):
        for rx in _RULES[name]:
            m = rx.fullmatch(core)
            if not m:
                continue
            key = m.group("key") if "key" in rx.groupindex else ""
            verb = "verb" in rx.groupindex and m.group("verb")
            day = group(m, "day").rstrip(" ?")
            if day:
                r = T.parse(day, now)
                if r.day is None or r.rest.strip(" ?") or r.timed:
                    continue                      # "reminder tomorrow at 9 dentist": a new one
            elif name == "list_weak":
                continue
            if key in _W["new_words"] and (m.group(0) == key or (day and not verb)):
                continue                          # the bare word, or the word and a day: a new one
            return "list_reminders", {"day": day, "kind": _KINDS.get(key, "")}
    for rx in _RULES["list_notes"]:
        m = rx.fullmatch(core)
        if m:
            query = group(m, "q").rstrip(" ?")
            if query.startswith("."):
                return None                       # a file with that name: not ours
            return "list_notes", {"query": query}

    # --- "a ten minute timer", "timer for 10 minutes for the pasta" ---------
    for rx in _RULES["add_timer"]:
        m = rx.match(core)
        if m:
            payload = _clean(orig(m.end()), _LEAD_DURATION)
            seconds, rest, taken = T.duration(payload)
            if seconds and _NEXT_STEP.match(rest.lower()):
                return None
            if seconds:
                return "add_timer", {"duration": taken, "label": _clean(rest, _LEAD_LABEL)}
            return "add_timer", {"duration": "", "label": _clean(payload, _LEAD_LABEL)}
    for rx in _RULES["add_timer_suffix"]:
        m = rx.fullmatch(core)
        if m:
            seconds, rest, taken = T.duration(group(m, "rest"))
            if seconds and not rest:
                return "add_timer", {"duration": taken}

    # --- "wake me up at 7" --------------------------------------------------
    for rx in _RULES["add_alarm"]:
        m = rx.match(core)
        if m:
            payload = _clean(orig(m.end()))
            r = T.parse(payload, now, prefer_morning=True)
            if r.matched and _NEXT_STEP.match(r.rest.lower()):
                return None
            if r.matched:
                label = _clean(r.rest, _LEAD_LABEL)
                return "add_alarm", {"when": r.matched, "label": _clean(label, _LEAD_LABEL)}
            if payload and "verb" in rx.groupindex and not m.group("verb"):
                return None                       # the bare word and no time: about something else
            # "set an alarm for 7 for the gym": a time that is only clear as
            # a whole answer, followed by what the alarm is for
            words = payload.split()
            for n in range(min(len(words) - 1, 5), 0, -1):
                head = " ".join(words[:n])
                r = T.parse(head, now, lenient=True, prefer_morning=True)
                if r.matched and not r.rest.strip():
                    label = " ".join(words[n:])
                    if _NEXT_STEP.match(label.lower()):
                        return None
                    return "add_alarm", {"when": head, "label": _clean(label, _LEAD_LABEL)}
            return "add_alarm", {"when": payload}

    # --- "remind me at 5 to call Marco" -------------------------------------
    # A question is never a reminder ("remind me how the terminal opens"):
    # that is a request to recall something, answered by the conversation.
    # Without a time the sentence must have the explicit form: "remind me
    # to…", or the noun ("a reminder…").
    asks = norm.rstrip().endswith("?")
    for rx in _RULES["add_reminder"]:
        m, head = rx.match(core), ""
        if not m:
            m, head = _time_first(rx, core, orig, now)    # "in 20 minutes remind me to…"
        if m:
            at = m.end() + len(core[m.end():]) - len(core[m.end():].lstrip(" ,:"))
            polite = _POLITE.match(core, at)
            if polite:
                at = polite.end()
            if _QUESTION.match(core, at):
                return None
            noun = "noun" in rx.groupindex
            explicit = not noun and bool(_EXPLICIT.match(core, at))
            if asks and (noun or at >= len(core)):
                return None                       # "is the reminder still there?"
            r = T.parse((head + " " + _clean(orig(at))).strip(), now)
            if r.matched:
                if asks and not explicit and r.problem == T.PAST:
                    return None                   # "…of yesterday?": about the past
            elif at < len(core) and not (explicit or noun):
                return None
            return "add_reminder", {"text": _clean(r.rest, _LEAD_TEXT), "when": r.matched}

    # --- "note that the gate code is 4521" ----------------------------------
    for rx in _RULES["add_note"]:
        m = rx.match(core)
        if m:
            return "add_note", {"text": _clean(_LEAD_NOTE.sub("", orig(m.end()), count=1))}

    # --- the answer to a question asked back --------------------------------
    pending, _s = _pending(now)
    if pending:
        said = orig(0)
        args = dict(pending.get("args") or {})
        if pending["need"] == "when":
            r = T.parse(said, now, lenient=True)
            if r.matched and not r.rest.strip(" ?.!"):
                args.update(when=said, earlier=args.get("when", ""))
                return pending["capability"], args
        elif pending["need"] == "duration":
            seconds, rest, taken = T.duration(said)
            if seconds and not rest.strip(" ?.!"):
                args["duration"] = taken
                return "add_timer", args
        elif pending["need"] == "text" and _LEAD_TEXT.match(said):
            args["text"] = _clean(said, _LEAD_TEXT)
            return pending["capability"], args
    return None


# ================================================================ reminders and alarms
def _not_armed(when: str, error: str) -> str:
    return tr("I saved it ({when}), but I couldn't start the timer that makes it fire: {error}. "
              "It will be started at the next login.").format(when=when, error=error or tr("error"))


def _arm(store, item, now: datetime):
    """Create the timer and check that it is really there: (ok, why not)."""
    ok, error = R.arm(item, _stamp(now))
    if ok and not R.is_armed(item):
        ok, error = False, tr("the timer did not start")
    return ok, error


def _schedule(capability: str, kind: str, args: dict) -> Outcome:
    now = NOW().replace(microsecond=0)
    store = _store()
    text = _clean(str(args.get("text") or args.get("label") or ""))
    when = str(args.get("when") or "").strip()
    earlier = str(args.get("earlier") or "").strip()
    morning = kind == "alarm"
    if when or earlier:
        r = T.parse(when, now, lenient=True, prefer_morning=morning, earlier=earlier)
    else:
        r = T.parse(text, now, prefer_morning=morning)       # the model may leave the time in the text
        if r.matched:
            text = _clean(r.rest, _LEAD_TEXT)
    said = (earlier + " " + when).strip()
    if r.problem == T.NONE:
        if kind == "reminder" and not text:
            return Outcome(False, tr("What should I remind you of, and when? For example: "
                                     "“remind me at 5 to call Marco”."))
        _wait_for(store, capability, {"text": text, "when": earlier}, "when", now)
        if said:
            return Outcome(False, tr("I didn't understand when. Tell me a time, for example: "
                                     "“tomorrow at 9” or “in 20 minutes”."))
        return Outcome(False, tr("When? For example: “tomorrow at 9” or “in 20 minutes”."))
    if r.problem:
        _wait_for(store, capability, {"text": text, "when": said}, "when", now)
        return Outcome(False, r.question)
    if kind == "reminder" and not text:
        _wait_for(store, capability, {"when": said}, "text", now)
        return Outcome(False, tr("What should I remind you of {when}? Start with “to”, for example: "
                                 "“to call Marco”.").format(when=r.spoken))
    if len(store.pending()) >= R.MAX_PENDING:
        return Outcome(False, tr("Too many reminders are already waiting: cancel some first."))
    item = store.add(text, _stamp(r.when), kind, r.repeat, now=_stamp(now))
    store.set_state("pending", None)
    ok, error = _arm(store, item, now)
    if not ok:
        return Outcome(False, _not_armed(r.spoken, error), {"id": item.id})
    if kind == "alarm":
        message = (tr("Alarm set: {when}, {text}.").format(when=r.spoken, text=text) if text
                   else tr("Alarm set: {when}.").format(when=r.spoken))
        log = tr("Alarm set: {when}.").format(when=r.spoken)
    else:
        message = tr("Ok: {when}, {text}").format(when=r.spoken, text=text)
        log = tr("Reminder set: {when}.").format(when=r.spoken)
    return Outcome(True, message, {"id": item.id, "due": item.due, "log": log})


@capabilities("add_reminder", "Sets a reminder: at the given time a notification appears and ZETA says it.",
              {"text": "what to be reminded of",
               "when": "when, in the user's words (tomorrow at 5 pm, in 20 minutes, every Monday at 9, "
                       "every year on May 5 at 9)"})
def add_reminder(args):
    return _schedule("add_reminder", "reminder", args)


@capabilities("add_alarm", "Sets an alarm clock that rings at the given time.",
              {"when": "when, in the user's words (at 7, tomorrow at 6:30, every day at 7)",
               "label": "what it is for (optional)"})
def add_alarm(args):
    return _schedule("add_alarm", "alarm", args)


@capabilities("add_timer", "Starts a countdown timer that rings when the time is up.",
              {"duration": "how long, in the user's words (10 minutes, an hour and a half)",
               "label": "what it is for (optional)"})
def add_timer(args):
    now = NOW().replace(microsecond=0)
    store = _store()
    text = _clean(str(args.get("label") or ""))
    seconds, rest, _taken = T.duration(str(args.get("duration") or ""))
    if seconds and rest and not text:
        text = _clean(rest, _LEAD_LABEL)
    if not seconds and text:
        seconds, rest, _taken = T.duration(text)          # the model may put it all in the label
        if seconds:
            text = _clean(rest, _LEAD_LABEL)
    if not seconds:
        _wait_for(store, "add_timer", {"label": text}, "duration", now)
        return Outcome(False, tr("For how long? For example: “10 minutes”."))
    if seconds > MAX_TIMER:
        return Outcome(False, tr("A timer lasts 30 days at most. For a later day, ask me for a reminder."))
    item = store.add(text, _stamp(now) + seconds, "timer", now=_stamp(now))
    store.set_state("pending", None)
    length, ends = T.describe_duration(seconds), T.describe(item.when, now)
    ok, error = _arm(store, item, now)
    if not ok:
        return Outcome(False, _not_armed(ends, error), {"id": item.id})
    if text:
        return Outcome(True, tr("Timer for {label} started: {duration}. It ends {when}.").format(
            label=text, duration=length, when=ends), {"id": item.id, "due": item.due, "log": tr(
                "Timer started: {duration}. It ends {when}.").format(duration=length, when=ends)})
    return Outcome(True, tr("Timer started: {duration}. It ends {when}.").format(duration=length, when=ends),
                   {"id": item.id, "due": item.due})


# ================================================================ the agenda
def _bullets(lines: list[str]) -> str:
    out = ["• " + ln for ln in lines[:LISTED]]
    if len(lines) > LISTED:
        more = len(lines) - LISTED
        out.append(ntr("…and {n} more.", "…and {n} more.", more).format(n=more))
    return "\n".join(out)


def _nothing(kind: str) -> str:
    if kind == "timer":
        return tr("No timer is running.")
    if kind == "alarm":
        return tr("No alarm is set.")
    if kind == "reminder":
        return tr("No reminder is waiting.")
    return tr("You have no reminders, timers or alarms waiting.")


@capabilities("list_reminders", "Lists the reminders, timers and alarms that are waiting, or the agenda of a day.",
              {"day": "the day, in the user's words (today, tomorrow, Monday; optional)",
               "kind": "reminder, timer or alarm (optional)"}, risk="read")
def list_reminders(args):
    now = NOW().replace(microsecond=0)
    kind = args.get("kind") if args.get("kind") in R.KINDS else ""
    items = _store().pending(kind or None)
    day_words = str(args.get("day") or "").strip()
    if day_words:
        r = T.parse(day_words, now, lenient=True)
        if r.day is None:
            return Outcome(False, tr("I didn't understand which day. Say, for example: "
                                     "“what do I have tomorrow?”."))
        day_name = T.describe_day(r.day, now)
        # in time order: a repeating item is listed at its time of day
        chosen = sorted((i for i in items if R.occurs_on(i, r.day)),
                        key=lambda i: (i.when.hour, i.when.minute, i.id))
        if not chosen:
            return Outcome(True, tr("You have nothing planned for {day}.").format(day=day_name), {"items": []})
        n = len(chosen)
        return Outcome(True, ntr("You have {n} thing planned for {day}:", "You have {n} things planned for {day}:",
                                 n).format(n=n, day=day_name) + "\n" +
                       _bullets([R.line(i, _stamp(now), day_known=True) for i in chosen]),
                       {"items": [i.id for i in chosen]})
    if not items:
        return Outcome(True, _nothing(kind), {"items": []})
    lines = [R.line(i, _stamp(now)) for i in items]
    if len(items) == 1:
        return Outcome(True, lines[0][:1].upper() + lines[0][1:] + ".", {"items": [items[0].id]})
    n = len(items)
    return Outcome(True, ntr("{n} thing is waiting:", "{n} things are waiting:", n).format(n=n) + "\n" +
                   _bullets(lines), {"items": [i.id for i in items]})


def _match(items: list, which: str, now: datetime) -> list:
    """The items the words point to: a number, some words of the text, or a time."""
    which = which.strip()
    if which.lstrip("#").isdigit():
        by_id = [i for i in items if i.id == int(which.lstrip("#"))]
        if by_id:
            return by_id
    words = _words(which)
    if words:
        def has(item):
            mine = _words(item.text) + _words(R.kind_name(item.kind))
            return all(any(m.startswith(w) for m in mine) for w in words)
        by_text = [i for i in items if has(i)]
        if by_text:
            return by_text
    r = T.parse(which, now, lenient=True)
    if not r.matched or (r.hm is None and r.named_day is None):
        return []
    out = []
    for i in items:
        if r.named_day is not None and not R.occurs_on(i, r.named_day):
            continue
        if r.hm is not None and r.timed:
            hour, minute = r.hm
            same = i.when.hour == hour % 24 if r.certain else i.when.hour % 12 == hour % 12
            if not (same and i.when.minute == minute):
                continue
        out.append(i)
    return out


@capabilities("cancel_reminder", "Cancels a reminder, a timer or an alarm (or stops the one that is ringing).",
              {"which": "words of the reminder to cancel, or its time (optional)",
               "kind": "reminder, timer or alarm (optional)",
               "all": "yes to cancel all of them (optional)"})
def cancel_reminder(args):
    now = NOW().replace(microsecond=0)
    store = _store()
    kind = args.get("kind") if args.get("kind") in R.KINDS else ""
    which = _clean(str(args.get("which") or ""))
    every = str(args.get("all") or "").strip().lower() in _W["yes_words"]
    if T.normalize(which)[0] in _W["all_words"]:
        every, which = True, ""
    items = store.pending(kind or None)
    if which:
        matches = _match(items, which, now) or (_match(store.pending(), which, now) if kind else [])
    else:
        matches = items
    # the one that is ringing right now is stopped too ("stop the alarm")
    ringing = [i.id for i in store.recently_fired(_stamp(now), R.RING_SECONDS + 15)
               if i.kind in R.SOUNDS and (not kind or i.kind == kind)]
    if not matches:
        if ringing and not which:
            R.stop_ringing(store, ringing, _stamp(now))
            return Outcome(True, tr("Stopped."))
        if which:
            return Outcome(False, tr("I can't find a reminder, a timer or an alarm like “{which}”.").format(
                which=which))
        return Outcome(True, _nothing(kind), {"already": True})
    if len(matches) > 1 and not every:
        return Outcome(False, tr("Which one? These are waiting:") + "\n" +
                       _bullets([R.line(i, _stamp(now)) for i in matches]) + "\n" +
                       tr("Tell me some of its words or its time, or say “all”."))
    lines = [R.line(i, _stamp(now)) for i in matches]
    for item in matches:
        R.disarm(item.id)
        store.update(item.id, done=R.CANCELED)
    if ringing:
        R.stop_ringing(store, ringing, _stamp(now))
    # verification: none of them is waiting any more
    left = {i.id for i in store.pending()} & {i.id for i in matches}
    if left:
        return Outcome(False, tr("I couldn't cancel it."))
    n = len(matches)
    log = ntr("Canceled {n} item.", "Canceled {n} items.", n).format(n=n)
    if n == 1:
        return Outcome(True, tr("Canceled: {what}.").format(what=lines[0]), {"items": [matches[0].id], "log": log})
    return Outcome(True, ntr("Canceled {n} item:", "Canceled {n} items:", n).format(n=n) + "\n" + _bullets(lines),
                   {"items": [i.id for i in matches], "log": log})


@capabilities("snooze_reminder", "Brings back the reminder, timer or alarm that has just fired, later "
                                 "(in 10 minutes unless a time is given).",
              {"when": "when, in the user's words (in 10 minutes, at 6; optional)"})
def snooze_reminder(args):
    now = NOW().replace(microsecond=0)
    store = _store()
    item = store.last_fired(_stamp(now))
    if item is None:
        return Outcome(False, tr("No reminder has fired in the last hour: there's nothing to postpone."))
    when = str(args.get("when") or "").strip()
    if when:
        r = T.parse(when, now, lenient=True)
        if r.problem:
            return Outcome(False, r.question or tr("I didn't understand when. Tell me a time, for example: "
                                                   "“tomorrow at 9” or “in 20 minutes”."))
        due, spoken = _stamp(r.when), r.spoken
    else:
        due = _stamp(now) + R.SNOOZE_SECONDS
        spoken = tr("in {duration}, at {time}").format(
            duration=T.describe_duration(R.SNOOZE_SECONDS), time=T.clock(datetime.fromtimestamp(due)))
    R.stop_ringing(store, [item.id])
    again, ok, error = R.snooze(store, item, due, _stamp(now))
    if ok and not R.is_armed(again):
        ok, error = False, tr("the timer did not start")
    if not ok:
        return Outcome(False, _not_armed(spoken, error), {"id": again.id})
    return Outcome(True, tr("Ok, again {when}: {what}").format(when=spoken, what=R.label(again)),
                   {"id": again.id, "due": again.due, "log": tr("Postponed: {when}.").format(when=spoken)})


# ================================================================ notes
def _match_notes(notes: list, words_said: str) -> list:
    words = _words(words_said)
    if not words:
        return []

    def has(note):
        mine = _words(note.text)
        return all(any(m.startswith(w) for m in mine) for w in words)
    return [n for n in notes if has(n)]


@capabilities("add_note", "Writes down a note (a fact to keep: a code, an address, an idea).",
              {"text": "the note"})
def add_note(args):
    store = _store()
    text = _clean(str(args.get("text") or ""))
    if not text:
        return Outcome(False, tr("What should I note? For example: “note that the gate code is 4521”."))
    same = T.normalize(text)[0]
    for n in store.notes():
        if T.normalize(n.text)[0] == same:
            return Outcome(True, tr("I already have this note: {text}").format(text=n.text),
                           {"id": n.id, "log": tr("Note saved.")})
    note = store.add_note(text)
    if store.note(note.id) is None:
        return Outcome(False, tr("I couldn't save the note."))
    R.export_notes(store)
    return Outcome(True, tr("Noted: {text}").format(text=note.text), {"id": note.id, "log": tr("Note saved.")})


@capabilities("list_notes", "Shows the notes, or searches them for some words.",
              {"query": "words to search for (optional)"}, risk="read")
def list_notes(args):
    notes = _store().notes()
    query = _clean(str(args.get("query") or ""))
    if not notes:
        return Outcome(True, tr("You have no notes yet. Say, for example: “note that the gate code is 4521”."),
                       {"notes": []})
    if query:
        found = _match_notes(notes, query)
        if not found:
            return Outcome(True, tr("I found no note about “{query}”.").format(query=query), {"notes": []})
        n = len(found)
        return Outcome(True, ntr("I found {n} note:", "I found {n} notes:", n).format(n=n) + "\n" +
                       _bullets([x.text for x in found]), {"notes": [x.id for x in found]})
    n = len(notes)
    return Outcome(True, ntr("You have {n} note:", "You have {n} notes:", n).format(n=n) + "\n" +
                   _bullets([x.text for x in notes]), {"notes": [x.id for x in notes]})


def _check_delete_note(args):
    """The note to delete: exactly one. None when found (its id is put in
    the arguments), otherwise the answer to give."""
    notes = _store().notes()
    which = _clean(str(args.get("which") or ""))
    if not notes:
        return Outcome(False, tr("You have no notes."))
    words = _words(which)
    if which.lstrip("#").isdigit() and any(n.id == int(which.lstrip("#")) for n in notes):
        found = [n for n in notes if n.id == int(which.lstrip("#"))]
    elif words and any(w in _W["last_words"] for w in words) and \
            all(w in _W["last_words"] or w in _W["note_words"] or len(w) == 1 for w in words):
        found = notes[:1]                         # "the last note"
    elif not words:
        return Outcome(False, tr("Which note? Tell me some of its words."))
    else:
        found = _match_notes(notes, which)
    if not found:
        return Outcome(False, tr("I found no note about “{query}”.").format(query=which))
    if len(found) > 1:
        return Outcome(False, tr("Which note? I found these:") + "\n" + _bullets([n.text for n in found]) +
                       "\n" + tr("Tell me more of its words."))
    args["_id"], args["_text"] = found[0].id, found[0].text
    return None


@capabilities("delete_note", "Deletes a note for good.", {"which": "words of the note to delete"},
              risk="confirm", check=_check_delete_note,
              preview=lambda a: tr("Delete the note “{text}”").format(text=a.get("_text") or a.get("which", "")))
def delete_note(args):
    if "_id" not in args:
        err = _check_delete_note(args)
        if err:
            return err
    store = _store()
    store.delete_note(args["_id"])
    if store.note(args["_id"]) is not None:
        return Outcome(False, tr("I couldn't delete the note."))
    R.export_notes(store)
    from . import agent
    agent.forget_text(args["_text"])              # «for good»: not even quoted in ZETA's own logs
    return Outcome(True, tr("Note deleted: {text}").format(text=args["_text"]), {"log": tr("Note deleted.")})


# The user's own words (notes, reminders): actions.log and the journal keep
# only the argument names and the content-free "log" line, never the text.
for _name in ("add_reminder", "add_alarm", "add_timer", "list_reminders", "cancel_reminder",
              "snooze_reminder", "add_note", "list_notes", "delete_note"):
    REGISTRY[_name].private = True
