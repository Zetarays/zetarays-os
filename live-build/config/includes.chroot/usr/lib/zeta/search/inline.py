# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS search: ZETA's answer inside the search panel (6.0, pure logic,
no GTK: tested in tools/tests/test_search_panel.py).

When the typed text is a question («how do I share the screen?», «who
wrote the Iliad?») and no exact answer (search/answers.py) fits,
the panel shows ZETA's answer as its first row, written while it arrives;
the files and settings found stay in the list below. The model runs in a
separate helper (/usr/libexec/zeta-search-answer) started once the typing
pauses: the panel stays in memory and never loads the intelligence itself.
The helper writes JSON lines, read here (event):

  {"chunk": "..."}                       a piece of the answer
  {"done": true, "kind": K, "text": T}   the end; K is "answer", "handoff"
                                         (something to do, or to look at:
                                         ZETA's window does it), "web" (it
                                         needs a look online) or "error"

Answer holds what the row shows; Enter on the row continues in ZETA's
window. A finished answer goes along (save_carry, read back by
`zeta-core --answered FILE` with take_carry): ZETA shows it and keeps it in
the conversation without asking the model again. Text that reads like a task
on the computer (is_task: ZETA's own words for it) gets «Do it for me»: the
request goes the same way (save_task, `zeta-core --do FILE`) and ZETA starts
using the computer there. English question words are here; the words of
other languages are language data (/usr/share/zeta/i18n-data/search-questions.json).
"""
from __future__ import annotations

import json
import os
import re

from i18n import tr

from .natural import fold

HELPER = "/usr/libexec/zeta-search-answer"
MIN_WORDS = 2                  # «weather?» alone is a search, not a question
QUESTION_CHARS = 500           # longer text is not sent to the helper
SHOWN_CHARS = 4000             # the row shows at most this much of the answer
# how long the typing must pause before the model starts: a question mark
# says the question is complete; without it the user may still be typing
PAUSE_MARK_MS = 400
PAUSE_MS = 1200
KINDS = ("answer", "handoff", "web", "error")
# the private file that takes a finished answer, or a «Do it for me», to ZETA's window
CARRY_PREFIX = "zeta-answer-"
CARRY_SUFFIX = ".json"

_ENGLISH = ("what", "what's", "whats", "who", "who's", "whose", "when", "where", "where's", "why",
            "how", "how's", "which", "explain", "define", "tell me")
_STARTS = None
# ZETA's own words for using the computer (i18n-data/computer.json, read by
# cap_computer.understand; agent.json "use_computer", the model chooser's):
# (the requests that start a session, the chooser's words, «do it for me» alone)
_TASK = None


def warm():
    """Read the language data now (the panel calls it when it starts)."""
    global _STARTS, _TASK
    from i18n_data import load
    words = list(_ENGLISH) + list(load("search-questions")["starts"])
    alternation = "|".join(re.escape(fold(w)) for w in sorted(set(words), key=len, reverse=True))
    _STARTS = re.compile(r"^(?:%s)(?=\s|$)" % alternation)
    computer = load("computer")
    _TASK = ([re.compile(p) for p in computer["start"] + computer["whole"]],
             re.compile(r"\b(?:%s)" % load("agent")["words"]["use_computer"]),
             re.compile(computer["do_it"]))


def is_question(text: str) -> bool:
    """A question for ZETA: at least MIN_WORDS words, and a final question
    mark or a question word first («what», «how», «why»)."""
    t = " ".join(fold(text or "").split())
    if len(t.split()) < MIN_WORDS or len(t) > QUESTION_CHARS:
        return False
    if t.endswith("?"):
        return True
    if _STARTS is None:
        warm()
    return bool(_STARTS.match(t))


def is_task(text: str) -> bool:
    """Something for ZETA to do on the computer («book me a table…», «fill
    in the form…», «use the computer to…»): the panel offers «Do it for me».
    «Do it for me» alone is not one: there is nothing to do yet."""
    t = " ".join(fold(text or "").split()).strip(" .!?;")
    if len(t.split()) < MIN_WORDS or len(t) > QUESTION_CHARS:
        return False
    if _TASK is None:
        warm()
    starts, words, alone = _TASK
    if alone.fullmatch(t):
        return False
    return any(p.fullmatch(t) for p in starts) or bool(words.search(t))


def pause_ms(text: str) -> int:
    """Milliseconds of pause in the typing before the model starts."""
    return PAUSE_MARK_MS if (text or "").rstrip().endswith("?") else PAUSE_MS


def request(question: str) -> bytes:
    """What the panel writes on the helper's standard input."""
    return json.dumps({"question": " ".join((question or "").split())[:QUESTION_CHARS]}).encode()


def event(line) -> dict | None:
    """One line of the helper as an event; None when it is not one."""
    try:
        data = json.loads(line)
    except (TypeError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    if isinstance(data.get("chunk"), str):
        return {"chunk": data["chunk"]}
    if data.get("done") is True and data.get("kind") in KINDS:
        return {"done": True, "kind": data["kind"], "text": str(data.get("text") or "")}
    return None


class Answer:
    """The state of the answer row: "waiting" (the typing has not paused
    yet), "thinking", "writing", "done" (with kind)."""

    def __init__(self, question: str):
        self.question = question
        self.state = "waiting"
        self.kind = ""
        self.text = ""

    def start(self) -> None:
        self.state = "thinking"

    def feed(self, ev: dict) -> None:
        if self.state == "done":
            return
        if "chunk" in ev:
            self.state = "writing"
            self.text = (self.text + ev["chunk"])[:SHOWN_CHARS]
            return
        self.state, self.kind = "done", ev["kind"]
        if ev["text"].strip():
            self.text = ev["text"].strip()[:SHOWN_CHARS]

    def ended(self) -> None:
        """The helper is gone: without its last line it failed."""
        if self.state != "done":
            self.state, self.kind, self.text = "done", "error", ""

    @property
    def finished(self) -> bool:
        """A whole answer of the model: ZETA's window can take it as it is."""
        return self.state == "done" and self.kind == "answer" and bool(self.text.strip())

    def row(self) -> tuple[str, str]:
        """(title, subtitle) of the row."""
        more = tr("Enter: continue in ZETA")
        if self.state == "waiting":
            return tr("Ask ZETA"), "“%s”" % self.question
        if self.state == "thinking":
            return tr("ZETA is thinking…"), more
        if self.state == "writing":
            return self.text.strip() or tr("ZETA is thinking…"), tr("ZETA is answering…") + " · " + more
        if self.kind == "handoff":
            return tr("ZETA can do this in her window."), more
        if self.kind == "web":
            return tr("This needs a look online."), more
        if self.kind == "error":
            return self.text or tr("ZETA couldn't answer here."), more
        return self.text, more


def _runtime_dir() -> str:
    return os.environ.get("XDG_RUNTIME_DIR") or "/run/user/%d" % os.getuid()


def _save(data: dict) -> str:
    """`data` in a new file only the user can read (in XDG_RUNTIME_DIR,
    never on a command line); its path."""
    import tempfile                        # only on Enter: the panel stays small
    fd, path = tempfile.mkstemp(prefix=CARRY_PREFIX, suffix=CARRY_SUFFIX, dir=_runtime_dir())
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    return path


def save_carry(answer: Answer) -> str:
    """The question and its finished answer, for `zeta-core --answered`."""
    return _save({"question": answer.question, "answer": answer.text})


def save_task(goal: str) -> str:
    """The request of «Do it for me», for `zeta-core --do`."""
    return _save({"task": goal})


def _take(path: str) -> dict:
    """What a file written by _save holds; the file is removed. {} for any
    other path (nothing else is read or removed) or a damaged file."""
    real = os.path.realpath(path or "")
    name = os.path.basename(real)
    if os.path.dirname(real) != os.path.realpath(_runtime_dir()) or \
            not (name.startswith(CARRY_PREFIX) and name.endswith(CARRY_SUFFIX)):
        return {}
    try:
        with open(real, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    finally:
        try:
            os.unlink(real)
        except OSError:
            pass
    return data if isinstance(data, dict) else {}


def take_carry(path: str) -> tuple[str, str] | None:
    """(question, answer) of a file written by save_carry; None for anything
    else."""
    data = _take(path)
    question = " ".join(str(data.get("question") or "").split())[:QUESTION_CHARS]
    text = str(data.get("answer") or "").strip()[:SHOWN_CHARS]
    return (question, text) if question and text else None


def take_task(path: str) -> str:
    """The request of a file written by save_task; "" for anything else."""
    return " ".join(str(_take(path).get("task") or "").split())[:QUESTION_CHARS]
