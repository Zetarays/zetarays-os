# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS — the official wallpapers installed with the system.

They live in /usr/share/zeta/wallpapers, with a small thumbnail in
thumbnails/ (the Settings gallery must not load every large image just to
show them at 190 pixels). This module only holds the list with the display
names and the lookup by name, also used by ZETA ("set the blue waves
wallpaper"). The wallpaper itself is always applied by zeta-wallpaper.

6.0: the color palette of Settings › Appearance › Colors, the names of a
color choice, and the colors ZETA understands ("set the sage green
wallpaper", "a blue and purple gradient wallpaper", "the accent color").
Solid colors are drawn without an image file (system/wallpaper_choice.py).
"""
from __future__ import annotations

import functools
import os
import re

from i18n import tr
from i18n_data import load
from system import wallpaper_choice as choice
from ui.accent import PALETTE as ACCENTS, color_name

FOLDER = "/usr/share/zeta/wallpapers"
THUMBNAILS = os.path.join(FOLDER, "thumbnails")
# The release wallpaper (6.0 "Obsidian"): the desktop of anyone who never chose one,
# and the login screen (sddm theme.conf "background").
DEFAULT = os.path.join(FOLDER, "zeta-obsidian-black.jpg")

# Names a wallpaper can be searched by, in English and in Italian whatever the
# system language, and the words that may precede them: language data in
# /usr/share/zeta/i18n-data/wallpapers.json.
_DATA = load("wallpapers")

# file: display name, and the names it can be searched by. The order is the
# gallery order: Obsidian, pyramids, logos, waves, circuits. The first is
# the wallpaper of this release (DEFAULT).
CATALOG = [(f, name, tuple(_DATA["search_names"][f])) for f, name in (
    ("zeta-obsidian-black.jpg", tr("Obsidian black")),
    ("zeta-obsidian-blue.jpg", tr("Obsidian blue")),
    ("zeta-obsidian-purple.jpg", tr("Obsidian purple")),
    ("zeta-obsidian-green.jpg", tr("Obsidian green")),
    ("zeta-obsidian-red.jpg", tr("Obsidian red")),
    ("zeta-pyramid-black.jpg", tr("Black pyramid")),
    ("zeta-pyramid-blue.jpg", tr("Blue pyramid")),
    ("zeta-pyramid-purple.jpg", tr("Purple pyramid")),
    ("zeta-pyramid-white.jpg", tr("White pyramid")),
    ("zeta-pyramid-green.jpg", tr("Green pyramid")),
    ("zeta-pyramid-red.jpg", tr("Red pyramid")),
    ("zeta-blue.jpg", tr("Blue logo")),
    ("zeta-green.jpg", tr("Green logo")),
    ("zeta-red.jpg", tr("Red logo")),
    ("zeta-purple.jpg", tr("Purple logo")),
    ("zeta-white.jpg", tr("White logo")),
    ("zeta-blue-waves.jpg", tr("Blue waves")),
    ("zeta-green-circuits.jpg", tr("Green circuits")),
)]

# The swatches of Settings › Appearance › Colors, in their order: darks, deep
# tones, pastels, earth tones, vivid colors, then the five accent colors of
# ui/accent.py (RRGGBB, display name).
PALETTE = [
    ("000000", tr("Black")),
    ("1C1C1E", tr("Graphite")),
    ("101935", tr("Midnight blue")),
    ("0F4C5C", tr("Petrol blue")),
    ("1F3D2B", tr("Forest green")),
    ("5C1A2B", tr("Burgundy")),
    ("3B1F4A", tr("Aubergine")),
    ("A7C7E7", tr("Sky blue")),
    ("B8E0D2", tr("Mint")),
    ("C8B8E8", tr("Lavender")),
    ("F2C4CE", tr("Blush pink")),
    ("F3EBDD", tr("Cream")),
    ("8A9A5B", tr("Sage green")),
    ("C0623F", tr("Terracotta")),
    ("D8C3A5", tr("Sand")),
    ("6B4A3A", tr("Coffee")),
    ("F97316", tr("Orange")),
    ("FACC15", tr("Yellow")),
    ("EC4899", tr("Pink")),
] + [(color[1:], color_name(key)) for key, color, _n in ACCENTS]

# Words of a color request, in English and in Italian whatever the system
# language: /usr/share/zeta/i18n-data/wallpaper-colors.json.
_COLORS = load("wallpaper-colors")


def listing() -> list:
    """[(path, name, thumbnail)] of the wallpapers actually present on disk."""
    out = []
    for f, name, _search in CATALOG:
        p = os.path.join(FOLDER, f)
        if os.path.isfile(p):
            m = os.path.join(THUMBNAILS, f)
            out.append((p, name, m if os.path.isfile(m) else p))
    return out


def name_of(path: str) -> str | None:
    """The display name of an official wallpaper, None if it is not one."""
    for p, name, _m in listing():
        if os.path.abspath(path or "") == p:
            return name
    return None


def _simple(t: str) -> str:
    return " ".join(t.lower().replace("-", " ").replace("_", " ").split())


def _names(path: str, name: str) -> list:
    """All the names of a wallpaper: the displayed one and the fixed search names."""
    f = os.path.basename(path)
    fixed_names = next((c for file, _n, c in CATALOG if file == f), ())
    return [_simple(name)] + [_simple(c) for c in fixed_names]


def search(text: str) -> str | None:
    """The path of the official wallpaper with that name (even a partial
    match: "blue waves", "circuits", "obsidian red"), None if there is none or if
    the name matches more than one."""
    t = _simple(text)
    for prefix in _DATA["prefixes"]:
        if t.startswith(prefix):
            t = t[len(prefix):]
            break
    if not t:
        return None
    entries = listing()
    for p, name, _m in entries:
        if t in _names(p, name) + [_simple(os.path.basename(p)[:-4]), _simple(os.path.basename(p))]:
            return p
    found = [p for p, name, _m in entries if any(t in n for n in _names(p, name))]
    return found[0] if len(found) == 1 else None


# ---------------------------------------------------------------- colors (6.0)
def palette_name(color: str) -> str:
    """The display name of a palette color, else "#RRGGBB"."""
    return next((name for c, name in PALETTE if c == color), "#" + color)


def describe(line: str) -> str | None:
    """The display name of a color choice (a spec of zeta-wallpaper get),
    None for an image."""
    if line == "accent":
        return tr("Accent color (follows the accent)")
    parts = line.split(":")
    if parts[0] == "color" and len(parts) == 2:
        return tr("{name} (solid color)").format(name=palette_name(parts[1]))
    if parts[0] == "gradient" and len(parts) >= 4:
        return tr("Gradient from {first} to {second}").format(first=palette_name(parts[1]),
                                                             second=palette_name(parts[2]))
    return None


class ColorRequest:
    """A color wallpaper ZETA was asked for: the zeta-wallpaper arguments,
    the spec `zeta-wallpaper get` prints once it is applied, and its name."""

    def __init__(self, line: str):
        self.spec = line
        self.argv = choice.argv(line)
        self.name = describe(line)


@functools.lru_cache(maxsize=1)
def _table() -> tuple:
    """({word tuple: (role, value)}, the longest phrase in words) of the
    color words, for the longest-first matching of _tokens."""
    entries = ([(n, ("color", c)) for c, names in _COLORS["colors"].items() for n in names] +
               [(n, (role, None)) for role in ("filler", "join", "gradient", "radial", "accent")
                for n in _COLORS[role]] +
               [(n, ("angle", a)) for a, names in _COLORS["angles"].items() for n in names])
    table = {tuple(name.split()): value for name, value in entries}
    return table, max(len(k) for k in table)


def _words(text: str) -> list:
    """The request as words: lowercase, no accents, no punctuation."""
    from intelligence.agent.state import fold
    t = fold(text).replace("\u2019", "'")
    return re.sub(r"[^\w#]+", " ", t).split()


def _tokens(words: list) -> list | None:
    """Each phrase of the request as (role, value), longest phrases first;
    None when a word is neither a color nor one of the known words."""
    table, longest = _table()
    out, i = [], 0
    while i < len(words):
        for size in range(min(longest, len(words) - i), 0, -1):
            hit = table.get(tuple(words[i:i + size]))
            if hit:
                out.append(hit)
                i += size
                break
        else:
            color = choice.hex6(words[i])
            if not color:
                return None
            out.append(("color", color))
            i += 1
    return out


def color_request(text: str) -> ColorRequest | None:
    """A solid color, a gradient or the accent color from a request in
    English or Italian ("sage green", "blue and purple gradient", "radial
    gradient from black to navy", "the accent color", "#8A9A5B"); None when
    the words also say something else ("blue pyramid" is an image)."""
    tokens = _tokens(_words(text))
    if not tokens:
        return None
    roles = {role for role, _v in tokens}
    colors = [v for role, v in tokens if role == "color"]
    if "accent" in roles and not colors:
        return ColorRequest("accent")
    if len(colors) == 1 and not roles & {"gradient", "radial"}:
        return ColorRequest("color:" + colors[0])
    if not colors or len(colors) > 2 or not roles & {"gradient", "radial", "join"}:
        return None
    if len(colors) == 1:
        # one color alone fades into a deeper shade of itself
        colors.append(choice.mix(colors[0], "000000", 0.6))
    angle = next((int(v) for role, v in tokens if role == "angle"), choice.DEFAULT_ANGLE)
    g = choice.gradient(colors[0], colors[1], "radial" if "radial" in roles else "linear", angle)
    return ColorRequest(choice.gradient_spec(g))
