# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS Intelligence: routines discovered from what the user opens (5.1).

"Every morning you open Thunderbird, Firefox and Calendar. Shall I make it
one word?" A yes creates a scene (agent/cap_resume.py), so «activate the
scene morning» opens them all; it is one journal entry with its Undo.

Where the data comes from, without anything new running:
  - the resident `zeta-workspaces listen` (rules.SessionHook) notes the FIRST
    opening of each app of the day, with its minute: one small JSON file,
    ~/.local/share/zeta/routines.json (0600), at most KEEP_DAYS days, written
    only when an app is opened for the first time that day;
  - the apps ZETA opened (open_application in actions.log) count too.

When: only at login (`zeta-nudge login`, 90 s after the session started,
through a transient timer), and at most once every EVERY seconds (a week).
It needs MIN_DAYS mornings among the last WINDOW_DAYS days on which the
same apps were opened within SPAN minutes of the first one, before noon.

Opt-out: Settings › AI › "Suggest routines", or "stop suggesting routines" (then nothing is noted either). Nothing is
noted in guest mode. Terminals and password managers are not noted.
"""
from __future__ import annotations

import json
import os
import re
import time
from datetime import date, datetime, timedelta

from i18n import language, tr
from i18n_data import load

HOME = os.path.expanduser("~")
PATH = os.path.join(HOME, ".local", "share", "zeta", "routines.json")
ACTIONS_LOG = os.path.join(HOME, ".local", "share", "zeta", "actions.log")
KEEP_DAYS = 21
WINDOW_DAYS = 14
MIN_DAYS = 3
MORNING_END = 12 * 60             # minutes: a morning app is opened before noon
SPAN = 120                        # minutes after the first app of the day
MIN_APPS, MAX_APPS = 2, 5
EVERY = 7 * 86400                 # at most one proposal a week
PENDING_FOR = 2 * 86400           # how long «yes, make the routine» still works
ACTIONS_TAIL = 400_000            # bytes of actions.log read

SKIP_PREFIXES = ("org.zetarays.", "zeta-")
SKIP = {"keepassxc", "org.keepassxc.keepassxc", "bitwarden", "keepass2", "1password", "foot",
        "footclient", "kitty", "alacritty", "org.wezfurlong.wezterm", "xfce4-terminal",
        "org.gnome.terminal", "gnome-terminal-server", "konsole", "xterm", "wvkbd", "zeta", ""}

_W = load("nudges")


# ---------------------------------------------------------------- the file
def load_data(path: str | None = None) -> dict:
    try:
        with open(path or PATH, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    if not isinstance(data.get("days"), dict):
        data["days"] = {}
    return data


def save_data(data: dict, path: str | None = None) -> bool:
    path = path or PATH
    try:
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        from system import atomic_file
        with atomic_file(path, 0o600) as f:
            json.dump(data, f, ensure_ascii=False)
        return True
    except OSError:
        return False


def is_off(data: dict | None = None) -> bool:
    return bool((data if data is not None else load_data()).get("off"))


def set_off(off: bool, path: str | None = None) -> bool:
    """Opt out (True) or in again. Opting out also forgets what was noted."""
    data = load_data(path)
    data["off"] = bool(off)
    if off:
        data["days"] = {}
        data.pop("pending", None)
    return save_data(data, path)


def _guest() -> bool:
    runtime = os.environ.get("XDG_RUNTIME_DIR") or ""
    return bool(runtime) and os.path.exists(os.path.join(runtime, "zeta", "guest"))


def skip_class(cls: str) -> bool:
    c = (cls or "").strip().lower()
    return c in SKIP or c.startswith(SKIP_PREFIXES)


class OpenLog:
    """The first opening of each app of the day (rules.SessionHook calls
    note() for every openwindow event). The file is read once a day and
    written only for an app not seen yet today."""

    def __init__(self, path: str | None = None, clock=time.time):
        self.path = path or PATH
        self.clock = clock
        self.day = None
        self.seen = set()
        self.off = False

    def note(self, cls: str) -> bool:
        now = datetime.fromtimestamp(self.clock())
        day = now.strftime("%Y-%m-%d")
        c = (cls or "").strip().lower()
        if day != self.day:
            data = load_data(self.path)
            self.day, self.off = day, is_off(data)
            self.seen = set((data["days"].get(day) or {}).keys())
        if self.off or skip_class(c) or c in self.seen or _guest():
            return False
        self.seen.add(c)
        data = load_data(self.path)
        if is_off(data):
            self.off = True
            return False
        days = data["days"]
        days.setdefault(day, {})[c] = now.hour * 60 + now.minute
        cutoff = (now.date() - timedelta(days=KEEP_DAYS)).isoformat()
        data["days"] = {d: v for d, v in days.items() if d >= cutoff and isinstance(v, dict)}
        return save_data(data, self.path)


def zeta_opened(path: str | None = None, keep_days: int = KEEP_DAYS, now: float | None = None) -> dict:
    """{day: {app name: minute}} of the apps ZETA opened (actions.log)."""
    out = {}
    try:
        with open(path or ACTIONS_LOG, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - ACTIONS_TAIL))
            raw = f.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return out
    cutoff = datetime.fromtimestamp(now or time.time()) - timedelta(days=keep_days)
    for line in raw:
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if not isinstance(r, dict) or r.get("action") != "open_application" or not r.get("ok"):
            continue
        app = str((r.get("args") or {}).get("app") or "").strip().lower()
        try:
            t = datetime.strptime(str(r.get("t")), "%Y-%m-%dT%H:%M:%S")
        except ValueError:
            continue
        if not app or t < cutoff:
            continue
        day = out.setdefault(t.strftime("%Y-%m-%d"), {})
        day.setdefault(app, t.hour * 60 + t.minute)
    return out


# ---------------------------------------------------------------- finding the routine
def discover(days: dict, today: date, min_days: int = MIN_DAYS) -> list[str]:
    """The apps opened most mornings: [(key)] ordered by their usual minute.
    Today is not counted (the morning is not over)."""
    start = today - timedelta(days=WINDOW_DAYS)
    counts, minutes, mornings = {}, {}, 0
    for day, apps in days.items():
        try:
            d = date.fromisoformat(day)
        except ValueError:
            continue
        if not (start <= d < today) or not isinstance(apps, dict):
            continue
        times = {k: v for k, v in apps.items() if isinstance(v, int) and not skip_class(k)}
        if not times:
            continue
        first = min(times.values())
        if first >= MORNING_END:
            continue
        mornings += 1
        for k, v in times.items():
            if v < MORNING_END and v - first <= SPAN:
                counts[k] = counts.get(k, 0) + 1
                minutes.setdefault(k, []).append(v)
    if mornings < min_days:
        return []
    usual = [k for k, n in counts.items() if n >= min_days]
    usual.sort(key=lambda k: (sorted(minutes[k])[len(minutes[k]) // 2], k))
    return usual[:MAX_APPS] if len(usual) >= MIN_APPS else []


def merge(*sources: dict) -> dict:
    out = {}
    for src in sources:
        for day, apps in (src or {}).items():
            if isinstance(apps, dict):
                d = out.setdefault(day, {})
                for k, v in apps.items():
                    if isinstance(v, int):
                        d[k] = min(v, d.get(k, v))
    return out


def app_names(keys: list[str], app_of=None) -> list[str]:
    """Window classes and app words -> the apps' names, once each; a key
    that is no installed app is left out."""
    if app_of is None:
        from .agent import state as S

        def app_of(key):
            return S.app_of_window({"class": key}) or S.find_app(key)
    names = []
    for k in keys:
        try:
            a = app_of(k)
        except Exception:  # noqa: BLE001
            a = None
        if a is not None and a.name not in names:
            names.append(a.name)
    return names


def _join(names: list[str]) -> str:
    if len(names) <= 1:
        return "".join(names)
    return tr("{first} and {last}").format(first=", ".join(names[:-1]), last=names[-1])


def routine_name(existing=()) -> str:
    names = _W["routine_name"]
    base = names.get(language()) or names["en"]
    taken = {str(n).strip().lower() for n in existing}
    name, n = base, 2
    while name.lower() in taken:
        name, n = "%s %d" % (base, n), n + 1
    return name


def _scene_names():
    try:
        from . import resume
        return [s["name"] for s in resume.scenes()], [sorted(s.get("apps") or []) for s in resume.scenes()]
    except Exception:  # noqa: BLE001
        return [], []


def proposal(now: float | None = None, data: dict | None = None, opened=None, app_of=None,
             scenes=None) -> dict | None:
    """{"apps": [names], "name": scene name, "text": what to say} when a
    proposal is due now, else None. Pure apart from reading the files."""
    now = now or time.time()
    data = data if data is not None else load_data()
    if is_off(data) or _guest():
        return None
    if now - float(data.get("last_proposal") or 0) < EVERY:
        return None
    today = datetime.fromtimestamp(now).date()
    days = merge(data["days"], zeta_opened(now=now) if opened is None else opened)
    keys = discover(days, today)
    names = app_names(keys, app_of)
    if len(names) < MIN_APPS:
        return None
    scene_names, scene_apps = scenes if scenes is not None else _scene_names()
    lowered = sorted(n.lower() for n in names)
    if any(sorted(a.lower() for a in apps) == lowered for apps in scene_apps):
        return None                                   # that scene exists already
    if any(sorted(d) == lowered for d in data.get("declined") or []):
        return None
    name = routine_name(scene_names)
    text = tr("Every morning you open {apps}. Shall I make it one word? Click here, or tell me "
              "“yes, make the routine”: then “activate the scene {name}” opens them all.").format(
        apps=_join(names), name=name)
    return {"apps": names, "name": name, "text": text}


def remember_proposal(p: dict, now: float | None = None, path: str | None = None) -> None:
    now = now or time.time()
    data = load_data(path)
    data["last_proposal"] = round(now)
    data["pending"] = {"apps": p["apps"], "name": p["name"], "until": round(now + PENDING_FOR)}
    save_data(data, path)


def pending(now: float | None = None, path: str | None = None) -> dict | None:
    p = load_data(path).get("pending")
    if not isinstance(p, dict) or not isinstance(p.get("apps"), list):
        return None
    if float(p.get("until") or 0) < (now or time.time()):
        return None
    return p


def drop_pending(declined: bool = False, path: str | None = None) -> None:
    data = load_data(path)
    p = data.pop("pending", None)
    if declined and isinstance(p, dict):
        data.setdefault("declined", []).append(sorted(a.lower() for a in p.get("apps") or []))
        data["declined"] = data["declined"][-10:]
    save_data(data, path)


def accept(execute=None, path: str | None = None):
    """Creates the scene of the pending proposal: (ok, message)."""
    p = pending(path=path)
    if p is None:
        return False, tr("I have no routine to make right now. I propose one at login when I notice "
                         "the same apps every morning.")
    if execute is None:
        from .agent import agent
        execute = agent.execute
    es = execute("create_scene", {"name": p["name"], "items": ", ".join(p["apps"])}, None,
                 origin="routine")
    if es.ok:
        drop_pending(path=path)
    return bool(es.ok), es.message


def matches(key: str, text: str) -> bool:
    return bool(re.fullmatch(_W[key], text))
