# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA Core capability «use the computer» (6.0; computer.py runs the session):

  use_computer   «use the computer to turn on the night light», «fill in
                 this form ...», «book me a table ...», «do it for me» right
                 after a question: ZETA looks at the window in front and
                 presses, types, clicks or uses its own actions, a few steps
                 at a time, until the goal is reached. It asks before
                 anything that sends, buys, pays or deletes; Esc twice or Stop
                 ends it; moving the mouse or typing pauses it.

Requests in ZETA's window and by voice arrive through respond()
(assistant.py), which hands the session the turn's confirmation card and its
live lines; the capability is the same session for the model chooser and
for a step of a plan; the search panel's «Do it for me» hands its words
over with hand() (zeta-core --do). A goal of two or more steps shows its plan card first
(agent.plan_card) and waits for one confirmation. A session that asked a
question or was paused waits in memory (PENDING_SECONDS) for the answer,
«continue» or «stop»: no process, no timer. actions.log keeps the steps,
never the typed text nor the goal's words (computer.py, REGISTRY private).

Faster than a model:
  - instant commands (i18n-data/computer.json "instant"): «scroll down»,
    «next tab», «zoom in», «press ctrl+s», «open Firefox» run as one known
    command line, with no model and no overlay; the browser ones only in a
    browser; scrolling and the browser ones also on their own within
    CONTEXT_SECONDS of ZETA using the computer; «a bit more» repeats the
    last one within MORE_SECONDS;
  - learned routines: a session that reached its goal is kept by
    computer_memory (its steps by element name, typed text only when the
    goal says it); the next time the same task is asked in the same app it
    is repeated without the planner, each step checked, and the model takes
    over at the first one that does not fit; «again» / «rifallo» repeats
    what ZETA last did with the computer.
