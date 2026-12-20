# SPDX-License-Identifier: GPL-3.0-or-later
"""Screen time (5.0): how long the computer and each app were used.

Nothing new runs for it. The events come from processes that already exist:

  zeta-workspaces listen   the one Hyprland event reader of the session
                           (zeta-session supervises it): session start and
                           end, and every change of the focused app;
  hypridle                 five minutes without input ("idle 300"), input
                           again ("active"), suspend and wake;
  the hyprlock wrapper     the screen was locked and unlocked.

Each one appends a short line to a file of the day,
~/.local/share/zeta/screentime/YYYY-MM-DD.log (folder 0700, files 0600):

    1765190000 start <Hyprland signature>
    1765190003 focus firefox-esr
    1765190400 idle 300
    1765190460 active
    1765190900 lock
    1765191200 unlock
    1765195000 end

Only the window class is written: never a title, a file or an address.
Nothing is written while guest mode is on (intelligence/guest.py) or when
the user turned screen time off (~/.config/zeta/screentime-off): a guest
session leaves one "pause" line, dated when guest mode began, and "resume"
when it is over. Files older than KEEP_DAYS are deleted when a new day
begins. An account with app time limits (parental controls, 6.0) is always
recorded: the limits count on it (AppLimits; $XDG_RUNTIME_DIR/zeta/
screentime-required tells zeta-screentime-mark).

account() turns the lines into seconds: time counts while a session runs,
the screen is not locked, the computer is not asleep, guest mode is off and
there was input in the last five minutes (an "idle 300" line takes back the
300 seconds before it). It is a pure function, tested in
tools/tests/test_family.py.
"""
from __future__ import annotations

import datetime as _dt
import os
import threading
import time

KEEP_DAYS = 35
IDLE_SECONDS = 300            # hypridle's screen time listener (zeta-appearance)
# a session that ended without an "end" line (power cut, crash): its last
# stretch counts at most this long after the last event
UNCLEAN_CAP = IDLE_SECONDS
KINDS = ("start", "end", "focus", "idle", "active", "lock", "unlock", "sleep", "wake",
         "pause", "resume")


# ================================================================ files
def folder() -> str:
    base = os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share")
    return os.path.join(base, "zeta", "screentime")


def off_flag() -> str:
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, "zeta", "screentime-off")


def enabled() -> bool:
    return not os.path.exists(off_flag())


def set_enabled(on: bool) -> bool:
    path = off_flag()
    try:
        if on:
            if os.path.exists(path):
                os.remove(path)
        else:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w") as f:
                f.write("off\n")
    except OSError:
        pass
    return enabled() == bool(on)


def day_key(when: float) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(when))


def day_file(day: str) -> str:
    return os.path.join(folder(), day + ".log")


def _guest():
    try:
        from intelligence import guest
        return guest
    except ImportError:          # a tree without ZETA's assistant
        return None


def guest_active() -> bool:
    g = _guest()
    return bool(g and g.active())


def append(kind: str, value: str = "", when: float | None = None) -> bool:
    """Write one line in the file of its day. False when nothing was written."""
    if kind not in KINDS:
        return False
    when = time.time() if when is None else when
    value = "".join(c for c in str(value or "") if c.isprintable() and not c.isspace())[:120]
    d = folder()
    try:
        os.makedirs(d, mode=0o700, exist_ok=True)
        path = day_file(day_key(when))
        new = not os.path.exists(path)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        with os.fdopen(fd, "a") as f:
            f.write(("%d %s %s" % (int(when), kind, value)).rstrip() + "\n")
    except OSError:
        return False
    if new:
        prune(day_key(when))
    return True


def prune(today: str, keep: int = KEEP_DAYS) -> list[str]:
    """Delete day files older than `keep` days. Returns the removed days."""
    try:
        first = _dt.date.fromisoformat(today) - _dt.timedelta(days=keep - 1)
        names = os.listdir(folder())
    except (OSError, ValueError):
        return []
    removed = []
    for name in names:
        if not name.endswith(".log"):
            continue
        try:
            day = _dt.date.fromisoformat(name[:-4])
        except ValueError:
            continue
        if day < first:
            try:
                os.remove(os.path.join(folder(), name))
                removed.append(name[:-4])
            except OSError:
                pass
    return sorted(removed)


