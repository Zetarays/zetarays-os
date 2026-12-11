# SPDX-License-Identifier: GPL-3.0-or-later
"""What ZETA opened: the last file, folder or web page an action opened in
this session, for the left column of ZETA mode; and whether the last
rewritten text can go in place of the selection (the Replace button).

The actions (intelligence/agent/capabilities.py) open things through
state.launch(): `xdg-open FILE|URL` or `zeta-default-app file FOLDER`.
`install()` watches those calls from inside this process only, while an
action runs (agent.execute), and keeps the target when the action reports
success. Nothing is scanned or read: only the name and the place are kept,
in memory, for this window.
"""
import os
import threading
import time
from collections import namedtuple
from urllib.parse import urlsplit

from core.screen import place_of
from i18n import tr

Item = namedtuple("Item", "kind target name place time")   # kind: file | folder | page | trash

_lock = threading.Lock()
_last = None
_replaceable = 0.0                     # when an action last left a text ready to replace the selection
_running = threading.local()          # the launches of the action running in this thread
_installed = False


def from_command(argv, home=None, now=None):
    """The Item an opening command stands for, or None (pure: tested).

    `xdg-open TARGET` opens a page (http/https) or a file or folder;
    `zeta-default-app file TARGET` opens a folder in the file manager."""
    argv = [str(a) for a in (argv or [])]
    now = time.time() if now is None else now
    target = None
    if len(argv) == 2 and os.path.basename(argv[0]) == "xdg-open":
        target = argv[1]
    elif len(argv) == 3 and os.path.basename(argv[0]) == "zeta-default-app" and argv[1] == "file":
        target = argv[2]
    if not target:
        return None
    low = target.lower()
    if low.startswith(("http://", "https://")):
        host = urlsplit(target).hostname or target
        name = host[4:] if host.startswith("www.") else host
        return Item("page", target, name, host, now)
    if low.startswith("trash:"):
        return Item("trash", target, tr("Trash"), "", now)
    if low.startswith("file://"):
        target = target[7:]
    if not target.startswith("/"):
        return None
    path = os.path.normpath(target)
    kind = "folder" if argv[0].endswith("zeta-default-app") or os.path.isdir(path) else "file"
    name = os.path.basename(path) or path
    return Item(kind, path, name, place_of(path, home), now)


def note(argv) -> None:
    """Called for every launch: kept only inside a running action."""
    pending = getattr(_running, "items", None)
    if pending is None:
        return
    item = from_command(argv)
    if item is not None:
        pending.append(item)


def done(ok: bool, items) -> None:
    """An action ended: the last thing it opened becomes "what ZETA opened"."""
    global _last
    if ok and items:
        with _lock:
            _last = items[-1]


def outcome_seen(name: str, outcome, now=None) -> None:
    """Any action's result: a rewritten text that can go in place of the
    selection (rewrite_text's Outcome.data["replaceable"], task W2-D) makes
    the screen offer a Replace button; replacing, or a rewrite that cannot be
    put back, withdraws it."""
    global _replaceable
    data = getattr(outcome, "data", None)
    data = data if isinstance(data, dict) else {}
    with _lock:
        if data.get("replaceable") and getattr(outcome, "ok", False):
            _replaceable = time.time() if now is None else now
        elif name in ("rewrite_text", "replace_selection") or "replaceable" in data:
            _replaceable = 0.0


def replaceable(since: float = 0.0) -> bool:
    """Did an action since `since` leave a text ready to replace the selection?"""
    with _lock:
        return bool(_replaceable) and _replaceable >= since


def last(since: float = 0.0):
    """The last Item opened by an action since `since` (seconds), or None."""
    with _lock:
        item = _last
    if item is None or (since and item.time < since):
        return None
    return item


def show_command(item):
    """The command of the button under the card: a file is shown in its
    folder, a folder or the Trash is opened, a page is opened again."""
    if item is None:
        return None
    if item.kind == "page":
        return ["xdg-open", item.target]
    if item.kind == "file":
        return ["zeta-default-app", "file", os.path.dirname(item.target) or "/"]
    return ["zeta-default-app", "file", item.target]


def button_label(item) -> str:
    if item is None:
        return ""
    if item.kind == "page":
        return tr("Open the page")
    if item.kind == "file":
        return tr("Show in folder")
    return tr("Open the folder")


def icon_name(item, content_type_icon=None) -> str:
    """A symbolic icon for the card; files use the icon of their type
    when the caller can find it (Gio), else a generic document."""
    if item is None:
        return ""
    if item.kind == "page":
        return "web-browser-symbolic"
    if item.kind == "trash":
        return "user-trash-symbolic"
    if item.kind == "folder":
        return "folder-symbolic"
    return content_type_icon or "text-x-generic-symbolic"


def install() -> bool:
    """Watch the actions of this process (idempotent). False when the agent
    cannot be imported: the column then just stays hidden."""
    global _installed
    if _installed:
        return True
    try:
        from intelligence.agent import agent as A
        from intelligence.agent import state as S
    except Exception:  # noqa: BLE001 - no agent, nothing to watch
        return False
    launch, execute = S.launch, A.execute

    def watched_launch(cmd, *args, **kwargs):
        p = launch(cmd, *args, **kwargs)
        try:
            note(cmd)
        except Exception:  # noqa: BLE001 - a display detail must never break an action
            pass
        return p

    def watched_execute(*args, **kwargs):
        outer = getattr(_running, "items", None)
        _running.items = items = []
        try:
            outcome = execute(*args, **kwargs)
        finally:
            _running.items = outer
        try:
            done(bool(getattr(outcome, "ok", False)), items)
            outcome_seen(str(args[0]) if args else str(kwargs.get("name", "")), outcome)
        except Exception:  # noqa: BLE001
            pass
        return outcome

    watched_launch.__wrapped__ = launch
    watched_execute.__wrapped__ = execute
    S.launch = watched_launch
    A.execute = watched_execute
    _installed = True
    return True
