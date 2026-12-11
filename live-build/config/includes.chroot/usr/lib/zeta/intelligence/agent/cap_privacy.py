# SPDX-License-Identifier: GPL-3.0-or-later
"""Guest mode by voice, and the guard that keeps the owner's things closed
while it is on (5.0; intelligence/guest.py explains the mode).

  guest_mode(state)   "on": guest mode starts; "off": says where the switch
                      is (a guest must not end it by asking); "status": says
                      whether it is on.

The guard: every capability defined in the modules of GUARDED (memories,
reminders and notes, the documents index, the journal and its Undo, the
calendar), and
those named in GUARDED_NAMES, gets a
check in front of its own, so that agent.execute refuses it while guest
mode is on, before any confirmation is asked. It is installed once, when
this module is imported (the last lines of capabilities.py import it after
those modules); install() can be called again for modules imported later.

Words: i18n-data/privacy.json ("guest"), read by understand() below, which
understanding.py consults before its other rules. No model words: the
model never picks guest_mode.
"""
from __future__ import annotations

import importlib
import re

from i18n import tr
from i18n_data import load

from .. import guest
from .capabilities import REGISTRY, Outcome, capabilities

# cap_calendar: the owner's calendar (often a synced online account) is
# neither read nor written by a guest, and its apps are not opened for them
GUARDED = ("cap_memory", "cap_reminders", "cap_documents", "cap_undo", "cap_calendar")
# single capabilities of other modules that tell the owner's past activity
# («what was I doing yesterday?», agent/cap_resume.py); by name, because a
# module may also wrap capabilities that are not its own (cap_resume wraps
# log out and restart, which a guest may use)
GUARDED_NAMES = ("last_session",
                 # 5.0: the command line reads the owner's files; the security
                 # events are the owner's logs (cap_terminal, cap_netguard)
                 "run_command", "terminal_command", "update_system", "security_events",
                 "block_address", "unblock_address", "unblock_all",
                 # the owner's devices and connections are not a guest's business
                 "scan_device", "network_devices", "internet_connections", "open_ports")
# modules imported after this one whose capabilities are in GUARDED_NAMES
_LATER = ("cap_netguard", "cap_terminal")

_W = load("privacy")["guest"]
_ON = re.compile(_W["on"])
_OFF = re.compile(_W["off"])
_STATUS = re.compile(_W["status"])


# ================================================================ the guard
def _guarded_module(cap) -> bool:
    if cap.name in GUARDED_NAMES:
        return True
    module = getattr(cap.execute, "__module__", "") or ""
    return module.rsplit(".", 1)[-1] in GUARDED


def _guard(cap) -> None:
    inner = cap.check

    def check(args):
        if guest.active():
            return Outcome(False, guest.refusal(), {"log": "guest mode"})
        return inner(args) if inner is not None else None

    check.guest_guard = True
    check.__wrapped__ = inner
    cap.check = check


def _load_guarded() -> None:
    """Import every guarded module, also those capabilities.py imports after
    this one (cap_calendar), so that install() finds their capabilities."""
    for mod in GUARDED + _LATER:
        importlib.import_module("." + mod, __package__)


def install() -> list[str]:
    """Put the guest check in front of the guarded capabilities (once each).
    Returns the names guarded now."""
    _load_guarded()
    done = []
    for name, cap in REGISTRY.items():
        if _guarded_module(cap) and not getattr(cap.check, "guest_guard", False):
            _guard(cap)
            done.append(name)
    return done


def guarded() -> list[str]:
    return sorted(n for n, c in REGISTRY.items() if getattr(c.check, "guest_guard", False))


# ================================================================ by voice
def understand(t: str):
    """(capability, arguments) for «turn on guest mode», «end guest mode»,
    «are you in guest mode?»; None otherwise. `t` as understanding.py gives
    it: lowercase, no accents, polite words removed."""
    t = " ".join((t or "").replace("’", "'").split()).strip(" .,:;!?")
    if not t:
        return None
    if _STATUS.fullmatch(t):
        return "guest_mode", {"state": "status"}
    if _OFF.fullmatch(t):
        return "guest_mode", {"state": "off"}
    if _ON.fullmatch(t):
        return "guest_mode", {"state": "on"}
    return None


@capabilities("guest_mode", "Turns on ZETA's guest mode (no memories, reminders, notes, documents "
              "or journal until it is turned off with the switch).",
              {"state": "on, off or status"}, ["state"])
def guest_mode(args):
    state = (args.get("state") or "").strip().lower()
    if state == "on":
        if guest.active():
            return Outcome(True, tr("Guest mode is already on."))
        if guest.start():
            return Outcome(True, tr("Guest mode is on: until it ends I don't read or keep memories, "
                                    "reminders, notes, documents or the list of what I did. It ends "
                                    "with the switch in the Control Center, at logout or at restart."))
        return Outcome(False, tr("I couldn't turn on guest mode."))
    if state == "off":
        if not guest.active():
            return Outcome(True, tr("Guest mode is not on."))
        return Outcome(False, tr("Guest mode ends only with the switch in the Control Center or in "
                                 "Settings › Privacy, at logout or at restart: I can't end it by voice."))
    if guest.active():
        return Outcome(True, tr("Yes, guest mode is on."))
    return Outcome(True, tr("No, guest mode is off."))


install()
