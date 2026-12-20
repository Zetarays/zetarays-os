# SPDX-License-Identifier: GPL-3.0-or-later
"""On-screen keyboard, hotspot and game mode by voice (5.0).

  osk_show() / osk_hide()      «show the on-screen keyboard» (system/osk.py)
  hotspot_on()                 «turn on the hotspot», «share my connection»:
                               says the name and the password (system/hotspot.py)
  hotspot_off()                «turn off the hotspot»
  hotspot_info()               «what's the hotspot password?» (read)
  game_mode_on() / game_mode_off() / game_mode_status()
                               «game mode» (system/game_mode.py)

Each one refuses first, before doing anything, with the reason in plain
words: the keyboard or GameMode not installed, a Wi-Fi card that cannot be
an access point, the internet arriving on that same card, nothing to share.

Words: i18n-data/devices.json, read by understand(), which understanding.py
consults right after the phone rule. No model words: only these sentences
run them.
"""
from __future__ import annotations

import re

from i18n import tr
from i18n_data import load

from ..lazy import lazy_module
from .capabilities import Outcome, capabilities

# loaded at the first use
G = lazy_module("system.game_mode")
H = lazy_module("system.hotspot")
K = lazy_module("system.osk")
_W = load("devices")
_RULES = [(re.compile(_W[key]), name) for key, name in (
    ("osk_hide", "osk_hide"), ("osk_show", "osk_show"),
    ("hotspot_info", "hotspot_info"), ("hotspot_off", "hotspot_off"), ("hotspot_on", "hotspot_on"),
    ("game_status", "game_mode_status"), ("game_off", "game_mode_off"), ("game_on", "game_mode_on"))]


# ================================================================ by voice
def understand(t: str):
    """(capability, {}) for these sentences; None otherwise. `t` as
    understanding.py gives it (lowercase, no accents)."""
    t = " ".join((t or "").replace("’", "'").split()).strip(" .,:;!?")
    if not t:
        return None
    for rx, name in _RULES:
        if rx.fullmatch(t):
            return name, {}
    return None


# ================================================================ keyboard
def _check_osk(_args):
    if not K.installed():
        return Outcome(False, tr("The on-screen keyboard is not installed."))
    return None


@capabilities("osk_show", "Shows the on-screen keyboard.", {}, [], check=_check_osk)
def osk_show(args):
    stop = _check_osk(args)
    if stop:
        return stop
    if not K.start(hidden=False):
        return Outcome(False, tr("I couldn't open the on-screen keyboard."))
    K.refresh_bar()
    return Outcome(True, tr("Here is the on-screen keyboard. The keyboard button in the bar hides it."))


@capabilities("osk_hide", "Hides the on-screen keyboard.", {})
def osk_hide(_args):
    if not K.own_pids():
        return Outcome(True, tr("The on-screen keyboard is not open."))
    K.hide()
    return Outcome(True, tr("I hid the on-screen keyboard."))


# ================================================================ hotspot
def hotspot_text(info) -> str:
    return tr("The hotspot is on. Network: “{name}”, password: {password}. The QR code to join is in "
              "Settings › Wi-Fi & Network.").format(name=info.get("ssid", ""),
                                                     password=info.get("password") or "—")


def _check_hotspot(_args):
    if H.status()["on"]:
        return None
    _iface, why = H.can_start()
    if why:
        return Outcome(False, H.reason_text(why))
    return None


@capabilities("hotspot_on", "Shares this computer's internet over Wi-Fi (hotspot) and tells the name and "
              "password.", {}, [], check=_check_hotspot)
def hotspot_on(args):
    info = H.status()
    if info["on"]:
        return Outcome(True, hotspot_text(info))
    ok, why, info = H.start()
    if not ok:
        return Outcome(False, H.reason_text(why), {"log": "hotspot not started: %s" % why})
    # the password is the user's own: it is said, never written to the action log
    return Outcome(True, hotspot_text(info), {"log": "hotspot on"})


@capabilities("hotspot_off", "Stops sharing the internet over Wi-Fi (hotspot).", {})
def hotspot_off(_args):
    if not H.status()["on"]:
        return Outcome(True, tr("The hotspot is already off."))
    if not H.stop():
        return Outcome(False, tr("I couldn't turn off the hotspot."))
    return Outcome(True, tr("Hotspot off: this computer no longer shares its connection."))


@capabilities("hotspot_info", "Whether the hotspot is on, its name and password.", {}, risk="read")
def hotspot_info(_args):
    info = H.status()
    if not info["on"]:
        return Outcome(True, tr("The hotspot is off. Say “turn on the hotspot” to share the connection."))
    return Outcome(True, hotspot_text(info), {"log": "hotspot info"})


# ================================================================ game mode
@capabilities("game_mode_on", "Game mode: Do Not Disturb, full power, search indexing paused.", {})
def game_mode_on(_args):
    if G.is_on():
        return Outcome(True, tr("Game mode is already on."))
    G.turn_on("manual")
    return Outcome(True, tr("Game mode on: no notifications, full power and no file indexing. "
                            "Say “turn off game mode” when you are done."))


@capabilities("game_mode_off", "Turns game mode off and puts everything back as it was.", {})
def game_mode_off(_args):
    if not G.is_on():
        return Outcome(True, tr("Game mode is already off."))
    G.turn_off("manual")
    return Outcome(True, tr("Game mode off: everything is back as it was."))


@capabilities("game_mode_status", "Whether game mode is on.", {}, risk="read")
def game_mode_status(_args):
    st = G.load_state()
    sources = st.get("sources") or []
    if "game" in sources:
        return Outcome(True, tr("Game mode is on: a game is running."))
    if sources:
        return Outcome(True, tr("Game mode is on."))
    return Outcome(True, tr("Game mode is off."))
