# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS Intelligence: ZETA speaks first, only on real events (5.1).

Opt-in: Settings › AI › "ZETA can speak first" (off by default). Then ZETA
says, in one notification (a click opens ZETA), and aloud only when "Say it
aloud" is also on:

  download   "The download of X is finished": a path unit on the Downloads
             folder (written into ~/.config/systemd/user when the switch is
             turned on, removed when it is turned off) starts
             zeta-nudge@download.service on every change there; a file that
             replaced a partial download (.part, .crdownload...) is told
  battery    "Battery at 15%, shall I turn on power saving?": the power event
             of the rules (udev, zeta-event@power.service) calls battery()
  break      "You've been at the computer for two hours": the screen time
             marks (zeta-screentime-mark: active, unlock, wake) arm ONE
             transient user timer, the idle, lock and sleep marks stop it; a
             pause of five minutes starts the count again
  birthday   "Tomorrow is Marco's birthday": the facts of the memory with a
             birthday slot (read through store.slot_facts), checked once a
             day at login or at the first active mark of the day

Never while: Do Not Disturb, guest mode, a full-screen window, quiet hours
(22 to 8 by default); at most per_day a day (3). Each kind and thing is told
once (state in ~/.local/share/zeta/nudges-state.json). Nothing polls:
`zeta-nudge` runs, decides and exits.
"""
from __future__ import annotations

import html
import json
import os
import re
import subprocess
import time
from datetime import date, datetime, timedelta

from i18n import tr
from i18n_data import load

HOME = os.path.expanduser("~")
CONFIG = os.environ.get("XDG_CONFIG_HOME") or os.path.join(HOME, ".config")
SETTINGS = os.path.join(CONFIG, "zeta", "nudges.json")
STATE = os.path.join(HOME, ".local", "share", "zeta", "nudges-state.json")
DND_FILE = os.path.join(CONFIG, "zeta", "do-not-disturb")
UNIT_DIR = os.path.join(CONFIG, "systemd", "user")
DOWNLOAD_UNIT = "zeta-nudge-download.path"
BREAK_UNIT = "zeta-nudge-break"
HELPER = "/usr/libexec/zeta-nudge"
KINDS = ("download", "battery", "break", "birthday")
DEFAULTS = {"enabled": False, "voice": False, "per_day": 3, "quiet_from": 22, "quiet_to": 8,
            "battery": 15, "break_minutes": 120}
DOWNLOAD_FRESH = 120              # seconds: a file finished longer ago is old news
CLICK_WAIT = 60                   # seconds the notification waits for a click

_W = load("nudges")


# ---------------------------------------------------------------- settings
def settings(path: str | None = None) -> dict:
    out = dict(DEFAULTS)
    try:
        with open(path or SETTINGS, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return out
    if not isinstance(data, dict):
        return out
    for k in ("enabled", "voice"):
        if isinstance(data.get(k), bool):
            out[k] = data[k]
    for k, lo, hi in (("per_day", 1, 10), ("quiet_from", 0, 23), ("quiet_to", 0, 23),
                      ("battery", 5, 50), ("break_minutes", 30, 240)):
        v = data.get(k)
        if isinstance(v, int) and not isinstance(v, bool) and lo <= v <= hi:
            out[k] = v
    return out


def save_settings(values: dict, path: str | None = None) -> bool:
    path = path or SETTINGS
    data = settings(path)
    data.update({k: v for k, v in values.items() if k in DEFAULTS})
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        from system import atomic_file
        with atomic_file(path, 0o600) as f:
            json.dump(data, f, indent=1)
            f.write("\n")
        return True
    except OSError:
        return False


def load_state(path: str | None = None) -> dict:
    try:
        with open(path or STATE, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_state(state: dict, path: str | None = None) -> None:
    path = path or STATE
    try:
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        from system import atomic_file
        with atomic_file(path, 0o600) as f:
            json.dump(state, f, ensure_ascii=False)
    except OSError:
        pass


# ---------------------------------------------------------------- when to stay silent
def in_quiet_hours(hour: int, start: int, end: int) -> bool:
    if start == end:
        return False
    return start <= hour < end if start < end else (hour >= start or hour < end)


def _guest() -> bool:
    runtime = os.environ.get("XDG_RUNTIME_DIR") or ""
    return bool(runtime) and os.path.exists(os.path.join(runtime, "zeta", "guest"))


def _dnd() -> bool:
    try:
        with open(DND_FILE, encoding="ascii", errors="replace") as f:
            return f.read(8).strip() == "1"
    except OSError:
        return False


def _fullscreen() -> bool:
    try:
        from .agent import state as S
        w = S.active_window() or {}
    except Exception:  # noqa: BLE001
        return False
    v = w.get("fullscreen")
    return v is True or (isinstance(v, int) and not isinstance(v, bool) and v >= 2)


def silent_reason(s: dict, state: dict, now: datetime, guest=None, dnd=None, fullscreen=None) -> str:
    """"" when ZETA may speak now, else why not."""
    if not s.get("enabled"):
        return "off"
    if (_guest() if guest is None else guest):
        return "guest"
    if (_dnd() if dnd is None else dnd):
        return "dnd"
    if in_quiet_hours(now.hour, s["quiet_from"], s["quiet_to"]):
        return "quiet"
    day = now.strftime("%Y-%m-%d")
    if state.get("day") == day and int(state.get("count") or 0) >= s["per_day"]:
        return "limit"
    if (_fullscreen() if fullscreen is None else fullscreen):
        return "fullscreen"
    return ""


def count(state: dict, now: datetime) -> None:
    day = now.strftime("%Y-%m-%d")
    if state.get("day") != day:
        state["day"], state["count"] = day, 0
    state["count"] = int(state.get("count") or 0) + 1


# ---------------------------------------------------------------- what to say
def message(kind: str, **data) -> tuple[str, str]:
    """(title, body)."""
    if kind == "download":
        return tr("Download finished"), tr("“{name}” is ready in {folder}.").format(
            name=data.get("name", ""), folder=data.get("folder", ""))
    if kind == "battery":
        return (tr("Battery at {n}%").format(n=data.get("percent")),
                tr("Shall I turn on power saving? Tell me “turn on power saving”."))
    if kind == "break":
        from . import timeparse
        return tr("Time for a break?"), tr("You've been at the computer for {time}. A short break does "
                                           "you good.").format(
            time=timeparse.describe_duration(int(data.get("minutes", 120)) * 60))
    if kind == "birthday":
        if data.get("own"):
            return tr("Birthday tomorrow"), tr("Tomorrow is your birthday!")
        return tr("Birthday tomorrow"), tr("Tomorrow: {fact}").format(fact=data.get("fact", ""))
    return "ZETA", ""


def _open_zeta() -> None:
    for cmd in (["hyprctl", "dispatch", 'hl.dsp.exec_cmd("zeta-core")'],
                ["systemd-run", "--user", "--quiet", "--collect", "--", "/usr/local/bin/zeta-core"]):
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
        except (OSError, subprocess.SubprocessError):
            continue
        if r.returncode == 0 and (cmd[0] != "hyprctl" or r.stdout.strip().lower() in ("", "ok")):
            return


def _say(text: str) -> None:
    try:
        import threading
        from . import speech
        if not (speech.enabled() and speech.available()):
            return
        done = threading.Event()
        if speech.say(text, on_done=done.set):
            done.wait(30)
    except Exception:  # noqa: BLE001 - a voice problem never loses the notification
        pass


def deliver(kind: str, title: str, body: str, s: dict, popen=subprocess.Popen, say=_say,
            opener=_open_zeta, action_text: str | None = None) -> str:
    """The notification (a click opens ZETA, or runs the default action
    given by the caller) and, when chosen, the voice. Returns the action
    clicked ("default") or ""."""
    cmd = ["notify-send", "-a", "ZETA", "-i", "zeta-ai", "-u", "normal", "-t", str(CLICK_WAIT * 1000),
           "-A", "default=" + (action_text or tr("Open ZETA")), "--wait", title, html.escape(body, quote=False)]
    try:
        note = popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    except OSError:
        note = None
    if s.get("voice"):
        say("%s. %s" % (title, body))
    if note is None:
        return ""
    try:
        out, _err = note.communicate(timeout=CLICK_WAIT + 5)
    except subprocess.TimeoutExpired:
        note.kill()
        try:
            note.communicate(timeout=5)
        except (subprocess.SubprocessError, OSError):
            pass
        return ""
    clicked = (out or "").strip()
    if clicked == "default" and action_text is None:
        opener()
    return clicked


def speak_first(kind: str, data: dict, key: str, state: dict | None = None, now: datetime | None = None,
                s: dict | None = None, deliver_fn=None, **checks) -> bool:
    """Tell one moment once: True when it was told. `key` names the thing
    told (a file, a birthday, a discharge) so it is never told twice."""
    s = s or settings()
    state = load_state() if state is None else state
    now = now or datetime.now()
    told = state.setdefault("told", {})
    if key in told:
        return False
    why = silent_reason(s, state, now, **checks)
    if why:
        return False
    title, body = message(kind, **data)
    told[key] = int(now.timestamp())
    # keep the list short: what was told more than 40 days ago is forgotten
    cutoff = now.timestamp() - 40 * 86400
    state["told"] = {k: v for k, v in told.items() if isinstance(v, (int, float)) and v > cutoff}
    count(state, now)
    save_state(state)
    (deliver_fn or deliver)(kind, title, body, s)
    return True


# ---------------------------------------------------------------- download
def user_dir(name: str, home: str = HOME, config: str = CONFIG) -> str:
    """The XDG folder (DOWNLOAD -> ~/Downloads, or its translated name), from
    user-dirs.dirs, else the English name."""
    try:
        with open(os.path.join(config, "user-dirs.dirs"), encoding="utf-8") as f:
            for line in f:
                m = re.match(r'\s*XDG_%s_DIR="(.*)"\s*$' % name, line)
                if m:
                    path = m.group(1).replace("$HOME", home)
                    if os.path.isabs(path) and os.path.realpath(path) != os.path.realpath(home):
                        return path
    except OSError:
        pass
    return os.path.join(home, {"DOWNLOAD": "Downloads"}.get(name, name.title()))


def partial(name: str) -> bool:
    n = name.lower()
    return n.endswith(tuple(_W["partial_suffixes"])) or n.startswith(".")


def download_check(folder: str, state: dict, now: float, scan=os.scandir) -> dict | None:
    """Called on every change in the Downloads folder. While partial files
    are there, their names are remembered; when one is gone and a complete
    file newer than the start of the download is there, it is the finished
    download: {"name", "key"}. Pure apart from reading the folder."""
    d = state.setdefault("download", {})
    partials, newest = [], None
    try:
        for e in scan(folder):
            try:
                if not e.is_file(follow_symlinks=False):
                    continue
                st = e.stat(follow_symlinks=False)
            except OSError:
                continue
            if partial(e.name):
                partials.append(e.name)
            elif st.st_size > 0 and (newest is None or st.st_mtime > newest[1]):
                newest = (e.name, st.st_mtime)
    except OSError:
        return None
    before = d.get("partials") or []
    started = float(d.get("since") or 0)
    if partials:
        if not before:
            d["since"] = now
        d["partials"] = sorted(partials)[:20]
        if set(partials) >= set(before):
            return None
    else:
        d["partials"] = []
    if not before or newest is None:
        return None
    name, mtime = newest
    if mtime + 2 < started or now - mtime > DOWNLOAD_FRESH:
        return None
    return {"name": name, "key": "download:%s:%d" % (name, int(mtime))}


def download_unit_text(folder: str) -> str:
    # systemd unit paths: % is the specifier character
    return ("# ZETA RAYS: written when Settings › AI › “ZETA can speak first” was turned on,\n"
            "# removed when it is turned off (intelligence/nudges.py).\n"
            "[Unit]\nDescription=ZETA: a download finished\n\n"
            "[Path]\nPathChanged=%s\nUnit=zeta-nudge@download.service\n"
            "TriggerLimitIntervalSec=10s\nTriggerLimitBurst=40\n\n"
            "[Install]\nWantedBy=default.target\n") % folder.replace("%", "%%")


# ---------------------------------------------------------------- battery
def battery_key(power: dict, state: dict, threshold: int) -> str | None:
    """The key of this discharge when the level is at or below the
    threshold on battery (told once per discharge), else None. Charging or
    a level above the threshold starts a new discharge."""
    b = state.setdefault("battery", {})
    cap = power.get("capacity")
    if cap is None:
        return None
    if power.get("ac") or not power.get("discharging") or cap > threshold:
        b.pop("cycle", None)           # the next time below the threshold is a new discharge
        return None
    return "battery:%s" % b.setdefault("cycle", int(time.time()))


# ---------------------------------------------------------------- birthdays
def _months() -> dict:
    names = load("character")["months"]
    out = {}
    for i, n in enumerate(names):
        # Italian and English full names first (12 + 12), then short English ones
        if i < 24:
            out[n] = i % 12 + 1
        else:
            out[n] = {"jan": 1, "feb": 2, "mar": 3, "apr": 4, "jun": 6, "jul": 7, "aug": 8, "sep": 9,
                      "sept": 9, "oct": 10, "nov": 11, "dec": 12}.get(n, 0)
    return {k: v for k, v in out.items() if v}


def day_month(text: str) -> tuple[int, int] | None:
    """(day, month) said in a fact: "5 May", "May 5th", "5/5" (month names: character.json)."""
    from .rules import norm
    t = norm(text)
    months = _months()
    alt = "|".join(sorted(map(re.escape, months), key=len, reverse=True))
    m = re.search(r"\b(\d{1,2})(?:st|nd|rd|th|°|º)?(?: of| di)? (%s)\b" % alt, t)
    if m:
        d, mo = int(m.group(1)), months[m.group(2)]
    else:
        m = re.search(r"\b(%s) (\d{1,2})(?:st|nd|rd|th)?\b" % alt, t)
        if m:
            d, mo = int(m.group(2)), months[m.group(1)]
        else:
            m = re.search(r"\b(\d{1,2})[/.-](\d{1,2})\b", t)
            if not m:
                return None
            d, mo = int(m.group(1)), int(m.group(2))
    if 1 <= mo <= 12 and 1 <= d <= 31:
        return d, mo
    return None


def birthdays_tomorrow(facts, today: date) -> list[dict]:
    """[{"fact", "own", "key"}] for the facts with a birthday slot whose
    day is tomorrow. `facts`: objects with .id, .text, .slot."""
    tomorrow = today + timedelta(days=1)
    out = []
    for f in facts or []:
        slot = str(getattr(f, "slot", "") or "")
        if not slot.startswith("birthday") and ":birthday" not in slot:
            continue
        dm = day_month(getattr(f, "text", "") or "")
        if dm and dm == (tomorrow.day, tomorrow.month):
            out.append({"fact": getattr(f, "text", ""), "own": slot == "birthday",
                        "key": "birthday:%s:%d" % (getattr(f, "id", slot), tomorrow.year)})
    return out


def _memory_facts():
    """The facts with a slot, only while ZETA may use what she remembers:
    memory on, long-term memory on, not paused (guest mode)."""
    try:
        from . import memory, store
        mem = memory.Memory()
        if not (mem.enabled and mem.long_term) or memory.paused():
            return []
        return store.slot_facts()
    except Exception:  # noqa: BLE001 - no memory, no birthdays
        return []


# ---------------------------------------------------------------- the switch and the timers
def _run(cmd, timeout=15):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.returncode, r.stdout, r.stderr
    except (OSError, subprocess.SubprocessError) as e:
        return 1, "", str(e)


def arm_break(s: dict, run=_run) -> None:
    """One transient timer: break_minutes from now, unless one is waiting."""
    rc, out, _e = run(["systemctl", "--user", "is-active", BREAK_UNIT + ".timer"])
    if rc == 0 and out.strip() == "active":
        return
    run(["systemd-run", "--user", "--quiet", "--collect", "--unit=" + BREAK_UNIT,
         "--on-active=%dm" % s["break_minutes"], "--timer-property=AccuracySec=30s", HELPER, "break"])


def disarm_break(run=_run) -> None:
    run(["systemctl", "--user", "stop", BREAK_UNIT + ".timer"])


def set_enabled(on: bool, run=_run) -> bool:
    """The Settings switch: saves the choice and writes (or removes) the
    Downloads path unit; the break timer is armed now or stopped."""
    if not save_settings({"enabled": bool(on)}):
        return False
    path = os.path.join(UNIT_DIR, DOWNLOAD_UNIT)
    if on:
        try:
            os.makedirs(UNIT_DIR, exist_ok=True)
            from system import atomic_file
            with atomic_file(path, 0o644) as f:
                f.write(download_unit_text(user_dir("DOWNLOAD")))
        except OSError:
            pass
        run(["systemctl", "--user", "daemon-reload"])
        run(["systemctl", "--user", "enable", "--now", DOWNLOAD_UNIT])
        arm_break(settings(), run)
    else:
        run(["systemctl", "--user", "disable", "--now", DOWNLOAD_UNIT])
        try:
            os.unlink(path)
        except OSError:
            pass
        run(["systemctl", "--user", "daemon-reload"])
        disarm_break(run)
    return True


# ---------------------------------------------------------------- the events
def battery(power: dict | None = None) -> bool:
    """From the power event (zeta-rule event power)."""
    s = settings()
    if not s["enabled"]:
        return False
    if power is None:
        from .rules import power_now
        power = power_now()
    state = load_state()
    key = battery_key(power, state, s["battery"])
    save_state(state)
    if key is None:
        return False
    return speak_first("battery", {"percent": power.get("capacity")}, key, state, s=s)


def download() -> bool:
    s = settings()
    folder = user_dir("DOWNLOAD")
    state = load_state()
    found = download_check(folder, state, time.time())
    save_state(state)
    if not found or not s["enabled"]:
        return False
    return speak_first("download", {"name": found["name"], "folder": os.path.basename(folder.rstrip("/"))},
                       found["key"], state, s=s)


def take_break() -> bool:
    s = settings()
    now = datetime.now()
    return speak_first("break", {"minutes": s["break_minutes"]}, "break:%d" % int(now.timestamp() // 600),
                       s=s, now=now)


def birthday_check(now: datetime | None = None) -> int:
    """Once a day: tomorrow's birthdays in the memory."""
    now = now or datetime.now()
    state = load_state()
    day = now.strftime("%Y-%m-%d")
    if state.get("birthday_checked") == day:
        return 0
    state["birthday_checked"] = day
    save_state(state)
    told = 0
    for b in birthdays_tomorrow(_memory_facts(), now.date()):
        told += speak_first("birthday", {"fact": b["fact"], "own": b["own"]}, b["key"], now=now)
    return told


