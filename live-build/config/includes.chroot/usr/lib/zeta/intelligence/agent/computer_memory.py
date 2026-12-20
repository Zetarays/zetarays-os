# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA uses the computer (6.0): what ZETA remembers between sessions.

Two things, all local, in one private file
(~/.local/share/zeta/computer-memory.json, 0600), never written or read in
guest mode or while memory is paused (memory.paused):

App notes. The user's short facts about an app ("the Save button is in the
⋮ menu"), added in Settings › AI › ZETA uses the computer: at most
NOTES_PER_APP per app and MAX_APPS apps (the app noted longest ago is
dropped first). A session reads only the notes of the app in front
(notes(app) is computer.run's app_notes), never the others. Text that looks
like a password or a card number is never kept (computer.looks_secret).

Learned routines. A session that reached its goal leaves its steps
(computer.Result.trace: computer.routine_step dicts, a command line with
elements by name and the window class it ran in); record() keeps them with
the window class in front at the start (none when the first step opens an
app) and the goal as a pattern. match(goal, app) gives them back for
computer.run(routine=...), which repeats them without the planner, each one
checked like a model's line, and hands over to the model at the first one
that does not fit; used() and missed() count how it went, and a routine that
stops fitting MAX_MISSES times in a row is dropped. again() gives the last
one, for "again".

Privacy of typed text: kept only when the user wrote it in the goal itself,
and then as a slot of the pattern, never as text. "search black cats in
Firefox" that typed "black cats" keeps «search {1} in firefox» and «type
"{1}"»; "search dogs in Firefox" then repeats it typing "dogs". Any other
text (typed, or an argument of a `do` line) is kept as a placeholder step,
which always goes back to the model. The goal's other words are the
pattern: Settings shows every routine, renames and deletes it.

Nothing here runs on its own: no thread, no timer; the file is read when a
session starts or Settings opens it.
"""
from __future__ import annotations

import os
import re
import secrets
import time

from . import state as S

PATH = os.path.expanduser("~/.local/share/zeta/computer-memory.json")
VERSION = 1
NOTES_PER_APP = 5
MAX_APPS = 10
NOTE_CHARS = 160
MAX_ROUTINES = 30
MAX_STEPS = 40                      # computer.MAX_STEPS: a longer session is not kept
MAX_MISSES = 3                      # replays in a row that stopped fitting: the routine is dropped
NAME_CHARS = 80
MIN_LITERAL = 3                     # letters of the pattern outside its slots
END_MARKS = " .,:;!?"
ARGS = "args."                      # a slot in an argument of `do TOOL`: "args.<name>"


# ================================================================ the file
def _paused() -> bool:
    from .. import memory
    return memory.paused()


def _load(path: str = "") -> dict:
    from system import load_json
    data = load_json(path or PATH, {})
    notes = data.get("notes") if isinstance(data.get("notes"), dict) else {}
    routines = data.get("routines") if isinstance(data.get("routines"), list) else []
    return {"version": VERSION,
            "notes": {k: v for k, v in notes.items() if isinstance(k, str) and _valid_app_notes(v)},
            "routines": [r for r in routines if _valid_routine(r)]}


def _save(data: dict, path: str = "") -> bool:
    from system import save_json
    try:
        save_json(path or PATH, data, perms=0o600, folder_mode=0o700, ensure_ascii=False)
        return True
    except OSError:
        return False


class _changing:
    """Read, change and save the file under its lock (Settings and ZETA may
    write it at the same time): `with _changing(path) as data: ...`. Not
    saved when the block raises or sets data["_keep"] = True."""

    def __init__(self, path: str = ""):
        from system import locked
        self.path = path or PATH
        self.lock = locked(self.path)
        self.data = None

    def __enter__(self) -> dict:
        self.lock.__enter__()
        self.data = _load(self.path)
        return self.data

    def __exit__(self, kind, error, trace):
        try:
            if kind is None and not self.data.pop("_keep", False):
                _save(self.data, self.path)
        finally:
            self.lock.__exit__(kind, error, trace)
        return False


def _valid_app_notes(v) -> bool:
    return isinstance(v, dict) and isinstance(v.get("notes"), list) and \
        all(isinstance(n, str) for n in v["notes"])


def _valid_routine(r) -> bool:
    return isinstance(r, dict) and isinstance(r.get("id"), str) and isinstance(r.get("pattern"), list) \
        and all(isinstance(p, (str, int)) for p in r["pattern"]) and isinstance(r.get("steps"), list) \
        and all(isinstance(s, dict) and isinstance(s.get("line"), str) for s in r["steps"])


# ================================================================ words
def app_key(app: str) -> str:
    """How an app is compared: its name or class, folded."""
    return S.norm(app)


def _one_line(text, limit: int) -> str:
    return " ".join(str(text or "").split())[:limit]


def normalized(text: str):
    """(the text folded, with single spaces and no marks at the ends, and
    for each of its characters the index of the character of `text` it
    comes from): the slots of a pattern are read back from the original."""
    out, where = [], []
    for i, ch in enumerate(str(text or "")):
        if ch.isspace():
            if out and out[-1] != " ":
                out.append(" ")
                where.append(i)
            continue
        for f in S.fold(ch):
            out.append(f)
            where.append(i)
    start, end = 0, len(out)
    while start < end and out[start] in END_MARKS:
        start += 1
    while end > start and out[end - 1] in END_MARKS:
        end -= 1
    return "".join(out[start:end]), where[start:end]


def _secret(text: str) -> bool:
    from .computer import looks_secret
    return looks_secret(text)


# ================================================================ app notes
def add_note(app: str, text: str, path: str = "") -> bool:
    """Keep a note about `app`; False when it is empty, looks secret, is
    already there, or nothing may be remembered now."""
    note, key = _one_line(text, NOTE_CHARS), app_key(app)
    if not note or not key or _secret(note) or _paused():
        return False
    with _changing(path) as data:
        entry = data["notes"].setdefault(key, {"name": _one_line(app, NAME_CHARS), "notes": []})
        if any(normalized(n)[0] == normalized(note)[0] for n in entry["notes"]):
            data["_keep"] = True
            return False
        entry["notes"] = (entry["notes"] + [note])[-NOTES_PER_APP:]
        entry["t"] = time.time()
        keep = sorted(data["notes"], key=lambda k: data["notes"][k].get("t") or 0)[-MAX_APPS:]
        data["notes"] = {k: data["notes"][k] for k in keep}
    return True


def notes(app: str, path: str = "") -> list:
    """The notes about `app` (the app in front), oldest first."""
    key = app_key(app)
    if not key or _paused():
        return []
    entry = _load(path)["notes"].get(key)
    return list(entry["notes"]) if entry else []


def forget_notes(app: str, index: int | None = None, path: str = "") -> bool:
    """Forget one note of `app` (its index in notes()) or all of them."""
    key = app_key(app)
    with _changing(path) as data:
        entry = data["notes"].get(key)
        if entry is None or (index is not None and not 0 <= index < len(entry["notes"])):
            data["_keep"] = True
            return False
        if index is None or len(entry["notes"]) == 1:
            del data["notes"][key]
        else:
            entry["notes"].pop(index)
    return True


def all_notes(path: str = "") -> list:
    """[(app name, [notes])] for Settings, the app used last first."""
    entries = sorted(_load(path)["notes"].values(), key=lambda e: -(e.get("t") or 0))
    return [(e.get("name") or "?", list(e["notes"])) for e in entries]


# ================================================================ routines: patterns
def _slots(goal_norm: str, texts) -> list:
    """The texts that the goal itself contains (whole words), longest
    first, each once: [(normalized text, start, end)] without overlaps."""
    found, taken = [], []
    for t in sorted({normalized(t)[0] for t in texts if isinstance(t, str)}, key=len, reverse=True):
        if not t:
            continue
        for m in re.finditer(r"(?<!\w)%s(?!\w)" % re.escape(t), goal_norm):
            if all(m.end() <= a or m.start() >= b for a, b in taken):
                found.append((t, m.start(), m.end()))
                taken.append((m.start(), m.end()))
                break
    return sorted(found, key=lambda f: f[1])


def pattern_of(goal: str, texts=()) -> tuple:
    """(the goal as a pattern: a list of literal parts and slot numbers,
    {normalized text: slot number}); the pattern is [] when the goal has
    too few letters of its own outside the slots."""
    g, _where = normalized(goal)
    parts, numbers, pos = [], {}, 0
    for t, a, b in _slots(g, texts):
        if a > pos:
            parts.append(g[pos:a])
        numbers[t] = len(numbers) + 1
        parts.append(numbers[t])
        pos = b
    if pos < len(g):
        parts.append(g[pos:])
    literal = "".join(p for p in parts if isinstance(p, str))
    if sum(c.isalpha() for c in literal) < MIN_LITERAL:
        return [], {}
    return parts, numbers


def _regex(parts) -> re.Pattern:
    return re.compile("".join(re.escape(p) if isinstance(p, str) else "(.+?)" for p in parts))


def _values(parts, goal: str):
    """The slot values of `goal` for a pattern (as the user wrote them), or
    None when the goal does not fit it."""
    g, where = normalized(goal)
    m = _regex(parts).fullmatch(g)
    if m is None:
        return None
    raw = str(goal or "")
    return [raw[where[m.start(k)]:where[m.end(k) - 1] + 1] for k in range(1, (m.lastindex or 0) + 1)]


def _display(parts) -> str:
    return _one_line("".join(p if isinstance(p, str) else "…" for p in parts), NAME_CHARS)


# ================================================================ routines: the steps
def _fields(action) -> dict:
    """The texts of an action that may be private: {"text": ...} of a type
    line, {"args.<name>": ...} of the string arguments of a do line."""
    out = {"text": action["text"]} if isinstance(action.get("text"), str) and action["verb"] == "type" else {}
    if action["verb"] == "do":
        out.update({ARGS + k: v for k, v in (action.get("args") or {}).items() if isinstance(v, str)})
    return out


def _set(action, field: str, value) -> None:
    if field.startswith(ARGS):
        action["args"] = dict(action.get("args") or {}, **{field[len(ARGS):]: value})
    else:
        action[field] = value


def _placeholder(step: dict, verb: str) -> dict:
    """A step whose text is not kept: computer.replayable never repeats it."""
    return {"line": "%s …" % verb, "app": step.get("app") or "", "placeholder": True}


def _template(step: dict, numbers: dict):
    """The learned step as kept: each private text replaced by its slot
    number ("slots": {field: n}), or a placeholder step when a text is not
    one of the goal's; None for a step that is no command line."""
    from . import computer as C
    if not isinstance(step, dict) or not isinstance(step.get("line"), str):
        return None
    if step.get("placeholder"):
        return _placeholder(step, step["line"].split(" ", 1)[0])
    try:
        action = C.parse_line(step["line"])
    except C.GrammarError:
        return None
    slots = {}
    for field, text in _fields(action).items():
        n = numbers.get(normalized(text)[0])
        if not n:
            return _placeholder(step, action["verb"])
        slots[field] = n
        _set(action, field, "{%d}" % n)
    out = {"line": C.line_of(action) if slots else step["line"], "app": str(step.get("app") or "")}
    if slots:
        out["slots"] = slots
    return out


def _filled(step: dict, values: list) -> dict:
    """A kept step for computer.run: its slots filled with this goal's words."""
    from . import computer as C
    out = {k: v for k, v in step.items() if k != "slots"}
    if not step.get("slots"):
        return out
    action = C.parse_line(step["line"])
    for field, n in step["slots"].items():
        _set(action, field, values[n - 1] if 0 < n <= len(values) else "")
    out["line"] = C.line_of(action)
    return out


def _texts(steps) -> list:
    from . import computer as C
    out = []
    for step in steps:
        try:
            out += list(_fields(C.parse_line(step["line"])).values())
        except (C.GrammarError, KeyError, TypeError):
            continue
    return out


# ================================================================ routines: keeping and finding
def record(goal: str, app: str, trace, path: str = "") -> dict | None:
    """Keep the learned steps of a session that reached `goal` (trace:
    computer.Result.trace), started with the window of class `app` in
    front. The same goal pattern in the same app replaces the older
    routine (its name stays, if the user renamed it). The routine kept, or
    None (nothing to keep, a session too long, or memory paused)."""
    steps = [s for s in trace or () if isinstance(s, dict) and isinstance(s.get("line"), str)]
    if not steps or len(steps) > MAX_STEPS or _paused():
        return None
    parts, numbers = pattern_of(goal, _texts(steps))
    if not parts:
        return None
    kept = [t for t in (_template(s, numbers) for s in steps) if t is not None]
    if len(kept) != len(steps):
        return None
    key = "" if kept[0]["line"].lower().startswith("open ") else app_key(app)
    now = time.time()
    with _changing(path) as data:
        old = next((r for r in data["routines"] if r.get("app") == key and r["pattern"] == parts), None)
        routine = {"id": (old or {}).get("id") or secrets.token_hex(4),
                   "name": (old or {}).get("name") or _display(parts),
                   "app": key, "app_name": _one_line(app, NAME_CHARS), "pattern": parts,
                   "steps": kept, "created": (old or {}).get("created") or now, "used": now,
                   "uses": int((old or {}).get("uses") or 0), "misses": 0}
        rest = sorted((r for r in data["routines"] if r is not old), key=lambda r: r.get("used") or 0)
        data["routines"] = rest[-(MAX_ROUTINES - 1):] + [routine]
    _remember_last(routine["id"], _values(parts, goal) or [])
    return routine


_last = {}                          # the routine kept or used last, in this process only


def _remember_last(rid: str, values: list) -> None:
    _last.clear()
    _last.update(id=rid, values=list(values))


def _ready(routine: dict, values: list) -> dict:
    """{"id", "name", "steps"}: the steps for computer.run(routine=...)."""
    return {"id": routine["id"], "name": routine.get("name") or _display(routine["pattern"]),
            "steps": [_filled(s, values) for s in routine["steps"]]}


def match(goal: str, app: str, path: str = "") -> dict | None:
    """The routine for `goal` with a window of class `app` in front (the
    one used last when several fit), its slots filled from this goal; None
    when there is none."""
    if _paused():
        return None
    key, best = app_key(app), None
    for r in _load(path)["routines"]:
        if r.get("app") not in ("", key):
            continue
        values = _values(r["pattern"], goal)
        if values is not None and (best is None or (r.get("used") or 0) > (best[0].get("used") or 0)):
            best = (r, values)
    if best is None:
        return None
    _remember_last(best[0]["id"], best[1])
    return _ready(*best)


def again(path: str = "") -> dict | None:
    """The routine kept or matched last in this ZETA, for "again"."""
    if not _last or _paused():
        return None
    r = next((r for r in _load(path)["routines"] if r["id"] == _last["id"]), None)
    return _ready(r, _last["values"]) if r else None


def used(rid: str, path: str = "") -> None:
    """Repeated to the goal: used now, once more, misses forgotten."""
    with _changing(path) as data:
        for r in data["routines"]:
            if r["id"] == rid:
                r.update(used=time.time(), uses=int(r.get("uses") or 0) + 1, misses=0)


def missed(rid: str, path: str = "") -> None:
    """A step did not fit the screen: after MAX_MISSES in a row the routine
    is dropped (a session that then reaches the goal keeps a new one)."""
    with _changing(path) as data:
        for r in data["routines"]:
            if r["id"] == rid:
                r["misses"] = int(r.get("misses") or 0) + 1
        data["routines"] = [r for r in data["routines"] if int(r.get("misses") or 0) < MAX_MISSES]
    if _last.get("id") == rid and not any(r["id"] == rid for r in _load(path)["routines"]):
        _last.clear()


# ================================================================ routines: Settings
def routines(path: str = "") -> list:
    """[{id, name, app_name, steps, uses, used}] for Settings, newest first."""
    out = [{"id": r["id"], "name": r.get("name") or _display(r["pattern"]),
            "app_name": r.get("app_name") or "", "steps": len(r["steps"]),
            "uses": int(r.get("uses") or 0), "used": r.get("used") or 0}
           for r in _load(path)["routines"]]
    return sorted(out, key=lambda r: -r["used"])


def rename(rid: str, name: str, path: str = "") -> bool:
    name = _one_line(name, NAME_CHARS)
    with _changing(path) as data:
        r = next((r for r in data["routines"] if r["id"] == rid), None)
        if r is None or not name:
            data["_keep"] = True
            return False
        r["name"] = name
    return True


def delete(rid: str, path: str = "") -> bool:
    with _changing(path) as data:
        before = len(data["routines"])
        data["routines"] = [r for r in data["routines"] if r["id"] != rid]
        if len(data["routines"]) == before:
            data["_keep"] = True
            return False
    if _last.get("id") == rid:
        _last.clear()
    return True
