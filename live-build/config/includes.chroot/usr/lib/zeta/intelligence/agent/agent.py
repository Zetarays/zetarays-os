# SPDX-License-Identifier: GPL-3.0-or-later
"""The ZETA Core chain: request -> understand -> action -> verify -> reply.

  1. understand locally (understanding.py): milliseconds, no network;
  2. if that is not enough, the model picks ONE action from the catalog (JSON
     answer constrained to the capability names); the arguments it picks
     must appear in the request (no invented names);
  3. "confirm" actions ask for permission first;
  4. the reply is the verification's result, never a courtesy "done".
Every action is logged in ~/.local/share/zeta/actions.log (passwords are not)
and, when it changes something, in the journal with its Undo (journal.py).
"""
from __future__ import annotations

import re
import json
import os
import time
from dataclasses import dataclass

from i18n import ntr, tr
from i18n_data import load

from . import capabilities as C
from . import state as S

LOG = os.path.expanduser("~/.local/share/zeta/actions.log")
SECRETS = {"password", "psk", "key", "token"}


@dataclass
class ConfirmationRequest:
    """What is shown when confirmation is needed (the same fields as before:
    the ZETA window and the terminal already know how to display them)."""
    preview: str
    impact: str
    ok: bool = True
    output: str = ""
    needs_confirmation: bool = True
    # set by the window when nobody answered in time: the dialog was closed
    # and the action refused (a late «Allow» must not seem to work)
    expired: bool = False
    # a computer session's step (6.0): the window may offer «Don't ask again
    # for this app» (never for money); `remembered` says the user chose it
    can_remember: bool = False
    remembered: bool = False


class Consent:
    """One answer to one confirmation request, given at most once.

    The window shows the question on its own thread and calls answer() from
    the buttons; the worker thread waits with wait(). After the timeout the
    request expires: a late answer is ignored (answer() returns False, so the
    window knows it must not look accepted) and the action is refused. The
    lock makes «answered» and «expired» exclusive."""

    def __init__(self):
        import threading
        self._lock = threading.Lock()
        self._event = threading.Event()
        self.ok = False
        self.answered = False
        self.expired = False

    def answer(self, ok: bool) -> bool:
        """Record the user's answer; False when it came too late (or twice)."""
        with self._lock:
            if self.expired or self.answered:
                return False
            self.answered = True
            self.ok = bool(ok)
        self._event.set()
        return True

    def wait(self, timeout: float) -> bool:
        """The answer, waiting at most `timeout` seconds: False when refused
        or when nobody answered in time (then `expired` is True)."""
        if not self._event.wait(timeout):
            with self._lock:
                if not self.answered:
                    self.expired = True
        return self.ok and not self.expired


def _private(name) -> bool:
    """A capability that handles the user's own words (notes, reminders):
    actions.log keeps only its argument names, never their values."""
    return bool(getattr(C.REGISTRY.get(name), "private", False))


def _loggable(outcome, private: bool = False) -> str:
    """What the action log keeps of a reply. A capability whose reply quotes
    the user's own documents (sentences found inside files, an answer built
    from them) puts a short, content-free line in data["log"] instead: the
    log must never become a copy of the user's files. A private capability
    without that line keeps only whether it was done."""
    data = outcome.data if isinstance(getattr(outcome, "data", None), dict) else {}
    text = data.get("log")
    if not isinstance(text, str):
        text = outcome.message if not private else (tr("Done.") if outcome.ok else tr("Not done."))
    return text[:300]


def _log_call(name, args, outcome, origin):
    private = _private(name)
    try:
        # "_" keys are a capability's own working values (a plan with dates,
        # the text of the note found): never logged
        safe_args = {k: ("***" if k in SECRETS and v else v) for k, v in (args or {}).items()
                     if not str(k).startswith("_")}
        if private:
            safe_args = sorted(safe_args)
        write_log({"action": name, "args": safe_args, "ok": outcome.ok,
                   "outcome": _loggable(outcome, private), "origin": origin})
    except (TypeError, ValueError):
        pass
    try:
        from .. import guest
        if guest.active():               # guest mode (5.0): the journal is neither read nor written
            return
        from . import journal            # the list of what ZETA did, with Undo (5.0)
        journal.record(name, args, outcome, origin)
    except Exception:  # noqa: BLE001 - the journal must never stop an action
        pass


