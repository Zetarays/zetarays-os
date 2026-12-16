# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA capability: airplane mode.

  airplane_mode(state)   "on": every radio off (Wi-Fi, Bluetooth, mobile
                         broadband) with `rfkill block all`; "off": back on;
                         "status": whether it is on

The state is read from /sys/class/rfkill (no command needed). The session
user may switch the radios through /dev/rfkill (systemd gives the active
session access); where rfkill refuses, NetworkManager (nmcli radio all)
and BlueZ do it instead. Undo restores exactly the radios that were on
before. Words: i18n-data/airplane.json.
"""
from __future__ import annotations

import glob
import os
import re

from i18n import tr
from i18n_data import load

from system import tool
from . import capabilities as C
from . import state as S
from .capabilities import Outcome, capabilities

_W = load("airplane")
_RULES = {k: [re.compile(p.replace("{mode}", _W["mode"])) for p in _W[k]] for k in ("status", "on", "off")}
RFKILL = "/sys/class/rfkill"     # the tests point it at a temporary folder
RUN = S.run
TYPES = ("wlan", "bluetooth", "wwan")


def understand(t: str):
    """("airplane_mode", {"state": ...}) for these sentences; None otherwise.
    `t` as understanding.py gives it (lowercase, no accents)."""
    t = " ".join((t or "").replace("’", "'").split()).strip(" .,:;!?")
    if not t:
        return None
    for state in ("status", "off", "on"):
        if any(rx.fullmatch(t) for rx in _RULES[state]):
            return "airplane_mode", {"state": state}
    return None


# ================================================================ state
def _read(path: str) -> str:
    try:
        with open(path, encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def radios() -> list[dict]:
    """[{type, soft, hard}] of the radios the kernel knows (rfkill)."""
    out = []
    for d in sorted(glob.glob(os.path.join(RFKILL, "rfkill*"))):
        kind = _read(os.path.join(d, "type"))
        if kind:
            out.append({"type": kind, "soft": _read(os.path.join(d, "soft")) == "1",
                        "hard": _read(os.path.join(d, "hard")) == "1"})
    return out


def is_on(found=None) -> bool | None:
    """True when every radio is off, False when one is on, None without radios."""
    found = radios() if found is None else found
    if not found:
        return None
    return all(r["soft"] or r["hard"] for r in found)


def radios_on(found=None) -> list[str]:
    """The kinds of radio that are on now (wlan, bluetooth, wwan...)."""
    found = radios() if found is None else found
    return sorted({r["type"] for r in found if not r["soft"] and not r["hard"]})


def check_airplane(left) -> str | None:
    """cap_undo's check "airplane": None while the mode is still as the
    change left it."""
    now = is_on()
    if now is None or now != bool((left or {}).get("on")):
        return tr("airplane mode was changed again after that")
    return None


# ================================================================ switching
def _fallback(on: bool, kinds=None) -> None:
    """Without rfkill access: NetworkManager's radios and BlueZ."""
    RUN(["nmcli", "radio", "all", "off" if on else "on"], timeout=10)
    if on or kinds is None or "bluetooth" in kinds:
        try:
            C._bt().set_power(not on)
        except Exception:  # noqa: BLE001 - no Bluetooth: nothing to switch
            pass


def _switch_on() -> bool:
    rc, _o, _e = RUN([tool("rfkill"), "block", "all"], timeout=10)
    if rc == 0 and S.wait(lambda: is_on() is True, 3):
        return True
    _fallback(True)
    return bool(S.wait(lambda: is_on() is True or (C._wifi_radio() is False and
                                                   not (C._bt().adapter() or {}).get("powered")), 4))


def _switch_off(kinds) -> bool:
    targets = [k for k in (kinds or ["all"]) if k == "all" or re.fullmatch(r"[a-z]+", str(k))]
    ok = True
    for k in targets or ["all"]:
        rc, _o, _e = RUN([tool("rfkill"), "unblock", k], timeout=10)
        ok = ok and rc == 0
    if ok and S.wait(lambda: is_on() is False, 3):
        return True
    _fallback(False, kinds)
    return bool(S.wait(lambda: is_on() is False, 4))


@capabilities("airplane_mode", "Airplane mode: turns every radio (Wi-Fi, Bluetooth, mobile broadband) off "
                               "or back on, or says whether it is on.",
              {"state": "on, off or status", "restore": "the kinds of radio to turn back on (optional)"},
              ["state"])
def airplane_mode(args):
    state = str(args.get("state") or "status").strip().lower()
    found = radios()
    now = is_on(found)
    if now is None:
        return Outcome(False if state != "status" else True,
                       tr("This computer has no wireless radios (Wi-Fi, Bluetooth), so airplane mode has "
                          "nothing to switch."))
    if state == "status":
        return Outcome(True, tr("Airplane mode is on: Wi-Fi and Bluetooth are off.") if now else
                       tr("Airplane mode is off."), {"on": now})
    if state == "on":
        if now:
            return Outcome(True, tr("Airplane mode is already on."), {"already": True})
        before = radios_on(found)
        if not _switch_on():
            return Outcome(False, tr("I couldn't turn on airplane mode: the radios didn't switch off."))
        return Outcome(True, tr("Airplane mode on: Wi-Fi, Bluetooth and the other radios are off."),
                       {"undo": {"capability": "airplane_mode", "arguments": {"state": "off", "restore": before},
                                 "check": "airplane", "left": {"on": True},
                                 "label": tr("Turn airplane mode off")}})
    if state != "off":
        return Outcome(False, tr("Say “on”, “off”, or ask whether it is on."))
    if not now:
        return Outcome(True, tr("Airplane mode is already off."), {"already": True})
    kinds = args.get("restore")
    kinds = [str(k) for k in kinds] if isinstance(kinds, list) else None
    if kinds == []:
        kinds = ["all"]
    if not _switch_off(kinds):
        if any(r["hard"] for r in radios()):
            return Outcome(False, tr("The radios are off with a switch or a key on the computer: "
                                     "use that to turn them back on."))
        return Outcome(False, tr("I couldn't turn off airplane mode."))
    return Outcome(True, tr("Airplane mode off: the radios are back on."),
                   {"undo": {"capability": "airplane_mode", "arguments": {"state": "on"}, "check": "airplane",
                             "left": {"on": False}, "label": tr("Turn airplane mode back on")}})


def _register_check() -> None:
    from . import cap_undo
    cap_undo._CHECKS["airplane"] = check_airplane


_register_check()
