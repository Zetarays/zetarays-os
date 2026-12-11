# SPDX-License-Identifier: GPL-3.0-or-later
"""The journal of what ZETA did on the computer, with Undo (5.0).

Every action that changes something (risk "normal" or "confirm") is written
here by agent._log_call, next to actions.log: one JSON line per action in
~/.local/share/zeta/journal.jsonl (private, 0600, at most MAX_ENTRIES
entries: the oldest are dropped). An entry keeps:

  id          a short unique string
  time        seconds since the epoch
  capability  the action's name
  title       the short reply of the action, already translated (the same
              content-free text actions.log keeps: never file contents)
  ok          whether the action's own verification confirmed it
  undo        how to undo it (Outcome.data["undo"]) or None
  undone      True once it has been undone
  plan, step  when the action was one step of a plan (several actions from
              one request, agent.run_all): the plan's id and the step's
              number, from 1. «Undo» then undoes the whole plan, newest step
              first; «undo only the second» one step (undo_plan, undo_step)

The file is append-only: undoing an entry appends a small marker line
({"id": ..., "mark": "undone"}); markers are folded into their entries
when the file is read and when it is compacted. Lines that cannot be read
are skipped.

The API used by the ZETA screen (core/zeta_mode.py) and by cap_undo.py:

  recent(limit=8, since=None) -> [Entry]    newest first
  undo(entry_id) -> Outcome                 checks the state, then undoes
  latest_undoable(within=UNDO_WINDOW)       for «undo» / «undo that»
  today() -> [Entry]                        oldest first
"""
from __future__ import annotations

import json
import os
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import datetime

from i18n import ntr, tr

PATH = os.path.expanduser("~/.local/share/zeta/journal.jsonl")
MAX_ENTRIES = 500
SLACK = 50                       # lines allowed past the cap before the file is compacted
UNDO_WINDOW = 600                # seconds: how far back «undo» reaches
TITLE_LENGTH = 160
# Not worth a line in the journal: undoing writes its own entry, and the
# list of today's actions only reads.
SKIP = {"undo_last", "undo_step", "actions_today"}

_lock = threading.Lock()         # one undo at a time inside this process
_scope = threading.local()       # the plan step being run on this thread (plan_step)


@dataclass
class Entry:
    id: str
    time: float
    title: str
    ok: bool
    undo_label: str | None       # None: it cannot be undone, or it already was
    capability: str = ""
    undone: bool = False
    undo: dict | None = None
    plan: str | None = None
    step: int = 0


