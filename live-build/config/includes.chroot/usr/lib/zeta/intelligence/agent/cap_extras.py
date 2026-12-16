# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA: small everyday requests that used to miss.

Local rules for capabilities that already exist:
  «press the Tab key»                   press_key (cap_ui.py)
  «set a pasta timer for 9 minutes»     add_timer with «pasta» as its label
  «is there an update?»                 update_system (cap_terminal.py)
  «make it brighter»                    set_brightness (capabilities.py)

and two new capabilities:
  os_version        «which version do I have?»: the system version and the
                    version of the desktop update installed
  next_wallpaper    «change the wallpaper»: the next ZETA RAYS wallpaper,
                    in the order of the Settings gallery; Undo goes back

understand_first() runs on the sentence before the free-text rules
(cap_ui.py takes «press the X key» for a button called «key», and
cap_reminders.py takes «pasta» in «a timer for the pasta of 9 minutes» as
part of the label); understand() runs with the other rules. Words:
i18n-data/extras.json.
"""
from __future__ import annotations

import re

from i18n import tr
from i18n_data import load

from .. import timeparse as T
from . import state as S
from .capabilities import Outcome, capabilities

_W = load("extras")
_PRESS = re.compile(_W["press_key"])
_TIMERS = [re.compile(p) for p in _W["food_timer"]]
_NOT_LABEL = re.compile(_W["not_label"])
_UPDATE = re.compile(_W["update_question"])
_WALLPAPER = re.compile(_W["next_wallpaper"])
_BRIGHTER = re.compile(_W["brighter"])
_DIMMER = re.compile(_W["dimmer"])
_VERSION = re.compile(_W["version"])
RUN = S.run
PACKAGE = "zeta-rays-desktop"
STEP = 10


def _plain(text: str) -> str:
    from .understanding import _clean
    return " ".join(_clean(text or "").replace("’", "'").split()).strip(" .,:;!?")


def understand_first(text: str):
    """[(capability, arguments)] for «press the Tab key» and for a timer
    named after what it is for; None otherwise. `text` as the user wrote it."""
    t = _plain(text)
    if not t:
        return None
    m = _PRESS.fullmatch(t)
    if m:
        from .cap_ui import KEYS
        name = (m.group("k") or m.group("k2") or "").strip()
        key = KEYS.get(name)
        if key:
            # the name as the user wrote it («Home»), like cap_ui.py
            m = re.search(r"(?<!\w)" + re.escape(name) + r"(?!\w)", text or "", re.IGNORECASE)
            return [("press_key", {"key": key, "name": m.group(0) if m else name})]
        return None
    for rx in _TIMERS:
        m = rx.fullmatch(t)
        if not m:
            continue
        label, dur = m.group("label").strip(" '"), m.group("dur").strip()
        if not label or _NOT_LABEL.search(label):
            continue
        seconds, rest, taken = T.duration(dur)
        if seconds and not rest.strip(" ,"):
            return [("add_timer", {"duration": taken, "label": label})]
    return None


def understand(t: str):
    """(capability, arguments) for these sentences; None otherwise. `t` as
    understanding.py gives it (lowercase, no accents)."""
    t = " ".join((t or "").replace("’", "'").split()).strip(" .,:;!?")
    if not t:
        return None
    if _UPDATE.fullmatch(t):
        return "update_system", {}
    if _WALLPAPER.fullmatch(t):
        return "next_wallpaper", {}
    if _BRIGHTER.fullmatch(t):
        return "set_brightness", {"change": STEP}
    if _DIMMER.fullmatch(t):
        return "set_brightness", {"change": -STEP}
    if _VERSION.fullmatch(t):
        return "os_version", {}
    return None


# ================================================================ version
def package_version() -> str:
    """The installed version of the desktop package ("5.1"), "" if unknown."""
    rc, out, _e = RUN(["dpkg-query", "-W", "-f=${Version}", PACKAGE], timeout=5)
    return out.strip() if rc == 0 else ""


@capabilities("os_version", "Which version of ZETA RAYS OS this computer runs (and the desktop update "
                            "installed).", {}, risk="read")
def os_version(args):
    from system import release
    info = release.os_release()
    name = info.get("NAME") or "ZETA RAYS OS"
    version = info.get("VERSION_ID") or ""
    if not version:
        return Outcome(False, tr("I can't read the system version."))
    said = tr("You have {name} {version}.").format(name=name, version=version)
    pkg = package_version()
    if pkg and pkg != version:
        said += " " + tr("Desktop update installed: {version}.").format(version=pkg)
    base = ""
    try:
        with open("/etc/debian_version", encoding="utf-8") as f:
            base = f.read().strip()
    except OSError:
        pass
    if base and base[:1].isdigit():
        said += " " + tr("It is based on Debian {version}.").format(version=base)
    return Outcome(True, said, {"version": version, "package": pkg})


# ================================================================ wallpaper
def _current_wallpaper() -> str:
    _rc, out, _e = RUN(["zeta-wallpaper", "get"], timeout=10)
    return out.split("\n")[0].strip() if out else ""


def next_of(current: str, listing: list) -> tuple:
    """The (path, name) after `current` in the gallery order (the first one
    when the current wallpaper is not an official one)."""
    paths = [p for p, _n, _m in listing]
    i = paths.index(current) if current in paths else -1
    p, n, _m = listing[(i + 1) % len(listing)]
    return p, n


@capabilities("next_wallpaper", "Changes the wallpaper to the next ZETA RAYS wallpaper (in the order of the "
                                "Settings gallery).", {})
def next_wallpaper(args):
    from system import wallpapers
    from . import cap_undo
    listing = wallpapers.listing()
    if not listing:
        return Outcome(False, tr("I can't find the ZETA RAYS wallpapers."))
    current = _current_wallpaper()
    path, name = next_of(current, listing)
    if path == current:
        return Outcome(True, tr("There is only one ZETA RAYS wallpaper here."))
    state = cap_undo.before("set_wallpaper", {})
    rc, _o, e = RUN(["zeta-wallpaper", "set", path], timeout=30)
    ok = rc == 0 and _current_wallpaper() == path
    es = Outcome(ok, tr("New wallpaper: {name}. Say “change the wallpaper” again for the next one.").format(name=name)
                 if ok else tr("That didn't work: {error}").format(error=e or tr("the wallpaper didn't change")),
                 {"path": path})
    cap_undo.attach("set_wallpaper", {}, es, state)
    return es
