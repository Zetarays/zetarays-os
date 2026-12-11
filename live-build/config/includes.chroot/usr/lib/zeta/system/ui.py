# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA's hands in the other apps (5.0): their buttons, menus, fields and
text, through the accessibility bus (AT-SPI), the same way a screen reader
sees them. Nothing is guessed from pixels: a button is pressed by its name.

The work runs in a separate process (this file, run as a program) with a
time limit: an app that does not answer can never freeze ZETA, and the
accessibility library never shares the process with ZETA's own window.

    call(command, window, **arguments) -> dict

  find     name=...           the control that best matches a name
  press    name=..., path=... presses it (path: the one `find` returned, so
                              exactly the control that was confirmed)
  field    name=...           the text field that best matches a name, and its text
  focus    name=...           puts the cursor in it (then the text is typed:
                              Firefox and Thunderbird take only typed text)
  fill     name=..., text=... sets its text directly (apps that allow it)
                              Never a password field.
  controls                    the buttons and fields that can be used now
  text                        the text of the window, in reading order

`window` is a Hyprland client (reading.target_window()): its process and
title pick the app and its window on the bus. Firefox and Thunderbird take
part only when the bus is on at their start (toolkit-accessibility, image
default); GTK apps always do. A terminal (foot) shows nothing: the terminal
skill covers it.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import unicodedata

SECONDS = 8                      # the whole job, at most
NODES = 6000                     # a web page can have tens of thousands of nodes
TEXT_CHARS = 20000


class UIError(Exception):
    pass


