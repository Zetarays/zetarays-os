# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA capability: windows placed by voice (zeta-snap does the work).

  snap_window(app, zone, app2?, zone2?)
        «put firefox on the left and the terminal on the right», «snap the
        editor to the top right», «put it in the center», «tile firefox and
        the terminal» (side by side: the first on the left, the second on
        the right). Without an app, the active window.

The zones are the names of zeta-snap (left, right, top, bottom, the four
corners, center...): the geometry is computed inside Hyprland
(/usr/lib/zeta/hypr/window_snap.lua). understand() holds the local rule; the
words are language data (i18n-data/snap.json). A sentence whose things are
not open-able apps («move the file to the left») is not ours: it goes on to
the other rules.
"""
from __future__ import annotations

import re

from i18n import tr
from i18n_data import load

from . import state as S
from .capabilities import Outcome, _display_name, _target_window, capabilities

_W = load("snap")
ZONES = ("left", "right", "top", "bottom", "top-left", "top-right", "bottom-left", "bottom-right", "center")
OPPOSITE = {"left": "right", "right": "left", "top": "bottom", "bottom": "top", "top-left": "bottom-right",
            "bottom-right": "top-left", "top-right": "bottom-left", "bottom-left": "top-right"}
_ZONE_WORDS = _W["zones"]
_ZONE = r"%s(?P<{n}>%s)%s" % (_W["zone_lead"], "|".join(
    re.escape(w) for w in sorted(_ZONE_WORDS, key=lambda w: (-len(w), w))), _W["zone_tail"])
_ONE = re.compile(r"%s (?P<a>.+?) %s" % (_W["verbs"], _ZONE.format(n="z1")))
_TWO = re.compile(r"%s (?P<a>.+?) %s%s(?:%s )?(?P<b>.+?) %s" % (
    _W["verbs"], _ZONE.format(n="z1"), _W["join"], _W["verbs"], _ZONE.format(n="z2")))
_IT = re.compile(r"%s %s" % (_W["clitics"], _ZONE.format(n="z1")))
_SIDE = re.compile(_W["side_by_side"])
_SIDE_WORDS = re.compile(r"\b%s\b" % _W["side_by_side_words"])
_WINDOW = set(_W["window_words"])


def zone_of(word: str) -> str:
    """The zeta-snap name of a zone said in words ("left", "top right"), "" if none."""
    w = S.norm(str(word or "")).strip(" .,:;!?").replace("_", "-")
    return w if w in ZONES else _ZONE_WORDS.get(w, "")


def _thing(text: str):
    """The app said ("" = the active window), or None when it is not an app."""
    text = text.strip(" ,")
    if text in _WINDOW:
        return ""
    return text if S.find_app(text) is not None else None


def understand(t: str):
    """("snap_window", arguments) for these sentences; None otherwise. `t`
    as understanding.py gives it (lowercase, no accents)."""
    t = " ".join((t or "").replace("’", "'").split()).strip(" .,:;!?")
    if not t:
        return None
    m = _TWO.fullmatch(t)
    if m:
        a, b = _thing(m.group("a")), _thing(m.group("b"))
        if a is not None and b is not None and a and b:
            return "snap_window", {"app": a, "zone": _ZONE_WORDS[m.group("z1")],
                                   "app2": b, "zone2": _ZONE_WORDS[m.group("z2")]}
    m = _ONE.fullmatch(t)
    if m:
        a = _thing(m.group("a"))
        if a is not None:
            return "snap_window", {"app": a, "zone": _ZONE_WORDS[m.group("z1")]}
    m = _IT.fullmatch(t)
    if m:
        return "snap_window", {"app": "", "zone": _ZONE_WORDS[m.group("z1")]}
    m = _SIDE.fullmatch(t)
    if m and _SIDE_WORDS.search(t):
        a, b = _thing(m.group("a")), _thing(m.group("b"))
        if a and b:
            return "snap_window", {"app": a, "zone": "left", "app2": b, "zone2": "right"}
    return None


def _zone_name(zone: str) -> str:
    return {"left": tr("the left half"), "right": tr("the right half"), "top": tr("the top half"),
            "bottom": tr("the bottom half"), "top-left": tr("the top left corner"),
            "top-right": tr("the top right corner"), "bottom-left": tr("the bottom left corner"),
            "bottom-right": tr("the bottom right corner"), "center": tr("the center")}[zone]


def _snap_one(app: str, zone: str):
    """(ok, sentence) for one window."""
    a, w, err = _target_window({"app": app})
    if err:
        return False, err.message
    name = _display_name(a, w)
    rc, _out, _err = S.run(["zeta-snap", zone, w["address"]], timeout=6)
    if rc != 0:
        return False, tr("I couldn't move {app} to {zone}.").format(app=name, zone=_zone_name(zone))
    return True, tr("{app} is in {zone}.").format(app=name, zone=_zone_name(zone))


@capabilities("snap_window", "Places the window of an app (or the active window) in a zone of the screen: "
                             "left, right, top, bottom, a corner or the center; optionally a second app in "
                             "another zone (side by side).",
              {"app": "app name (optional: the active window)",
               "zone": "left, right, top, bottom, top-left, top-right, bottom-left, bottom-right or center",
               "app2": "a second app (optional)", "zone2": "the zone of the second app (optional)"})
def snap_window(args):
    zone = zone_of(args.get("zone"))
    if not zone:
        return Outcome(False, tr("Where should I put it? Left, right, top, bottom, a corner or the center."))
    app2 = str(args.get("app2") or "").strip()
    zone2 = zone_of(args.get("zone2")) or OPPOSITE.get(zone, "")
    ok, said = _snap_one(str(args.get("app") or "").strip(), zone)
    if not app2 or not zone2:
        return Outcome(ok, said)
    ok2, said2 = _snap_one(app2, zone2)
    return Outcome(ok and ok2, said + " " + said2)