def clear() -> int:
    """Delete the whole history. Returns how many day files were removed."""
    n = 0
    try:
        names = os.listdir(folder())
    except OSError:
        return 0
    for name in names:
        if name.endswith(".log"):
            try:
                os.remove(os.path.join(folder(), name))
                n += 1
            except OSError:
                pass
    return n


def required_flag() -> str:
    return os.path.join(os.environ.get("XDG_RUNTIME_DIR") or "/run/user/%d" % os.getuid(),
                        "zeta", "screentime-required")


def _account() -> str:
    import pwd
    try:
        return pwd.getpwuid(os.getuid()).pw_name
    except KeyError:
        return ""


def required() -> bool:
    """App time limits (parental controls) count on this account's screen
    time: it cannot be turned off or cleared from Settings."""
    from system import family
    return bool((family.load()["users"].get(_account()) or {}).get("app_limits"))


class AppLimits:
    """The app time limits of this account (Settings › Users › Parental
    controls), kept by the Recorder. Nothing runs between focus changes: a
    limited app that gets the focus is checked against today's screen time,
    and one timer waits for its next step (a warning or the end) only while
    it stays in front. At the end its windows close; opened again the same
    day, they close at once. Rules changed during the session give five
    minutes (family.GRACE), as for the daily limit."""

    def __init__(self, conf: str = "", user: str = ""):
        from system import family
        self.F = family
        self.conf = conf or family.CONF
        self.user = user or _account()
        self.stamp = None         # (mtime, size) of the rules last read; None = never read
        self.limits = {}          # app id -> seconds a day
        self.classes = {}         # app id -> window classes
        self.names = {}           # app id -> name shown in the warnings
        self.focus = ""
        self.timer = None
        self.warned = {}          # (day, app id) -> steps already warned ("5", "1")
        self.grace_until = 0.0
        self.lock = threading.Lock()

    def active(self, now: float | None = None) -> bool:
        """This account has app time limits (the rules are read again when
        their file changed: a stat per focus change)."""
        now = time.time() if now is None else now
        try:
            st = os.stat(self.conf)
            stamp = (st.st_mtime_ns, st.st_size)
        except OSError:
            stamp = ()
        if stamp != self.stamp:
            changed = self.stamp is not None
            self.stamp = stamp
            self._load()
            if changed and self.limits:
                self.grace_until = now + self.F.GRACE
            self._mark_required(bool(self.limits))
        return bool(self.limits)

    def _load(self):
        from i18n import system_language
        rules = self.F.load(self.conf)["users"].get(self.user) or {}
        limits = rules.get("app_limits") or {}
        self.limits = {a: m * 60 for a, m in limits.items()}
        self.classes, self.names = {}, {}
        for app_id in limits:
            text = ""
            for d in self.F.APPS_DIRS:
                try:
                    with open(os.path.join(d, app_id + ".desktop"), encoding="utf-8", errors="replace") as f:
                        text = f.read()
                    break
                except OSError:
                    continue
            fields = self.F._desktop_fields(text)
            self.classes[app_id] = self.F.app_classes(app_id, text)
            self.names[app_id] = fields.get("Name[%s]" % system_language()) or fields.get("Name") or app_id

    @staticmethod
    def _mark_required(on: bool):
        path = required_flag()
        try:
            if on:
                os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
                with open(path, "w") as f:
                    f.write("app limits\n")
            elif os.path.exists(path):
                os.remove(path)
        except OSError:
            pass

    def app_of(self, window_class: str) -> str:
        return next((a for a, c in self.classes.items() if self.F.is_app_window(window_class, c)), "")

    def focused(self, window_class: str, now: float | None = None):
        """A window of `window_class` got the focus (after the recorder wrote it)."""
        now = time.time() if now is None else now
        with self.lock:
            self._cancel()
            self.focus = window_class
            app = self.app_of(window_class) if self.active(now) else ""
            if app:
                self._check(app, now)

    def stop(self):
        with self.lock:
            self._cancel()
            self.focus = ""

    def _cancel(self):
        if self.timer is not None:
            self.timer.cancel()
            self.timer = None

    def _fire(self, app: str):
        with self.lock:
            self.timer = None
            if self.app_of(self.focus) == app:
                self._check(app, time.time())

    def _check(self, app: str, now: float):
        used = self.F.app_seconds(usage(now=now)["apps"], self.classes[app])
        end = max(now + max(0, self.limits[app] - used), self.grace_until)
        key = (day_key(now), app)
        moment = _dt.datetime.fromtimestamp(now)
        action, nxt = self.F.step(moment, _dt.datetime.fromtimestamp(end), self.warned.get(key, ""))
        if action == "logout":
            self._close(app)
        elif action:
            self._warn(app, 5 if action == "warn5" else 1)
            self.warned[key] = self.warned.get(key, "") + action[-1]
        if nxt is not None:
            self.timer = threading.Timer(max(1.0, (nxt - moment).total_seconds()), self._fire, (app,))
            self.timer.daemon = True
            self.timer.start()

    def _warn(self, app: str, minutes: int):
        from i18n import ntr, tr
        from system import notify
        notify(tr("Computer time"), ntr("{app} closes in {n} minute: its time for today is almost over.",
                                        "{app} closes in {n} minutes: its time for today is almost over.",
                                        minutes).format(app=self.names[app], n=minutes),
               icon="zeta-clock", urgency="critical")

    def _close(self, app: str):
        from i18n import tr
        from system import notify, windows
        for c in windows.clients():
            if isinstance(c, dict) and c.get("address") and \
                    self.F.is_app_window(c.get("class", ""), self.classes[app]):
                windows.close(c["address"])
        notify(tr("Computer time"), tr("The time for {app} is over for today.").format(app=self.names[app]),
               icon="zeta-clock")


