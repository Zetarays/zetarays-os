# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA Core capabilities: Settings by voice (5.0).

Every simple value of Settings can be changed by saying it:

  set_text_size(size?, change?)          Appearance › Text size (zeta-appearance font-size)
  set_accent_color(color)                Appearance › Accent color (zeta-accent)
  set_display_scale(scale?, change?)     Appearance › Interface scaling (zeta-appearance scale)
  set_pointer_size(size?, change?)       Appearance › Pointer size (zeta-appearance cursor-size)
  do_not_disturb(on?)                    Notifications › Do Not Disturb (zeta-dnd)
  notification_sound(on?)                Notifications › Sound (zeta-appearance notification-sound)
  set_lock_delay(minutes)                Lock Screen › Lock the screen after (auto-lock)
  set_screen_off_delay(minutes)          Lock Screen › Turn off the screen after (screen-off)
  set_power_mode(mode)                   Power & Battery › Power Mode (power-profiles-daemon)
  set_keyboard_layout(layout?)           the keyboard in use, among those of Language & Region
  set_pointer_speed(speed?, change?)     Keyboard & Mouse › Pointer speed (ui/input_page.py)
  natural_scrolling(on?, device?)        Keyboard & Mouse › Natural scrolling (ui/input_page.py)
  show_hidden_files(on?)                 the file manager (Thunar) and the file dialogs
  night_light_schedule(schedule, ...)    the night light's schedule (system/night_light.py)
  set_dock_position(position)            Dock › Bar position (zeta-appearance dock-position)
  set_language(language?)                opens Language & Region: a new language needs a new login

Each one goes through the back-end its Settings page uses, reads the value
back after the change (the answer says the new value and the previous one)
and returns Outcome.data["undo"] = {"capability": name, "arguments": {...}}:
the same capability with the previous value, plus "expect", the value the
change left. Undoing refuses (data["changed"]) when the value was changed
again in the meantime, so an undo never overwrites a newer choice.

understand() holds the local rules for the common phrasings (language data:
i18n-data/settings.json); agent/understanding.py calls it before the 4.5
rules, so these requests never wait for the model.
"""
from __future__ import annotations

import json
import re

from i18n import ntr, tr
from i18n_data import load

from . import state as S
from .capabilities import Outcome, capabilities

_W = load("settings")
_R = {k: re.compile(v) for k, v in _W["patterns"].items()}


# ================================================================ back-ends
# Small functions around the commands and modules the Settings pages use;
# tools/tests/test_settings_voice.py replaces them with fakes.

def appearance_get() -> dict:
    """Every zeta-appearance value (key -> text), as Settings reads them."""
    _rc, out, _e = S.run(["zeta-appearance", "get"], timeout=10)
    values = {}
    for line in out.splitlines():
        k, _, v = line.partition("=")
        if k.strip():
            values[k.strip()] = v.strip()
    return values


def appearance_set(key: str, value) -> tuple[bool, str]:
    """zeta-appearance set KEY VALUE: saves and applies (it validates the value)."""
    rc, _o, err = S.run(["zeta-appearance", "set", key, str(value)], timeout=90)
    return rc == 0, err


def dnd_get() -> bool | None:
    _rc, out, _e = S.run(["zeta-dnd", "status"], timeout=5)
    try:
        return bool(json.loads(out)["dnd"])
    except (ValueError, KeyError, TypeError):
        return None


def dnd_set(on: bool) -> tuple[bool, str]:
    rc, _o, err = S.run(["zeta-dnd", "on" if on else "off"], timeout=10)
    return rc == 0, err


def accent_get() -> str:
    from ui import accent
    return accent.chosen_hex()


def accent_set(color: str) -> tuple[bool, str]:
    rc, _o, err = S.run(["zeta-accent", color], timeout=90)
    return rc == 0, err


def notification_sound_available() -> bool:
    from system import notifications
    return bool(notifications.sound_file())


def power_module():
    from system import power
    return power


def night_light_module():
    from system import night_light
    return night_light


def input_page():
    """Settings › Keyboard & Mouse: load(), save(), hypr_table(), lua_literal,
    session_layouts(), layout_names(), has_touchpad() (it imports GTK)."""
    from ui import input_page as page
    return page


def hypr_eval(code: str) -> bool:
    """Lua run inside the running Hyprland, waiting for its answer."""
    if not S.desktop_active():
        return False
    rc, _o, _e = S.run(["hyprctl", "eval", code], timeout=5)
    return rc == 0


def hypr_option(name: str):
    """A Hyprland option as the compositor holds it now (None outside a session)."""
    if not S.desktop_active():
        return None
    data = S.hypr_json("getoption " + name)
    if not isinstance(data, dict):
        return None
    for k in ("float", "int", "bool"):
        if k in data:
            return data[k]
    return None


def keyboards() -> list[dict]:
    data = S.hypr_json("devices")
    return (data or {}).get("keyboards") or [] if isinstance(data, dict) else []


def switch_layout(index: int) -> bool:
    rc, _o, _e = S.run(["hyprctl", "switchxkblayout", "all", str(index)], timeout=5)
    S.run(["pkill", "-RTMIN+14", "-x", "waybar"], timeout=3)       # the indicator in the bar
    return rc == 0


_THUNAR = ["xfconf-query", "-c", "thunar", "-p", "/last-show-hidden"]
_CHOOSERS = ("org.gtk.gtk4.Settings.FileChooser", "org.gtk.Settings.FileChooser")


def hidden_files_get() -> bool | None:
    rc, out, _e = S.run(_THUNAR, timeout=5)
    if rc == 0 and out.strip() in ("true", "false"):
        return out.strip() == "true"
    if rc != 127:
        return False                       # never set: Thunar hides them
    rc, out, _e = S.run(["gsettings", "get", _CHOOSERS[0], "show-hidden"], timeout=5)
    return out.strip() == "true" if rc == 0 else None


def hidden_files_set(on: bool) -> tuple[bool, str]:
    word = "true" if on else "false"
    rc, _o, err = S.run(_THUNAR + ["-n", "-t", "bool", "-s", word], timeout=5)
    for schema in _CHOOSERS:                # the file dialogs of the apps (GTK 4 and 3)
        S.run(["gsettings", "set", schema, "show-hidden", word], timeout=5)
    return rc in (0, 127), err


def open_settings_page(page: str) -> Outcome:
    from . import capabilities as C
    return C.open_settings({"page": page})


# ================================================================ helpers
def _bool(value):
    """True, False or None (switch) from what the model or a rule gave."""
    if isinstance(value, bool) or value is None:
        return value
    word = str(value).strip().lower()
    if word in ("true", "1", "yes", "on", "show", "enable", "enabled"):
        return True
    if word in ("false", "0", "no", "off", "hide", "disable", "disabled"):
        return False
    return None


def _number(value):
    """A number from 12, "12", "+2", "12%", "1,25"; None when it is not one."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    m = re.fullmatch(r"\s*([+-]?\d+(?:[.,]\d+)?)\s*%?\s*", str(value))
    return float(m.group(1).replace(",", ".")) if m else None