def write_log(record: dict) -> None:
    """Appends one line (`record` and the time) to actions.log: private to
    the user, kept short. Also the steps of «ZETA uses the computer»
    (computer.py), which are not capabilities. Nothing in guest mode: the
    owner's list of what ZETA did is neither read nor written then."""
    from .. import guest
    if guest.active():
        return
    try:
        os.makedirs(os.path.dirname(LOG), exist_ok=True)
        line = json.dumps(dict({"t": time.strftime("%Y-%m-%dT%H:%M:%S")}, **record),
                          ensure_ascii=False, default=str) + "\n"
        if os.path.exists(LOG) and os.path.getsize(LOG) > 1_000_000:
            os.replace(LOG, LOG + ".1")          # keep the log short
        fd = os.open(LOG, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        with os.fdopen(fd, "a", encoding="utf-8", errors="surrogateescape") as f:
            if os.fstat(fd).st_mode & 0o077:
                os.fchmod(fd, 0o600)              # an older log: private again
            f.write(line)
    except (OSError, TypeError, ValueError):
        pass


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for v in value.values():
            yield from _strings(v)
    elif isinstance(value, (list, tuple)):
        for v in value:
            yield from _strings(v)


def mentions(record, text: str) -> bool:
    """A log or journal line of a private capability that quotes `text`
    (or its start, when the line was cut)."""
    key = " ".join(str(text or "").split())[:24].casefold()
    return bool(key) and any(key in " ".join(s.split()).casefold() for s in _strings(record))


def forget_text(text: str) -> int:
    """After a note is deleted for good: drops from actions.log (and its
    older half) and from the journal the lines of private capabilities that
    quote it. Returns how many lines were dropped."""
    dropped = 0
    for path in (LOG, LOG + ".1"):
        try:
            with open(path, encoding="utf-8", errors="surrogateescape") as f:
                lines = f.readlines()
        except OSError:
            continue
        kept = []
        for ln in lines:
            try:
                r = json.loads(ln)
            except ValueError:
                r = None
            if isinstance(r, dict) and _private(r.get("action")) and mentions(r, text):
                dropped += 1
                continue
            kept.append(ln)
        if len(kept) == len(lines):
            continue
        try:
            from system import atomic_file
            with atomic_file(path, 0o600, errors="surrogateescape") as f:
                f.writelines(kept)
        except OSError:
            pass
    try:
        from . import journal
        dropped += journal.forget(lambda r: _private(r.get("capability")) and mentions(r.get("title"), text))
    except Exception:  # noqa: BLE001 - forgetting must never stop the deletion
        pass
    return dropped


# The last action carried out, for the avatar: what it was, whether it
# worked, and the mood and form its outcome suggests (Outcome.data "mood",
# "form"). Written by one thread, read by the window: a dict swapped whole.
_last_action = {}


def last_action(since=0.0):
    """The last action run at or after `since` (time.time()), or None."""
    a = _last_action
    return a if a and a["at"] >= since else None


def streaming_site(data) -> str:
    """The host of the music service an action opened (Outcome.data
    "service" of music_streaming.play), "" for any other action."""
    service = (data or {}).get("service") if isinstance(data, dict) else None
    if not service:
        return ""
    try:
        from .music_streaming import SERVICES
    except Exception:  # noqa: BLE001 - no music module: nothing to tell
        return ""
    entry = SERVICES.get(service)
    return entry[3][0] if entry and entry[3] else ""


def _tell_network(data) -> None:
    """A music service was opened (YouTube Music in the browser, Spotify):
    the internet was used, so the network chip names the site under the
    answer, as it does for a lookup. It said «On your computer, no
    internet» under «I'm playing lofi on YouTube Music.» (VM-F, ANS 20 Dec)."""
    site = streaming_site(data)
    if not site:
        return
    try:
        from .. import websearch
        with websearch.network(site):
            pass
    except Exception:  # noqa: BLE001 - an indicator must never break an action
        pass


def execute(name, args, confirm=None, origin="local", authorized=False) -> C.Outcome:
    global _last_action
    es = _execute(name, args, confirm, origin, authorized)
    data = es.data if isinstance(getattr(es, "data", None), dict) else {}
    _tell_network(data)
    _last_action = {"at": time.time(), "name": name, "ok": bool(es.ok),
                    "mood": data.get("mood"), "form": data.get("form")}
    if origin != "undo" and name not in ("undo_last", "undo_step"):
        from . import journal
        if not getattr(journal._scope, "plan", None):
            if es.ok:
                remember([(name, args)])       # a plan remembers itself, whole
            # tried, worked or not: «no, I meant ...» corrects above all a
            # command that failed («open work»: no such app)
            global _tried
            _tried = {"at": time.time(), "actions": [(name, dict(args or {}))]}
    return es


_guards = []        # guest-mode guards installed (cap_privacy.install), once


def _execute(name, args, confirm=None, origin="local", authorized=False) -> C.Outcome:
    if not _guards:
        # here every capability module is loaded, whatever the import order
        # was (a module that imported capabilities.py first registers its
        # capabilities only after cap_privacy ran)
        from . import cap_privacy
        cap_privacy.install()
        _guards.append(True)
    cap = C.REGISTRY.get(name)
    if cap is None:
        return C.Outcome(False, tr("I don't know how to do “{action}”.").format(action=name))
    args = {k: v for k, v in (args or {}).items() if v is not None and v != ""}
    missing = [p for p in cap.required if not args.get(p)]
    if missing:
        return C.Outcome(False, tr("I'm missing some information: {what}.").format(
            what=", ".join(C.label(p) for p in missing)))
    if cap.check:
        es = cap.check(args)
        if es is not None:
            _log_call(name, args, es, origin)
            return es
    text = None
    if cap.risk == "confirm" and callable(authorized):
        # a step of a plan: the plan's card said what it would do; after the
        # check the step knows exactly (the real button, the note, the app):
        # the same words, no new question; anything else is asked again
        text = cap.preview(args) if cap.preview else cap.description
        authorized = bool(authorized(text, _target(args)))
    if cap.risk == "confirm" and not authorized:
        text = text or (cap.preview(args) if cap.preview else cap.description)
        r = ConfirmationRequest(preview=text, impact=tr("Your confirmation is needed."))
        if not (confirm and confirm(r)):
            # the user's own «no» (or no answer) is not a failure: no
            # cross, no sad voice (voice_mood.of_action, zeta-core)
            if r.expired:
                es = C.Outcome(False, tr("Nobody confirmed in time: the request expired and "
                                         "nothing was done."), {"mood": "neutral"})
            else:
                es = C.Outcome(False, tr("Canceled: nothing was done."), {"mood": "neutral"})
            _log_call(name, args, es, origin)
            return es
    from . import cap_undo
    before = cap_undo.before(name, args)     # the state Undo will need (5.0)
    try:
        es = cap.execute(args)
    except Exception as e:  # noqa: BLE001 - an action must never bring ZETA down
        es = C.Outcome(False, tr("Error during “{action}”: {error}").format(action=name, error=e))
    cap_undo.attach(name, args, es, before)
    _log_call(name, args, es, origin)
    return es


MAX_STEPS = 6                    # a plan longer than this is refused: better to split it


def _step_label(name, args, said=""):
    """How a step is named on the plan card: the user's own words when the
    request was split locally, else the action's own preview or name."""
    if said:
        return said
    cap = C.REGISTRY.get(name)
    if cap is not None and cap.preview:
        try:
            return cap.preview(args)
        except Exception:  # noqa: BLE001 - a preview may need arguments that are missing
            pass
    main = next((str(v) for v in (args or {}).values() if isinstance(v, (str, int)) and v != ""), "")
    return name.replace("_", " ") + (" " + main if main else "")


def _target(args):
    """What a step acts on, as its check found it: the window and the exact
    control (cap_ui). Two windows of the same app give the same preview
    («Press «Send» in Thunderbird»), never the same target."""
    w, m = (args or {}).get("_window"), (args or {}).get("_match")
    return (w.get("address") if isinstance(w, dict) else None,
            repr(m.get("path")) if isinstance(m, dict) else None)


def _shown(name, args):
    """(preview, target) of a step for the plan card; (None, None) when it
    needs no confirmation of its own."""
    cap = C.REGISTRY.get(name)
    if cap is None or cap.risk != "confirm" or not cap.preview:
        return None, None
    a = {k: v for k, v in (args or {}).items() if v is not None and v != ""}
    try:
        if cap.check and cap.check(a) is not None:
            a = dict(args or {})
        return cap.preview(a), _target(a)
    except Exception:  # noqa: BLE001 - a preview may need what only the check finds
        return None, None


def _shown_preview(name, args):
    """What the plan card says a step that needs a confirmation will do: its
    preview after its check, on a copy of the arguments (the check finds the
    real button, note or program), else before; None when there is none.
    The step runs without a new question only if, when its turn comes, its
    own preview is still exactly this (run_all)."""
    cap = C.REGISTRY.get(name)
    if cap is None or cap.risk != "confirm" or not cap.preview:
        return None
    a = {k: v for k, v in (args or {}).items() if v is not None and v != ""}
    try:
        if cap.check and cap.check(a) is not None:
            a = dict(args or {})
        return cap.preview(a)
    except Exception:  # noqa: BLE001 - a preview may need what only the check finds
        return None


def plan_card(actions, said=(), shown=None, ask=True) -> str:
    """The card of a plan: every step numbered, and for the steps that need
    a confirmation of their own, what exactly they do (their preview) on
    the line below. `ask`: the card is the plan's one confirmation (it ends
    by saying so); a read-only plan shows it without asking."""
    lines = [ntr("A plan of {n} step:", "A plan of {n} steps:", len(actions)).format(n=len(actions))]
    shown = shown if shown is not None else [_shown_preview(n, a) for n, a in actions]
    for i, (name, args) in enumerate(actions, 1):
        lines.append("%d. %s" % (i, _step_label(name, args, said[i - 1] if i - 1 < len(said) else "")))
        if shown[i - 1]:
            lines.append("   ⚠ " + shown[i - 1])
    if ask:
        lines.append("")
        lines.append(tr("One confirmation for all the steps. You can stop it while it runs, "
                        "and “undo” undoes all of it."))
    return "\n".join(lines)


def changes_something(actions) -> bool:
    """A plan changes something when one of its steps is not read-only (an
    unknown action counts as one that changes)."""
    return any(getattr(C.REGISTRY.get(n), "risk", "normal") != "read" for n, _a in actions)


# a line that already carries a step mark and number: «✓ 1. ...»
_STEP_LINE = re.compile(r"^[✓✗•→] \d+\. ")


class Ticks:
    """The lines of a plan or of a computer session as they happen: each one
    is kept and shown at once through on_text (on a new line after the
    first). A window already closed does not stop the work."""

    def __init__(self, on_text=None):
        self.lines = []
        self.on_text = on_text

    def __call__(self, line: str) -> None:
        self.lines.append(line)
        if self.on_text is not None:
            try:
                self.on_text(("\n" if len(self.lines) > 1 else "") + line)
            except Exception:  # noqa: BLE001 - the window may be gone: the work goes on
                pass


def run_all(actions, confirm=None, origin="local", on_text=None, stop=None) -> str:
    """Runs the actions of one request. One action: as it is. Several (a
    plan, understanding.Plan): the plan's card first. A plan that changes
    something waits for one confirmation of the whole card; a read-only one
    shows the card and starts at once. Then the steps one at a time, each verified by its own
    capability; every line is sent to on_text as soon as it is known (the
    window shows the ticks live), stop() is asked before each step (the
    stop button), the first failure ends the plan. The journal keeps the
    steps together: «undo» undoes them all, newest first."""
    said = list(getattr(actions, "said", None) or [])
    actions = list(actions)
    if len(actions) == 1:
        name, args = actions[0]
        return execute(name, args, confirm, origin).message
    if not actions:
        return ""
    if len(actions) > MAX_STEPS:
        return tr("That's too many steps for one request: at most {n}. Tell me the first ones, "
                  "then the others.").format(n=MAX_STEPS)
    say = Ticks(on_text)

    confirmed = False
    found = [_shown(n, a) for n, a in actions]
    shown = [f[0] for f in found]
    if changes_something(actions):
        r = ConfirmationRequest(preview=plan_card(actions, said, shown),
                                impact=tr("Your confirmation is needed."))
        if not (confirm and confirm(r)):
            return tr("Nobody confirmed in time: the request expired and nothing was done.") \
                if r.expired else tr("Canceled: nothing was done.")
        confirmed = True
    else:
        say(plan_card(actions, said, shown, ask=False))   # the steps tick under it
    done = []
    from . import journal
    plan = journal.new_plan_id()
    for i, (name, args) in enumerate(actions, 1):
        if stop is not None and stop():
            say(tr("Stopped: I didn't do the remaining steps."))
            break
        # a step is authorized by the card only if it still does exactly
        # what the card said (its preview after its own check)
        # and on the very window and control it was shown for
        authorized = (lambda text, target=None, card=found[i - 1]:
                      bool(card[0]) and text == card[0] and target == card[1]) if confirmed else False
        with journal.plan_step(plan, i):
            es = execute(name, args, confirm, origin, authorized=authorized)
        if es.ok:
            done.append((name, args))
        text = (es.message or "").strip()
        if _STEP_LINE.match(text) and shown[i - 1]:
            # a step that reports its own numbered steps (a computer session):
            # the plan's step names it, its lines go under it, not «✓ 1. ✓ 1.»
            text = shown[i - 1] + "\n" + text
        say("%s %d. %s" % ("✓" if es.ok else "✗", i, text.replace("\n", "\n   ")))
        if not es.ok:
            if i < len(actions):
                say(tr("Stopping here: I didn't do the remaining actions."))
            break
    try:
        if any(e.undo_label for e in journal.plan_entries(plan)):
            say(tr("Say “undo” to undo all of it."))
    except Exception:  # noqa: BLE001 - the Undo hint is a courtesy: the plan is done
        pass
    remember(done)                  # «close them» closes only what was really opened
    return "\n".join(say.lines)


# ------------------------------------------------------------ the last command
# What the last request did, for the follow-ups of the next one («close it»,
# «also Thunderbird», «do it again»: followup.py). Kept in memory only.
_previous = {"at": 0.0, "actions": []}


def remember(actions) -> None:
    global _previous
    _previous = {"at": time.time(), "actions": [(n, dict(a or {})) for n, a in actions]}


_tried = {"at": 0.0, "actions": []}


def tried(within: float = 300.0):
    """(the last single command tried in the last `within` seconds, even
    one that failed, as [(capability, arguments)], when), or ([], 0.0)."""
    p = _tried
    if p["actions"] and time.time() - p["at"] <= within:
        return list(p["actions"]), p["at"]
    return [], 0.0


def previous(within: float = 300.0):
    """[(capability, arguments)] of the last request of the last `within`
    seconds, or []."""
    p = _previous
    return list(p["actions"]) if p["actions"] and time.time() - p["at"] <= within else []


# ------------------------------------------------------------ the model chooses
def _catalog(names=None):
    lines = []
    for c in C.REGISTRY.values():
        if names is not None and c.name not in names:
            continue
        par = ", ".join("%s%s" % (k, "" if k in c.required else "?") for k in c.parameters)
        lines.append("%s(%s): %s" % (c.name, par, c.description))
    return "\n".join(lines)


INSTRUCTIONS = (
    "You are the command engine of an operating system. Read the user's request (it may be in any "
    "language) and choose ONE action from the list, with its arguments taken from the user's words. "
    "Copy argument values exactly as the user wrote them, in the user's language: do not translate them. "
    "If the request does not ask to do something on the computer (a question, a conversation, a text "
    "to write), choose \"none\". Never invent file, app or network names the user did not say.\n"
    "Answer only with JSON: {\"action\": \"name\", \"arguments\": {...}}\n\nActions:\n")


# Words that must appear in the request for the model to be allowed to pick
# that action. The local model is small: on its own it picked "screenshot"
# for any sentence (tested). An action with no words here cannot be chosen by
# the model: only local understanding can trigger it.
# Italian and English: the request may arrive in either language. The table
# (capability -> regex alternatives) is language data: i18n-data/agent.json.
WORDS = load("agent")["words"]


def _plausible(name: str, text: str) -> bool:
    import re
    p = WORDS.get(name)
    return bool(p and re.search(r"\b(?:%s)" % p, S.norm(text)))


def _grounded(value: str, text: str) -> bool:
    """An argument chosen by the model must come from the request."""
    v = [w for w in S.norm(str(value)).replace(".", " ").split() if len(w) > 1]
    t = S.norm(text)
    if not v:
        return True
    present = sum(1 for w in v if w in t)
    return present / len(v) >= 0.6


def choose_with_model(text: str, provider) -> list | None:
    """The local model (any ZETA engine): a JSON answer constrained to the
    names of the plausible actions."""
    structured = getattr(provider, "structured", None)
    if structured is None or not provider.available():
        return None
    # only the actions the sentence talks about: if there are none, just
    # chat, without waiting on a pointless choice
    candidates = [n for n in C.REGISTRY if _plausible(n, text)]
    if not candidates:
        return None
    names = candidates + ["none"]
    schema = {"type": "object", "properties": {"action": {"type": "string", "enum": names},
                                                "arguments": {"type": "object"}},
              "required": ["action"]}
    # a model that thinks by default (granite4.2, qwen3) is asked not to by
    # the provider: its reasoning would use up the 120 tokens before the JSON
    try:
        choice = structured([{"role": "system", "content": INSTRUCTIONS + _catalog(candidates)},
                             {"role": "user", "content": text}], schema, 120)
    except Exception:  # noqa: BLE001 - if the model does not answer, fall back to chatting
        return None
    if not isinstance(choice, dict):
        return None
    name = choice.get("action")
    args = choice.get("arguments") or {}
    if name not in C.REGISTRY or not isinstance(args, dict) or not _plausible(name, text):
        return None
    cap = C.REGISTRY[name]
    args = {k: v for k, v in args.items() if k in cap.parameters}
    for k, v in args.items():
        if isinstance(v, str) and k not in ("text",) and not _grounded(v, text):
            return None              # invented name: better to ask than to get it wrong
    if any(not args.get(p) for p in cap.required):
        return None
    if cap.takes is not None and not cap.takes(args):
        return None                  # «how old is Elon Musk now?» is not a sum: the model answers
    return [(name, args)]


def plan_with_model(text: str, provider, stop=None, report=None):
    """A request with several steps that local understanding did not take
    whole («open firefox and write to Marco that I'm late»): each piece is
    understood locally when possible, otherwise the model picks the action of
    that piece alone (same rules as choose_with_model: plausible, grounded in
    the piece). Every piece must be understood, or None: half a plan is
    never run. At most MAX_STEPS pieces.

    `report`, a dict, says why there is no plan: "too_many" (the number of
    pieces), or "missing" (the words of the first piece nobody understood)
    with "understood" (True when some other piece was understood: the
    request really has several steps, so no single action taken from the
    whole sentence may stand in for it, see half_plan)."""
    from . import understanding as U
    parts = U.pieces(text)
    if not parts:
        return None
    if len(parts) > MAX_STEPS:
        if report is not None:
            report["too_many"] = len(parts)
        return None
    plan = U.Plan()
    for i, (lower, orig) in enumerate(parts):
        if stop is not None and stop():
            return None
        r = U.pronoun(lower, plan) or U.one(lower, orig)
        if not r:
            chosen = choose_with_model(orig, provider)
            if not chosen:
                if report is not None:
                    report["missing"] = orig.strip(" ,;")
                    report["understood"] = bool(plan) or _any_understood(parts[i + 1:], provider, stop)
                return None
            r = chosen[0]
        plan.append(r)
        plan.said.append(orig.strip(" ,;"))
    return plan


def _any_understood(parts, provider, stop=None) -> bool:
    """Is any of these pieces understood on its own? Locally first (no
    wait), then by the model, piece by piece."""
    from . import understanding as U
    if any(U.one(lower, orig) for lower, orig in parts):
        return True
    for _lower, orig in parts:
        if stop is not None and stop():
            return False
        if choose_with_model(orig, provider):
            return True
    return False


def half_plan(report: dict) -> str | None:
    """The answer to a request with several steps that cannot all be run
    (report from plan_with_model): nothing was done, and why. None when no
    piece was understood: then the split was probably a mistake and the
    whole sentence may still be one command."""
    if report.get("too_many"):
        return tr("That's too many steps for one request: at most {n}. Tell me the first ones, "
                  "then the others.").format(n=MAX_STEPS)
    if report.get("missing") and report.get("understood"):
        return tr("Your request has several steps and I didn't understand “{step}”, so I did "
                  "nothing: I never do only part of a request. Say that step in other words, or "
                  "ask me the steps one at a time.").format(step=report["missing"])
    return None