class Recorder:
    """Kept by zeta-workspaces while it listens to Hyprland: one line per
    change of the focused app, nothing in guest mode or when turned off
    (unless app time limits need it)."""

    def __init__(self, signature: str = "", limits: AppLimits | None = None):
        self.signature = signature
        self.last = None          # last class written
        self.paused = False
        self.limits = limits if limits is not None else AppLimits()

    def _allowed(self, now: float) -> bool:
        if self.limits.active(now):
            if self.paused:       # guest mode does not stop the limits
                append("resume", when=now)
                self.paused = False
                self.last = None
            return True
        if not enabled():
            return False
        if guest_active():
            if not self.paused:
                g = _guest()
                since = g.since() if g else None
                append("pause", when=min(now, since) if since else now)
                self.paused = True
            return False
        if self.paused:
            append("resume", when=now)
            self.paused = False
            self.last = None
        return True

    def start(self, now: float | None = None):
        now = time.time() if now is None else now
        if self.limits.active(now) or (enabled() and not guest_active()):
            append("start", self.signature, when=now)
        self.last = None

    def end(self, now: float | None = None):
        now = time.time() if now is None else now
        self.limits.stop()
        if self.limits.active(now) or (enabled() and not guest_active()):
            append("end", when=now)

    def event(self, line: str, now: float | None = None):
        """One line of Hyprland's event socket."""
        if not line.startswith("activewindow>>"):
            return
        now = time.time() if now is None else now
        window_class = line.split(">>", 1)[1].split(",", 1)[0].strip()
        if not self._allowed(now):
            return
        if window_class != self.last:
            append("focus", window_class, when=now)
            self.last = window_class
        self.limits.focused(window_class, now)


# ================================================================ reading
def parse(text: str) -> list[tuple[int, str, str]]:
    out = []
    for line in (text or "").splitlines():
        parts = line.split(" ", 2)
        if len(parts) < 2 or parts[1] not in KINDS:
            continue
        try:
            t = int(parts[0])
        except ValueError:
            continue
        out.append((t, parts[1], parts[2].strip() if len(parts) > 2 else ""))
    return out


def read_day(day: str) -> list[tuple[int, str, str]]:
    try:
        with open(day_file(day), encoding="utf-8", errors="replace") as f:
            return parse(f.read())
    except OSError:
        return []