The model of a session (vision.computer_model) is loaded only when a step
needs it; its answers stream, so the first line runs while it writes the
next; a small yes-or-no decision (stale plan, goal reached) uses the model
already in memory on a small computer, the chat model elsewhere.
"""
from __future__ import annotations

import os
import re
import time
import traceback
import unicodedata

from i18n import LANGUAGE_NAMES, ntr, tr
from i18n_data import load

from ..lazy import lazy_module
from . import state as S
from .capabilities import REGISTRY, Outcome, capabilities

C = lazy_module(".computer", __package__)  # loaded at the first use
_W = load("computer")
_START = [re.compile(p) for p in _W["start"]]
_WHOLE = [re.compile(p) for p in _W["whole"]]
_DO_IT = re.compile(_W["do_it"])
_STOP = re.compile(_W["stop"])
_RESUME = re.compile(_W["resume"])
_INSTANT = [dict(e, re=re.compile(e["re"])) for e in _W["instant"]]
_KEY_NAMES = sorted(_W["key_names"].items(), key=lambda kv: -len(kv[0]))
_KEY_JOIN = re.compile(_W["key_join"])
_MORE = re.compile(_W["more"])
_AGAIN = re.compile("(?:%s|%s)" % (load("followup")["again"], _W["again"]))

PENDING_SECONDS = 600.0          # a paused session or a question waits this long for the user
# a few command lines, a grounding box or the plan's few lines; without a cap
# the model that sees can repeat its box until the time limit (lead's bench)
REPLY_TOKENS = 200
DECIDE_TOKENS = 4                # yes or no
MAX_IMAGE_BYTES = 40 * 1024 * 1024
CONTEXT_SECONDS = 120.0          # instant commands on their own, after ZETA used the computer
MORE_SECONDS = 15.0              # «a bit more» repeats the last instant command
AGAIN_SECONDS = 300.0            # «again» repeats what ZETA last did with the computer
DECIDE = "You check a step of a computer assistant. Answer with one word: yes or no."
BROWSERS = re.compile(r"^(?:firefox(?:-esr)?|org\.mozilla\.firefox|librewolf|io\.gitlab\.librewolf-community|"
                      r"chromium(?:-browser)?|org\.chromium\.chromium|google-chrome|brave-browser|"
                      r"com\.brave\.browser|vivaldi-stable|microsoft-edge|org\.gnome\.epiphany|falkon|"
                      r"org\.kde\.falkon|org\.qutebrowser\.qutebrowser|zen|app\.zen_browser\.zen)$", re.I)


# ================================================================ the request
def _request(text: str):
    """(the request as written, the same folded for the patterns)."""
    raw = unicodedata.normalize("NFC", " ".join(str(text or "").replace("’", "'").split())).strip(" .!?;")
    return raw, S.fold(raw)


def _as_written(raw: str, plain: str, m, group: str) -> str:
    """A group of a match on the folded text, with the user's own letters
    when folding kept the length (it does for every accent of Latin text)."""
    return raw[m.start(group):m.end(group)] if len(raw) == len(plain) else m.group(group)


def understand(text: str):
    """("goal", the goal) for a request to use the computer, ("previous",
    "") for «do it for me» on its own, None for anything else."""
    raw, plain = _request(text)
    if not plain:
        return None
    if _DO_IT.fullmatch(plain):
        return ("previous", "")
    for p in _START:
        m = p.fullmatch(plain)
        if m:
            return ("goal", _as_written(raw, plain, m, "goal").strip(" ,:;"))
    if any(p.fullmatch(plain) for p in _WHOLE):
        return ("goal", raw)
    return None


def previous_request(history) -> str:
    """The user's last request in the conversation that is not itself a
    «do it for me», as the goal of «do it for me»: "" when there is none."""
    for m in reversed(list(history or ())):
        if getattr(m, "role", "") != "user":
            continue
        said = " ".join(str(getattr(m, "content", "") or "").split())
        if said and not _DO_IT.fullmatch(_request(said)[1]):
            return 'Do for the user what this request of theirs asks about: "%s"' % said
    return ""


# ================================================================ instant commands
def _key_words(text: str) -> str:
    """The words of keys (computer.json "key_names" and "key_join") as the
    grammar's keys: "control plus s" -> ctrl+s, "arrow down" -> Down."""
    t = " %s " % " ".join(text.split())
    for name, key in _KEY_NAMES:
        t = t.replace(" %s " % name, " %s " % key).replace(" %s " % name, " %s " % key)
    parts = [p for p in _KEY_JOIN.split(t.strip()) if p]
    return "+".join(parts)


def _filled(entry, m, raw, plain) -> str:
    """The entry's line with the request's words in it; quoted values are
    escaped for the grammar."""
    values = dict(entry.get("defaults") or {})
    for group, value in m.groupdict().items():
        if not value:
            continue
        if group.startswith("bit"):
            values.update(entry.get("bit") or {})
        elif group == "keys":
            values[group] = _key_words(value)
        else:
            values[group] = _as_written(raw, plain, m, group).strip().replace("\\", "\\\\").replace('"', '\\"')
    return entry["line"].format(**values)


def _front_class() -> str:
    from .. import reading
    return str((reading.target_window() or {}).get("class") or "")


def instant_line(text: str, explicit: bool = True, front=None) -> str:
    """The one command line of an instant command (computer.json "instant"),
    or "". `explicit`: the user asked to use the computer (else only the
    "context" ones); `front`: the class of the window in front (looked up
    only when a browser command matches)."""
    raw, plain = _request(text)
    for entry in _INSTANT:
        if not (explicit or entry.get("context")):
            continue
        m = entry["re"].fullmatch(plain)
        if not m:
            continue
        if entry.get("browser"):
            front = _front_class() if front is None else front
            if not BROWSERS.match(front):
                continue
        try:
            line = _filled(entry, m, raw, plain)
            C.parse_line(line)
        except (C.GrammarError, KeyError, ValueError):
            continue
        return line
    return ""


# ================================================================ the pieces of the session
def _settings() -> dict:
    """Settings › AI › ZETA uses the computer."""
    from system import computer_settings
    return computer_settings.load()


def _io():
    """The eyes and the hands."""
    from system import computer_io
    return computer_io