def _step(change, step):
    """+step / -step from «+2», «-1», «up», «down», «bigger»..."""
    if change is None:
        return None
    word = str(change).strip().lower()
    if word in ("up", "more", "bigger", "larger", "faster", "+", "increase"):
        return step
    if word in ("down", "less", "smaller", "slower", "-", "decrease"):
        return -step
    n = _number(change)
    return None if n is None else n


def _undo(name: str, arguments: dict, left) -> dict:
    """The undo data of a change (agent/cap_undo.py runs it): the same
    capability with the previous value. "check"/"left" let cap_undo refuse
    when the value was changed again; "expect" makes the capability itself
    refuse too, whoever runs it."""
    return {"capability": name, "arguments": dict(arguments, expect=left), "check": "setting",
            "left": {"capability": name, "value": left}, "label": _undo_label(name, arguments)}


def _undo_label(name: str, a: dict) -> str:
    """The text of the Undo button: what undoing will bring back."""
    if name == "set_text_size":
        return tr("Text size back to {value} points").format(value=a.get("size"))
    if name == "set_pointer_size":
        return tr("Pointer size back to {value}").format(value=a.get("size"))
    if name == "set_lock_delay":
        return tr("Screen lock delay back to {time}").format(time=_minutes_label(int(a.get("minutes") or 0)))
    if name == "set_screen_off_delay":
        return tr("Screen turn-off delay back to {time}").format(time=_minutes_label(int(a.get("minutes") or 0)))
    if name == "set_display_scale":
        return tr("Interface scale back to {scale}").format(scale=_scale_label(str(a.get("scale"))))
    if name == "set_dock_position":
        return tr("Bar back to the top") if a.get("position") == "top" else tr("Bar back to the bottom")
    if name == "notification_sound":
        return tr("Turn the notification sound back on") if a.get("on") else \
            tr("Turn the notification sound off again")
    if name == "do_not_disturb":
        return tr("Turn Do Not Disturb back on") if a.get("on") else tr("Turn Do Not Disturb off again")
    if name == "set_accent_color":
        return tr("Accent color back to {color}").format(color=_color_name(str(a.get("color"))))
    if name == "set_power_mode":
        return tr("Power mode back to {mode}").format(mode=_mode_name(str(a.get("mode"))))
    if name == "set_keyboard_layout":
        return tr("Keyboard back to {layout}").format(layout=str(a.get("layout") or "").upper())
    if name == "set_pointer_speed":
        return tr("Pointer speed back to {speed}%").format(speed=a.get("speed"))
    if name == "show_hidden_files":
        return tr("Show hidden files again") if a.get("on") else tr("Hide hidden files again")
    if name == "natural_scrolling":
        return tr("Natural scrolling back as it was")
    if name == "night_light_schedule":
        return tr("Night light back as it was")
    return tr("Put it back as it was")


def _current(name: str, left):
    """The value a setting has now, in the form the change left it (for the
    undo check); None when it can't be read."""
    if name in _NUMBERS:
        key, default = _NUMBERS[name]
        return _int_of(appearance_get(), key, default)
    if name == "set_display_scale":
        return appearance_get().get("scale", "auto") or "auto"
    if name == "set_dock_position":
        return appearance_get().get("dock-position", "bottom") or "bottom"
    if name == "notification_sound":
        return appearance_get().get("notification-sound", "0") == "1"
    if name == "do_not_disturb":
        return dnd_get()
    if name == "set_accent_color":
        return accent_get()
    if name == "set_power_mode":
        return (power_module().power_profiles() or {}).get("active")
    if name == "set_keyboard_layout":
        page = input_page()
        codes = [c for c in page.session_layouts()[0].split(",") if c]
        return _active_layout(codes, page.layout_names())
    if name == "set_pointer_speed":
        return round(float(input_page().load()["sensitivity"]), 2)
    if name == "natural_scrolling":
        prefs = input_page().load()
        return {d: bool(prefs[_SCROLL_KEYS[d][0]]) for d in (left or {}) if d in _SCROLL_KEYS}
    if name == "show_hidden_files":
        return hidden_files_get()
    if name == "night_light_schedule":
        conf = night_light_module().load()
        return {k: conf[k] for k in _NIGHT_KEYS}
    return None


def check_setting(left) -> str | None:
    """cap_undo's check "setting": None when the setting still has the value
    the change left, else the reason the undo is refused."""
    name = (left or {}).get("capability")
    try:
        now = _current(name, left.get("value"))
    except Exception:  # noqa: BLE001 - an unreadable state is a reason not to undo
        now = None
    if now is not None and now == left.get("value"):
        return None
    return tr("the setting was changed again after that")


# zeta-appearance numbers: capability -> (key, default)
_NUMBERS = {"set_text_size": ("font-size", 10), "set_pointer_size": ("cursor-size", 24),
            "set_lock_delay": ("auto-lock", 10), "set_screen_off_delay": ("screen-off", 10)}


def _changed_since(args, now, shown) -> Outcome | None:
    """For an undo: the value must still be the one the change left."""
    if "expect" not in args or args["expect"] is None:
        return None
    if str(args["expect"]) == str(now):
        return None
    return Outcome(False, tr("the setting was changed again afterwards (now: {value})").format(value=shown),
                   {"changed": True})


def _int_of(values: dict, key: str, default: int) -> int:
    try:
        return int(values.get(key, default))
    except (TypeError, ValueError):
        return default


def _not_changed(error: str) -> Outcome:
    return Outcome(False, tr("I couldn't change it: {error}").format(
        error=(error or "").strip()[:160] or tr("the value didn't change")))