def account(events, start: float, end: float, now: float | None = None,
            live_signature: str | None = None) -> dict:
    """{"total": seconds, "apps": {class: seconds}} used between start and end.

    `events` are (time, kind, value), also from before `start` (the day
    before: its state carries over midnight). The stretch after the last
    event counts until `now` only for the live session (`live_signature`,
    or any session when it is None), else at most UNCLEAN_CAP seconds.
    """
    now = end if now is None else now
    events = sorted(events, key=lambda e: e[0])
    segments = []            # [from, to, class]
    st = {"running": False, "sig": None, "focus": "", "idle": False, "locked": False,
          "asleep": False, "paused": False}

    def counting():
        return st["running"] and not (st["idle"] or st["locked"] or st["asleep"] or st["paused"])

    def add(a, b):
        if b > a and counting():
            segments.append([a, b, st["focus"]])

    prev = None
    for t, kind, value in events:
        if prev is not None:
            if kind == "start" and st["running"] and value != st["sig"]:
                # the session before ended without an "end": power cut, crash
                add(prev, min(t, prev + UNCLEAN_CAP))
            else:
                add(prev, t)
        prev = t
        if kind == "start":
            if not (st["running"] and value == st["sig"]):      # not just the reader restarting
                st.update(running=True, sig=value, focus="", idle=False, locked=False,
                          asleep=False, paused=False)
        elif kind == "end":
            st["running"] = False
        elif kind == "focus":
            st["focus"] = value
        elif kind == "idle":
            try:
                back = max(0, int(value or 0))
            except ValueError:
                back = 0
            cut = t - back
            for s in segments:          # no input in the last `back` seconds
                if s[1] > cut:
                    s[1] = max(s[0], cut)
            st["idle"] = True
        elif kind == "active":
            st["idle"] = False
        elif kind == "lock":
            st["locked"] = True
        elif kind == "unlock":
            st.update(locked=False, idle=False)
        elif kind == "sleep":
            st["asleep"] = True
        elif kind == "wake":
            st["asleep"] = False
        elif kind == "pause":
            st["paused"] = True
        elif kind == "resume":
            st["paused"] = False
    if prev is not None:
        live = live_signature is None or st["sig"] == live_signature
        add(prev, now if live else min(now, prev + UNCLEAN_CAP))
    total, apps = 0, {}
    for a, b, cls in segments:
        a, b = max(a, start), min(b, end)
        if b <= a:
            continue
        total += b - a
        if cls:
            apps[cls] = apps.get(cls, 0) + (b - a)
    return {"total": int(total), "apps": {k: int(v) for k, v in apps.items()}}


def _bounds(day: str):
    d = _dt.date.fromisoformat(day)
    start = time.mktime(d.timetuple())
    end = time.mktime((d + _dt.timedelta(days=1)).timetuple())
    return start, end


def usage(day: str | None = None, now: float | None = None) -> dict:
    """Use of one day ("YYYY-MM-DD", default today), from its file and the
    day before's (for a session that went past midnight)."""
    now = time.time() if now is None else now
    day = day or day_key(now)
    start, end = _bounds(day)
    before = (_dt.date.fromisoformat(day) - _dt.timedelta(days=1)).isoformat()
    events = read_day(before) + read_day(day)
    return account(events, start, end, now=min(now, end),
                   live_signature=os.environ.get("HYPRLAND_INSTANCE_SIGNATURE") or None)


def week(now: float | None = None, days: int = 7) -> list[tuple[str, int]]:
    """[(day, seconds)] of the last `days` days, oldest first, today last."""
    now = time.time() if now is None else now
    today = _dt.date.fromisoformat(day_key(now))
    out = []
    for i in range(days - 1, -1, -1):
        d = (today - _dt.timedelta(days=i)).isoformat()
        out.append((d, usage(d, now)["total"]))
    return out


def top_apps(apps: dict, n: int = 8) -> list[tuple[str, int]]:
    """The most used classes, at least one minute each, most used first."""
    return [(k, v) for k, v in sorted(apps.items(), key=lambda kv: (-kv[1], kv[0])) if v >= 60][:n]


def app_names(classes) -> dict:
    """class -> the app's name from its .desktop file (or the class itself)."""
    names = {}
    try:
        from intelligence.agent import state as S
        apps = S.installed_apps()
    except Exception:  # noqa: BLE001 - a name is a nicety
        apps = []
    for c in classes:
        key = (c or "").strip().lower()
        found = None
        for a in apps:
            if key and (key in a.classes or key.rsplit(".", 1)[-1] in a.classes):
                found = a.name
                break
        names[c] = found or (c.rsplit(".", 1)[-1][:1].upper() + c.rsplit(".", 1)[-1][1:] if c else c)
    return names


def span(seconds: float) -> str:
    """"2 hours and 5 minutes", "40 minutes", "less than a minute"."""
    from i18n import ntr, tr
    minutes = int(seconds // 60)
    if minutes < 1:
        return tr("less than a minute")
    hours, minutes = divmod(minutes, 60)
    parts = []
    if hours:
        parts.append(ntr("{n} hour", "{n} hours", hours).format(n=hours))
    if minutes:
        parts.append(ntr("{n} minute", "{n} minutes", minutes).format(n=minutes))
    if len(parts) == 1:
        return parts[0]
    return tr("{first} and {second}").format(first=parts[0], second=parts[1])