def _model():
    """(the model for a session, whether it reads pictures): the best
    installed one that sees, else the chat model on the elements alone."""
    from .. import vision
    return vision.computer_model()


def _memory():
    """computer_memory: learned routines and the user's notes about apps."""
    from . import computer_memory
    return computer_memory


def _remembered(name, *args):
    """A computer_memory function's answer, None when it fails (a broken
    file): learning is a help, never a reason for a session to fail."""
    try:
        return getattr(_memory(), name)(*args)
    except Exception:  # noqa: BLE001 - a broken memory file: the session goes on without learning
        return None


def _app_notes(app: str) -> list:
    return _remembered("notes", app) or []


# ================================================================ the model
class NoRoom(Exception):
    """Not enough memory for the model that sees (the text says why)."""


class SessionModel:
    """call(system, user, image_path="", on_text=None) -> text, for one
    session: the model that sees when there is one (its picture sized for
    this computer, vision.image_budget), else the chat model; both stop with
    the session's token. Nothing is loaded until a step needs the model
    (a learned routine may need none). `streams`: answers come as they are
    written (Ollama: a Cut raised by on_text ends the request; ZETA CORE
    answers whole, because it may start again after a crash and the lines
    already acted must not run twice). decide(question): a yes or no."""

    def __init__(self, model: str, sees: bool, token):
        self.model, self.sees, self.token = model, sees, token
        self.prov = self.judge = None
        self.budget = 0
        self.plan = ""                    # vision.make_room's plan for the model that sees
        self.last_cut = False

    def ready(self):
        """Load the provider now (NoRoom when there is no memory for it)."""
        self._provider()

    def _provider(self):
        if self.prov is not None:
            return self.prov
        from .. import models, resources, texts, vision as V
        base = texts.turn_provider()
        if self.sees:
            self.plan = V.make_room(self.model)
            if self.plan == "short":
                raise NoRoom(resources.memory_reason(models.loaded_gb(self.model)))
            prov = V.provider_for(base, self.model)
        else:
            prov = base
            if self.model:
                prov.config.model = self.model
        if not prov.available():
            raise NoRoom(tr("ZETA needs a local model to use the computer: open Settings › AI."))
        prov.cancel_token = self.token
        prov.config.temperature = 0.0             # the same screen, the same step (thinking is off: models.thinks)
        self.budget = V.image_budget(prov.config.context or models.context_size(), reply=REPLY_TOKENS)
        self.prov = prov
        return prov

    @property
    def streams(self) -> bool:
        from ..providers.ollama import OllamaProvider
        return isinstance(self._provider(), OllamaProvider)

    def __call__(self, system: str, user: str, image: str = "", on_text=None) -> str:
        from .. import vision as V
        from ..providers.base import Message
        prov = self._provider()
        prov.config.system = system
        prov.config.max_tokens = REPLY_TOKENS
        images = ()
        if image and self.sees and os.path.getsize(image) <= MAX_IMAGE_BYTES:
            with open(image, "rb") as f:
                images = (V.shrink(f.read(), self.budget)[0],)
        messages = [Message("user", user, images=images)]
        reply = prov.stream(messages, on_text) if on_text is not None and self.streams else prov.chat(messages)
        self.last_cut = bool(getattr(reply, "cut", False))
        return reply.text

    def _judge(self):
        """The decision model: on a small computer, or when the two would
        not fit together, the session's own (already in memory, never a
        second one); else the chat model, which is smaller and faster."""
        if self.judge is None:
            from .. import texts, vision as V
            if not self.sees or V._small_machine() or self.plan != "ok":
                self.judge = self._provider()
            else:
                self.judge = texts.turn_provider()
                self.judge.cancel_token = self.token
                self.judge.config.temperature = 0.0
        return self.judge

    def decide(self, question: str):
        return _yes_no(self._judge(), question)

    def close(self):
        from .. import vision as V
        from ..providers.core import CoreProvider
        if self.prov is not None and self.sees and not isinstance(self.prov, CoreProvider) and V._small_machine():
            try:
                self.prov.unload()            # on a small computer the chat model needs the room back
            except Exception:  # noqa: BLE001 - Ollama gone or busy: it unloads the model by itself later
                pass


