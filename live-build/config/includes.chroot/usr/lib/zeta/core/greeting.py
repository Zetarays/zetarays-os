# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA's good morning (5.0).

The first time the session starts, or the screen is unlocked, after 5:00
on a new day, ZETA greets the user once: "Good morning, Alex", the
weather in one line (only when looking online is on, a town is saved and
"Weather in the greeting" is on: the one request ZETA makes by itself,
listed in Settings › Privacy), and today's reminders and alarms (intelligence/reminders.py, the store of
cap_reminders). Nothing else. A notification by default; spoken too when
the user turned on "Speak the greeting" (never during Do Not Disturb).
Settings › AI › ZETA Behavior has the three switches (settings_rows below).

It runs on events only, never on a timer: zeta-session starts
/usr/libexec/zeta-greeting at login, and the hyprlock wrapper
(/usr/local/bin/hyprlock) starts it after a successful unlock. It decides,
says what it has to say and exits. The day is claimed under a file lock
before anything slow is done, so a login and an unlock a second apart
greet once.

The decisions are pure functions with the clock passed in (`now`), tested
by tools/tests/test_welcome.py.
"""
import fcntl
import json
import os
import subprocess
import time
from collections import namedtuple
from datetime import datetime

from i18n import ntr, tr

SETTINGS_FILE = os.path.expanduser("~/.config/zeta/greeting.json")
STATE_FILE = os.path.expanduser("~/.local/share/zeta/greeting.json")
FIRST_HOUR = 5                 # before 5:00 it is still last night: no good morning
DEFAULTS = {"enabled": True, "speak": False, "weather": True}
ICON = "zeta-ai"
RAIN_WORTH_SAYING = 50         # percent: below this the one line says nothing of rain
NETWORK_WAIT = 20              # seconds, at login, for the connection (nm-online, events)
NOTIFIER_WAIT = 60             # seconds, at login, for the notification service

Greeting = namedtuple("Greeting", "title body spoken")


# --------------------------------------------------------------- settings
def load_settings(path=None):
    """{"enabled": bool, "speak": bool, "weather": bool}; a missing or
    damaged file, or a missing key = the defaults."""
    out = dict(DEFAULTS)
    try:
        with open(path or SETTINGS_FILE, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return out
    if isinstance(data, dict):
        for key in DEFAULTS:
            if isinstance(data.get(key), bool):
                out[key] = data[key]
    return out


def save_setting(key, value, path=None):
    if key not in DEFAULTS:
        raise KeyError(key)
    path = path or SETTINGS_FILE
    data = load_settings(path)
    data[key] = bool(value)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    from system import atomic_file
    with atomic_file(path) as f:
        json.dump(data, f)


# ----------------------------------------------------------- once a day
def greeting_day(now):
    """The day a greeting at `now` belongs to; None before FIRST_HOUR (the
    night still belongs to yesterday, and nobody is greeted at 2:00)."""
    if now.hour < FIRST_HOUR:
        return None
    return now.date().isoformat()


def due(now, last_day):
    """Greet now? Only after 5:00, and only if today was not greeted yet."""
    day = greeting_day(now)
    return day is not None and day != last_day


def _read_state(f):
    f.seek(0)
    try:
        data = json.loads(f.read() or "{}")
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _write_state(f, data):
    f.seek(0)
    f.truncate()
    f.write(json.dumps(data))
    f.flush()


def _open_state(path):
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    return os.fdopen(fd, "r+", encoding="utf-8")


def claim(now, path=None, trigger=""):
    """True when this call is the one that greets today: the day is written
    under an exclusive lock, so two triggers at once greet only once."""
    path = path or STATE_FILE
    with _open_state(path) as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        state = _read_state(f)
        if not due(now, state.get("day")):
            return False
        _write_state(f, {"day": greeting_day(now), "time": now.isoformat(timespec="seconds"),
                         "trigger": trigger})
        return True


def mark(now, path=None, trigger="welcome"):
    """Today counts as greeted (the first start's welcome has just said
    hello: no good morning on top of it)."""
    day = greeting_day(now) or now.date().isoformat()
    path = path or STATE_FILE
    with _open_state(path) as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        _write_state(f, {"day": day, "time": now.isoformat(timespec="seconds"), "trigger": trigger})


def last_day(path=None):
    try:
        with open(path or STATE_FILE, encoding="utf-8") as f:
            data = json.load(f)
        return data.get("day") if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


# ------------------------------------------------------------ the words
def salutation(now, name=""):
    """"Good morning, Alex" (afternoon from 12:00, evening from 18:00)."""
    if FIRST_HOUR <= now.hour < 12:
        text = tr("Good morning, {name}") if name else tr("Good morning")
    elif 12 <= now.hour < 18:
        text = tr("Good afternoon, {name}") if name else tr("Good afternoon")
    else:
        text = tr("Good evening, {name}") if name else tr("Good evening")
    return text.format(name=name) if name else text


def weather_line(forecast, today, units=None):
    """Today's weather in one line, from the numbers of the forecast:
    "Today in Turin: overcast, from 0°C to 7°C." plus the rain when it is
    likely. "" when the forecast has no line for today."""
    from intelligence.sources import weather
    days = weather.pick_days(forecast, "today", today)
    if not days:
        return ""
    u = units or weather.units()
    day = days[0]
    line = weather._day_line(day, today, forecast.place, u)
    if day.rain_chance is not None and day.rain_chance >= RAIN_WORTH_SAYING:
        line += " " + weather._rain_line(day, u)
    return line


def agenda_lines(items, now):
    """Today's reminders and alarms, in time order: ["17:00: call Marco"].
    Timers are left out (one running is not news)."""
    from intelligence import reminders as R
    today = now.date()
    stamp = int(now.timestamp())
    chosen = sorted((i for i in items if i.kind != "timer" and R.occurs_on(i, today)),
                    key=lambda i: (i.when.hour, i.when.minute, i.id))
    return [R.line(i, stamp, day_known=True) for i in chosen]


def compose(now, name="", weather="", agenda=(), credit="", resume=""):
    """The greeting: (title, body of the notification, sentence for the voice).
    `resume`: what was open last time (intelligence/resume.summary), offered
    only at the first login of the day."""
    from intelligence import timeparse
    title = salutation(now, name)
    body, spoken = [], [title + "."]
    if weather:
        body.append(weather)
        spoken.append(weather)
    agenda = list(agenda)
    if agenda:
        n = len(agenda)
        head = ntr("You have {n} thing planned for {day}:", "You have {n} things planned for {day}:",
                   n).format(n=n, day=timeparse.describe_day(now.date(), now))
        shown = agenda[:5]
        lines = ["• " + a for a in shown]
        if n > len(shown):
            more = n - len(shown)
            lines.append(ntr("…and {n} more.", "…and {n} more.", more).format(n=more))
        body.append(head + "\n" + "\n".join(lines))
        spoken.append(head + " " + "; ".join(shown) + ".")
    if resume:
        offer = resume + " " + tr("Say \u201cpick up where I left off\u201d to reopen them.")
        body.append(offer)
        spoken.append(offer)
    if weather and credit:
        body.append(credit)               # the weather data's license asks for it
    return Greeting(title, "\n".join(body), " ".join(spoken))


# ------------------------------------------------------- the real sources
def fetches_weather(settings=None):
    """True when the greeting asks for the forecast by itself, once a day
    (Settings › Privacy lists it): the greeting and its weather are on.
    Looking online and a saved town are checked by _weather."""
    settings = settings if settings is not None else load_settings()
    return bool(settings.get("enabled", True) and settings.get("weather", True))


def _name():
    try:
        from intelligence import memory
        return memory.user_name()
    except Exception:  # noqa: BLE001 - no name: "Good morning"
        return ""


def _paused():
    try:
        from intelligence import memory
        return memory.paused()
    except Exception:  # noqa: BLE001 - no memory store: greet as usual
        return False


def _weather(now, wait_network=False):
    """(line, credit) or ("", "") when looking online is off, no town is
    saved, or there is no forecast. Only the saved town's coordinates are
    sent (weather.py)."""
    try:
        from intelligence import sources
        from intelligence.sources import places, weather
        if not sources.online():
            return "", ""
        place = places.load()
        if place is None:
            return "", ""
        if wait_network:
            _wait_for_network()
        forecast, _stale = weather.get(place)
        today = weather.local_today(forecast, now)
        line = weather_line(forecast, today)
        return (line, weather.attribution()) if line else ("", "")
    except Exception:  # noqa: BLE001 - offline, service down: no weather line
        return "", ""


def _agenda(now):
    try:
        from intelligence import reminders as R
        if not os.path.exists(R.DB):
            return []                     # never create the store just to look
        store = R.Store()
        try:
            return agenda_lines(store.pending(), now)
        finally:
            store.close()
    except Exception:  # noqa: BLE001 - a damaged store: no agenda
        return []


def _resume():
    """What was open at the end of the last session (W3-D), or ""."""
    try:
        from intelligence import resume
        return resume.summary() or ""
    except Exception:  # noqa: BLE001 - no record or a damaged one: no offer
        return ""


def _wait_for_network():
    """At login the connection may still be coming up: nm-online waits on
    NetworkManager's own events, at most NETWORK_WAIT seconds."""
    try:
        subprocess.run(["nm-online", "-q", "-t", str(NETWORK_WAIT)], timeout=NETWORK_WAIT + 5,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        pass


def _wait_for_notifier():
    try:
        subprocess.run(["gdbus", "wait", "--session", "--timeout", str(NOTIFIER_WAIT),
                        "org.freedesktop.Notifications"], timeout=NOTIFIER_WAIT + 5,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        pass


def do_not_disturb():
    try:
        out = subprocess.run(["zeta-dnd", "status"], capture_output=True, text=True, timeout=5).stdout
        return bool(json.loads(out or "{}").get("dnd"))
    except (OSError, ValueError, subprocess.SubprocessError, AttributeError):
        return False


def _notify(g):
    import html
    from system import notify
    return notify(g.title, html.escape(g.body, quote=False), ICON, urgency="normal", wait=15, app="ZETA")


def _say(text):
    """Say it and wait (this process ends after); False without a voice."""
    import threading
    from i18n import language
    from intelligence import speech
    finished = threading.Event()
    if not speech.say(text, on_done=finished.set, lang=language()):
        return False
    finished.wait(timeout=90)
    return True


# --------------------------------------------------------------- the run
def run(trigger, now=None, settings=None, state_path=None, name=None, weather=None, agenda=None,
        notify=None, say=None, dnd=None, paused=None, wait=True, resume=None):
    """Greet if it is the moment. Returns the Greeting shown, or None.

    Everything the greeting reads or does can be given (the tests do):
    `now` (the clock), `name`, `weather` ((line, credit)), `agenda`
    (lines), `notify(greeting)`, `say(text)`, `dnd()`, `paused()`,
    `resume` (the sentence about what was open last time)."""
    now = now or datetime.now()
    settings = settings if settings is not None else load_settings()
    if not settings.get("enabled", True):
        return None
    if (paused or _paused)():
        return None                       # guest mode: not the owner's day, not the owner's name
    if not claim(now, state_path, trigger):
        return None
    at_login = trigger == "session"
    if wait and at_login and notify is None:
        _wait_for_notifier()
    if weather is None:
        weather = _weather(now, wait_network=wait and at_login) if fetches_weather(settings) else ("", "")
    line, credit = weather
    if resume is None:
        resume = _resume() if at_login else ""
    g = compose(now, name if name is not None else _name(), line,
                agenda if agenda is not None else _agenda(now), credit, resume or "")
    (notify or _notify)(g)
    if settings.get("speak") and not (dnd or do_not_disturb)():
        (say or _say)(g.spoken)
    return g


def main(argv):
    """zeta-greeting session | unlock (see /usr/libexec/zeta-greeting)."""
    trigger = argv[1] if len(argv) > 1 else "session"
    if trigger not in ("session", "unlock"):
        print("usage: zeta-greeting session|unlock")
        return 2
    if trigger == "session":
        from core import firstrun
        if firstrun.live_session():
            return 0
        if not firstrun.done():
            if firstrun.language_pending():
                return 0                  # Language & Region first; the welcome next login
            time.sleep(4)                 # the bar and the wallpaper first
            subprocess.Popen(["zeta-core", "--welcome"], start_new_session=True,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return 0
    elif os.path.isdir("/run/live/medium"):
        return 0
    run(trigger)
    return 0


# -------------------------------------------------------------- Settings
def settings_rows(toast=None):
    """The three switches of Settings › AI (ZETA Behavior)."""
    import gi
    gi.require_version("Adw", "1")
    from gi.repository import Adw
    current = load_settings()
    on = Adw.SwitchRow(title=tr("Good morning greeting"),
                       subtitle=tr("The first time you start or unlock the computer each day: "
                                   "your name, the weather and today's reminders"))
    on.set_active(current["enabled"])
    speak = Adw.SwitchRow(title=tr("Speak the greeting"),
                          subtitle=tr("Otherwise it is only a notification"))
    speak.set_active(current["speak"])
    speak.set_sensitive(current["enabled"])
    weather = Adw.SwitchRow(title=tr("Weather in the greeting"),
                            subtitle=weather_subtitle())
    weather.set_active(current["weather"])
    weather.set_sensitive(current["enabled"])

    def changed(row, _p, key):
        try:
            save_setting(key, row.get_active())
        except OSError as e:
            if toast:
                toast(tr("Choice not saved: {error}").format(error=e))
            return
        if key == "enabled":
            speak.set_sensitive(row.get_active())
            weather.set_sensitive(row.get_active())
    on.connect("notify::active", changed, "enabled")
    speak.connect("notify::active", changed, "speak")
    weather.connect("notify::active", changed, "weather")
    return [on, speak, weather]


def weather_subtitle():
    """What the weather of the greeting sends (also on Settings › Privacy)."""
    return tr("Once a day, at the first start or unlock: the position of your saved town, rounded to "
              "about a kilometer, goes to the weather service. Only with looking online on")