def _minutes_label(n: int) -> str:
    if n == 0:
        return tr("Never")
    if n >= 60 and n % 60 == 0:
        return ntr("{n} hour", "{n} hours", n // 60).format(n=n // 60)
    return ntr("{n} minute", "{n} minutes", n).format(n=n)


# ================================================================ appearance values
def _appearance_number(name, key, args, lo, hi, step, default, arg, say, say_same, say_now):
    """A number kept by zeta-appearance (text size, pointer size, idle times):
    the new value from args[arg], args["change"] or args["default"]; set,
    then read back."""
    old = _int_of(appearance_get(), key, default)
    refused = _changed_since(args, old, old)
    if refused:
        return refused
    if args.get(arg) is not None:
        n = _number(args[arg])
        if n is None:
            return Outcome(False, tr("I didn't understand the value “{value}”.").format(value=args[arg]))
        target = int(round(n))
    elif args.get("change") is not None:
        d = _step(args["change"], step)
        if d is None:
            return Outcome(False, tr("I didn't understand the value “{value}”.").format(value=args["change"]))
        target = old + int(round(d))
    elif _bool(args.get("default")):
        target = default
    else:
        return Outcome(True, say_now(old), {"value": old})
    target = max(lo, min(hi, target))
    if target == old:
        return Outcome(True, say_same(old), {"value": old})
    ok, err = appearance_set(key, target)
    now = _int_of(appearance_get(), key, default)
    if not ok or now != target:
        return _not_changed(err)
    return Outcome(True, say(now, old), {"value": now, "undo": _undo(name, {arg: old}, now)})


@capabilities("set_text_size", "Makes the text of menus, panels and apps bigger or smaller (8-16 points).",
              {"size": "8-16 points (optional)", "change": "+N or -N points (optional)",
               "default": "true to go back to the normal size (optional)"})
def set_text_size(args):
    return _appearance_number(
        "set_text_size", "font-size", args, 8, 16, 2, 10, "size",
        lambda new, old: tr("Text size: {size} points (it was {old}).").format(size=new, old=old),
        lambda v: (tr("The text is already as big as it gets: {size} points.") if v >= 16 else
                   tr("The text is already as small as it gets: {size} points.") if v <= 8 else
                   tr("The text size is already {size} points.")).format(size=v),
        lambda v: tr("The text size is {size} points.").format(size=v))


@capabilities("set_pointer_size", "Makes the mouse pointer bigger or smaller (16-48).",
              {"size": "16-48 (optional)", "change": "+N or -N (optional)",
               "default": "true to go back to the normal size (optional)"})
def set_pointer_size(args):
    return _appearance_number(
        "set_pointer_size", "cursor-size", args, 16, 48, 8, 24, "size",
        lambda new, old: tr("Pointer size: {size} (it was {old}).").format(size=new, old=old),
        lambda v: tr("The pointer size is already {size}.").format(size=v),
        lambda v: tr("The pointer size is {size}.").format(size=v))


@capabilities("set_lock_delay", "After how many idle minutes the screen locks by itself (0 = never).",
              {"minutes": "0-120, 0 = never"})
def set_lock_delay(args):
    def say(new, old):
        if new == 0:
            return tr("The screen no longer locks by itself (before: after {old}).").format(
                old=_minutes_label(old))
        return tr("The screen now locks after {time} without use (before: {old}).").format(
            time=_minutes_label(new), old=_minutes_label(old) if old else tr("never"))
    return _appearance_number(
        "set_lock_delay", "auto-lock", args, 0, 120, 5, 10, "minutes", say,
        lambda v: (tr("The screen already locks after {time} without use.").format(time=_minutes_label(v))
                   if v else tr("The screen already never locks by itself.")),
        lambda v: (tr("The screen locks after {time} without use.").format(time=_minutes_label(v))
                   if v else tr("The screen never locks by itself.")))


@capabilities("set_screen_off_delay", "After how many idle minutes the screen turns off (0 = never).",
              {"minutes": "0-120, 0 = never"})
def set_screen_off_delay(args):
    def say(new, old):
        if new == 0:
            return tr("The screen no longer turns off by itself (before: after {old}).").format(
                old=_minutes_label(old))
        return tr("The screen now turns off after {time} without use (before: {old}).").format(
            time=_minutes_label(new), old=_minutes_label(old) if old else tr("never"))
    return _appearance_number(
        "set_screen_off_delay", "screen-off", args, 0, 120, 5, 10, "minutes", say,
        lambda v: (tr("The screen already turns off after {time} without use.").format(
            time=_minutes_label(v)) if v else tr("The screen already never turns off by itself.")),
        lambda v: (tr("The screen turns off after {time} without use.").format(time=_minutes_label(v))
                   if v else tr("The screen never turns off by itself.")))


# --- interface scale ---------------------------------------------------------
SCALES = ("1", "1.25", "1.5", "2")          # the fixed choices of Settings › Appearance


def _scale_label(value: str) -> str:
    if value == "auto":
        return tr("Automatic")
    try:
        return "%d%%" % round(float(value) * 100)
    except ValueError:
        return value


def _scale_id(value) -> str | None:
    """«auto», 125, «125%», 1.25, «1,25» -> the Settings id ("1.25")."""
    word = str(value).strip().lower()
    if word in ("auto", "automatic") or _R["auto"].search(word):
        return "auto"
    n = _number(word.rstrip("x"))
    if n is None:
        return None
    if n > 3:
        n = n / 100
    for s in SCALES:
        if abs(float(s) - n) < 0.01:
            return s
    return None


def _scale_in_use() -> float:
    mons = S.hypr_json("monitors") or []
    try:
        return float(mons[0]["scale"])
    except (IndexError, KeyError, TypeError, ValueError):
        return 1.0


@capabilities("set_display_scale", "Makes everything on the screen bigger or smaller (interface scale: "
              "automatic, 100%, 125%, 150%, 200%).",
              {"scale": "auto, 100, 125, 150 or 200 (optional)", "change": "+1 bigger, -1 smaller (optional)"})
def set_display_scale(args):
    old = appearance_get().get("scale", "auto") or "auto"
    refused = _changed_since(args, old, _scale_label(old))
    if refused:
        return refused
    if args.get("scale") is not None:
        target = _scale_id(args["scale"])
        if target is None:
            return Outcome(False, tr("The interface scale can be automatic, 100%, 125%, 150% or 200%."))
    elif args.get("change") is not None:
        d = _step(args["change"], 1)
        if d is None or d == 0:
            return Outcome(False, tr("I didn't understand the value “{value}”.").format(value=args["change"]))
        now = float(old) if old in SCALES else _scale_in_use()
        values = [float(s) for s in SCALES]
        if d > 0:
            bigger = [v for v in values if v > now + 0.01]
            if not bigger:
                return Outcome(True, tr("The interface is already at the largest scale, 200%."), {"value": old})
            target = SCALES[values.index(bigger[0])]
        else:
            smaller = [v for v in values if v < now - 0.01]
            if not smaller:
                return Outcome(True, tr("The interface is already at the smallest scale, 100%."), {"value": old})
            target = SCALES[values.index(smaller[-1])]
    else:
        return Outcome(True, tr("Interface scale: {scale}.").format(scale=_scale_label(old)), {"value": old})
    if target == old:
        return Outcome(True, tr("The interface scale is already {scale}.").format(scale=_scale_label(old)),
                       {"value": old})
    ok, err = appearance_set("scale", target)
    now = appearance_get().get("scale", "auto") or "auto"
    if not ok or now != target:
        return _not_changed(err)
    return Outcome(True, tr("Interface scale: {scale} (it was {old}).").format(
        scale=_scale_label(now), old=_scale_label(old)),
        {"value": now, "undo": _undo("set_display_scale", {"scale": old}, now)})


# --- the bar ----------------------------------------------------------------------
@capabilities("set_dock_position", "Moves the bar with the Dock to the top or the bottom of the screen.",
              {"position": "top or bottom"}, ["position"])
def set_dock_position(args):
    want = _W["positions"].get(S.norm(str(args.get("position") or "")), "")
    if want not in ("top", "bottom"):
        return Outcome(False, tr("The bar can be at the top or at the bottom."))
    old = appearance_get().get("dock-position", "bottom") or "bottom"
    refused = _changed_since(args, old, old)
    if refused:
        return refused
    say = {"top": tr("The bar is at the top."), "bottom": tr("The bar is at the bottom.")}
    if want == old:
        return Outcome(True, say[old], {"value": old})
    ok, err = appearance_set("dock-position", want)
    now = appearance_get().get("dock-position", "bottom")
    if not ok or now != want:
        return _not_changed(err)
    return Outcome(True, tr("I moved the bar: it is now at the top.") if now == "top" else
                   tr("I moved the bar: it is now at the bottom."),
                   {"value": now, "undo": _undo("set_dock_position", {"position": old}, now)})


# --- notification sound ----------------------------------------------------------
@capabilities("notification_sound", "Turns the sound of new notifications on or off.",
              {"on": "true or false (optional: switches it)"})
def notification_sound(args):
    old = appearance_get().get("notification-sound", "0") == "1"
    refused = _changed_since(args, old, tr("on") if old else tr("off"))
    if refused:
        return refused
    on = _bool(args.get("on"))
    on = (not old) if on is None else on
    if on and not notification_sound_available():
        return Outcome(False, tr("This system has no sound file for notifications, so they stay silent."))
    if on == old:
        return Outcome(True, tr("The notification sound is already on.") if on else
                       tr("The notification sound is already off."), {"value": old})
    ok, err = appearance_set("notification-sound", "1" if on else "0")
    now = appearance_get().get("notification-sound", "0") == "1"
    if not ok or now != on:
        return _not_changed(err)
    return Outcome(True, tr("Notification sound on.") if now else tr("Notification sound off."),
                   {"value": now, "undo": _undo("notification_sound", {"on": old}, now)})


# --- Do Not Disturb ---------------------------------------------------------------
@capabilities("do_not_disturb", "Turns Do Not Disturb on or off (notifications stay silent).",
              {"on": "true or false (optional: switches it)"})
def do_not_disturb(args):
    old = dnd_get()
    if old is None:
        return Outcome(False, tr("I can't read the state of Do Not Disturb."))
    refused = _changed_since(args, old, tr("on") if old else tr("off"))
    if refused:
        return refused
    on = _bool(args.get("on"))
    on = (not old) if on is None else on
    if on == old:
        return Outcome(True, tr("Do Not Disturb is already on.") if on else
                       tr("Do Not Disturb is already off."), {"value": old})
    ok, err = dnd_set(on)
    now = dnd_get()
    if not ok or now != on:
        return _not_changed(err)
    return Outcome(True, tr("Do Not Disturb is on: notifications stay silent (critical ones still appear).")
                   if now else tr("Do Not Disturb is off: notifications appear again."),
                   {"value": now, "undo": _undo("do_not_disturb", {"on": old}, now)})


# --- accent color -------------------------------------------------------------------
def _palette():
    from ui import accent
    return accent


def _color_hex(value) -> str | None:
    """A color name (Italian or English), a palette key or #RRGGBB -> #RRGGBB."""
    word = S.norm(str(value or "")).strip("«»\"'“” .")
    m = re.fullmatch(r"#?([0-9a-f]{6})", word)
    if m:
        return "#" + m.group(1).upper()
    key = _W["colors"].get(word, word)
    if key.startswith("#"):
        return key.upper()
    return _palette().color_of(key)


def _color_name(hex_color: str) -> str:
    acc = _palette()
    for key, color, _name in acc.PALETTE:
        if color == hex_color:
            return acc.color_name(key)
    return {"#FFB020": tr("Yellow"), "#FF8A34": tr("Orange"), "#FF6FA5": tr("Pink"),
            "#2DD4BF": tr("Turquoise"), "#8A8A8E": tr("Gray")}.get(hex_color, hex_color)


@capabilities("set_accent_color", "Changes the accent color of the whole interface (blue, red, green, purple, "
              "white, yellow, orange, pink, turquoise, gray or #RRGGBB).",
              {"color": "the color name or #RRGGBB"}, ["color"])
def set_accent_color(args):
    want = _color_hex(args.get("color"))
    if want is None:
        return Outcome(False, tr("I don't know the color “{color}”. Try blue, red, green, purple or white.").format(
            color=args.get("color")))
    old = accent_get()
    refused = _changed_since(args, old, _color_name(old))
    if refused:
        return refused
    if want == old:
        return Outcome(True, tr("The accent color is already {color}.").format(color=_color_name(old)),
                       {"value": old})
    ok, err = accent_set(want)
    now = accent_get()
    if not ok or now != want:
        return _not_changed(err)
    return Outcome(True, tr("Accent color: {color} (it was {old}).").format(
        color=_color_name(now), old=_color_name(old)),
        {"value": now, "undo": _undo("set_accent_color", {"color": old}, now)})


# --- power mode ---------------------------------------------------------------------------
def _mode_name(mode: str) -> str:
    return {"power-saver": tr("Power Saver"), "balanced": tr("Balanced"),
            "performance": tr("Performance")}.get(mode, mode)


@capabilities("set_power_mode", "Power mode: power saver, balanced or performance.",
              {"mode": "power-saver, balanced or performance"}, ["mode"])
def set_power_mode(args):
    word = S.norm(str(args.get("mode") or ""))
    want = _W["power_modes"].get(word, word)
    if want not in ("power-saver", "balanced", "performance"):
        return Outcome(False, tr("The power modes are Power Saver, Balanced and Performance."))
    power = power_module()
    info = power.power_profiles()
    if not info:
        return Outcome(False, tr("This computer has no power modes to choose from."))
    old = info.get("active") or "balanced"
    refused = _changed_since(args, old, _mode_name(old))
    if refused:
        return refused
    if want not in (info.get("available") or []):
        return Outcome(False, tr("This computer doesn't offer the {mode} mode.").format(mode=_mode_name(want)))
    if want == old:
        return Outcome(True, tr("The power mode is already {mode}.").format(mode=_mode_name(old)), {"value": old})
    power.set_power_profile(want)
    now = (power.power_profiles() or {}).get("active")
    if now != want:
        return _not_changed(tr("the power mode didn't change"))
    text = tr("Power mode: {mode} (it was {old}).").format(mode=_mode_name(now), old=_mode_name(old))
    if want == "performance" and info.get("degraded"):
        text += " " + tr("Performance is limited right now") + "."
    return Outcome(True, text, {"value": now, "undo": _undo("set_power_mode", {"mode": old}, now)})


# --- keyboard layout -------------------------------------------------------------------------
def _active_layout(codes: list[str], names: dict) -> str | None:
    kbs = keyboards()
    main = next((k for k in kbs if k.get("main")), kbs[0] if kbs else None)
    if not main:
        return None
    keymap = main.get("active_keymap") or ""
    for code in codes:
        if names.get(code) == keymap:
            return code
    idx = main.get("active_layout_index")
    if isinstance(idx, int) and 0 <= idx < len(codes):
        return codes[idx]
    return None


def _layout_label(code: str, names: dict) -> str:
    return names.get(code) or code.upper()


@capabilities("set_keyboard_layout", "Switches the keyboard layout in use (among the keyboards chosen in "
              "Language & Region), or to the next one.",
              {"layout": "a language or a layout code, e.g. italian, us (optional: the next keyboard)"})
def set_keyboard_layout(args):
    if not S.desktop_active():
        return Outcome(False, tr("The keyboard can be switched only inside the desktop session."))
    page = input_page()
    layouts, _options = page.session_layouts()
    codes = [c for c in layouts.split(",") if c]
    names = page.layout_names()
    old = _active_layout(codes, names) or (codes[0] if codes else None)
    refused = _changed_since(args, old, _layout_label(old or "", names))
    if refused:
        return refused
    asked = S.norm(str(args.get("layout") or "")).strip()
    if asked in ("", "next", "other"):
        if len(codes) < 2:
            return Outcome(False, tr("There is only one keyboard ({layout}). Others can be added in Settings › "
                                     "Language & Region.").format(layout=_layout_label(old or "us", names)))
        want = codes[(codes.index(old) + 1) % len(codes)] if old in codes else codes[0]
    else:
        wanted = [asked] if asked in codes else list(_W["layouts"].get(asked, []))
        if not wanted:
            wanted = [c for c, d in names.items() if S.norm(d).split(" (")[0] == asked]
        want = next((c for c in wanted if c in codes), None)
        if want is None:
            opened = open_settings_page("language")
            text = tr("{layout} isn't among your keyboards. Add it in Settings › Language & Region (the "
                      "administrator password is needed, because it applies to the login screen too).").format(
                layout=_layout_label(wanted[0], names) if wanted else args.get("layout"))
            if opened.ok:
                text += " " + tr("I opened the page for you.")
            return Outcome(False, text)
    if want == old:
        return Outcome(True, tr("The keyboard is already {layout}.").format(layout=_layout_label(old, names)),
                       {"value": old})
    switch_layout(codes.index(want))
    now = S.wait(lambda: _active_layout(codes, names) == want, 2) and want
    if now != want:
        return _not_changed(tr("the keyboard didn't change"))
    return Outcome(True, tr("Keyboard: {layout} (it was {old}).").format(
        layout=_layout_label(want, names), old=_layout_label(old or "", names)),
        {"value": want, "undo": _undo("set_keyboard_layout", {"layout": old}, want)})


# --- mouse and touchpad --------------------------------------------------------------------------
def _speed_percent(sensitivity: float) -> int:
    """Hyprland's sensitivity (-1..1) as the position of the Settings slider."""
    return int(round((float(sensitivity) + 1) * 50))


def _apply_input(page, prefs) -> bool:
    page.save(prefs)
    return hypr_eval("hl.config(%s)" % page.lua_literal(page.hypr_table(prefs)))


@capabilities("set_pointer_speed", "Mouse and touchpad pointer speed (0-100%, 50% is the normal speed).",
              {"speed": "0-100 (optional)", "change": "+N or -N (optional)",
               "default": "true to go back to the normal speed (optional)"})
def set_pointer_speed(args):
    page = input_page()
    prefs = page.load()
    old = round(float(prefs["sensitivity"]), 2)
    refused = _changed_since(args, old, "%d%%" % _speed_percent(old))
    if refused:
        return refused
    if args.get("speed") is not None:
        n = _number(args["speed"])
        if n is None:
            return Outcome(False, tr("I didn't understand the value “{value}”.").format(value=args["speed"]))
        target = n / 50.0 - 1
    elif args.get("change") is not None:
        d = _step(args["change"], 20)
        if d is None:
            return Outcome(False, tr("I didn't understand the value “{value}”.").format(value=args["change"]))
        target = old + d / 50.0
    elif _bool(args.get("default")):
        target = 0.0
    else:
        return Outcome(True, tr("Pointer speed: {speed}%.").format(speed=_speed_percent(old)), {"value": old})
    target = round(max(-1.0, min(1.0, target)), 2)
    if abs(target - old) < 0.005:
        return Outcome(True, tr("The pointer speed is already {speed}%.").format(speed=_speed_percent(old)),
                       {"value": old})
    prefs["sensitivity"] = target
    _apply_input(page, prefs)
    saved = round(float(page.load()["sensitivity"]), 2)
    live = hypr_option("input:sensitivity")
    if abs(saved - target) > 0.005 or (live is not None and abs(float(live) - target) > 0.01):
        return _not_changed(tr("the pointer speed didn't change"))
    return Outcome(True, tr("Pointer speed: {speed}% (it was {old}%).").format(
        speed=_speed_percent(saved), old=_speed_percent(old)),
        {"value": saved, "undo": _undo("set_pointer_speed", {"speed": _speed_percent(old)}, saved)})


_SCROLL_KEYS = {"mouse": ("natural_scroll", "input:natural_scroll"),
                "touchpad": ("touchpad_natural_scroll", "input:touchpad:natural_scroll")}


@capabilities("natural_scrolling", "Natural scrolling (the content follows the fingers or the wheel) on or off, "
              "for the mouse, the touchpad or both.",
              {"on": "true or false (optional: switches it)", "device": "mouse, touchpad or both (optional)"})
def natural_scrolling(args):
    page = input_page()
    prefs = page.load()
    device = _W["devices"].get(S.norm(str(args.get("device") or "")), "")
    if not device:
        device = "both"
    devices = ["mouse", "touchpad"] if device == "both" else [device]
    old = {d: bool(prefs[_SCROLL_KEYS[d][0]]) for d in devices}
    if "expect" in args and isinstance(args["expect"], dict):
        if any(old.get(d) != bool(v) for d, v in args["expect"].items() if d in old):
            return Outcome(False, tr("the setting was changed again afterwards (now: {value})").format(
                value=", ".join("%s %s" % (d, tr("on") if v else tr("off")) for d, v in old.items())),
                {"changed": True})
    on = _bool(args.get("on"))
    if isinstance(args.get("on"), dict):              # an undo: one value per device
        want = {d: bool(args["on"].get(d, old[d])) for d in devices}
    else:
        want = {d: (not old[d]) if on is None else on for d in devices}
    if want == old:
        return Outcome(True, _scroll_text(want, device, already=True), {"value": old})
    for d, v in want.items():
        prefs[_SCROLL_KEYS[d][0]] = v
    _apply_input(page, prefs)
    saved = page.load()
    now = {d: bool(saved[_SCROLL_KEYS[d][0]]) for d in devices}
    live_ok = all(hypr_option(_SCROLL_KEYS[d][1]) in (None, int(v), v) for d, v in want.items())
    if now != want or not live_ok:
        return _not_changed(tr("natural scrolling didn't change"))
    return Outcome(True, _scroll_text(now, device),
                   {"value": now, "undo": _undo("natural_scrolling", {"on": old, "device": device}, now)})


def _scroll_text(state: dict, device: str, already=False) -> str:
    values = set(state.values())
    if len(values) > 1:
        return tr("Natural scrolling: on for the {on}, off for the {off}.").format(
            on=tr("mouse") if state.get("mouse") else tr("touchpad"),
            off=tr("touchpad") if state.get("mouse") else tr("mouse"))
    on = values.pop()
    texts = {
        ("mouse", True): tr("Natural scrolling on for the mouse."),
        ("mouse", False): tr("Natural scrolling off for the mouse."),
        ("touchpad", True): tr("Natural scrolling on for the touchpad."),
        ("touchpad", False): tr("Natural scrolling off for the touchpad."),
        ("both", True): tr("Natural scrolling on for the mouse and the touchpad."),
        ("both", False): tr("Natural scrolling off for the mouse and the touchpad."),
    }
    text = texts[(device, on)]
    return (tr("Already so: {state}").format(state=text)) if already else text


# --- hidden files ---------------------------------------------------------------------------------
@capabilities("show_hidden_files", "Shows or hides the hidden files (names starting with a dot) in the file "
              "manager and in the file dialogs.", {"on": "true to show them, false to hide them (optional)"})
def show_hidden_files(args):
    old = hidden_files_get()
    if old is None:
        return Outcome(False, tr("I can't read the file manager's preferences."))
    refused = _changed_since(args, old, tr("shown") if old else tr("hidden"))
    if refused:
        return refused
    on = _bool(args.get("on"))
    on = (not old) if on is None else on
    if on == old:
        return Outcome(True, tr("Hidden files are already shown.") if on else
                       tr("Hidden files are already hidden."), {"value": old})
    ok, err = hidden_files_set(on)
    now = hidden_files_get()
    if not ok or now != on:
        return _not_changed(err)
    return Outcome(True, tr("Hidden files are now shown in the file manager and in the file dialogs.") if now
                   else tr("Hidden files are hidden again."),
                   {"value": now, "undo": _undo("show_hidden_files", {"on": old}, now)})


# --- night light schedule ------------------------------------------------------------------------------
def _hhmm(value) -> str | None:
    """«22», «22:30», «22.30», «10 pm», 7 -> "HH:MM"; None when it is not a time."""
    m = re.fullmatch(r"\s*(\d{1,2})(?:[:.](\d{2}))?\s*(am|pm)?\s*", str(value or "").lower())
    if not m:
        return None
    h, mi = int(m.group(1)), int(m.group(2) or 0)
    if m.group(3) == "pm" and h < 12:
        h += 12
    elif m.group(3) == "am" and h == 12:
        h = 0
    if h == 24:
        h = 0
    if not (0 <= h <= 23 and 0 <= mi <= 59):
        return None
    return "%02d:%02d" % (h, mi)


_NIGHT_KEYS = ("enabled", "schedule", "from", "to")


@capabilities("night_light_schedule", "When the night light warms the colors: always, from sunset to sunrise, "
              "or between two times (it also turns it on).",
              {"schedule": "always, sunset or custom", "from": "HH:MM (custom)", "to": "HH:MM (custom)"},
              ["schedule"])
def night_light_schedule(args):
    nl = night_light_module()
    word = S.norm(str(args.get("schedule") or ""))
    schedule = _W["schedules"].get(word, word)
    if schedule not in ("always", "sunset", "custom"):
        return Outcome(False, tr("The night light can stay on always, follow sunset and sunrise, or go on "
                                 "between two times."))
    old_conf = nl.load()
    old = {k: old_conf[k] for k in _NIGHT_KEYS}
    if isinstance(args.get("expect"), dict) and any(old.get(k) != v for k, v in args["expect"].items()):
        return Outcome(False, tr("the setting was changed again afterwards (now: {value})").format(
            value=_night_text(old_conf)), {"changed": True})
    values = {"schedule": schedule, "enabled": _bool(args.get("enabled")) is not False}
    if schedule == "custom":
        start, end = _hhmm(args.get("from")), _hhmm(args.get("to"))
        if not start or not end or start == end:
            return Outcome(False, tr("From what time to what time? For example: from 21 to 7."))
        values["from"], values["to"] = start, end
    elif _hhmm(args.get("from")) and _hhmm(args.get("to")) and _hhmm(args.get("from")) != _hhmm(args.get("to")):
        values["from"], values["to"] = _hhmm(args["from"]), _hhmm(args["to"])   # an undo: the old times too
    try:
        conf = nl.update(**values)
    except ValueError:
        return Outcome(False, tr("From what time to what time? For example: from 21 to 7."))
    applied = nl.apply(conf)
    saved = nl.load()
    now = {k: saved[k] for k in _NIGHT_KEYS}
    if any(now[k] != values[k] for k in values) or (now["enabled"] and applied is False):
        return _not_changed(tr("the night light didn't start"))
    if now == old:
        return Outcome(True, tr("Already so: {state}").format(state=_night_text(saved)), {"value": now})
    return Outcome(True, _night_text(saved), {"value": now, "undo": _undo(
        "night_light_schedule", {"schedule": old["schedule"], "from": old["from"], "to": old["to"],
                                 "enabled": old["enabled"]}, now)})


def _night_text(conf: dict) -> str:
    if not conf.get("enabled"):
        return tr("Night light off.")
    if conf.get("schedule") == "always":
        return tr("Night light on all the time.")
    if conf.get("schedule") == "sunset":
        return tr("Night light on from sunset to sunrise.")
    return tr("Night light on from {start} to {end}.").format(start=conf.get("from"), end=conf.get("to"))


# --- language -----------------------------------------------------------------------------------------
@capabilities("set_language", "Opens Settings › Language & Region to change the language of the system "
              "(it applies after a new login).", {"language": "the language (optional)"})
def set_language(args):
    r = open_settings_page("language")
    if not r.ok:
        return r
    wanted = str(args.get("language") or "").strip()
    if wanted:
        return Outcome(True, tr("A new language applies after logging out and back in, so I don't change it by "
                                "myself: I opened Settings › Language & Region, choose {language} there.").format(
            language=wanted))
    return Outcome(True, tr("I opened Settings › Language & Region. A new language applies after logging out "
                            "and back in."))


# ================================================================ local understanding
def _switch(t):
    """True (turn on / show), False (turn off / hide) or None."""
    if _R["off"].search(t):
        return False
    if _R["on"].search(t):
        return True
    return None


def _value(t):
    """The first number of the sentence (12, 1.25), or None."""
    m = _R["number"].search(t)
    if not m:
        return None
    return float(m.group(1) + ("." + m.group(2) if m.group(2) else ""))


def _minutes(t):
    """«after 5 minutes», «after an hour», «never» -> minutes (0 = never), or None."""
    if _R["never"].search(t):
        return 0
    m = _R["minutes"].search(t)
    if m:
        return int(m.group(1))
    m = _R["hours"].search(t)
    if m:
        return int(m.group(1)) * 60
    for words, n in sorted(_W["durations"].items(), key=lambda kv: -len(kv[0])):
        if re.search(r"\b%s\b" % re.escape(words), t):
            return int(n)
    return None


def _dnd(t):
    if _R["dnd_on"].fullmatch(t):
        return "do_not_disturb", {"on": True}
    if _R["dnd_off"].fullmatch(t):
        return "do_not_disturb", {"on": False}
    if not _R["dnd"].fullmatch(t):
        return None
    return "do_not_disturb", {"on": _switch(t) is not False}


def _idle(t):
    """«lock the screen after 5 minutes», «turn off the screen after 10
    minutes», «never lock the screen» (a single «lock the screen» locks it
    now: it is not a setting)."""
    if _R["one_shot"].search(t):
        return None
    minutes = _minutes(t)
    if minutes is None or (minutes and not _R["delay_lead"].search(t)):
        return None
    if _R["lock"].search(t) and _R["lock_object"].search(t):
        return "set_lock_delay", {"minutes": minutes}
    if _R["screen_off_verb"].search(t) and _R["screen"].search(t):
        return "set_screen_off_delay", {"minutes": minutes}
    return None


def _night(t):
    if not _R["night"].search(t):
        return None
    m = _R["from_to"].search(t)
    if m:
        start = "%s%s %s" % (m.group(1), ":" + m.group(2) if m.group(2) else "", m.group(3) or "")
        end = "%s%s %s" % (m.group(4), ":" + m.group(5) if m.group(5) else "", m.group(6) or "")
        return "night_light_schedule", {"schedule": "custom", "from": _hhmm(start) or start.strip(),
                                        "to": _hhmm(end) or end.strip()}
    if _R["sunset"].search(t):
        return "night_light_schedule", {"schedule": "sunset"}
    if _R["always"].search(t) and _switch(t) is not False:
        return "night_light_schedule", {"schedule": "always"}
    return None


def _hidden(t):
    if not _R["hidden"].search(t):
        return None
    if _R["hide"].search(t):
        return "show_hidden_files", {"on": False}
    if _R["show"].search(t) or _switch(t):
        return "show_hidden_files", {"on": True}
    return None


def _scrolling(t):
    if not _R["natural"].search(t):
        return None
    on = _switch(t)
    device = "touchpad" if _R["touchpad"].search(t) else "mouse" if _R["mouse"].search(t) else "both"
    args = {"device": device}
    if on is not None or not _R["set_verb"].search(t):
        args["on"] = on is not False
    return "natural_scrolling", args


def _text(t):
    if not _R["text"].search(t) or _R["text_other"].search(t):
        return None
    big, small = bool(_R["bigger"].search(t)), bool(_R["smaller"].search(t))
    n = _value(t)
    if n is not None and 8 <= n <= 16 and (_R["set_verb"].search(t) or _R["delay_lead"].search(t)):
        return "set_text_size", {"size": int(n)}
    if big != small:
        step = 4 if _R["much"].search(t) else 2
        return "set_text_size", {"change": step if big else -step}
    if (_R["normal"].search(t) and _R["set_verb"].search(t)) or _R["reset"].search(t):
        return "set_text_size", {"default": True}
    return None


def _pointer(t):
    if not _R["pointer_device"].search(t) or _R["natural"].search(t):
        return None
    if _R["speed"].search(t) or _R["faster"].search(t) or _R["slower"].search(t):
        p = _R["percent"].search(t)
        if p:
            return "set_pointer_speed", {"speed": int(p.group(1))}
        fast, slow = bool(_R["faster"].search(t) or _R["fast"].search(t)), \
            bool(_R["slower"].search(t) or _R["slow"].search(t))
        if fast != slow:
            return "set_pointer_speed", {"change": 20 if fast else -20}
        if _R["normal"].search(t):
            return "set_pointer_speed", {"default": True}
        return None
    if _R["pointer"].search(t) and _R["pointer_size_words"].search(t):
        big, small = bool(_R["bigger"].search(t)), bool(_R["smaller"].search(t))
        n = _value(t)
        if n is not None and 16 <= n <= 48:
            return "set_pointer_size", {"size": int(n)}
        if big != small:
            return "set_pointer_size", {"change": 8 if big else -8}
        if (_R["normal"].search(t) and _R["set_verb"].search(t)) or _R["reset"].search(t):
            return "set_pointer_size", {"default": True}
    return None


def _scale(t):
    if _R["scale_up"].fullmatch(t):
        return "set_display_scale", {"change": 1}
    if _R["scale_down"].fullmatch(t):
        return "set_display_scale", {"change": -1}
    if not _R["scale"].search(t):
        return None
    if _R["auto"].search(t):
        return "set_display_scale", {"scale": "auto"}
    m = _R["percent"].search(t) or _R["times"].search(t)
    if m:
        return "set_display_scale", {"scale": m.group(1).replace(",", ".")}
    n = _value(t)
    if n is not None and n in (100, 125, 150, 200):
        return "set_display_scale", {"scale": str(int(n))}
    big, small = bool(_R["bigger"].search(t)), bool(_R["smaller"].search(t))
    if big != small:
        return "set_display_scale", {"change": 1 if big else -1}
    return None


def _power_mode(t):
    off = _switch(t) is False
    if _R["power_saver"].search(t):
        return "set_power_mode", {"mode": "balanced" if off else "power-saver"}
    if _R["performance"].search(t) and (_R["set_verb"].search(t) or _switch(t) is not None or
                                        _R["mode_word"].search(t)):
        return "set_power_mode", {"mode": "balanced" if off else "performance"}
    if _R["balanced"].search(t) and _R["power_context"].search(t) and \
            (_R["set_verb"].search(t) or _switch(t) or _R["mode_word"].search(t)):
        return "set_power_mode", {"mode": "balanced"}
    return None


def _sounds(t):
    if not _R["sounds"].search(t):
        return None
    on = False if _R["mute"].search(t) else _switch(t)
    if on is None:
        return None
    return "notification_sound", {"on": on}


def _keyboard(t):
    if _R["keyboard_next"].fullmatch(t):
        return "set_keyboard_layout", {}
    if not _R["keyboard"].search(t):
        return None
    if not (_R["set_verb"].search(t) or len(t.split()) <= 4):
        return None
    for word in sorted(_W["layouts"], key=len, reverse=True):
        if re.search(r"\b%s\b" % re.escape(word), t):
            return "set_keyboard_layout", {"layout": word}
    return None


def _language(t):
    m = _R["language_system"].fullmatch(t)
    if m and m.group(1) in _W["languages"]:
        return "set_language", {"language": m.group(1)}
    if not _R["language"].search(t) or _R["language_exclude"].search(t) or not _R["set_verb"].search(t):
        return None
    for word in _W["languages"]:
        if re.search(r"\b%s\b" % re.escape(word), t):
            return "set_language", {"language": word}
    return "set_language", {}


def _autohide(t):
    """«auto-hide the dock»: the bar has no automatic hiding;
    a ready answer says so (agent/cap_system.py, how_to)."""
    if _R["bar"].search(t) and _R["autohide"].search(t):
        return "how_to", {"topic": "dock_autohide"}
    return None


def _bar(t):
    if not (_R["bar"].search(t) and _R["bar_verb"].search(t)):
        return None
    if _R["top"].search(t) and not _R["bottom"].search(t):
        return "set_dock_position", {"position": "top"}
    if _R["bottom"].search(t) and not _R["top"].search(t):
        return "set_dock_position", {"position": "bottom"}
    return None


def _accent(t):
    if _R["accent_exclude"].search(t):
        return None
    if not (_R["accent"].search(t) or _R["accent_loose"].search(t)):
        return None
    if not (_R["set_verb"].search(t) or len(t.split()) <= (5 if _R["accent"].search(t) else 3)):
        return None
    for word in sorted(_W["colors"], key=len, reverse=True):
        if re.search(r"\b%s\b" % re.escape(word), t):
            return "set_accent_color", {"color": word}
    m = re.search(r"#?\b([0-9a-f]{6})\b", t)
    if m:
        return "set_accent_color", {"color": "#" + m.group(1)}
    return None


_RULES = (_dnd, _idle, _night, _hidden, _scrolling, _pointer, _text, _scale, _power_mode, _sounds,
          _keyboard, _language, _autohide, _bar, _accent)


def understand(t: str):
    """(capability, arguments) for a request to change a setting, None for
    anything else. `t` is the sentence as understanding.py prepares it
    (lowercase, no accents, polite words removed). A question, a request
    for a Settings page or for a text to write is never a setting."""
    t = (t or "").replace("’", "'").strip(" .,:;!?")
    if not t or _R["question"].search(t) or _R["settings_page"].search(t) or _R["writing"].search(t) \
            or _R["statement"].search(t):
        return None
    for rule in _RULES:
        r = rule(t)
        if r:
            return r
    return None


def _register_check():
    """The undo check of these settings, in agent/cap_undo.py's table."""
    try:
        from . import cap_undo
    except ImportError:
        return
    cap_undo._CHECKS["setting"] = check_setting


_register_check()