def call(command: str, window: dict | None, **arguments) -> dict:
    """Runs one job in a separate process; a dict with "ok" (and "error" in
    plain words when it failed)."""
    if not window or not window.get("pid"):
        return {"ok": False, "error": "no-window"}
    job = {"command": command, "pid": int(window["pid"]), "title": str(window.get("title") or ""),
           "class": str(window.get("class") or "")}
    job.update(arguments)
    try:
        r = subprocess.run([sys.executable or "/usr/bin/python3", os.path.abspath(__file__)],
                           input=json.dumps(job), capture_output=True, text=True, timeout=SECONDS + 2)
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "timeout"}
    except OSError:
        return {"ok": False, "error": "unavailable"}
    try:
        out = json.loads(r.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return {"ok": False, "error": "unavailable"}
    return out if isinstance(out, dict) else {"ok": False, "error": "unavailable"}


def norm(text: str) -> str:
    """A name as compared: lowercase, no accents, no mnemonic underscore, no
    «…» and no final colon."""
    t = unicodedata.normalize("NFD", str(text or "").replace("_", "").replace("&", ""))
    t = "".join(c for c in t if unicodedata.category(c) != "Mn").casefold()
    t = t.replace("…", " ").replace("...", " ").replace("’", "'")
    return " ".join(t.split()).strip(" :.«»\"“”'")


def score(query: str, name: str) -> int:
    """How well a control's name matches what the user said (0: not at all)."""
    q, n = norm(query), norm(name)
    if not q or not n:
        return 0
    if q == n:
        return 100
    if n.startswith(q + " ") or n.startswith(q):
        return 80 if n.startswith(q + " ") else 60
    words = n.split()
    if q in words or (" " in q and (" " + q + " ") in (" " + n + " ")):
        return 55
    if len(q) >= 4 and q in n:
        return 40
    return 0


# ======================================================== the worker process
def _worker(job: dict) -> dict:
    import gi
    gi.require_version("Atspi", "2.0")
    from gi.repository import Atspi

    R, ST = Atspi.Role, Atspi.StateType
    deadline = time.monotonic() + SECONDS
    try:
        Atspi.set_timeout(1500, 3000)
    except Exception:  # noqa: BLE001 - older libraries: their default timeout
        pass

    PRESSABLE = {R.PUSH_BUTTON: 0, R.TOGGLE_BUTTON: 1, R.MENU_ITEM: 2, R.CHECK_MENU_ITEM: 2,
                 R.RADIO_MENU_ITEM: 2, R.LINK: 3, R.PAGE_TAB: 4, R.CHECK_BOX: 5, R.RADIO_BUTTON: 5,
                 R.MENU: 6, R.LIST_ITEM: 7, R.TREE_ITEM: 7, R.TABLE_CELL: 8}
    FIELDS = {R.ENTRY, R.TEXT, R.PASSWORD_TEXT, R.SPIN_BUTTON, R.COMBO_BOX}
    for extra in ("PUSH_BUTTON_MENU", "BUTTON"):
        if hasattr(R, extra):
            PRESSABLE.setdefault(getattr(R, extra), 0)
    SKIP_TEXT = {R.MENU_BAR, R.TOOL_BAR, R.MENU, R.POPUP_MENU, R.PASSWORD_TEXT}

    def states(a):
        try:
            return a.get_state_set()
        except Exception:  # noqa: BLE001
            return None

    def has(st, s):
        return st is not None and st.contains(s)

    def name_of(a):
        try:
            n = a.get_name() or ""
        except Exception:  # noqa: BLE001
            n = ""
        if not n.strip():
            try:
                for rel in a.get_relation_set() or []:
                    if rel.get_relation_type() == Atspi.RelationType.LABELLED_BY and rel.get_n_targets():
                        n = rel.get_target(0).get_name() or ""
                        break
            except Exception:  # noqa: BLE001
                pass
        if not n.strip():
            try:
                attrs = a.get_attributes() or {}
                n = attrs.get("placeholder-text") or attrs.get("placeholder") or ""
            except Exception:  # noqa: BLE001
                pass
        if not n.strip():
            try:
                n = a.get_description() or ""
            except Exception:  # noqa: BLE001
                pass
        return " ".join(n.split())

    def role(a):
        try:
            return a.get_role()
        except Exception:  # noqa: BLE001
            return None

    def children(a):
        try:
            n = min(a.get_child_count(), 400)
        except Exception:  # noqa: BLE001
            return
        for i in range(n):
            try:
                c = a.get_child_at_index(i)
            except Exception:  # noqa: BLE001
                c = None
            if c is not None:
                yield i, c

    # The interfaces are called through their classes (Atspi.Text.get_text(a, ...)):
    # a.get_text_iface() returns the same object, where get_text() is the old
    # Accessible method without arguments, and the text read was always empty.
    def ifaces(a):
        try:
            return set(a.get_interfaces() or [])
        except Exception:  # noqa: BLE001
            return set()

    def text_of(a, limit=TEXT_CHARS):
        if "Text" not in ifaces(a):
            return None
        try:
            n = Atspi.Text.get_character_count(a)
            return (Atspi.Text.get_text(a, 0, min(n, limit)) or "").replace("\ufffc", "")
        except Exception:  # noqa: BLE001
            return None

    def editable(a):
        return "EditableText" in ifaces(a)

    # ---- the app and its window
    desktop = Atspi.get_desktop(0)
    app = None
    cls = norm(job.get("class"))
    for _i, a in children(desktop):
        try:
            pid = a.get_process_id()
        except Exception:  # noqa: BLE001
            pid = -1
        if pid == job["pid"]:
            app = a
            break
    if app is None:
        for _i, a in children(desktop):
            if cls and norm(a.get_name()) and (norm(a.get_name()) in cls or cls in norm(a.get_name())):
                app = a
                break
    if app is None:
        return {"ok": False, "error": "no-app"}
    title = norm(job.get("title"))
    frames = list(children(app))
    if not frames:
        return {"ok": False, "error": "no-app"}

    def frame_rank(item):
        _i, f = item
        n, st = norm(name_of(f)), states(f)
        r = 0
        if title and n and (n == title or n in title or title in n):
            r += 2
        if has(st, ST.ACTIVE):
            r += 1
        if has(st, ST.SHOWING):
            r += 1
        return -r

    frames.sort(key=frame_rank)
    root_index, root = frames[0]
    # GTK marks what is on screen as SHOWING; Firefox and Thunderbird under
    # Wayland do not (they cannot know their place on screen) and mark it
    # VISIBLE only: then VISIBLE is what counts
    on_screen = ST.SHOWING
    if not any(has(states(c), ST.SHOWING) for _i, c in children(root)):
        on_screen = ST.VISIBLE

    # ---- walking the window
    def walk(top, want_hidden=False, state=None):
        """(path, node) in reading order, only what is on screen (or, with
        state=VISIBLE, everything not hidden: a whole web page)."""
        need = state or on_screen
        stack = [((), top)]
        seen = 0
        while stack and seen < NODES and time.monotonic() < deadline:
            path, a = stack.pop()
            seen += 1
            st = states(a)
            if not want_hidden and path and not has(st, need):
                continue
            yield path, a
            kids = list(children(a))
            for i, c in reversed(kids):
                stack.append((path + (i,), c))

    def at(path):
        a = root
        for i in path:
            a = a.get_child_at_index(i)
            if a is None:
                return None
        return a

    def usable(st):
        return has(st, ST.SENSITIVE) or has(st, ST.ENABLED)

    def best_control(query, kinds):
        found = []
        for path, a in walk(root):
            r = role(a)
            if r not in kinds:
                continue
            n = name_of(a)
            s = score(query, n)
            if s:
                pri = kinds[r] if isinstance(kinds, dict) else 0
                found.append((s * 10 - pri, path, a, n, r))
        found.sort(key=lambda x: -x[0])
        return found

    def described(item):
        _s, path, a, n, r = item
        st = states(a)
        try:
            rn = a.get_role_name()
        except Exception:  # noqa: BLE001
            rn = ""
        return {"name": n, "role": rn, "path": list(path), "enabled": usable(st),
                "password": r == R.PASSWORD_TEXT, "app": app.get_name() or ""}

    cmd = job["command"]
    if cmd in ("find", "press"):
        path = job.get("path")
        if cmd == "press" and isinstance(path, list):
            a = at(path)
            if a is None or norm(name_of(a)) != norm(job.get("name")):
                return {"ok": False, "error": "changed"}
            item = (0, tuple(path), a, name_of(a), role(a))
        else:
            found = best_control(job.get("name", ""), PRESSABLE)
            if not found:
                near = sorted({name_of(a) for _p, a in walk(root) if role(a) in PRESSABLE and name_of(a)})
                return {"ok": False, "error": "not-found", "near": near[:12]}
            item = found[0]
        out = described(item)
        if cmd == "find":
            return dict(out, ok=True)
        if not out["enabled"]:
            return dict(out, ok=False, error="disabled")
        a = item[2]
        try:
            if "Action" not in ifaces(a) or Atspi.Action.get_n_actions(a) < 1:
                return dict(out, ok=False, error="no-action")
            done = Atspi.Action.do_action(a, 0)
        except Exception as e:  # noqa: BLE001
            return dict(out, ok=False, error="failed", detail=str(e)[:200])
        return dict(out, ok=bool(done))

    if cmd in ("field", "fill", "focus"):
        found = best_control(job.get("name", ""), {k: 0 for k in FIELDS})
        if not found:
            near = sorted({name_of(a) for _p, a in walk(root) if role(a) in FIELDS and name_of(a)})
            return {"ok": False, "error": "not-found", "near": near[:12]}
        item = found[0]
        out = described(item)
        a = item[2]
        if out["password"]:
            return dict(out, ok=False, error="password")
        if not editable(a):
            # a combo box (Firefox's address bar): its editable entry inside
            inner = next((c for _p, c in walk(a, True) if c is not a and editable(c)), None)
            a = inner or a
        if role(a) == R.PASSWORD_TEXT:
            return dict(out, ok=False, error="password")

        def current():
            return text_of(a, 20000) or ""

        out["old"] = current()[:2000]
        if cmd == "field":
            return dict(out, ok=True)
        if not out["enabled"]:
            return dict(out, ok=False, error="disabled")
        if cmd == "focus":
            # the cursor in the field, so that the text can be typed in it
            # (Firefox and Thunderbird take only typed text as the user's)
            try:
                if "Component" in ifaces(a):
                    Atspi.Component.grab_focus(a)
            except Exception:  # noqa: BLE001
                pass
            for _n in range(15):
                if has(states(a), ST.FOCUSED):
                    return dict(out, ok=True)
                time.sleep(0.1)
            return dict(out, ok=False, error="no-focus")
        text = str(job.get("text") or "")
        try:
            ok = editable(a) and bool(Atspi.EditableText.set_text_contents(a, text))
        except Exception:  # noqa: BLE001
            ok = False
        ok = ok and current() == text
        return dict(out, ok=ok, error=None if ok else "read-only")

    if cmd == "controls":
        buttons, fields = [], []
        for _path, a in walk(root):
            r = role(a)
            if r in PRESSABLE and r not in (R.LIST_ITEM, R.TREE_ITEM, R.TABLE_CELL):
                n = name_of(a)
                if n and usable(states(a)) and n not in buttons:
                    buttons.append(n)
            elif r in FIELDS and r != R.PASSWORD_TEXT:
                n = name_of(a)
                if n and n not in fields:
                    fields.append(n)
        return {"ok": True, "app": app.get_name() or "", "buttons": buttons[:40], "fields": fields[:20]}

    if cmd == "text":
        lines, size, skip_under = [], 0, None
        # the whole document, also what is scrolled away («summarize this page»)
        for path, a in walk(root, state=ST.VISIBLE):
            if skip_under is not None and path[:len(skip_under)] == skip_under:
                continue
            skip_under = None
            r = role(a)
            if r in SKIP_TEXT:
                skip_under = path
                continue
            piece = text_of(a) or ""
            if not piece and r in (R.LABEL, R.HEADING, R.STATIC, R.TABLE_CELL, R.LIST_ITEM):
                piece = name_of(a)
            piece = " ".join(piece.replace("￼", " ").split())
            if piece and (not lines or lines[-1] != piece):
                lines.append(piece)
                size += len(piece) + 1
                if size >= TEXT_CHARS:
                    break
        return {"ok": True, "app": app.get_name() or "", "title": name_of(root), "text": "\n".join(lines)[:TEXT_CHARS]}

    return {"ok": False, "error": "unknown-command"}


if __name__ == "__main__":
    try:
        result = _worker(json.loads(sys.stdin.read() or "{}"))
    except Exception as e:  # noqa: BLE001 - always one JSON line, never a traceback
        result = {"ok": False, "error": "unavailable", "detail": str(e)[:200]}
    print(json.dumps(result, ensure_ascii=False))
