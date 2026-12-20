# SPDX-License-Identifier: GPL-3.0-or-later
"""Undo (5.0): how each reversible action is undone, and the two commands

  undo_last()       «undo», «undo that»: undoes the newest action of the
                    last 10 minutes that can still be undone
  actions_today()   «what did you do today?»

How the undo data is made. agent.execute() calls before(name, args) right
before an action runs and attach(name, args, outcome, state) right after it:
for the actions listed in _BEFORE/_AFTER they read the state before and
after (the volume, the Dock, where a file went...) and put in
Outcome.data["undo"] what is needed to go back. A capability may also set
Outcome.data["undo"] itself (agent/cap_settings.py does): then it is kept as
it is. Two forms are understood by revert():

  {"capability": NAME, "arguments": {...}}     run that capability
  {"steps": [{"capability", "arguments"}, ...]} several, in order
      optional: "check" (a name in _CHECKS) and "left" (the state the action
      left, compared before undoing), "label" (the text of the Undo button)
  {"op": NAME, ...}                            an inverse of this file (_OPS)

Before undoing, the state must still be the one the action left (the file is
still where it was moved, the volume was not changed again...): otherwise
nothing is done and the answer says why. Undo never deletes anything for
good: what an action created goes to the Trash, and what it threw away comes
back from the Trash. Paths listed in /etc/zeta/protected-paths are never
touched. Irreversible actions (emptying the Trash, installing or removing
programs, shutting down) have no undo data at all.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
import time
from urllib.parse import unquote

from i18n import tr
from i18n_data import load

from . import capabilities as C
from . import state as S
from .capabilities import Outcome, capabilities

from system import protected as _prot  # noqa: E402
PROTECTED_LIST = _prot.LIST             # tests point it at a temporary list
RUN = S.run                     # the commands run here (tests replace it)
WALLPAPER_CONF = os.path.join(S.HOME, ".config", "zeta", "wallpaper.json")
CONFIG_DIR = os.path.join(S.HOME, ".config", "zeta")
UNDO_DIR = os.path.join(S.HOME, ".local", "share", "zeta", "undo")
KEEP_WALLPAPERS = 3             # copies of earlier custom wallpapers kept for Undo

_D = load("undo")
_UNDO = re.compile(_D["undo"])
_STEP_WORD = re.compile(_D["step_word"])
_BARE = re.compile(_D["bare"])
_STEP = re.compile(_D["step"])
_TODAY = re.compile(_D["today"])


# ================================================================ the commands
@capabilities("undo_last", "Undoes the last thing ZETA did on the computer (in the last 10 minutes).", {})
def undo_last(args):
    from . import journal
    e = journal.latest_undoable()
    if e is None:
        return Outcome(False, tr("There's nothing I can undo from the last 10 minutes."))
    if e.plan:                       # one request with several steps: one Undo for all of it
        return journal.undo_plan(e.plan)
    return journal.undo(e.id)


@capabilities("undo_step", "Undoes one step of the last plan (several actions done for one request).",
              {"number": "the step, from 1 (0: the last one)"})
def undo_step(args):
    from . import journal
    try:
        n = int(args.get("number") or 0)
    except (TypeError, ValueError):
        n = 0
    return journal.undo_step(n)


@capabilities("actions_today", "Tells what ZETA did on the computer today.", {}, risk="read")
def actions_today(args):
    from . import journal
    return Outcome(True, journal.describe_today())


def _question_open() -> bool:
    """ZETA asked something and waits for the answer (the town for the
    weather, the time of a reminder): the bare Italian «undo» then means «never
    mind», not «undo»."""
    try:
        from ..sources import places
        if places.pending() is not None:
            return True
    except Exception:  # noqa: BLE001 - no place question pending
        pass
    try:
        from . import cap_reminders as CR
        return CR._pending(CR.NOW())[0] is not None
    except Exception:  # noqa: BLE001 - no reminder question pending
        return False


def understand(t: str):
    """(capability, arguments) for «undo» / «what did you do today?» in
    English and in Italian; None for anything else. `t` is the sentence
    as understanding.py prepares it (lowercase, no accents, polite words
    removed)."""
    t = (t or "").replace("’", "'").strip(" .,:;!?")
    if not t:
        return None
    if _TODAY.fullmatch(t):
        return "actions_today", {}
    m = _STEP.fullmatch(t)
    if m:
        word = next((g for g in m.groups() if g), "")
        n = _D["ordinals"].get(word)
        # «undo the last one/action» is the last action, not the last step of
        # a plan: «last» is a step only with the word «step» or «only»
        # («undo only the last one»); undo.json: step_word
        if n is not None and (n != 0 or _STEP_WORD.search(t)):
            return "undo_step", {"number": n}
        if n == 0:
            return "undo_last", {}
    if _UNDO.fullmatch(t):
        if _BARE.fullmatch(t) and _question_open():
            return None
        return "undo_last", {}
    return None


# ================================================================ helpers
def _protected(path: str) -> bool:
    """Inside a path listed in /etc/zeta/protected-paths."""
    return _prot.protected(path, PROTECTED_LIST)


def _allowed(*paths) -> bool:
    return all(p and C._inside_home(p) and not _protected(p) for p in paths)


def _changed(reason: str) -> Outcome:
    """The state is no longer the one the action left: nothing is done."""
    return Outcome(False, reason, {"changed": True})


def _base(p: str) -> str:
    return os.path.basename(p.rstrip("/")) or p


def _stamp(p: str) -> dict:
    st = os.stat(p)
    return {"size": st.st_size, "mtime_ns": st.st_mtime_ns}


# ================================================================ files
def _trash_entry(path: str, kind: str) -> dict:
    u = {"op": "trash", "path": path, "kind": kind, "label": tr("Move {name} to the Trash").format(name=_base(path))}
    if kind == "file":
        u.update(_stamp(path))
    elif kind == "folder":
        u["count"] = len(os.listdir(path))       # a copied folder: what it held
    return u


def _after_create_file(args, outcome, state):
    p = outcome.data.get("path")
    return _trash_entry(p, "file") if p and os.path.isfile(p) else None


def _after_create_folder(args, outcome, state):
    p = outcome.data.get("path")
    # «The folder … already exists»: nothing was created, nothing to undo
    if not p or outcome.message == tr("The folder {path} already exists.").format(path=C._short(p)):
        return None
    return _trash_entry(p, "empty_folder") if os.path.isdir(p) else None


def _after_copy(args, outcome, state):
    p = outcome.data.get("path")
    if not p or not os.path.lexists(p):
        return None
    return _trash_entry(p, "folder" if os.path.isdir(p) and not os.path.islink(p) else "file")


def _after_move(args, outcome, state, rename=False):
    src, dest = outcome.data.get("source"), outcome.data.get("path")
    if not src or not dest or src == dest:
        return None
    label = tr("Rename {new} back to {old}").format(new=_base(dest), old=_base(src)) if rename else \
        tr("Move {name} back to {folder}").format(name=_base(src), folder=C._short(os.path.dirname(src)))
    return {"op": "move_back", "from": dest, "to": src, "rename": rename, "label": label}


def _trash_dirs(path: str) -> list[tuple[str, str]]:
    """[(trash folder, the folder its relative paths start from)]: the
    user's own Trash, then the Trash at the top of the drive the item was on
    (what `gio trash` uses for external drives)."""
    out = [(C._trash_dir(), "/")]
    top = os.path.realpath(os.path.dirname(path) or "/")
    while top != "/" and not os.path.ismount(top):
        top = os.path.dirname(top)
    if top != "/":
        uid = os.getuid()
        out += [(os.path.join(top, ".Trash", str(uid)), top), (os.path.join(top, ".Trash-%d" % uid), top)]
    return out


def _read_info(p: str) -> dict:
    values = {}
    try:
        with open(p, encoding="utf-8", errors="replace") as f:
            for line in f:
                k, sep, v = line.partition("=")
                if sep:
                    values[k.strip()] = v.strip()
    except OSError:
        pass
    return values


def find_trashed(path: str) -> tuple[str, str] | None:
    """(the item inside the Trash, its .trashinfo file) of the newest item
    thrown away from `path`; None when it is not in a Trash."""
    want = {os.path.normpath(path),
            os.path.join(os.path.realpath(os.path.dirname(path)), os.path.basename(path))}
    best = None
    for base, top in _trash_dirs(path):
        info_dir = os.path.join(base, "info")
        try:
            names = os.listdir(info_dir)
        except OSError:
            continue
        for n in names:
            if not n.endswith(".trashinfo"):
                continue
            info = os.path.join(info_dir, n)
            v = _read_info(info)
            original = unquote(v.get("Path", ""))
            if not original:
                continue
            if not original.startswith("/"):
                original = os.path.join(top, original)
            if os.path.normpath(original) not in want:
                continue
            item = os.path.join(base, "files", n[:-len(".trashinfo")])
            if not os.path.lexists(item):
                continue
            try:
                when = os.path.getmtime(info)
            except OSError:
                when = 0
            key = (v.get("DeletionDate", ""), when)
            if best is None or key > best[0]:
                best = (key, item, info)
    return (best[1], best[2]) if best else None


def _after_delete(args, outcome, state):
    src = args.get("_path")
    found = find_trashed(src) if src else None
    if not found:
        return None
    return {"op": "restore", "path": src, "trash_file": found[0], "trash_info": found[1],
            "label": tr("Restore {name} from the Trash").format(name=_base(src))}


def _op_move_back(u):
    now, back = u["from"], u["to"]
    if not _allowed(now, back):
        return _changed(tr("that place is protected"))
    if not os.path.lexists(now):
        return _changed(tr("{name} is no longer where I put it").format(name=_base(now)))
    if "size" in u and "mtime_ns" in u:          # the very file that was moved, not a later one
        try:
            same = not os.path.islink(now) and _stamp(now) == {"size": u["size"], "mtime_ns": u["mtime_ns"]}
        except OSError:
            same = False
        if not same:
            return _changed(tr("{name} was changed after that").format(name=_base(now)))
    if os.path.lexists(back):
        return _changed(tr("there's already something called {name} in its old place").format(name=_base(back)))
    if not os.path.isdir(os.path.dirname(back)):
        return _changed(tr("its old folder {folder} is gone").format(folder=C._short(os.path.dirname(back))))
    try:
        shutil.move(now, back)
    except (OSError, shutil.Error) as e:
        return Outcome(False, tr("Move failed: {error}").format(error=e))
    ok = os.path.lexists(back) and not os.path.lexists(now)
    if not ok:
        return Outcome(False, tr("I couldn't put {name} back.").format(name=_base(back)))
    if u.get("rename"):
        return Outcome(True, tr("I renamed {new} back to {old}.").format(new=_base(now), old=_base(back)))
    return Outcome(True, tr("I put {name} back in {folder}.").format(
        name=_base(back), folder=C._short(os.path.dirname(back))))


def _op_trash(u):
    p = u["path"]
    if not _allowed(p):
        return _changed(tr("that place is protected"))
    if not os.path.lexists(p):
        return _changed(tr("{name} is no longer where I put it").format(name=_base(p)))
    kind = u.get("kind")
    if kind == "file":
        try:
            same = _stamp(p) == {"size": u.get("size"), "mtime_ns": u.get("mtime_ns")}
        except OSError:
            same = False
        if not same:
            return _changed(tr("{name} was changed after that").format(name=_base(p)))
    elif kind == "empty_folder":
        if not os.path.isdir(p):
            return _changed(tr("{name} is no longer where I put it").format(name=_base(p)))
        try:
            empty = not os.listdir(p)
        except OSError:
            empty = False
        if not empty:
            return _changed(tr("the folder {name} isn't empty any more").format(name=_base(p)))
    elif not os.path.isdir(p):
        return _changed(tr("{name} is no longer where I put it").format(name=_base(p)))
    elif "count" in u and len(os.listdir(p)) != u["count"]:
        return _changed(tr("{name} was changed after that").format(name=_base(p)))
    # the Trash, never a permanent delete: gio refuses when there is no Trash
    rc, _o, e = RUN(["gio", "trash", "--", p], timeout=30)
    ok = rc == 0 and not os.path.lexists(p)
    return Outcome(ok, tr("I moved {name} to the trash (it can be restored).").format(name=_base(p)) if ok
                   else tr("I couldn't move it to the Trash: {error}").format(error=e or tr("error")))


def _op_restore(u):
    path, item, info = u["path"], u["trash_file"], u["trash_info"]
    if not _allowed(path):
        return _changed(tr("that place is protected"))
    if not os.path.lexists(item):
        return _changed(tr("{name} is no longer in the Trash").format(name=_base(path)))
    if os.path.lexists(path):
        return _changed(tr("there's already something called {name} in its old place").format(name=_base(path)))
    if not os.path.isdir(os.path.dirname(path)):
        return _changed(tr("its old folder {folder} is gone").format(folder=C._short(os.path.dirname(path))))
    try:
        shutil.move(item, path)
    except (OSError, shutil.Error) as e:
        return Outcome(False, tr("Move failed: {error}").format(error=e))
    ok = os.path.lexists(path) and not os.path.lexists(item)
    if ok:
        try:
            os.remove(info)                     # its restore note: the item is back
        except OSError:
            pass
    return Outcome(ok, tr("I restored {name} from the Trash to {folder}.").format(
        name=_base(path), folder=C._short(os.path.dirname(path))) if ok else
        tr("I couldn't put {name} back.").format(name=_base(path)))


# ================================================================ settings
def _before_volume(args):
    v, m = C._volume()
    return {"volume": v, "muted": bool(m)} if v is not None else None


def _after_volume(args, outcome, state):
    if not state or not any(k in args for k in ("level", "change", "mute")):
        return None                              # only a question about the volume
    v, m = C._volume()
    if v is None or (v == state["volume"] and bool(m) == state["muted"]):
        return None
    if "mute" in args:
        steps = [{"capability": "set_volume", "arguments": {"mute": state["muted"]}}]
        label = tr("Mute the sound again") if state["muted"] else tr("Turn the sound back on")
    else:
        steps = [{"capability": "set_volume", "arguments": {"level": state["volume"]}}]
        if state["muted"] and not m:
            steps.append({"capability": "set_volume", "arguments": {"mute": True}})
        label = tr("Volume back to {level}%").format(level=state["volume"])
    return {"steps": steps, "check": "volume", "left": {"volume": v, "muted": bool(m)}, "label": label}


def _check_volume(left):
    v, m = C._volume()
    if v is None:
        return tr("the audio output is gone")
    if abs(v - int(left.get("volume", -100))) > 1 or bool(m) != bool(left.get("muted")):
        return tr("the volume was changed again after that")
    return None


def _before_brightness(args):
    _d, level = C._backlight()
    return {"brightness": level} if level is not None else None


def _after_brightness(args, outcome, state):
    if not state or not any(k in args for k in ("level", "change")):
        return None
    _d, now = C._backlight()
    if now is None or now == state["brightness"]:
        return None
    return {"capability": "set_brightness", "arguments": {"level": max(1, state["brightness"])},
            "check": "brightness", "left": {"brightness": now},
            "label": tr("Brightness back to {level}%").format(level=max(1, state["brightness"]))}


def _check_brightness(left):
    _d, now = C._backlight()
    if now is None or abs(now - int(left.get("brightness", -100))) > 2:
        return tr("the brightness was changed again after that")
    return None


def _theme() -> str:
    try:
        with open(os.path.join(S.HOME, ".config", "zeta", "theme"), encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def _before_theme(args):
    return {"theme": _theme()}


def _after_theme(args, outcome, state):
    before, now = (state or {}).get("theme"), _theme()
    if before not in ("light", "dark") or before == now:
        return None
    return {"capability": "set_theme", "arguments": {"theme": before}, "check": "theme", "left": {"theme": now},
            "label": tr("Back to the light theme") if before == "light" else tr("Back to the dark theme")}


def _check_theme(left):
    return None if _theme() == left.get("theme") else tr("the theme was changed again after that")


def _night_light_on():
    rc, out, _e = RUN(["zeta-night-light", "status"], timeout=10)
    try:
        return bool(json.loads(out).get("enabled")) if rc == 0 else None
    except (ValueError, AttributeError):
        return None


def _before_night_light(args):
    on = _night_light_on()
    return {"on": on} if on is not None else None


def _after_night_light(args, outcome, state):
    now = _night_light_on()
    if not state or now is None or now == state["on"]:
        return None
    return {"capability": "night_light", "arguments": {"on": state["on"]}, "check": "night_light",
            "left": {"on": now},
            "label": tr("Turn the night light back on") if state["on"] else tr("Turn the night light off again")}


def _check_night_light(left):
    return None if _night_light_on() == left.get("on") else tr("the night light was changed again after that")


def _before_wifi(args):
    on = C._wifi_radio()
    return {"on": on} if on is not None else None


def _after_wifi(args, outcome, state):
    now = C._wifi_radio()
    if not state or now is None or now == state["on"]:
        return None
    return {"capability": "wifi_on" if state["on"] else "wifi_off", "arguments": {}, "check": "wifi",
            "left": {"on": now},
            "label": tr("Turn Wi-Fi back on") if state["on"] else tr("Turn Wi-Fi off again")}


def _check_wifi(left):
    return None if C._wifi_radio() == left.get("on") else tr("Wi-Fi was changed again after that")


def _bluetooth_on():
    a = C._bt().adapter()
    return None if a is None else bool(a.get("powered"))


def _before_bluetooth(args):
    on = _bluetooth_on()
    return {"on": on} if on is not None else None


def _after_bluetooth(args, outcome, state):
    now = _bluetooth_on()
    if not state or now is None or now == state["on"]:
        return None
    return {"capability": "bluetooth_on" if state["on"] else "bluetooth_off", "arguments": {},
            "check": "bluetooth", "left": {"on": now},
            "label": tr("Turn Bluetooth back on") if state["on"] else tr("Turn Bluetooth off again")}


def _check_bluetooth(left):
    return None if _bluetooth_on() == left.get("on") else tr("Bluetooth was changed again after that")


# --- the wallpaper: zeta-wallpaper copies a chosen image over its single
# copy, so the earlier custom image is kept aside for Undo (a few at most).
# A color, a gradient or the accent color (6.0) is kept as its one-line spec.
def _wallpaper() -> str:
    """The saved choice: an image path ("" = the release wallpaper) or a color spec."""
    from system import wallpaper_choice
    return wallpaper_choice.spec(wallpaper_choice.read(WALLPAPER_CONF))


def _keep_aside(path: str) -> str:
    os.makedirs(UNDO_DIR, mode=0o700, exist_ok=True)
    dest = os.path.join(UNDO_DIR, "wallpaper-%d%s" % (time.time_ns(), os.path.splitext(path)[1].lower()))
    shutil.copyfile(path, dest)
    kept = sorted(n for n in os.listdir(UNDO_DIR) if n.startswith("wallpaper-"))
    for n in kept[:-KEEP_WALLPAPERS]:
        try:
            os.remove(os.path.join(UNDO_DIR, n))      # only ZETA's own spare copies
        except OSError:
            pass
    return dest


def _before_wallpaper(args):
    path = _wallpaper()
    if os.path.isabs(path) and os.path.realpath(path).startswith(os.path.realpath(CONFIG_DIR) + os.sep) \
            and os.path.isfile(path):
        return {"previous": _keep_aside(path), "copy": True}
    return {"previous": path}


def _after_wallpaper(args, outcome, state):
    now = _wallpaper()
    if state is None or now == state["previous"]:
        return None
    return {"op": "wallpaper", "previous": state["previous"], "left": now,
            "label": tr("Back to the previous wallpaper")}


def _op_wallpaper(u):
    from system import wallpaper_choice
    now, previous = _wallpaper(), wallpaper_choice.canonical(u.get("previous") or "")
    if now != u.get("left"):
        return _changed(tr("the wallpaper was changed again after that"))
    argv = wallpaper_choice.argv(previous)
    if argv[0] == "set" and not os.path.isfile(previous):
        return _changed(tr("the previous image is gone"))
    rc, _o, e = RUN(["zeta-wallpaper"] + argv, timeout=30)
    after = _wallpaper()
    ok = rc == 0 and (after == previous or (argv[0] == "set" and os.path.isfile(after) and
                                            os.path.getsize(after) == os.path.getsize(previous)))
    return Outcome(ok, tr("The previous wallpaper is back.") if ok else
                   tr("That didn't work: {error}").format(error=e or tr("the wallpaper didn't change")))


# --- the Dock: the whole list before and after, so Undo puts back exactly
# what was there, in the same order
def _before_dock(args):
    return {"dock": C._dock().load_dock()}


def _after_dock(args, outcome, state):
    now = C._dock().load_dock()
    if not state or now == state["dock"]:
        return None
    return {"op": "dock", "before": state["dock"], "left": now, "label": tr("Put the Dock back as it was")}


def _op_dock(u):
    d = C._dock()
    if d.load_dock() != u.get("left"):
        return _changed(tr("the Dock was changed again after that"))
    d.save_dock(u["before"])
    d.apply(u["before"])
    ok = d.load_dock() == u["before"]
    return Outcome(ok, tr("The Dock is back as it was.") if ok else tr("I couldn't put the Dock back."))


# ================================================================ windows
def _window(addr):
    for x in S.windows():
        if x.get("address") == addr:
            return x
    return None


def _minimized(w) -> bool:
    return str((w.get("workspace") or {}).get("name", "")).startswith("special:")


def _before_window(args):
    a, w, err = C._target_window(args)
    if err or not w:
        return None
    return {"address": w["address"], "app": C._display_name(a, w), "state": w.get("fullscreen", 0)}


def _after_minimize(args, outcome, state):
    if not state:
        return None
    return {"op": "window_restore", "address": state["address"], "app": state["app"],
            "label": tr("Bring back {app}").format(app=state["app"])}


def _after_toggle(mode):
    def after(args, outcome, state):
        if not state:
            return None
        now = C._screen_state(state["address"])
        if now is None or now == state["state"]:
            return None
        return {"op": "window_toggle", "mode": mode, "address": state["address"], "app": state["app"],
                "before": state["state"], "left": now,
                "label": tr("Put {app} back as it was").format(app=state["app"])}
    return after


def _op_window_restore(u):
    w = _window(u["address"])
    if w is None:
        return _changed(tr("{app} has been closed").format(app=u.get("app")))
    if not _minimized(w):
        return _changed(tr("{app} is no longer minimized").format(app=u.get("app")))
    from system import windows
    windows.restore(u["address"])
    ok = S.wait(lambda: not _minimized(_window(u["address"]) or {"workspace": {"name": "special:"}}), 3)
    return Outcome(bool(ok), (tr("{app} is back on screen.") if ok else
                              tr("I couldn't bring back {app}.")).format(app=u.get("app")))


def _op_window_toggle(u):
    addr = u["address"]
    now = C._screen_state(addr)
    if now is None:
        return _changed(tr("{app} has been closed").format(app=u.get("app")))
    if now != u.get("left"):
        return _changed(tr("{app} was changed again after that").format(app=u.get("app")))
    sel = "address:%s" % addr
    if u.get("mode") == "maximized":
        S.dispatch('hl.dsp.window.fullscreen({ mode = "maximized", window = "%s" })' % sel)
    else:
        S.dispatch('hl.dsp.window.fullscreen({ window = "%s" })' % sel)
    ok = S.wait(lambda: C._screen_state(addr) == u.get("before"), 3)
    return Outcome(bool(ok), (tr("{app} is back as it was.") if ok else
                              tr("I couldn't put {app} back as it was.")).format(app=u.get("app")))


# ================================================================ the tables
_BEFORE = {
    "set_volume": _before_volume,
    "set_brightness": _before_brightness,
    "set_theme": _before_theme,
    "set_wallpaper": _before_wallpaper,
    "night_light": _before_night_light,
    "wifi_on": _before_wifi,
    "wifi_off": _before_wifi,
    "bluetooth_on": _before_bluetooth,
    "bluetooth_off": _before_bluetooth,
    "dock_add": _before_dock,
    "dock_remove": _before_dock,
    "minimize_window": _before_window,
    "maximize_window": _before_window,
    "fullscreen_window": _before_window,
}

_AFTER = {
    "create_file": _after_create_file,
    "create_folder": _after_create_folder,
    "copy_item": _after_copy,
    "move_item": _after_move,
    "rename_item": lambda a, o, s: _after_move(a, o, s, rename=True),
    "delete_item": _after_delete,
    "set_volume": _after_volume,
    "set_brightness": _after_brightness,
    "set_theme": _after_theme,
    "set_wallpaper": _after_wallpaper,
    "night_light": _after_night_light,
    "wifi_on": _after_wifi,
    "wifi_off": _after_wifi,
    "bluetooth_on": _after_bluetooth,
    "bluetooth_off": _after_bluetooth,
    "dock_add": _after_dock,
    "dock_remove": _after_dock,
    "minimize_window": _after_minimize,
    "maximize_window": _after_toggle("maximized"),
    "fullscreen_window": _after_toggle("fullscreen"),
}

_CHECKS = {
    "volume": _check_volume,
    "brightness": _check_brightness,
    "theme": _check_theme,
    "night_light": _check_night_light,
    "wifi": _check_wifi,
    "bluetooth": _check_bluetooth,
}

_OPS = {
    "move_back": _op_move_back,
    "trash": _op_trash,
    "restore": _op_restore,
    "wallpaper": _op_wallpaper,
    "dock": _op_dock,
    "window_restore": _op_window_restore,
    "window_toggle": _op_window_toggle,
}


def undoable(name: str) -> bool:
    """True for the actions this file knows how to undo."""
    return name in _AFTER


def before(name: str, args: dict):
    """The state an action is about to change (None when not needed). Never
    raises: a failed reading only means no Undo."""
    fn = _BEFORE.get(name)
    if fn is None:
        return None
    try:
        return fn(args)
    except Exception as e:  # noqa: BLE001 - logged: the action runs, without Undo
        print("zeta: no undo state for %s: %r" % (name, e), file=sys.stderr)
        return None


def attach(name: str, args: dict, outcome, state) -> None:
    """Puts the undo data in outcome.data["undo"] after a verified action
    (unless the capability already gave its own). Never raises."""
    fn = _AFTER.get(name)
    if fn is None or not getattr(outcome, "ok", False):
        return
    try:
        if not isinstance(outcome.data, dict):
            outcome.data = {}
        if "undo" in outcome.data:
            return
        undo = fn(args, outcome, state)
    except Exception as e:  # noqa: BLE001 - logged: the action is done, without Undo
        print("zeta: no undo for %s: %r" % (name, e), file=sys.stderr)
        return
    if undo:
        outcome.data["undo"] = undo
    elif name == "set_wallpaper" and state and state.get("copy"):
        try:
            os.remove(state["previous"])                 # the spare copy is not needed
        except OSError:
            pass


def revert(undo: dict) -> Outcome:
    """Undoes one action from its undo data, after checking the state."""
    op = undo.get("op")
    if op:
        fn = _OPS.get(op)
        if fn is None:
            return Outcome(False, tr("I don't know how to undo this."))
        return fn(undo)
    check = _CHECKS.get(str(undo.get("check") or ""))
    if check is not None:
        reason = check(undo.get("left") or {})
        if reason:
            return _changed(reason)
    steps = undo.get("steps") or [{"capability": undo.get("capability"), "arguments": undo.get("arguments")}]
    from . import agent
    said = []
    for step in steps:
        if not isinstance(step, dict) or step.get("capability") not in C.REGISTRY:
            return Outcome(False, tr("I don't know how to undo this."))
        # an inverse that would need confirmation is never run by an Undo
        if C.REGISTRY[step["capability"]].risk == "confirm":
            return Outcome(False, tr("I don't know how to undo this."))
        es = agent.execute(step["capability"], dict(step.get("arguments") or {}), None, origin="undo")
        said.append(es.message)
        if not es.ok:
            return Outcome(False, " ".join(said))
    return Outcome(True, " ".join(said))