def mark(what: str) -> None:
    """From zeta-screentime-mark: active, unlock, wake arm the break timer
    (and check the birthdays once a day); idle, lock, sleep stop it."""
    s = settings()
    if not s["enabled"]:
        return
    if what in ("active", "unlock", "wake"):
        arm_break(s)
        birthday_check()
    elif what in ("idle", "lock", "sleep"):
        disarm_break()


def login() -> None:
    """The one login moment (rules.SessionHook asks systemd for it)."""
    try:
        from . import routines
        # a proposal is not a nudge (it has its own opt-out), but it keeps
        # the same manners: never in Do Not Disturb or over a full-screen window
        p = None if _dnd() or _fullscreen() else routines.proposal()
        if p:
            routines.remember_proposal(p)
            title = tr("A routine?")
            clicked = deliver("routine", title, p["text"], {"voice": False},
                              action_text=tr("Make it one word"))
            if clicked == "default":
                ok, text = routines.accept()
                deliver("routine", title, text, {"voice": False}, action_text=tr("Ok"))
    except Exception:  # noqa: BLE001 - a proposal never stops the login
        pass
    s = settings()
    if s["enabled"]:
        arm_break(s)
        birthday_check()


def main(argv: list[str]) -> int:
    if not argv:
        return 2
    kind = argv[0]
    if kind == "mark" and len(argv) > 1:
        mark(argv[1])
    elif kind == "break":
        take_break()
    elif kind == "download":
        download()
    elif kind == "battery":
        battery()
    elif kind == "birthday":
        birthday_check()
    elif kind == "login":
        login()
    else:
        return 2
    return 0
