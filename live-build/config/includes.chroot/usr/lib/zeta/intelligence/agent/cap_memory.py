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

from i18n import ntr, tr
from i18n_data import load

from .. import memory as M
from .. import store
from .capabilities import Outcome, capabilities

_D = load("memory")
_COMMANDS = {kind: [re.compile(p, re.I) for p in patterns] for kind, patterns in _D["commands"].items()}
_NAME_WORDS = re.compile(_D["name_words"])
# "remind me that what…" is a question, not a reminder: the same words as
# the reminders' own rule (i18n-data/reminders.json)
_QUESTION = re.compile(load("reminders")["question_lead"], re.I)

LISTED = 10                   # facts said in the answer to "what do you know about me?"
RECENT = 30 * 60              # "don't remember it" deletes the last fact if saved this recently

# the order matters: "forget it" before "forget <something>", "remember to"
# before "remember"
_ORDER = ("list", "forget_all", "forget_last", "forget", "ask_name", "name", "remind_to", "remember",
          "remind_that")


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
    return None


def run(text: str, confirm=None) -> str | None:
    """Answer a sentence about the memory, or None when it is not one."""
    actions = understand(text)
    if not actions:
        return None
    name, args = actions[0]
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


# the actions run() answers directly (see the module notes)
_CAPS = {"remember_fact": remember_fact, "list_memories": list_memories,
         "forget_memory": forget_memory, "set_user_name": set_user_name, "user_name": user_name}