def model_call(model: str, sees: bool, token):
    """(call, close) of one session: a SessionModel and its close()."""
    call = SessionModel(model, sees, token)
    return call, call.close


def _yes_no(prov, question: str):
    from ..providers.base import Message
    prov.config.system = DECIDE
    prov.config.max_tokens = DECIDE_TOKENS
    return C.yes_no(prov.chat([Message("user", question)]).text)


def decider():
    """decide(question) -> True, False or None with the chat model (the
    smallest one ZETA keeps for talking), for a yes or no asked outside a
    session (zeta-mcp's decide); None when no local model answers."""
    from .. import texts
    prov = texts.turn_provider()
    if not prov.available():
        return None
    prov.config.temperature = 0.0
    return lambda question: _yes_no(prov, question)


# ================================================================ the session
# The turn's own window parts (its confirmation card and live lines), for the
# capability run by agent.execute in the same turn: kept with the turn's token
_turn = {}
# A session that asked a question or was paused, waiting for the user
_pending = {}
# The request the search panel handed over with «Do it for me» (zeta-core --do)
_handed = {}
# What ZETA last did with the computer, for «again» and «a bit more»: an
# instant line, or the steps of a session that reached its goal
_last = {}


def _channels() -> dict:
    from ..providers.base import turn_token
    token = turn_token()
    return _turn if token is not None and _turn.get("token") is token else {}


def hand(goal: str) -> None:
    """The next request with exactly these words starts a session, whatever
    they say: the user chose «Do it for me» in the search panel. Only the
    next turn looks at it, and its plan card is always shown."""
    _handed.clear()
    _handed["plain"] = _request(goal)[1]


def _waiting() -> dict:
    if _pending and time.monotonic() - _pending["at"] > PENDING_SECONDS:
        _pending.clear()
    return _pending


def mode_line(mode: str) -> str:
    if mode == "guide":
        return tr("Mode: Guide. I show you where to click, and you do it.")
    if mode == "drive":
        return tr("Mode: Drive. I move the mouse and type.")
    return tr("Mode: Background. I press and type through the apps' own controls; the mouse stays yours.")


def card(goal: str, steps, mode: str, learned: int = 0) -> str:
    """What the user confirms before a session of two or more steps (or
    one that repeats `learned` steps)."""
    from .agent import plan_card
    if learned:
        head = ntr("I learned how to do this: I'll repeat {n} step, checking it.",
                   "I learned how to do this: I'll repeat {n} steps, checking each one.", learned).format(n=learned)
    elif steps:
        head = plan_card([("use_computer", {})] * len(steps), said=[C.for_user(s) for s in steps],
                         shown=[None] * len(steps), ask=False)
    else:
        head = tr("ZETA will use the computer to: {goal}").format(goal=goal)
    stop = (tr("Press Esc twice to stop me.") if mode == "guide" else
            tr("I ask before anything that sends, buys, pays or deletes. Press Esc twice to stop me; "
               "if you move the mouse or type, I pause."))
    return "\n".join([head, "", mode_line(mode), stop])


def _ask_user(confirm):
    """computer.run's confirm(card, money): the turn's confirmation card.
    "always" when the user chose «Don't ask again for this app», which the
    card offers only when no money is involved."""
    from .agent import ConfirmationRequest

    def ask(text, money=False):
        if confirm is None:
            return False
        r = ConfirmationRequest(preview=text, impact=tr("Your confirmation is needed."), can_remember=not money)
        if not confirm(r):
            return False
        return "always" if r.remembered and not money else True
    return ask


def _language(said: str) -> str:
    from ..registry import reply_language_code
    return LANGUAGE_NAMES.get(reply_language_code(said), "English")


def _off():
    return tr("“ZETA uses the computer” is off: turn it on in Settings › AI.")


