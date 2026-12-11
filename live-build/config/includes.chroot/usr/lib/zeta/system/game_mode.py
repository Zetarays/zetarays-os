# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS — game mode.

Feral's GameMode (Debian 13 main: gamemode, gamemode-daemon) is what games
ask for: games that know it ask by themselves, the others are started with
`gamemoderun game` (Steam: launch option `gamemoderun %command%`). The
daemon starts only then (D-Bus activation) and runs the [custom] start and
end commands of /etc/gamemode.ini, which call `zeta-game-mode hook start`
and `hook end`. ZETA RAYS adds, while a game runs:
  - Do Not Disturb (zeta-dnd), so no notification covers the game;
  - the Performance power mode (power-profiles-daemon), when the computer
    has it;
  - the search indexer paused: its hourly timer and its file watcher are
    stopped, an indexing pass already running is frozen (systemd freeze).
At the end, everything goes back as it was before: Do Not Disturb off
again only if it was off, the previous power mode only if it is still
Performance (the user may have changed it), the indexer started again only
where it was running.

The same extras can be turned on by hand ("game mode on", Settings ›
Power & Battery, by voice) for games that do not ask for GameMode. The
state lives in $XDG_RUNTIME_DIR/zeta/game-mode.json with who asked
("game", "manual"): the extras are applied when the first one asks and
taken back when the last one is done; turning it off by hand ends it even
while a game runs.

The automatic part follows the switch "Game mode for games" in
~/.config/zeta/game-mode.json ({"automatic": true} by default).

GameMode's own CPU governor change needs the "gamemode" group, which users
are not put in: the power mode above does that job through
power-profiles-daemon, the one place where Settings shows it.

