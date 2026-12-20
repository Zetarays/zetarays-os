# SPDX-License-Identifier: GPL-3.0-or-later
"""How see-through the desktop is (Settings > Appearance > Effects).

Two values of zeta-appearance, one file each in ~/.config/zeta:

  transparency        1 | 0    the switch: glass, blur and shadows
  transparency-level  0-100    how see-through the glass is

One level drives every surface: bar and dock, menus and panels,
notifications and terminal. Each surface keeps its own 5.1 opacity at the
default level, is solid at 0 and lets twice as much through at 100.
With the switch off (also Settings > Accessibility > Reduce transparency)
every surface is solid. A computer updated from 5.1 has no level file and
gets the default, so "on" looks exactly as before.

Used by zeta-accent (colors.css and the terminal), zeta-appearance (the
notifications) and zeta-shell (the terminal themes).
"""
from system import appearance_value

DEFAULT_LEVEL = 50

# Opacity of each surface at the default level, (dark theme, light theme):
# the values of 5.1. Notifications were "EE" (238 of 255) in both themes.
BASE = {
    "glass": (0.78, 0.82),               # bar and dock (@glass)
    "surface": (0.94, 0.96),             # menus, panels and their cards (@surface)
    "notification": (238 / 255, 238 / 255),
    "terminal": (0.96, 0.96),
}


def valid_level(value):
    """A level as zeta-appearance stores it: a whole number from 0 to 100."""
    return value.isdigit() and int(value) <= 100


def is_on():
    return appearance_value("transparency") != "0"


def level():
    value = appearance_value("transparency-level")
    return int(value) if valid_level(value) else DEFAULT_LEVEL


def opacity(surface, light=False, on=True, lvl=DEFAULT_LEVEL):
    """Opacity (0-1) of a surface for the switch and the level."""
    if not on:
        return 1.0
    base = BASE[surface][1 if light else 0]
    return 1.0 - (1.0 - base) * lvl / DEFAULT_LEVEL


def current(surface, light=False):
    """Opacity of a surface with the saved switch and level."""
    return opacity(surface, light, is_on(), level())


def alpha_byte(value):
    """Opacity as the two hex digits of a #RRGGBBAA color."""
    return "%02X" % round(value * 255)


def terminal(chosen=None, light=False):
    """Terminal opacity: the one chosen with "zeta shell transparency", else
    the system's. Solid when transparency is off, whatever was chosen."""
    if not is_on():
        return 1.0
    return float(chosen) if chosen is not None else current("terminal", light)


def shell_vars(light=False):
    """Values for zeta-accent, one NAME=value line each."""
    return "\n".join("%s_A=%.2f" % (name.upper(), current(name, light))
                     for name in ("glass", "surface", "terminal"))