# ---------------------------------------------------------------- the file
def _locked(fn):
    """Runs fn() holding the journal's lock file (zeta-core and the zeta
    command may write at the same time)."""
    import fcntl
    os.makedirs(os.path.dirname(PATH), exist_ok=True)
    fd = os.open(PATH + ".lock", os.O_WRONLY | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        return fn()
    finally:
        os.close(fd)


def _append(record: dict) -> None:
    line = (json.dumps(record, ensure_ascii=False) + "\n").encode("utf-8")

    def write():
        fd = os.open(PATH, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        try:
            if os.fstat(fd).st_mode & 0o077:
                os.fchmod(fd, 0o600)          # an older or copied file: private again
            os.write(fd, line)
        finally:
            os.close(fd)
        _compact_if_needed()
    _locked(write)


def _lines() -> list[dict]:
    try:
        with open(PATH, encoding="utf-8", errors="replace") as f:
            raw = f.readlines()
    except OSError:
        return []
    out = []
    for text in raw:
        try:
            r = json.loads(text)
        except ValueError:
            continue                           # a half-written or damaged line
        if isinstance(r, dict) and isinstance(r.get("id"), str):
            out.append(r)
    return out


def _fold(lines: list[dict]) -> list[dict]:
    """The entries, oldest first, with their markers applied."""
    entries, by_id = [], {}
    for r in lines:
        if r.get("mark") == "undone":
            e = by_id.get(r["id"])
            if e is not None:
                e["undone"] = True
            continue
        if not isinstance(r.get("time"), (int, float)) or not isinstance(r.get("title"), str):
            continue
        r = dict(r)
        r["undone"] = bool(r.get("undone"))
        r["ok"] = bool(r.get("ok"))
        if not isinstance(r.get("undo"), dict):
            r["undo"] = None
        entries.append(r)
        by_id[r["id"]] = r
    return entries[-MAX_ENTRIES:]


def _compact_if_needed() -> None:
    """Called with the lock held: past MAX_ENTRIES + SLACK lines, the file
    is rewritten with the newest MAX_ENTRIES entries (markers folded in)."""
    try:
        with open(PATH, "rb") as f:
            count = sum(1 for _ in f)
    except OSError:
        return
    if count <= MAX_ENTRIES + SLACK:
        return
    entries = _fold(_lines())
    tmp = PATH + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        for e in entries:
            f.write(json.dumps(e, ensure_ascii=False) + "\n")
    os.replace(tmp, PATH)


def forget(drop) -> int:
    """Rewrites the journal without the entries for which `drop(record)` is
    true (a note deleted for good must not stay quoted here); returns how
    many were dropped."""
    def rewrite():
        lines = _lines()
        gone = {r["id"] for r in lines if r.get("mark") is None and drop(r)}
        if not gone:
            return 0
        tmp = PATH + ".tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            for r in lines:
                if r["id"] not in gone:
                    f.write(json.dumps(r, ensure_ascii=False) + "\n")
        os.replace(tmp, PATH)
        return len(gone)
    return _locked(rewrite)


def _entry(r: dict) -> Entry:
    undo = r.get("undo")
    label = None
    if undo and r["ok"] and not r["undone"]:
        label = str(undo.get("label") or "") or tr("Undo")
    plan = r.get("plan") if isinstance(r.get("plan"), str) else None
    step = r.get("step") if isinstance(r.get("step"), int) else 0
    return Entry(id=r["id"], time=float(r["time"]), title=r["title"], ok=r["ok"], undo_label=label,
                 capability=str(r.get("capability") or ""), undone=r["undone"], undo=undo,
                 plan=plan, step=step)


def _entries() -> list[Entry]:
    return [_entry(r) for r in _fold(_lines())]


# ---------------------------------------------------------------- writing
def _title(name: str, args: dict, outcome, cap) -> str:
    from .agent import _loggable
    private = bool(getattr(cap, "private", False))       # notes, reminders: never their words
    text = _loggable(outcome, private).strip().splitlines()
    text = text[0] if text else name
    # a refused confirmation says only «Canceled: nothing was done»: tell what
    if not outcome.ok and cap is not None and cap.risk == "confirm" and cap.preview and not private:
        try:
            text = tr("{what}: {result}").format(what=cap.preview(args), result=text)
        except Exception:  # noqa: BLE001 - the preview needs arguments that may be missing
            pass
    return text if len(text) <= TITLE_LENGTH else text[:TITLE_LENGTH - 1].rstrip() + "…"


def _undo_data(outcome) -> dict | None:
    data = outcome.data if isinstance(getattr(outcome, "data", None), dict) else {}
    undo = data.get("undo")
    if not outcome.ok or not isinstance(undo, dict) or not (undo.get("op") or undo.get("capability")
                                                           or undo.get("steps")):
        return None
    try:
        json.dumps(undo)
    except (TypeError, ValueError):
        return None
    return undo


def record(name: str, args: dict | None, outcome, origin: str = "local") -> Entry | None:
    """Writes one action (called by agent._log_call). Actions that only read,
    the undo actions themselves and the inverse steps run by undo() are not
    written: undo() writes its own entry."""
    if origin == "undo" or name in SKIP:
        return None
    from . import capabilities as C
    cap = C.REGISTRY.get(name)
    if cap is not None and cap.risk == "read":
        return None
    r = {"id": "%x%s" % (int(time.time()), uuid.uuid4().hex[:6]), "time": round(time.time(), 3),
         "capability": name, "title": _title(name, dict(args or {}), outcome, cap),
         "ok": bool(outcome.ok), "undo": _undo_data(outcome), "undone": False}
    plan = getattr(_scope, "plan", None)
    if plan:
        r["plan"], r["step"] = plan, int(getattr(_scope, "step", 0))
    _append(r)
    return _entry(r)


def _record_undo(original: Entry, outcome) -> None:
    title = (outcome.message or "").strip().splitlines()
    _append({"id": "%x%s" % (int(time.time()), uuid.uuid4().hex[:6]), "time": round(time.time(), 3),
             "capability": "undo", "title": (title[0] if title else original.title)[:TITLE_LENGTH],
             "ok": bool(outcome.ok), "undo": None, "undone": False, "of": original.id})


class plan_step:
    """`with plan_step(plan_id, n):` the actions run inside are step n of
    that plan (agent.run_all)."""

    def __init__(self, plan: str, step: int):
        self.plan, self.step = plan, step

    def __enter__(self):
        _scope.plan, _scope.step = self.plan, self.step
        return self

    def __exit__(self, *exc):
        _scope.plan, _scope.step = None, 0
        return False


def new_plan_id() -> str:
    return "p%x%s" % (int(time.time()), uuid.uuid4().hex[:6])


# ---------------------------------------------------------------- reading
def _seconds(since) -> float | None:
    if since is None:
        return None
    if isinstance(since, datetime):
        return since.timestamp()
    return float(since)


def recent(limit: int = 8, since=None) -> list[Entry]:
    """The newest entries first, at most `limit`; with `since` (seconds since
    the epoch, or a datetime) only those written from then on."""
    start = _seconds(since)
    out = [e for e in reversed(_entries()) if start is None or e.time >= start]
    return out[:max(0, int(limit))] if limit is not None else out


def get(entry_id: str) -> Entry | None:
    for e in _entries():
        if e.id == entry_id:
            return e
    return None


def latest_undoable(within: float = UNDO_WINDOW, now: float | None = None) -> Entry | None:
    """The newest entry of the last `within` seconds that can still be undone."""
    now = time.time() if now is None else now
    for e in reversed(_entries()):
        if now - e.time > within:
            return None
        if e.undo_label is not None:
            return e
    return None


def plan_entries(plan: str) -> list[Entry]:
    """The entries of one plan, in the order of its steps."""
    return sorted((e for e in _entries() if e.plan == plan), key=lambda e: (e.step, e.time))


def latest_plan(within: float = UNDO_WINDOW, now: float | None = None) -> str | None:
    """The newest plan of the last `within` seconds."""
    now = time.time() if now is None else now
    for e in reversed(_entries()):
        if now - e.time > within:
            return None
        if e.plan:
            return e.plan
    return None


def today(now: float | None = None) -> list[Entry]:
    """Today's entries (local time), oldest first."""
    now = time.time() if now is None else now
    start = datetime.fromtimestamp(now).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    return [e for e in _entries() if start <= e.time <= now + 60]


# ---------------------------------------------------------------- undoing
def undo(entry_id: str):
    """Undoes one entry: checks that the state is still the one the action
    left, runs the inverse, marks the entry as undone and writes what was
    done as a new entry. Returns the Outcome (ok, message)."""
    from .capabilities import Outcome
    with _lock:
        e = get(entry_id)
        if e is None:
            return Outcome(False, tr("I can't find that action any more."))
        if e.undone:
            return Outcome(False, tr("That has already been undone."))
        if e.undo is None or not e.ok:
            return Outcome(False, tr("That can't be undone."))
        from . import cap_undo
        try:
            result = cap_undo.revert(e.undo)
        except Exception as ex:  # noqa: BLE001 - an undo must never bring ZETA down
            result = Outcome(False, tr("Error during “{action}”: {error}").format(action="undo", error=ex))
        if result.ok:
            _append({"id": e.id, "mark": "undone", "time": round(time.time(), 3)})
            _record_undo(e, result)
            return result
        if (result.data or {}).get("changed"):
            result = Outcome(False, tr("I can't undo it: {reason}.").format(reason=result.message),
                             result.data)
        _record_undo(e, result)
        return result


# ---------------------------------------------------------------- telling
def _status(e: Entry) -> str:
    if e.undone:
        return " " + tr("(undone)")
    if not e.ok:
        return " " + tr("(it didn't work)")
    return ""


def describe_today(now: float | None = None, most: int = 12) -> str:
    """«What did you do today?»: a short list, oldest first."""
    entries = today(now)
    if not entries:
        return tr("I haven't done anything on the computer today.")
    shown = entries[-most:]
    lines = [ntr("Today I did {n} thing:", "Today I did {n} things:", len(entries)).format(n=len(entries))]
    hidden = len(entries) - len(shown)
    if hidden:
        lines.append(ntr("(and {n} earlier one)", "(and {n} earlier ones)", hidden).format(n=hidden))
    for e in shown:
        lines.append("%s %s%s" % (time.strftime("%H:%M", time.localtime(e.time)), e.title, _status(e)))
    return "\n".join(lines)


def cli(limit: int = 50) -> int:
    """`zeta --actions`: the latest entries, newest first."""
    entries = recent(limit)
    if not entries:
        print(tr("ZETA hasn't done anything on this computer yet."))
        return 0
    for e in entries:
        text = "%s  %s%s" % (time.strftime("%Y-%m-%d %H:%M", time.localtime(e.time)), e.title, _status(e))
        if e.undo_label:
            text += "  [" + tr("can be undone: {what}").format(what=e.undo_label) + "]"
        print(text)
    print(tr("To undo the last action, say or type “undo”."))
    return 0


def undo_plan(plan: str):
    """Undoes every step of a plan that can still be undone, the last step
    first (the order that puts things back as they were). A step that
    cannot be undone does not stop the others: the answer tells each."""
    from .capabilities import Outcome
    steps = [e for e in plan_entries(plan) if e.undo_label is not None]
    if not steps:
        return Outcome(False, tr("Nothing in that plan can be undone."))
    lines, done = [], 0
    for e in reversed(steps):
        r = undo(e.id)
        done += bool(r.ok)
        first = (r.message or "").strip().splitlines()
        lines.append(("✓ " if r.ok else "✗ ") + tr("Step {n}: {result}").format(
            n=e.step, result=first[0] if first else ""))
    head = ntr("I undid {n} step of the plan:", "I undid {n} steps of the plan:", done).format(n=done) \
        if done else tr("I couldn't undo the plan:")
    return Outcome(done > 0, "\n".join([head] + lines))


def undo_step(number: int, plan: str | None = None):
    """Undoes one step (from 1; 0 or less: the last one) of the newest plan."""
    from .capabilities import Outcome
    plan = plan or latest_plan()
    if not plan:
        return Outcome(False, tr("There's no plan from the last 10 minutes."))
    entries = plan_entries(plan)
    if number <= 0 and entries:
        number = max(e.step for e in entries)
    e = next((x for x in entries if x.step == number), None)
    if e is None:
        return Outcome(False, tr("Step {n} didn't change anything I can undo.").format(n=number))
    if e.undone:
        return Outcome(False, tr("Step {n} has already been undone.").format(n=number))
    if e.undo_label is None:
        return Outcome(False, tr("Step {n} can't be undone.").format(n=number))
    return undo(e.id)
