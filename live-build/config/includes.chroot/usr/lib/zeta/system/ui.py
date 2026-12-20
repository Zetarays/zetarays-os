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
  focus    name=... or path=... puts the cursor in it (then the text is typed:
                              Firefox and Thunderbird take only typed text)
  fill     name=..., text=... sets its text directly (apps that allow it)
                              Never a password field.
  insert   path=..., name=..., text=...  inserts the text at the cursor of
                              that field (6.0, "ZETA uses the computer"
                              without the keyboard). Never a password field.
  select   path=..., name=...  puts the cursor in that field and selects its
                              whole text, then reads the selection back:
                              "not-selected" unless it is exactly the whole
                              text (6.0: what Drive types then replaces it all)
  replace  path=..., name=..., text=...  the same check, then the field's
                              text becomes `text`, read back (6.0, Background)
  controls                    the buttons and fields that can be used now
  text                        the text of the window, in reading order
  items                       (6.0) what can be used on screen, each with its
                              role, name, state words and box (window
                              coordinates, see system/computer_io.py), plus
                              the frame's own box and a short visible text;
                              in a browser also "url" and "doc_path": the
                              address of the web page on screen (its
                              DocURL) and where that page is in the tree
  page                        (6.0) the web page on screen as "items" gives
                              it, read whole (music_streaming.py): "url",
                              "doc_path", "items", "text"