def quick(line: str, said: str, confirm=None):
    """One instant command line (no model, no overlay): (ok, the reply)."""
    settings = _settings()
    if not settings.get("enabled", True):
        return False, _off()
    result = C.run(said, None, _io(), confirm=_ask_user(confirm), settings=settings, language=_language(said),
                   routine=[line], quick=True, sees=False)
    if result.status == "done":
        _last.clear()
        _last.update(kind="line", line=line, at=time.time())
    return result.status == "done", result.message


def start(goal: str, said: str, on_text=None, confirm=None, explicit=True, resume=None, answer="",
          routine=None):
    """Runs a session toward `goal` (`said`: the request as the user said
    it, for the reply language). `routine`: a learned routine to repeat
    (computer_memory: {"id", "name", "steps"}), else the one learned for
    this goal in the app in front, if any (then no plan is asked). (ok, the
    reply with the lines of the steps)."""
    from .agent import ConfirmationRequest, Ticks
    from ..providers.base import CancelToken, Canceled, turn_token
    settings = _settings()
    if not settings.get("enabled", True):
        return False, _off()
    io = _io()
    try:
        model, sees = _model()
        app = _front_class()
    except Exception as e:  # noqa: BLE001 - no model or no desktop to look at: say so, never crash the turn
        traceback.print_exc()               # stderr: the journal keeps the cause
        return False, _not_started(e)
    language = _language(said)
    again = routine is not None
    found = routine if again or resume else _remembered("match", goal, app)
    learned = list((found or {}).get("steps") or ())
    parent = turn_token()
    token = parent.child() if parent is not None else CancelToken()
    step_line = Ticks(on_text)
    call, close = model_call(model, sees, token)
    try:
        if not learned and hasattr(call, "ready"):
            call.ready()
        steps = list(resume.get("plan") or ()) if resume else [] if learned else _plan(goal, call, language, io)
        if steps is None:
            return False, tr("Stopped: I didn't do anything else.")
        mode = settings.get("mode") if settings.get("mode") in C.MODES else "background"
        if not resume and not again and (len(steps) >= 2 or not explicit or learned):
            r = ConfirmationRequest(preview=card(goal, steps, mode, len(learned)),
                                    impact=tr("Your confirmation is needed."))
            if not (confirm and confirm(r)):
                return False, (tr("Nobody confirmed in time: the request expired and nothing was done.")
                               if r.expired else tr("Canceled: nothing was done."))
        result = C.run(goal, call, io, confirm=_ask_user(confirm), ask=None, cancel=token, settings=settings,
                       language=language, plan_steps=steps, on_step=step_line,
                       resume=(resume or {}).get("state"), answer=answer, sees=sees,
                       decide=getattr(call, "decide", None), app_notes=_app_notes, routine=learned)
    except NoRoom as e:
        return False, str(e)
    except Canceled:
        return False, tr("Stopped: I didn't do anything else.")
    except Exception as e:  # noqa: BLE001 - the model could not load or the plan card failed: the turn goes on
        traceback.print_exc()               # stderr: the journal keeps the cause
        return False, _not_started(e)
    finally:
        close()
        token.close()
    _pending.clear()
    if result.state is not None:
        _pending.update(goal=goal, said=said, state=result.state, plan=steps, question=result.question,
                        at=time.monotonic())
    if found and result.fit:
        _remembered(result.fit, found["id"])          # used() or missed()
    if result.status == "done" and result.fit != "used" and result.trace:
        _remembered("record", goal, app, result.trace)
    if result.status == "done":
        _last.clear()
        _last.update(kind="session", goal=goal, said=said, at=time.time())
    return result.status == "done", "\n".join(step_line.lines + [result.message])


def _not_started(error) -> str:
    return tr("I couldn't start: {error}").format(error=error)


def _plan(goal, call, language, io):
    """The steps foreseen (computer.plan) from the window in front (its
    elements, no picture); [] when the model gives none, None when the user
    stopped it."""
    from ..providers.base import Canceled
    try:
        try:
            first = io.observe(window=None, want_image=False)
        except Exception:  # noqa: BLE001 - no look: the plan comes from the goal alone
            first = None
        return C.plan(goal, call, language, first)
    except Canceled:
        return None
    except Exception:  # noqa: BLE001 - no plan only means no card: the session itself may still work
        return []


