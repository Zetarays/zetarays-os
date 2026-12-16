# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA learns from corrections (5.1).

ZETA did the wrong thing and the user says so right away: "no, I meant the
Work folder". ZETA does the right thing
(apply_correction) and, once it really worked, keeps the pair

    the request said just before (normalized)  ->  (capability, arguments)

in the `corrections` table of the memory store (store.py). The next time
the very same words are said, understanding.understanding() asks lookup()
first and the learned action runs at once, with no rule and no model.
Only an exact normalized match counts: never a guess, never a similar
sentence.

  apply_correction(capability, arguments, request)   runs the corrected
        action; when it worked, learns it and says so
  forget_correction()       "forget this correction": the newest one (cap_memory.py
                            hands it over: the sentence starts like a
                            memory command)

Never learned: actions that ask for a confirmation, the private ones
(reminders, notes, mail: the user's own words), the memory's own and Undo.
Nothing is read or written while memory is paused (guest mode) or off;
learning also follows the switch "Remember by herself". "Forget everything"
empties the table (store.clear). Settings › AI › What I know about you
lists the corrections (ui/memory_page.py).

Words: i18n-data/followup.json ("correction", "correction_kinds"). The
last request heard and the last correction are kept in memory only.
"""
from __future__ import annotations

import re
import threading
import time

from i18n import tr
from i18n_data import load

from .. import memory as M
from .. import store
from . import state as S
from .capabilities import REGISTRY, Outcome, capabilities

_W = load("followup")
_KINDS = [dict(k, rx=re.compile(k["re"])) for k in _W.get("correction_kinds", ())]

WITHIN = 180.0            # seconds: a correction is about a command this recent
HEARD_GAP = 90.0          # the command ran at most this long after its request was heard
# actions a correction may switch to a folder, a file or an app
OPEN_LIKE = ("open_application", "focus_application", "open_folder", "open_file", "search_files",
             "find_in_files", "open_found", "open_latest_download", "open_url")
# the argument that names the thing, per action (as followup.ALSO, plus files)
KEYS = {"open_file": "item", "search_files": "text", "find_in_files": "text"}
NEVER = ("apply_correction", "forget_correction", "undo_last", "undo_step")

_heard = {"text": "", "at": 0.0}
_local = threading.local()        # .busy: inside our own call to understanding()


# ================================================================ the words
def normalize(text: str) -> str:
    """Lowercase, no accents, no punctuation, single spaces: the key of a
    learned request ("Open taxes!" and "open taxes" are the same)."""
    t = S.norm((text or "").replace("’", "'"))
    t = re.sub(r"[^\w\s']+", " ", t)
    return " ".join(t.split()).strip(" '")


def _can_read() -> bool:
    mem = M.Memory()
    return mem.enabled and mem.long_term and not M.paused()


def _can_learn() -> bool:
    return _can_read() and M.Memory().auto


def learnable(name: str) -> bool:
    """An action a correction may teach: never one that asks first, nor one
    that carries the user's own words."""
    cap = REGISTRY.get(name)
    if cap is None or name in NEVER or cap.risk == "confirm" or getattr(cap, "private", False):
        return False
    module = (getattr(cap.execute, "__module__", "") or "").rsplit(".", 1)[-1]
    return module not in ("cap_memory", "cap_learn", "cap_undo", "cap_privacy")


def _clean_args(args) -> dict:
    return {k: v for k, v in dict(args or {}).items()
            if not str(k).startswith("_") and v not in (None, "")}


def describe(name: str, args: dict) -> str:
    """The action in a few words, for the list of corrections."""
    args = args or {}
    thing = next((str(args[k]) for k in ("folder", "item", "app", "text", "query", "url", "place")
                  if args.get(k)), "")
    if name == "open_folder":
        return tr("open the folder {name}").format(name=thing)
    if name == "open_file":
        return tr("open the file {name}").format(name=thing)
    if name in ("open_application", "focus_application"):
        return tr("open {name}").format(name=thing)
    if name in ("search_files", "find_in_files"):
        return tr("search for {name}").format(name=thing)
    words = name.replace("_", " ")
    return "%s: %s" % (words, thing) if thing else words


# ================================================================ the turn
def understand(text: str):
    """Called first by understanding.understanding(): a correction of the
    command just run, or a request learned from one. [(capability,
    arguments)] or None (and whenever anything goes wrong)."""
    if getattr(_local, "busy", False):
        return None
    try:
        return _understand(text or "")
    except Exception:  # noqa: BLE001 - learning must never stand in the way of a command
        return None


def _understand(text: str):
    said = " ".join(text.split())
    if not said:
        return None
    from . import followup
    thing = followup.correction(said)
    if thing:
        return correct(thing)
    _heard.update(text=said, at=time.time())
    return lookup(said)


def lookup(text: str):
    """The action learned for these exact words, or None."""
    if not _can_read():
        return None
    found = store.find_correction(normalize(text))
    if found is None:
        return None
    name, args = found
    if not learnable(name):            # learned before a rule changed: not any more
        return None
    return [(name, args)]


def _previous():
    """(the last command as [(capability, arguments)], when it ran), with
    a corrected one in place of its wrapper."""
    from . import agent
    from .followup import unwrap
    last = unwrap(agent.previous(WITHIN))
    at = float((getattr(agent, "_previous", None) or {}).get("at") or 0.0)
    failed, failed_at = agent.tried(WITHIN)
    if failed and failed_at > at:
        return failed, failed_at       # the newest command failed: that is the one corrected
    return last, at


def _without_lookup(text: str):
    from . import understanding as U
    _local.busy = True
    try:
        return U.understanding(text)
    finally:
        _local.busy = False


def resolve(thing: str, last) -> list | None:
    """What «I meant <thing>» asks for, after the command `last`
    ([(capability, arguments)]): the kind it names («the folder X»), else
    the thing as a request of its own («open the Work folder»), else the
    same action with the thing in place of its object."""
    lower, orig = _two(thing)
    single = last[0] if len(last) == 1 else None
    key = None
    if single is not None:
        from .followup import ALSO
        key = ALSO.get(single[0]) or KEYS.get(single[0])
    for kind in _KINDS:
        m = kind["rx"].fullmatch(lower)
        if not m:
            continue
        value = orig[m.start("x"):m.end("x")].strip(" ,.;:!?\"'«»“”")
        if not value:
            continue
        if single is None or single[0] in OPEN_LIKE or not key:
            return [(kind["capability"], {kind["argument"]: value})]
        return [(single[0], {**_clean_args(single[1]), key: value})]
    found = _without_lookup(orig)
    if found:
        return list(found)
    if single is not None and key:
        value = orig.strip(" ,.;:!?\"'«»“”")
        args = {k: v for k, v in _clean_args(single[1]).items() if k == key or k not in ("item", "location")}
        args[key] = value
        return [(single[0], args)]
    return None


def _two(text: str):
    from .understanding import _two_versions
    return _two_versions(text)


def correct(thing: str):
    """«no, I meant <thing>» right after a command: the corrected action
    (wrapped, so that it is learned once it worked), or None."""
    last, at = _previous()
    if not last:
        return None
    actions = resolve(thing, last)
    if not actions:
        return None
    if not _can_learn():
        return actions                       # guest mode, memory off: redone, never learned
    request = _heard["text"]
    fresh = request and 0 <= at - _heard["at"] <= HEARD_GAP
    if len(actions) != 1 or len(last) != 1 or not fresh or normalize(request) == normalize(thing):
        return actions                       # redone, but nothing to learn
    name, args = actions[0]
    if not learnable(name) or [(name, _clean_args(args))] == [(n, _clean_args(a)) for n, a in last]:
        return actions
    return [("apply_correction", {"capability": name, "arguments": _clean_args(args), "request": request})]


# ================================================================ capabilities
def _guest_check(_args):
    from .. import guest
    if guest.active():
        return Outcome(False, guest.refusal(), {"log": "guest mode"})
    return None


@capabilities("apply_correction", "Does what the user meant after a correction, and learns it once it worked.",
              {"capability": "the action meant", "arguments": "its arguments",
               "request": "the request that was misunderstood, as said"},
              ["capability"], risk="read", check=_guest_check)
def apply_correction(args):
    name = str(args.get("capability") or "")
    inner = _clean_args(args.get("arguments") if isinstance(args.get("arguments"), dict) else {})
    if not learnable(name):
        return Outcome(False, tr("I can't do that this way: ask me again in full."))
    from . import agent
    es = agent.execute(name, inner, None, "local")
    request = " ".join(str(args.get("request") or "").split())
    if not es.ok or not request or not _can_learn():
        return es
    try:
        store.add_correction(normalize(request), request, name, inner)
    except Exception:  # noqa: BLE001 - the action was done: only the learning is lost
        return es
    note = tr("Got it: next time “{request}” does this right away. Say “forget this correction” to "
              "undo it.").format(request=request)
    data = dict(es.data or {})
    data["log"] = "correction learned"
    return Outcome(True, ((es.message or "").rstrip() + "\n\n" + note).strip(), data)


@capabilities("forget_correction", "Forgets the last correction ZETA learned.", {}, [], check=_guest_check)
def forget_correction(_args):
    if not _can_read():
        return Outcome(False, tr("Long-term memory is off. You can turn it on in Settings › AI › Memory."))
    gone = store.delete_last_correction()
    if gone is None:
        return Outcome(False, tr("I haven't learned any correction yet."))
    return Outcome(True, tr("Forgotten: “{request}” is understood as before.").format(request=gone),
                   {"log": "correction forgotten"})


for _name in ("apply_correction", "forget_correction"):
    REGISTRY[_name].private = True          # the request is the user's own words: never logged