A `path` is the one `find` or `items` returned; with it a job checks that
the control still has the same name ("changed" otherwise), so exactly the
control that was seen or confirmed is used.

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
ITEMS = 400                      # "items": at most this many (computer_io keeps the best)
ITEM_TEXT_CHARS = 1500           # "items": the short visible text
ITEM_VALUE_CHARS = 80            # "items": the text shown in a field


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
        except Exception:  # noqa: BLE001 - an accessible of a closing app: no states
            return None

    def has(st, s):
        return st is not None and s is not None and st.contains(s)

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
            except Exception:  # noqa: BLE001 - an accessible of a closing app: no label
                pass
        if not n.strip():
            try:
                attrs = a.get_attributes() or {}
                n = attrs.get("placeholder-text") or attrs.get("placeholder") or ""
            except Exception:  # noqa: BLE001 - an accessible of a closing app: no placeholder
                pass
        if not n.strip():
            try:
                n = a.get_description() or ""
            except Exception:  # noqa: BLE001 - an accessible of a closing app: no description
                pass
        return " ".join(n.split())

    def role(a):
        try:
            return a.get_role()
        except Exception:  # noqa: BLE001 - an accessible of a closing app: no role
            return None

    def children(a):
        try:
            n = min(a.get_child_count(), 400)
        except Exception:  # noqa: BLE001 - an accessible of a closing app: no children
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
        except Exception:  # noqa: BLE001 - an accessible of a closing app: no text
            return None

    def editable(a):
        return "EditableText" in ifaces(a)

    def extents(a):
        """[x, y, w, h] in the window's coordinates, None without a box."""
        if "Component" not in ifaces(a):
            return None
        try:
            r = Atspi.Component.get_extents(a, Atspi.CoordType.WINDOW)
        except Exception:  # noqa: BLE001 - an accessible of a closing app: no place
            return None
        return [int(r.x), int(r.y), int(r.width), int(r.height)]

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

    SEEN_STATES = (("focused", ST.FOCUSED), ("checked", ST.CHECKED), ("selected", ST.SELECTED),
                   ("expanded", ST.EXPANDED))
    CONTEXT = {R.LABEL, R.HEADING, R.STATIC, R.PARAGRAPH}

    def state_words(st, r):
        words = [w for w, s in SEEN_STATES if has(st, s)]
        if not usable(st):
            words.append("disabled")
        if r == R.PASSWORD_TEXT:
            words.append("password")
        elif r in FIELDS and has(st, ST.EDITABLE):
            words.append("editable")
            if has(st, getattr(ST, "SINGLE_LINE", None)):
                # a one-line entry: shift+Return there may submit its form
                # (computer._newline)
                words.append("single-line")
        return " ".join(words)

    def item_rank(r):
        """Lower is more useful: fields, buttons, menus, links and tabs,
        check boxes, list rows, table cells, sliders."""
        if r in FIELDS:
            return 0
        return PRESSABLE.get(r, 6)

    def doc_url(a):
        """The address of a web page (Firefox: the DocURL attribute)."""
        for getter in ("get_document_attribute_value", "get_attribute_value"):
            try:
                url = getattr(Atspi.Document, getter)(a, "DocURL")
            except Exception:  # noqa: BLE001 - an older library, or a page that is closing
                continue
            if url:
                return str(url)
        return ""

    WEB_PAGE = getattr(R, "DOCUMENT_WEB", None)

    def item_of(p, a, r, frame):
        """One control as "items" lists it; None without a box."""
        box = extents(a)
        if not box or box[2] < 1 or box[3] < 1:
            return None
        st = states(a)
        try:
            rn = a.get_role_name() or ""
        except Exception:  # noqa: BLE001
            rn = ""
        item = {"path": list(p), "role": rn, "name": name_of(a)[:120],
                "state": state_words(st, r), "rank": item_rank(r),
                "box": [box[0] - frame[0], box[1] - frame[1], box[2], box[3]]}
        if r in FIELDS and r != R.PASSWORD_TEXT:
            value = " ".join((text_of(a, ITEM_VALUE_CHARS) or "").split())
            if value:
                item["value"] = value
        return item

    def collect(nodes, frame):
        """(items, text lines) of (path, node) pairs, as "items" gives them."""
        items, lines, size = [], [], 0
        for p, a in nodes:
            r = role(a)
            if (r in PRESSABLE or r in FIELDS or r == R.SLIDER) and len(items) < ITEMS:
                item = item_of(p, a, r, frame)
                if item:
                    items.append(item)
            elif r in CONTEXT and size < ITEM_TEXT_CHARS:
                piece = " ".join((name_of(a) or text_of(a, 300) or "").split())
                if piece and (not lines or lines[-1] != piece):
                    lines.append(piece)
                    size += len(piece) + 1
            if len(items) >= ITEMS and size >= ITEM_TEXT_CHARS:
                break
        return items, lines

    def first_page():
        """(path, node, address) of the web page on screen, None without one."""
        if WEB_PAGE is None:
            return None
        for p, a in walk(root):
            if role(a) == WEB_PAGE and "Document" in ifaces(a):
                url = doc_url(a)
                if url:
                    return p, a, url
        return None

    def items_on_screen():
        """What can be used on screen (computer_io numbers and keeps the
        best of them) and the short visible text around it."""
        frame = extents(root) or [0, 0, 0, 0]
        page = {}

        def nodes():
            for p, a in walk(root):
                if WEB_PAGE is not None and not page and role(a) == WEB_PAGE and "Document" in ifaces(a):
                    url = doc_url(a)
                    if url:
                        page.update(url=url, doc_path=list(p))
                yield p, a
        items, lines = collect(nodes(), frame)
        return dict(page, ok=True, app=app.get_name() or "", title=name_of(root), frame=frame,
                    items=items, text="\n".join(lines)[:ITEM_TEXT_CHARS])

    def web_page():
        """(6.0) "page": the web page on screen read whole, also the parts
        inside containers marked only VISIBLE (a site's own layers): its
        address, where it is in the tree and its controls as "items"
        gives them (paths from the window, for "press")."""
        found = first_page()
        if found is None:
            return {"ok": False, "error": "no-page"}
        doc_path, doc, url = found
        frame = extents(root) or [0, 0, 0, 0]
        items, lines = collect(((tuple(doc_path) + p, a) for p, a in walk(doc, state=ST.VISIBLE)), frame)
        return {"ok": True, "app": app.get_name() or "", "title": name_of(root), "frame": frame,
                "url": url, "doc_path": list(doc_path), "items": items,
                "text": "\n".join(lines)[:ITEM_TEXT_CHARS]}

    def by_path(path):
        """The control at `path` if it still has the name it was seen with."""
        try:
            a = at(path)
        except Exception:  # noqa: BLE001 - gone from the tree
            a = None
        if a is None or norm(name_of(a)) != norm(job.get("name")):
            return None
        return (0, tuple(path), a, name_of(a), role(a))

    cmd = job["command"]
    path = job.get("path") if isinstance(job.get("path"), list) else None
    if cmd in ("find", "press"):
        if cmd == "press" and path is not None:
            item = by_path(path)
            if item is None:
                return {"ok": False, "error": "changed"}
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

    def focus_on(a):
        """The cursor in the field; True once the field says it has it."""
        try:
            if "Component" in ifaces(a):
                Atspi.Component.grab_focus(a)
        except Exception:  # noqa: BLE001 - the field cannot take the focus: the check below decides
            pass
        for _n in range(15):
            if has(states(a), ST.FOCUSED):
                return True
            time.sleep(0.1)
        return False

    def select_all(a):
        """Selects the whole text of the field and reads the selection back:
        None when it is exactly the whole text, else the error. An empty
        field has nothing to select."""
        if "Text" not in ifaces(a) or not editable(a):
            return "read-only"
        try:
            n = Atspi.Text.get_character_count(a)
            if n == 0:
                return None
            if Atspi.Text.get_n_selections(a) > 0:
                Atspi.Text.set_selection(a, 0, 0, n)
            else:
                Atspi.Text.add_selection(a, 0, n)
            chosen = Atspi.Text.get_selection(a, 0)
            whole = (Atspi.Text.get_n_selections(a) == 1 and chosen.start_offset == 0
                     and chosen.end_offset == n == Atspi.Text.get_character_count(a))
        except Exception:  # noqa: BLE001 - an app without text selection
            return "not-selected"
        return None if whole else "not-selected"

    if cmd in ("field", "fill", "focus", "insert", "select", "replace"):
        if cmd in ("select", "replace") and path is None:
            return {"ok": False, "error": "not-found"}
        if cmd in ("focus", "insert", "select", "replace") and path is not None:
            item = by_path(path)
            if item is None:
                return {"ok": False, "error": "changed"}
        else:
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
            return dict(out, ok=True) if focus_on(a) else dict(out, ok=False, error="no-focus")
        if cmd == "select":
            if not focus_on(a):
                return dict(out, ok=False, error="no-focus")
            problem = select_all(a)
            return dict(out, ok=problem is None, error=problem)
        text = str(job.get("text") or "")
        if cmd == "replace":
            problem = select_all(a)
            if problem:
                return dict(out, ok=False, error=problem)
            try:
                n = Atspi.Text.get_character_count(a)
                ok = ((n == 0 or bool(Atspi.EditableText.delete_text(a, 0, n)))
                      and bool(Atspi.EditableText.insert_text(a, 0, text, len(text.encode("utf-8")))))
            except Exception:  # noqa: BLE001
                ok = False
            ok = ok and current() == text
            return dict(out, ok=ok, error=None if ok else "read-only")
        if cmd == "insert":
            # at the cursor, as typing would; the end when there is none
            before = current()
            try:
                at_char = Atspi.Text.get_caret_offset(a)
            except Exception:  # noqa: BLE001
                at_char = -1
            if not 0 <= at_char <= len(before):
                at_char = len(before)
            try:
                ok = editable(a) and bool(Atspi.EditableText.insert_text(a, at_char, text,
                                                                        len(text.encode("utf-8"))))
            except Exception:  # noqa: BLE001
                ok = False
            ok = ok and text in current()
            return dict(out, ok=ok, error=None if ok else "read-only")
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

    if cmd == "items":
        return items_on_screen()

    if cmd == "page":
        return web_page()

    return {"ok": False, "error": "unknown-command"}


if __name__ == "__main__":
    try:
        result = _worker(json.loads(sys.stdin.read() or "{}"))
    except Exception as e:  # noqa: BLE001 - always one JSON line, never a traceback
        result = {"ok": False, "error": "unavailable", "detail": str(e)[:200]}
    print(json.dumps(result, ensure_ascii=False))
