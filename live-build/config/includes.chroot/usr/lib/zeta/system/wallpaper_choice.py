# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS: the wallpaper the user chose, an image or a color (6.0).

~/.config/zeta/wallpaper.json is written only by zeta-wallpaper:

    {"path": "...", "name": "...", "mode": "fill"}       an image (the keys of 5.1)
    {"kind": "color", "color": "8A9A5B"}                 a solid color, no image file
    {"kind": "gradient", "gradient": {"from": "1E3A8A", "to": "7C3AED",
                                      "shape": "linear", "angle": 135}}
    {"kind": "accent"}                                   a solid color that follows the accent
    "recent": ["8A9A5B", ...]                            the last colors used, newest first

A file without "kind" is an image choice, as every file written before 6.0.
A choice also fits in one line, its "spec", printed by `zeta-wallpaper get`
and kept by ZETA's Undo: an image path ("" for the release wallpaper),
"color:RRGGBB", "gradient:RRGGBB:RRGGBB:linear:ANGLE",
"gradient:RRGGBB:RRGGBB:radial" or "accent".

No translations and no GTK here: zeta-wallpaper imports this at every login.
"""
from __future__ import annotations

import math
import os
import re

CONF = os.path.expanduser("~/.config/zeta/wallpaper.json")
OFFICIAL = "/usr/share/zeta/wallpapers/"
KINDS = ("color", "gradient", "accent")
SHAPES = ("linear", "radial")
DEFAULT_ANGLE = 135              # top left to bottom right, as CSS counts it
RECENT_MAX = 8
CHOICE_KEYS = ("path", "name", "kind", "color", "gradient")

# The six solid JPGs of 5.1 (black and the five accents), retired in 6.0: a
# saved choice of one of them becomes the same color, drawn without a file.
RETIRED_SOLIDS = {
    "zeta-solid-black.jpg": "000000",
    "zeta-solid-blue.jpg": "3A8DFF",
    "zeta-solid-red.jpg": "C8102E",
    "zeta-solid-green.jpg": "4CC94A",
    "zeta-solid-purple.jpg": "7C3AED",
    "zeta-solid-white.jpg": "FFFFFF",
}

_HEX = re.compile(r"#?([0-9A-Fa-f]{6})")


def hex6(value) -> str | None:
    """"RRGGBB" in capitals from "#rrggbb" or "rrggbb"; None if it is not a color."""
    m = _HEX.fullmatch(str(value or "").strip())
    return m.group(1).upper() if m else None


def rgb(color: str) -> tuple:
    return tuple(int(color[i:i + 2], 16) for i in (0, 2, 4))


def mix(first: str, second: str, share: float = 0.5) -> str:
    """The color share of the way from first to second."""
    a, b = rgb(first), rgb(second)
    return "%02X%02X%02X" % tuple(round(x + (y - x) * share) for x, y in zip(a, b))


def read(path: str | None = None) -> dict:
    """The saved choice ({} when there is none or it cannot be read)."""
    from system import load_json
    return load_json(path or CONF, {})


def kind(d: dict) -> str:
    k = d.get("kind")
    return k if k in KINDS else "image"


def retired_color(path) -> str | None:
    """The color of a retired 5.1 solid wallpaper path, else None."""
    p = str(path or "")
    return RETIRED_SOLIDS.get(p[len(OFFICIAL):]) if p.startswith(OFFICIAL) else None


def select(d: dict, new_kind: str = "image", **values) -> dict:
    """Replace the choice in d (the fit mode and the recent colors stay)."""
    for k in CHOICE_KEYS:
        d.pop(k, None)
    if new_kind != "image":
        d["kind"] = new_kind
    d.update(values)
    return d


def remember(d: dict, *colors) -> None:
    """Put colors first in the recent list, without repeats."""
    old = [c for c in (hex6(c) for c in d.get("recent") or []) if c]
    new = []
    for c in list(colors) + old:
        if c not in new:
            new.append(c)
    d["recent"] = new[:RECENT_MAX]


def recent(d: dict) -> list:
    return [c for c in (hex6(c) for c in d.get("recent") or []) if c][:RECENT_MAX]


def gradient(first, second, shape="linear", angle=DEFAULT_ANGLE) -> dict | None:
    """A valid gradient description, or None."""
    a, b = hex6(first), hex6(second)
    if not a or not b or shape not in SHAPES:
        return None
    try:
        angle = int(angle) % 360
    except (TypeError, ValueError):
        return None
    g = {"from": a, "to": b, "shape": shape}
    if shape == "linear":
        g["angle"] = angle
    return g


def accent() -> str:
    """The accent color the user chose (not adapted to the theme)."""
    from ui.accent import chosen_hex
    return chosen_hex().lstrip("#")


def resolve(d: dict) -> tuple:
    """What to draw: ("color", RRGGBB), ("gradient", dict) or ("image", None)."""
    k = kind(d)
    if k == "accent":
        return "color", accent()
    if k == "color" and hex6(d.get("color")):
        return "color", hex6(d["color"])
    if k == "gradient":
        g = d.get("gradient") or {}
        g = gradient(g.get("from"), g.get("to"), g.get("shape", "linear"), g.get("angle", DEFAULT_ANGLE))
        if g:
            return "gradient", g
    return "image", None


def backdrop(d: dict | None = None) -> str | None:
    """"#RRGGBB": the color behind the desktop icons; None for an image
    (its colors are unknown)."""
    what, value = resolve(read() if d is None else d)
    if what == "color":
        return "#" + value
    if what == "gradient":
        return "#" + mix(value["from"], value["to"])
    return None


# ------------------------------------------------------------ one-line specs
def gradient_spec(g: dict) -> str:
    tail = "linear:%d" % g["angle"] if g["shape"] == "linear" else "radial"
    return "gradient:%s:%s:%s" % (g["from"], g["to"], tail)


def spec(d: dict) -> str:
    """The choice as one line (see the module docstring)."""
    k = kind(d)
    if k == "accent":
        return "accent"
    what, value = resolve(d)
    if what == "color":
        return "color:" + value
    if what == "gradient":
        return gradient_spec(value)
    return str(d.get("path") or "")


def canonical(line: str) -> str:
    """A spec as zeta-wallpaper would print it today: a retired solid path
    of 5.1 (kept in an old Undo entry) is its color."""
    color = retired_color(line)
    return "color:" + color if color else line


def argv(line: str) -> list:
    """The zeta-wallpaper arguments that bring a spec back."""
    line = canonical(line)
    if not line:
        return ["reset"]
    if line == "accent":
        return ["follow-accent", "on"]
    parts = line.split(":")
    if parts[0] == "color" and len(parts) == 2:
        return ["color", parts[1]]
    if parts[0] == "gradient" and len(parts) in (4, 5):
        return ["gradient"] + parts[1:]
    return ["set", line]


# ------------------------------------------------------------ the picture
def gradient_svg(g: dict, width: int, height: int) -> str:
    """An SVG of the whole screen with the gradient. Linear angles are
    counted as in CSS (0 = towards the top, 90 = towards the right) and the
    line is long enough for the corners to get the pure colors."""
    w, h = int(width), int(height)
    if g["shape"] == "radial":
        paint = ('<radialGradient id="g" gradientUnits="userSpaceOnUse" cx="%g" cy="%g" r="%.1f">'
                 % (w / 2, h / 2, math.hypot(w, h) / 2))
        close = "</radialGradient>"
    else:
        a = math.radians(g["angle"])
        dx, dy = math.sin(a), -math.cos(a)
        half = (abs(w * dx) + abs(h * dy)) / 2
        ends = (w / 2 - dx * half, h / 2 - dy * half, w / 2 + dx * half, h / 2 + dy * half)
        paint = ('<linearGradient id="g" gradientUnits="userSpaceOnUse" x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f">'
                 % tuple(round(v, 1) + 0.0 for v in ends))       # + 0.0: never "-0.0"
        close = "</linearGradient>"
    return ('<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" viewBox="0 0 %d %d">'
            '<defs>%s<stop offset="0" stop-color="#%s"/><stop offset="1" stop-color="#%s"/>%s</defs>'
            '<rect width="%d" height="%d" fill="url(#g)"/></svg>'
            % (w, h, w, h, paint, g["from"], g["to"], close, w, h))


def gradient_file_name(g: dict, width: int, height: int) -> str:
    """One picture per choice and screen size: the name says both."""
    return "wallpaper-%s-%dx%d.png" % (gradient_spec(g).replace(":", "-"), width, height)