def _is_command(text: str) -> bool:
    from .understanding import understanding
    try:
        return bool(understanding(text))
    except Exception:  # noqa: BLE001 - not understood as a command: the session's own words decide
        return False


def _recent(seconds: float) -> bool:
    """ZETA used the computer within `seconds`, and nothing else since."""
    from .agent import last_action
    at = _last.get("at", 0.0)
    return bool(_last) and time.time() - at <= seconds and last_action(at) is None


def _repeat(plain: str, said: str, on_text=None, confirm=None):
    """«a bit more», «again»: what ZETA last did with the computer, once
    more; None when the words or the moment are not that."""
    if _MORE.fullmatch(plain) and _last.get("kind") == "line" and _recent(MORE_SECONDS):
        return quick(_last["line"], said, confirm)[1]
    if not (_AGAIN.fullmatch(plain) and _recent(AGAIN_SECONDS)):
        return None
    if _last["kind"] == "line":
        return quick(_last["line"], said, confirm)[1]
    last = dict(_last)
    return start(last["goal"], last["said"], on_text, confirm, routine=_remembered("again"))[1]


def respond(assistant, text: str, on_text=None, confirm=None) -> str | None:
    """A request to use the computer, an instant command, «again», or the
    user's answer to a session that is waiting: the reply. None for anything
    else (and the turn goes on as usual)."""
    from ..providers.base import turn_token
    _turn.clear()
    _turn.update(token=turn_token(), on_text=on_text, confirm=confirm)
    raw, plain = _request(text)
    handed = _handed.pop("plain", None)
    asked = understand(text) or (("handed", raw) if plain and handed == plain else None)
    if asked is not None:
        _pending.clear()                 # a new goal replaces a session that was waiting
    waiting = _waiting()
    if waiting:
        if _STOP.fullmatch(plain):
            _pending.clear()
            return tr("Okay, I won't go on.")
        if _RESUME.fullmatch(plain) or (waiting.get("question") and not _is_command(text)):
            p = dict(waiting)
            _pending.clear()
            answer = "" if _RESUME.fullmatch(plain) else text
            _ok, reply = start(p["goal"], p["said"], on_text, confirm, resume=p, answer=answer)
            return _kept(assistant, text, reply)
    if asked is None:
        reply = _repeat(plain, raw, on_text, confirm)
        if reply is None and _recent(CONTEXT_SECONDS):
            line = instant_line(text, explicit=False)
            reply = quick(line, raw, confirm)[1] if line else None
        return None if reply is None else _kept(assistant, text, reply)
    goal = asked[1] if asked[0] != "previous" else previous_request(assistant.history)
    if not goal:
        return tr("Tell me what to do, for example: “use the computer to turn on the night light”.")
    line = instant_line(goal) if asked[0] == "goal" else ""
    if line:
        return _kept(assistant, text, quick(line, goal, confirm)[1])
    # words handed over by the search panel may only look like a task: the card always comes first
    _ok, reply = start(goal, text, on_text, confirm, explicit=asked[0] != "handed")
    return _kept(assistant, text, reply)


def _kept(assistant, text, reply) -> str:
    assistant.memory.save_turn(text, reply, operation=True)
    return reply


@capabilities("use_computer",
              "Uses the computer for the user as a person would: looks at the window in front and presses, "
              "types and clicks, step by step, to reach a goal (fill in a form, book something, do a task "
              "in an app).",
              {"goal": "what to do, in the user's words"}, ["goal"])
def use_computer(args):
    ch = _channels()
    goal = str(args.get("goal") or "")
    ok, reply = start(goal, goal, ch.get("on_text"), ch.get("confirm"), explicit=False)
    return Outcome(ok, reply, {"log": "used the computer"})


REGISTRY["use_computer"].private = True     # the goal is the user's own words
