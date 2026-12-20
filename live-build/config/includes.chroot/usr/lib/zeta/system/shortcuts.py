# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS: ZETA's own keyboard shortcuts, changed in Settings › Keyboard.

The keys bound by default are in hyprland.lua (/etc/skel). A shortcut changed
in Settings is kept in ~/.config/zeta/shortcuts.json ({action: keys}) and
written as Lua to ~/.config/hypr/zeta_shortcuts.lua, which hyprland.lua runs
last: it unbinds the default keys of the changed actions, then binds the new
ones. The running compositor gets the same change through "hyprctl eval"
(live_code), so nothing is reloaded.

Keys are written the way hyprland.lua writes them: modifiers first, in the
order SUPER, CTRL, ALT, SHIFT, then one XKB key name ("SUPER + SHIFT + J").
Hyprland matches the key without its modifiers applied (level 1 of the
layout), so the name is the unshifted one.
"""
from __future__ import annotations

import json
import os
import re
from collections import namedtuple

from i18n import tr
from system import load_json

PREFS = os.path.expanduser("~/.config/zeta/shortcuts.json")
LUA = os.path.expanduser("~/.config/hypr/zeta_shortcuts.lua")

# id, default keys, command, bind description (title() gives the name)
Action = namedtuple("Action", "id keys command description")
ACTIONS = (
    Action("talk", "SUPER + J", "zeta-core --talk", ""),
    Action("mode", "SUPER + SHIFT + J", "zeta-core --mode", ""),
    Action("look", "SUPER + SHIFT + SPACE", "zeta-text-capture --zeta", ""),
    Action("text", "SUPER + SHIFT + T", "zeta-text-capture", ""),
    Action("dictate", "SUPER + D", "/usr/libexec/zeta-dictate", ""),
    Action("snap", "SUPER + Z", "zeta-snap menu", "zeta-snap:menu"),
    Action("search", "SUPER + S", "zeta-panel search", ""),
    Action("screenshot", "SUPER + SHIFT + S", "zeta-screenshot region", ""),
)
BY_ID = {a.id: a for a in ACTIONS}


def title(action_id: str) -> str:
    """The action's name in the UI language."""
    return {
        "talk": tr("Talk with ZETA"),
        "mode": tr("ZETA mode"),
        "look": tr("ZETA looks at an area"),
        "text": tr("Text from an area"),
        "dictate": tr("Dictation"),
        "snap": tr("Snap layouts"),
        "search": tr("Search"),
        "screenshot": tr("Screenshot of an area"),
    }[action_id]


MODS = ("SUPER", "CTRL", "ALT", "SHIFT")
# Hyprland's modifier mask bits (hyprctl binds: "modmask")
MOD_BITS = {"SHIFT": 1, "CTRL": 4, "ALT": 8, "SUPER": 64}
_KEY_NAME = re.compile(r"[A-Za-z0-9_]{1,40}")
# keys that do nothing on their own: pressing one alone is not a shortcut yet
_MODIFIER_KEYS = re.compile(r"(Shift|Control|Alt|Super|Meta|Hyper)_[LR]|ISO_Level[35]_(Shift|Lock)"
                            r"|ISO_(Next|Prev)_Group|Caps_Lock|Num_Lock|Mode_switch")
# keys no app types with: they may be used without Super, Ctrl or Alt
_FREE_KEY = re.compile(r"F(1[3-9]|2[0-4])|XF86\w+")
# text that may appear inside a generated Lua string: no quote, no backslash
_LUA_SAFE = re.compile(r"[A-Za-z0-9 _+:./-]{1,80}")


def is_modifier(name: str) -> bool:
    return bool(_MODIFIER_KEYS.fullmatch(name or ""))


def parse(keys: str):
    """(frozenset of modifiers, key name) for "SUPER + SHIFT + J", or None."""
    parts = [p.strip() for p in str(keys or "").split("+")]
    if not all(parts):
        return None
    *mods, key = parts
    mods = [m.upper() for m in mods]
    if any(m not in MODS for m in mods) or len(set(mods)) != len(mods):
        return None
    if not _KEY_NAME.fullmatch(key) or key.upper() in MODS or is_modifier(key):
        return None
    return frozenset(mods), key


def canonical(mods, key: str) -> str:
    """The keys as hyprland.lua writes them: "SUPER + SHIFT + J"."""
    if len(key) == 1:
        key = key.upper()
    return " + ".join([m for m in MODS if m in mods] + [key])


def _norm(pair):
    """(modifiers, key) compared without case: Hyprland finds key names
    case-insensitively."""
    return (pair[0], pair[1].lower()) if pair else None


def same(a: str, b: str) -> bool:
    na = _norm(parse(a))
    return na is not None and na == _norm(parse(b))


def leaves_typing_alone(mods, key: str) -> bool:
    """Super, or Ctrl and Alt together, or a key no app types with: Ctrl + C,
    Alt + F or Shift + A belong to the apps."""
    return "SUPER" in mods or {"CTRL", "ALT"} <= set(mods) or bool(_FREE_KEY.fullmatch(key))


