# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS: the settings of «ZETA uses the computer» (6.0).

~/.config/zeta/computer.json, written by Settings › AI › ZETA uses the
computer (ui/computer_use_group.py) and read by the session
(intelligence/agent/computer.py, system/computer_io.py):

  enabled           ZETA may use the computer at all (on)
  mode              "guide" (shows where to click, never acts), "background"
                    (acts through the accessibility of the apps, the pointer
                    stays the user's) or "drive" (pointer and keyboard too);
                    "background" by default, "drive" only after the user
                    turned it on in Settings (drive_explained)
  ask_every_action  confirm every step, not only the sensitive ones (off)
  never_apps        apps ZETA never touches: names or window classes
                    (the session's gate compares them, agent/computer.py)
  drive_explained   the user read what Drive does (first switch to it)
  countdown_seconds the countdown before a sending or deleting step already
                    allowed for the app (5; 0 to MAX_COUNTDOWN, 0 = none)

Missing, broken or unknown values fall back to the defaults: an older or
hand-edited file always loads. The recent sessions shown in Settings come
from the lines the session writes to actions.log (origin "computer"): steps,
results and apps, never the text ZETA typed.
"""
import json
import os

from system import load_json, save_json

PATH = os.path.expanduser("~/.config/zeta/computer.json")
ACTIONS_LOG = os.path.expanduser("~/.local/share/zeta/actions.log")
MODES = ("guide", "background", "drive")
DEFAULTS = {"enabled": True, "mode": "background", "ask_every_action": False, "never_apps": [],
            "drive_explained": False, "countdown_seconds": 5}
MAX_COUNTDOWN = 30             # seconds of the countdown pill for a step already allowed (0: none)
MAX_APPS = 50                  # entries of never_apps kept
MAX_APP_NAME = 80              # characters of one entry
LOG_ORIGIN = "computer"        # the origin of the session's lines in actions.log
STEP_ACTION, SESSION_ACTION = "computer_step", "computer_session"   # a step, the end of a session
LOG_TAIL = 200_000             # bytes of actions.log read for the recent sessions


def clean_apps(values) -> list:
    """never_apps as kept: strings, trimmed, no duplicates (case ignored),
    at most MAX_APPS of MAX_APP_NAME characters."""
    out, seen = [], set()
    for value in values if isinstance(values, list) else []:
        if not isinstance(value, str):
            continue
        name = " ".join(value.split())[:MAX_APP_NAME]
        if name and name.casefold() not in seen:
            seen.add(name.casefold())
            out.append(name)
    return out[:MAX_APPS]


def countdown_seconds(data) -> int:
    """The seconds of the countdown pill in a settings dict, kept within
    0..MAX_COUNTDOWN; the default for a missing or broken value."""
    seconds = data.get("countdown_seconds") if isinstance(data, dict) else None
    if isinstance(seconds, int) and not isinstance(seconds, bool):
        return min(max(seconds, 0), MAX_COUNTDOWN)
    return DEFAULTS["countdown_seconds"]


def clean(data) -> dict:
    """The settings with every value checked; defaults for the rest."""
    data = data if isinstance(data, dict) else {}
    out = dict(DEFAULTS, never_apps=[])
    for key in ("enabled", "ask_every_action", "drive_explained"):
        if isinstance(data.get(key), bool):
            out[key] = data[key]
    if data.get("mode") in MODES:
        out["mode"] = data["mode"]
    out["never_apps"] = clean_apps(data.get("never_apps"))
    out["countdown_seconds"] = countdown_seconds(data)
    if out["mode"] == "drive" and not out["drive_explained"]:
        out["mode"] = DEFAULTS["mode"]       # Drive only after the explanation
    return out


def load(path: str = "") -> dict:
    """The settings, with defaults (a missing or broken file is no error)."""
    return clean(load_json(path or PATH, {}))


def save(changes: dict, path: str = "") -> dict:
    """Merge `changes` into the saved settings, write them, return them."""
    settings = clean(dict(load(path), **(changes or {})))
    save_json(path or PATH, settings, indent=1, ensure_ascii=False)
    return settings


def recent_sessions(lines, limit: int = 5) -> list:
    """The latest sessions, newest first, from actions.log lines: [{"t" (the
    time of its first step), "steps", "ok" (it reached its goal), "apps"
    (the apps it worked in)}]. The session's "computer_step" lines end with
    its "computer_session" line; steps with no end line (a session cut off)
    count as one that did not finish. Only the counts, the results and the
    app names are read: never a target or the text ZETA typed."""
    sessions, current = [], None
    for line in lines:
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if not isinstance(entry, dict) or entry.get("origin") != LOG_ORIGIN:
            continue
        args = entry.get("args") if isinstance(entry.get("args"), dict) else {}
        if current is None:
            current = {"t": str(entry.get("t", ""))[:16].replace("T", " "), "steps": 0, "ok": False, "apps": []}
            sessions.append(current)
        if entry.get("action") == STEP_ACTION:
            current["steps"] += 1
            app = args.get("app")
            if isinstance(app, str) and app.strip() and app.strip() not in current["apps"]:
                current["apps"].append(app.strip()[:MAX_APP_NAME])
        elif entry.get("action") == SESSION_ACTION:
            if isinstance(args.get("steps"), int) and args["steps"] >= 0:
                current["steps"] = args["steps"]
            current["ok"] = entry.get("ok") is True
            current = None
    return list(reversed(sessions))[:limit]


def log_tail(path: str = "") -> list:
    """The lines of the last LOG_TAIL bytes of actions.log ([] when there is
    none; the first line may be cut)."""
    try:
        with open(path or ACTIONS_LOG, "rb") as f:
            f.seek(max(0, os.fstat(f.fileno()).st_size - LOG_TAIL))
            return f.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return []


def read_sessions(path: str = "", limit: int = 5) -> list:
    """recent_sessions of the end of actions.log ([] when there is none)."""
    return recent_sessions(log_tail(path), limit)
