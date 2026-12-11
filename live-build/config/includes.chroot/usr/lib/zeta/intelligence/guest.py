# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA's guest mode (5.0).

Someone else uses the computer for a while: with guest mode on, ZETA still
answers, opens apps and looks things up, but nothing of the owner's is read
or written:

  - memory: the conversation history is neither sent to the model nor
    saved, long-term memories are not recalled, nothing is learned, the
    owner's name is not used (memory.paused(), memory.Memory);
  - the journal of what ZETA did ("What ZETA is doing", Undo): nothing is
    written (agent._log_call) and it is not read (the undo capabilities);
  - reminders, timers, alarms, notes, answers from the documents index:
    their capabilities refuse (agent/cap_privacy.py puts a check in front
    of every capability of cap_memory, cap_reminders, cap_documents and
    cap_undo), and so do the sentences answered before the agent
    (screen() below, called by Assistant._respond).

It is not a user account and not a lock: whoever sits at the computer can
turn it off with the switch. It ends with the switch (Control Center,
Settings › Privacy), at logout and after a restart: the flag is a file in
$XDG_RUNTIME_DIR (a tmpfs emptied when the user's last session ends and at
every boot), and zeta-desktop-session removes it at each login too.
By voice it can be turned on, never off: a guest must not be able to end it
by asking.
"""
from __future__ import annotations

import os
import time

FLAG_NAME = "guest"              # $XDG_RUNTIME_DIR/zeta/guest


def flag_path() -> str:
    """The flag file, or "" when there is no runtime folder (then guest
    mode cannot be on: a session without one is not a desktop session)."""
    runtime = os.environ.get("XDG_RUNTIME_DIR", "")
    return os.path.join(runtime, "zeta", FLAG_NAME) if runtime else ""


def active() -> bool:
    path = flag_path()
    return bool(path) and os.path.exists(path)


def since() -> float | None:
    """When guest mode began (seconds since the epoch), None when it is off."""
    try:
        return os.stat(flag_path()).st_mtime if active() else None
    except OSError:
        return None


def set_active(on: bool) -> bool:
    """Turn guest mode on or off. True when the state is now the one asked."""
    path = flag_path()
    if not path:
        return not on
    try:
        if on:
            os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w") as f:
                f.write("%d\n" % int(time.time()))
        elif os.path.exists(path):
            os.remove(path)
    except OSError:
        pass
    return active() == bool(on)


def start() -> bool:
    return set_active(True)


def stop() -> bool:
    return set_active(False)


def changed(holder) -> bool:
    """True when guest mode began or ended since `holder` (an Assistant)
    last looked. The first look counts as "not guest before": an assistant
    made during guest mode has an empty history anyway."""
    now = active()
    before = bool(getattr(holder, "_guest_seen", False))
    try:
        holder._guest_seen = now
    except AttributeError:
        return False
    return before != now


def refusal() -> str:
    from i18n import tr
    return tr("I'm in guest mode: memories, reminders, notes, your documents and the list of "
              "what I did stay closed. To end guest mode, use the switch in the Control Center "
              "or in Settings › Privacy.")


def _about_owner(text: str) -> bool:
    """A sentence answered before the agent that would read or write the
    owner's things: the memory commands (agent/cap_memory.py) and the
    questions about the documents (documents.py)."""
    try:
        from .agent import cap_memory
        if cap_memory.understand(text):
            return True
    except Exception:  # noqa: BLE001 - a broken rule must not stop the turn
        pass
    try:
        from . import documents
        return documents.document_question(text) is not None
    except Exception:  # noqa: BLE001
        return False


def screen(assistant, text: str) -> str | None:
    """Called at the start of each turn (Assistant._respond). When guest
    mode began or ended, the conversation held in memory is replaced (the
    owner's is not shown to a guest; the guest's is never kept). While guest
    mode is on, the reply for a sentence about the owner's things, else
    None (the turn goes on)."""
    if changed(assistant):
        try:
            assistant.history = assistant._clean(assistant.memory.load_history())
        except Exception:  # noqa: BLE001 - an empty history is always safe
            assistant.history = []
        try:
            assistant._window_first = None
        except AttributeError:
            pass
    if active() and _about_owner(text):
        return refusal()
    return None


def chip() -> str:
    """The chip of the ZETA screen: "Guest" while guest mode is on, else ""."""
    if not active():
        return ""
    from i18n import tr
    return tr("Guest")