def load(path: str = PREFS) -> dict:
    """{action id: keys} changed in Settings; anything unknown, invalid or
    equal to the default is dropped."""
    saved = load_json(path, {})
    out = {}
    for aid, keys in saved.items():
        a = BY_ID.get(aid)
        p = parse(keys) if isinstance(keys, str) else None
        if a is None or p is None or same(keys, a.keys):
            continue
        out[aid] = canonical(*p)
    return out


def effective(overrides: dict) -> dict:
    """{action id: the keys that run it now}."""
    return {a.id: overrides.get(a.id, a.keys) for a in ACTIONS}


def _lua_str(text: str) -> str:
    if not _LUA_SAFE.fullmatch(text):
        raise ValueError("unsafe Lua string: %r" % text)
    return '"%s"' % text


def _bind(action: Action, keys: str) -> str:
    extra = ", { description = %s }" % _lua_str(action.description) if action.description else ""
    return "hl.bind(%s, hl.dsp.exec_cmd(%s)%s)" % (_lua_str(keys), _lua_str(action.command), extra)


def _rebind(before: dict, after: dict) -> list:
    """Lua lines moving every changed action from its keys in «before» to its
    keys in «after»: all the unbinds first, so a key given up by one action
    can be taken by another."""
    changed = [a for a in ACTIONS if not same(before[a.id], after[a.id])]
    return (["hl.unbind(%s)" % _lua_str(before[a.id]) for a in changed]
            + [_bind(a, after[a.id]) for a in changed])


def lua_text(overrides: dict) -> str:
    """zeta_shortcuts.lua: run by hyprland.lua after its own shortcuts."""
    lines = _rebind(effective({}), effective(overrides))
    return ("-- Settings > Keyboard > ZETA's shortcuts (generated by ZETA RAYS Settings:\n"
            "-- changes made here are overwritten). Run at the end of hyprland.lua.\n"
            + "".join(line + "\n" for line in lines))


def live_code(before: dict, after: dict) -> str:
    """Lua for "hyprctl eval": the running compositor goes from the overrides
    «before» to the overrides «after»."""
    return "; ".join(_rebind(effective(before), effective(after)))


def save(overrides: dict) -> None:
    """Keep the overrides and write the Lua file; with none left, both files
    go (hyprland.lua then keeps its own keys)."""
    from system import atomic_write
    if not overrides:
        for path in (PREFS, LUA):
            try:
                os.remove(path)
            except FileNotFoundError:
                pass
        return
    text = lua_text(overrides)
    for path, data in ((PREFS, json.dumps(overrides, indent=1) + "\n"), (LUA, text)):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        atomic_write(path, data)


def keys_from_bind(modmask: int, key: str):
    """(modifiers, key) of an entry of "hyprctl -j binds"."""
    mods = frozenset(m for m, bit in MOD_BITS.items() if modmask & bit)
    return mods, key


def bound_now():
    """[(modifiers, key)] of the shortcuts Hyprland has now (outside submaps),
    or None outside a session."""
    from system import hypr_ipc
    data = hypr_ipc.request_json("binds", timeout=2.0)
    if not isinstance(data, list):
        return None
    return [keys_from_bind(int(b.get("modmask") or 0), str(b.get("key") or ""))
            for b in data if isinstance(b, dict) and not b.get("submap") and b.get("key")]


_LUA_BIND = re.compile(r'hl\.bind\(\s*(mod\s*\.\.\s*)?"([^"]+)"')


def bound_in_text(text: str) -> list:
    """[(modifiers, key)] of the hl.bind lines of a hyprland.lua with literal
    keys (`mod .. " + J"` is Super + J): the check when Hyprland cannot be
    asked."""
    out = []
    for m in _LUA_BIND.finditer(text):
        p = parse(("SUPER" if m.group(1) else "") + m.group(2))
        if p:
            out.append(p)
    return out


def problem(action_id: str, keys: str, overrides: dict, bound) -> str:
    """Why «keys» cannot run the action, or "" when they can. «bound» is
    bound_now() or bound_in_text(): (modifiers, key) pairs already taken."""
    p = parse(keys)
    if p is None:
        return tr("These keys cannot be used.")
    mods, key = p
    if not leaves_typing_alone(mods, key):
        return tr("Use Super, or Ctrl and Alt together: the other keys belong to your apps.")
    now = effective(overrides)
    if same(keys, now[action_id]):
        return ""
    for a in ACTIONS:
        if a.id != action_id and same(keys, now[a.id]):
            return tr("Already used for {name}.").format(name=title(a.id))
    # the default keys of a changed action are unbound: free again
    freed = {_norm(parse(a.keys)) for a in ACTIONS if a.id in overrides}
    want = _norm(p)
    if want not in freed and any(_norm(b) == want for b in bound or ()):
        return tr("Already used by another shortcut.")
    return ""


def changed(overrides: dict, action_id: str, keys: str) -> dict:
    """The overrides with «keys» for the action (back to the default keys:
    no override)."""
    out = dict(overrides)
    if same(keys, BY_ID[action_id].keys):
        out.pop(action_id, None)
    else:
        out[action_id] = canonical(*parse(keys))
    return out