Controllers: Xbox (xpad), PlayStation (hid-sony, hid-playstation) and Switch
(hid-nintendo) pads work with the kernel drivers and systemd's default
rules (joysticks get the logged-in user's access). steam-devices is not in
the image: it also opens /dev/uinput to every program of the user, so it is
installed only together with Steam (intelligence/winapps.py steam_text).
"""
import json
import os
import time

CONFIG = os.path.expanduser("~/.config/zeta/game-mode.json")
SOURCES = ("game", "manual")
INDEX_STOP = ("zeta-index.timer", "zeta-index-watch.service")
INDEX_FREEZE = ("zeta-index.service", "zeta-index-first.service")


# ================================================================ pure parts
def ini_text(command="/usr/local/bin/zeta-game-mode"):
    """/etc/gamemode.ini as shipped: only the [custom] commands (the rest
    comes from /usr/share/gamemode/gamemode.ini, merged by GameMode)."""
    return ("; ZETA RAYS: while a game uses GameMode, Do Not Disturb, the Performance\n"
            "; power mode and a paused search indexer (usr/lib/zeta/system/game_mode.py).\n"
            "; Your own ~/.config/gamemode.ini is read after this file.\n"
            "[custom]\n"
            "start=%s hook start\n"
            "end=%s hook end\n"
            "script_timeout=10\n" % (command, command))


def parse_ini_custom(text):
    """{"start": ..., "end": ..., "script_timeout": ...} of the [custom] section."""
    out, section = {}, ""
    for line in (text or "").splitlines():
        s = line.strip()
        if not s or s[0] in ";#":
            continue
        if s.startswith("[") and s.endswith("]"):
            section = s[1:-1].strip().lower()
            continue
        if section == "custom" and "=" in s:
            k, _, v = s.partition("=")
            out[k.strip()] = v.strip()
    return out


def empty_state():
    return {"sources": [], "saved": {}, "since": 0}


def begin(state, source, now=None):
    """(new state, apply?): apply the extras when nobody had asked before."""
    state = json.loads(json.dumps(state or empty_state()))
    sources = [s for s in state.get("sources", []) if s in SOURCES]
    first = not sources
    if source not in sources:
        sources.append(source)
    state["sources"] = sources
    if first:
        state["since"] = now if now is not None else time.time()
    return state, first


def finish(state, source, force=False):
    """(new state, restore?): take the extras back when the last one is done
    (force: turned off by hand, everything ends)."""
    state = json.loads(json.dumps(state or empty_state()))
    sources = [s for s in state.get("sources", []) if s in SOURCES]
    if not sources:
        return empty_state(), False
    if force:
        sources = []
    elif source in sources:
        sources.remove(source)
    else:
        return state, False
    if sources:
        state["sources"] = sources
        return state, False
    return empty_state(), True


def restore_plan(saved, now_dnd, now_profile):
    """What to put back: {"dnd_off": bool, "profile": str|None, "start": [...], "thaw": [...]}."""
    saved = saved or {}
    profile = None
    if saved.get("set_profile") and saved.get("profile") and now_profile == saved["set_profile"]:
        profile = saved["profile"]
    return {"dnd_off": saved.get("dnd") is False and bool(now_dnd),
            "profile": profile,
            "start": [u for u in saved.get("stopped", []) if u in INDEX_STOP],
            "thaw": [u for u in saved.get("frozen", []) if u in INDEX_FREEZE]}


def apply_plan(dnd_on, profiles, active_units):
    """What to do when game mode starts and what to remember.
    profiles: power.power_profiles() ({"active", "available"}); active_units:
    the indexer units running now."""
    saved = {"dnd": bool(dnd_on), "profile": None, "set_profile": None, "stopped": [], "frozen": []}
    todo = {"dnd_on": not dnd_on, "profile": None, "stop": [], "freeze": []}
    if profiles and "performance" in profiles.get("available", []) \
            and profiles.get("active") != "performance":
        saved["profile"], saved["set_profile"] = profiles.get("active"), "performance"
        todo["profile"] = "performance"
    for u in INDEX_STOP:
        if u in active_units:
            saved["stopped"].append(u)
            todo["stop"].append(u)
    for u in INDEX_FREEZE:
        if u in active_units:
            saved["frozen"].append(u)
            todo["freeze"].append(u)
    return todo, saved


def systemctl_argv(verb, units):
    return ["systemctl", "--user", verb] + list(units)


def load_config(path=None):
    try:
        with open(path or CONFIG, encoding="utf-8") as f:
            v = json.load(f).get("automatic")
    except (OSError, ValueError, AttributeError):
        v = None
    return {"automatic": v is not False}


def save_config(automatic, path=None):
    path = path or CONFIG
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump({"automatic": bool(automatic)}, f)
    os.replace(path + ".tmp", path)


# ================================================================ the system
def state_path():
    return os.path.join(os.environ.get("XDG_RUNTIME_DIR") or "/tmp", "zeta", "game-mode.json")


def load_state(path=None):
    try:
        with open(path or state_path(), encoding="utf-8") as f:
            st = json.load(f)
        if isinstance(st, dict) and isinstance(st.get("sources"), list):
            return st
    except (OSError, ValueError):
        pass
    return empty_state()


def save_state(state, path=None):
    path = path or state_path()
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(state, f)
    os.replace(path + ".tmp", path)


def _call(argv, timeout=8):
    import subprocess
    try:
        r = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
        return r.returncode, r.stdout
    except (OSError, subprocess.SubprocessError):
        return 1, ""


def dnd_on():
    rc, out = _call(["zeta-dnd", "status"])
    try:
        return rc == 0 and json.loads(out).get("dnd") is True
    except ValueError:
        return False


def active_units():
    units = INDEX_STOP + INDEX_FREEZE
    _rc, out = _call(systemctl_argv("is-active", units))
    return [u for u, s in zip(units, out.split()) if s in ("active", "activating", "reloading")]


def installed():
    import shutil
    return shutil.which("gamemoded") is not None


def _apply(state):
    from . import power
    todo, saved = apply_plan(dnd_on(), power.power_profiles(), active_units())
    if todo["dnd_on"]:
        _call(["zeta-dnd", "on"])
    if todo["profile"] and not power.set_power_profile(todo["profile"]):
        saved["profile"] = saved["set_profile"] = None
    if todo["stop"]:
        _call(systemctl_argv("stop", todo["stop"]), timeout=20)
    if todo["freeze"]:
        rc, _ = _call(systemctl_argv("freeze", todo["freeze"]))
        if rc != 0:
            saved["frozen"] = []          # it keeps running at idle priority: no harm
    state["saved"] = saved
    return state


def _restore(saved):
    from . import power
    plan = restore_plan(saved, dnd_on(), (power.power_profiles() or {}).get("active"))
    if plan["dnd_off"]:
        _call(["zeta-dnd", "off"])
    if plan["profile"]:
        power.set_power_profile(plan["profile"])
    if plan["thaw"]:
        _call(systemctl_argv("thaw", plan["thaw"]))
    if plan["start"]:
        _call(systemctl_argv("start", plan["start"]) + ["--no-block"])
    return plan


class _Lock:
    """One change at a time (a game starting while the user says "game mode")."""
    def __enter__(self):
        import fcntl
        path = state_path() + ".lock"
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        self.f = open(path, "w")
        fcntl.flock(self.f, fcntl.LOCK_EX)
        return self

    def __exit__(self, *_exc):
        self.f.close()


def turn_on(source="manual"):
    """Returns True when the extras were applied now (False: already on)."""
    with _Lock():
        state, first = begin(load_state(), source)
        if first:
            state = _apply(state)
        save_state(state)
    return first


def turn_off(source="manual", force=None):
    """Returns True when the extras were taken back now."""
    with _Lock():
        state = load_state()
        saved = state.get("saved") or {}
        new, restore = finish(state, source, force=(source == "manual") if force is None else force)
        if restore:
            _restore(saved)
        save_state(new)
    return restore


def is_on():
    return bool(load_state().get("sources"))


def hook(phase):
    """/etc/gamemode.ini [custom]: phase "start" or "end" (a game began or ended)."""
    if phase == "start":
        if not load_config()["automatic"]:
            return False
        return turn_on("game")
    return turn_off("game", force=False)
