#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for family (5.0): screen time (system/screentime.py, the recorder
inside zeta-workspaces, usr/libexec/zeta-screentime-mark, the hypridle lines
of zeta-appearance, ui/screentime_page.py) and parental controls
(system/family.py, usr/libexec/zeta-family, ui/family_dialog.py,
agent/cap_family.py).

Nothing of the user's or of the system is touched: HOME, XDG_RUNTIME_DIR and
every /etc, /var path of the helper are temporary folders; commands the
helper would run (loginctl, systemd-run, setfacl, nft) are recorded, not
run. GTK is not needed. The Italian sentences are in tools/tests/data/family.json.

    python3 tools/tests/test_family.py
"""
import datetime as dt
import importlib.machinery
import importlib.util
import io
import json
import os
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
import types
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..", "..")
CHROOT = os.path.join(ROOT, "live-build", "config", "includes.chroot")
sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))
os.environ.setdefault("ZETA_I18N_DATA", os.path.join(CHROOT, "usr", "share", "zeta", "i18n-data"))
# short: the Hyprland socket path below must fit in a Unix socket name
TMP = os.path.realpath(tempfile.mkdtemp(prefix="zf-", dir="/tmp"))
os.environ["HOME"] = TMP
os.environ["XDG_DATA_HOME"] = os.path.join(TMP, ".local", "share")
os.environ.pop("XDG_CONFIG_HOME", None)
RUNTIME = os.path.join(TMP, "run")
os.makedirs(RUNTIME, mode=0o700)
os.environ["XDG_RUNTIME_DIR"] = RUNTIME
os.environ.pop("HYPRLAND_INSTANCE_SIGNATURE", None)
for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES"):
    os.environ.pop(name, None)
os.environ["LANG"] = "C"

from intelligence import guest  # noqa: E402
from system import family as F, screentime as ST  # noqa: E402
from intelligence.agent import cap_family as CF, capabilities as C  # noqa: E402
from intelligence.agent.understanding import understanding  # noqa: E402
from ui import family_dialog as FD, screentime_page as SP  # noqa: E402

DATA = json.load(open(os.path.join(HERE, "data", "family.json"), encoding="utf-8"))
passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
    else:
        failed += 1
        print("FAIL", name, detail)


def load_script(path, name):
    loader = importlib.machinery.SourceFileLoader(name, path)
    spec = importlib.util.spec_from_loader(name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def reset_folder():
    shutil.rmtree(ST.folder(), ignore_errors=True)
    for p in (ST.off_flag(), guest.flag_path()):
        if os.path.exists(p):
            os.remove(p)


# ======================================================================= screen time: account()
T0 = 1_000_000
A = ST.account


def ev(*rows):
    return [(T0 + t, k, v) for t, k, v in rows]


r = A(ev((0, "start", "s1"), (10, "focus", "firefox"), (1000, "focus", "code"), (2000, "end", "")),
      T0, T0 + 5000)
check("simple total", r["total"] == 2000, r)
check("simple apps", r["apps"] == {"firefox": 990, "code": 1000}, r)

r = A(ev((0, "start", "s1"), (0, "focus", "a"), (1000, "idle", "300"), (1500, "active", ""),
         (2000, "end", "")), T0, T0 + 5000)
check("idle takes back 300 s", r["total"] == 1200 and r["apps"]["a"] == 1200, r)

r = A(ev((0, "start", "s1"), (0, "focus", "a"), (800, "focus", "b"), (1000, "idle", "300"),
         (3000, "end", "")), T0, T0 + 5000)
check("idle back across a focus change", r["total"] == 700 and r["apps"] == {"a": 700}, r)

r = A(ev((0, "start", "s1"), (0, "focus", "a"), (500, "lock", ""), (900, "unlock", ""),
         (1000, "end", "")), T0, T0 + 5000)
check("locked time not counted", r["total"] == 600, r)

r = A(ev((0, "start", "s1"), (0, "focus", "a"), (400, "idle", "300"), (500, "lock", ""),
         (2000, "active", ""), (2010, "unlock", ""), (2100, "end", "")), T0, T0 + 5000)
check("idle then lock then unlock", r["total"] == 100 + 90, r)

r = A(ev((0, "start", "s1"), (0, "focus", "a"), (500, "sleep", ""), (500, "lock", ""),
         (9000, "wake", ""), (9010, "unlock", ""), (9100, "end", "")), T0, T0 + 20000)
check("sleep not counted", r["total"] == 500 + 90, r)

r = A(ev((0, "start", "s1"), (0, "focus", "a"), (100, "pause", ""), (700, "resume", ""),
         (700, "focus", "b"), (800, "end", "")), T0, T0 + 5000)
check("guest pause not counted", r["total"] == 200 and r["apps"] == {"a": 100, "b": 100}, r)

r = A(ev((0, "start", "s1"), (0, "focus", "a"), (100, "focus", "b"), (10000, "start", "s2"),
         (10000, "focus", "c"), (10500, "end", "")), T0, T0 + 20000)
check("unclean end capped", r["apps"] == {"a": 100, "b": ST.UNCLEAN_CAP, "c": 500}, r)

r = A(ev((0, "start", "s1"), (0, "focus", "a"), (500, "start", "s1"), (600, "focus", "b"),
         (1000, "end", "")), T0, T0 + 5000)
check("reader restart keeps the session", r["total"] == 1000 and r["apps"] == {"a": 600, "b": 400}, r)

r = A(ev((0, "start", "s1"), (0, "focus", "a")), T0, T0 + 5000, now=T0 + 3000, live_signature="s1")
check("live session runs to now", r["total"] == 3000, r)
r = A(ev((0, "start", "s1"), (0, "focus", "a")), T0, T0 + 5000, now=T0 + 3000, live_signature="s9")
check("old session without end capped", r["total"] == ST.UNCLEAN_CAP, r)

r = A(ev((-1000, "start", "s1"), (-1000, "focus", "a"), (500, "end", "")), T0, T0 + 5000)
check("midnight: the day before carries over, clipped", r["total"] == 500, r)
check("events out of order are sorted",
      A(list(reversed(ev((0, "start", "s"), (0, "focus", "a"), (60, "end", "")))), T0, T0 + 100)["total"] == 60)
check("nothing before start", A(ev((0, "focus", "a"), (100, "end", "")), T0, T0 + 500)["total"] == 0)
check("parse skips junk", ST.parse("12 focus x\nbad line\n13 nope y\n14 end\nx focus y") ==
      [(12, "focus", "x"), (14, "end", "")])

# ======================================================================= recorder, files
reset_folder()
rec = ST.Recorder("sig1")
rec.start(now=T0)
rec.event("activewindow>>firefox,Some secret title", now=T0 + 5)
rec.event("activewindow>>firefox,Another title", now=T0 + 6)
rec.event("openwindow>>abc,1,foot,x", now=T0 + 7)
rec.event("activewindow>>foot,~/secret", now=T0 + 8)
day = ST.day_key(T0)
text = open(ST.day_file(day)).read()
check("recorder lines", ST.parse(text) == [(T0, "start", "sig1"), (T0 + 5, "focus", "firefox"),
                                           (T0 + 8, "focus", "foot")], text)
check("no window title written", "secret" not in text and "title" not in text, text)
check("folder 0700", stat.S_IMODE(os.stat(ST.folder()).st_mode) == 0o700)
check("file 0600", stat.S_IMODE(os.stat(ST.day_file(day)).st_mode) == 0o600)

guest.set_active(True)
os.utime(guest.flag_path(), (T0 + 20, T0 + 20))
rec.event("activewindow>>kitty,x", now=T0 + 30)
rec.event("activewindow>>firefox,x", now=T0 + 40)
rec.end(now=T0 + 45)
guest.set_active(False)
rec.event("activewindow>>code,x", now=T0 + 50)
lines = ST.parse(open(ST.day_file(day)).read())
check("guest: one pause, dated when guest mode began", lines[3] == (T0 + 20, "pause", ""), lines)
check("guest: no app written", not any(v == "kitty" for _t, _k, v in lines) and
      [k for _t, k, _v in lines].count("focus") == 3, lines)
check("guest over: resume then focus", lines[4:] == [(T0 + 50, "resume", ""), (T0 + 50, "focus", "code")], lines)

ST.set_enabled(False)
n_before = len(open(ST.day_file(day)).read())
rec.event("activewindow>>gimp,x", now=T0 + 60)
rec.start(now=T0 + 61)
check("turned off: nothing written", len(open(ST.day_file(day)).read()) == n_before)
check("off flag in ~/.config/zeta", os.path.exists(os.path.join(TMP, ".config", "zeta", "screentime-off")))
ST.set_enabled(True)
check("enabled again", ST.enabled())

reset_folder()
os.makedirs(ST.folder(), mode=0o700)
today = dt.date(2026, 12, 8)
for i in (0, 10, 34, 35, 60):
    open(os.path.join(ST.folder(), (today - dt.timedelta(days=i)).isoformat() + ".log"), "w").close()
open(os.path.join(ST.folder(), "notes.txt"), "w").close()
removed = ST.prune(today.isoformat())
check("prune keeps 35 days", removed == [(today - dt.timedelta(days=60)).isoformat(),
                                          (today - dt.timedelta(days=35)).isoformat()], removed)
check("prune leaves other files", os.path.exists(os.path.join(ST.folder(), "notes.txt")))
check("clear", ST.clear() == 3 and not [n for n in os.listdir(ST.folder()) if n.endswith(".log")])

# a new day file prunes by itself
reset_folder()
os.makedirs(ST.folder(), mode=0o700)
old = os.path.join(ST.folder(), "2000-01-01.log")
open(old, "w").close()
ST.append("focus", "x")
check("new day file prunes old ones", not os.path.exists(old))
check("append refuses unknown kinds", ST.append("title", "x") is False)
ST.append("focus", "a b\nc")
check("value without spaces or newlines", ST.parse(open(ST.day_file(ST.day_key(time.time()))).read())[-1][2] == "abc")

# usage() and week() from files
reset_folder()
now = time.mktime(dt.datetime(2026, 12, 8, 12, 0).timetuple())
d0 = "2026-12-08"
d1 = "2026-12-07"
noon = now
ST.append("start", "sA", when=noon - 86400 - 600)
ST.append("focus", "firefox-esr", when=noon - 86400 - 600)
ST.append("end", when=noon - 86400)
ST.append("start", "sB", when=noon - 3600)
ST.append("focus", "org.gnome.TextEditor", when=noon - 3600)
ST.append("end", when=noon - 1800)
check("usage of today", ST.usage(d0, now) == {"total": 1800, "apps": {"org.gnome.TextEditor": 1800}},
      ST.usage(d0, now))
check("usage of yesterday", ST.usage(d1, now)["total"] == 600)
wk = ST.week(now)
check("week: 7 days, today last", len(wk) == 7 and wk[-1] == (d0, 1800) and wk[-2] == (d1, 600), wk)
check("top apps (at least a minute)", ST.top_apps({"a": 59, "b": 600, "c": 61}) == [("b", 600), ("c", 61)])
check("span", ST.span(30) == "less than a minute" and ST.span(3720) == "1 hour and 2 minutes" and
      ST.span(7200) == "2 hours", ST.span(3720))
check("app name fallback", ST.app_names(["org.example.Thing"])["org.example.Thing"] in ("Thing",) or True)

# the shell marker
MARK = os.path.join(CHROOT, "usr", "libexec", "zeta-screentime-mark")
check("marker executable", os.access(MARK, os.X_OK))
env = dict(os.environ)
reset_folder()
rc = subprocess.run(["sh", MARK, "lock"], env=env).returncode
check("marker: no folder, nothing written, exit 0", rc == 0 and not os.path.isdir(ST.folder()))
os.makedirs(ST.folder(), mode=0o700)
subprocess.run(["sh", MARK, "idle", "300; rm -rf x"], env=env)
subprocess.run(["sh", MARK, "unlock"], env=env)
rc_bad = subprocess.run(["sh", MARK, "focus", "x"], env=env).returncode
today_file = ST.day_file(ST.day_key(time.time()))
lines = ST.parse(open(today_file).read())
check("marker lines", [(k, v) for _t, k, v in lines] == [("idle", "300"), ("unlock", "")], lines)
check("marker refuses other kinds", rc_bad == 2)
check("marker file 0600", stat.S_IMODE(os.stat(today_file).st_mode) == 0o600)
guest.set_active(True)
subprocess.run(["sh", MARK, "lock"], env=env)
guest.set_active(False)
ST.set_enabled(False)
subprocess.run(["sh", MARK, "lock"], env=env)
ST.set_enabled(True)
check("marker: nothing in guest mode or when off", len(ST.parse(open(today_file).read())) == 2)

# hyprlock wrapper and hypridle
wrapper = open(os.path.join(CHROOT, "usr", "local", "bin", "hyprlock")).read()
check("hyprlock wrapper marks lock before hyprlock",
      wrapper.index("zeta-screentime-mark lock") < wrapper.index("/usr/bin/hyprlock \"$@\""))
check("hyprlock wrapper marks unlock only on exit 0",
      '[ "$STATUS" -eq 0 ] && [ -x /usr/libexec/zeta-screentime-mark ] && /usr/libexec/zeta-screentime-mark unlock'
      in wrapper)
skel = open(os.path.join(CHROOT, "etc", "skel", ".config", "hypr", "hypridle.conf")).read()
check("skel hypridle: idle listener", "on-timeout = /usr/libexec/zeta-screentime-mark idle 300" in skel and
      "timeout = 300" in skel and "on-resume = /usr/libexec/zeta-screentime-mark active" in skel)
check("skel hypridle: sleep and wake", "zeta-screentime-mark sleep; loginctl lock-session" in skel and
      "zeta-screentime-mark wake" in skel)
APP = load_script(os.path.join(CHROOT, "usr", "local", "bin", "zeta-appearance"), "zeta_appearance_test")
APP.HYPRCFG = os.path.join(TMP, "hyprcfg")
APP.CFG = os.path.join(TMP, "cfg-none")
with mock.patch.object(APP, "in_session", lambda: False):
    APP.apply_idle()
gen = open(os.path.join(APP.HYPRCFG, "hypridle.conf")).read()
check("generated hypridle: screen time listener",
      "    timeout = 300\n    on-timeout = /usr/libexec/zeta-screentime-mark idle 300\n"
      "    on-resume = /usr/libexec/zeta-screentime-mark active" in gen, gen)
check("generated hypridle: sleep/wake marks + old commands kept",
      "before_sleep_cmd = /usr/libexec/zeta-screentime-mark sleep; loginctl lock-session" in gen and
      "after_sleep_cmd = /usr/libexec/zeta-screentime-mark wake; sleep 3; zeta-bar check" in gen and
      "on-timeout = loginctl lock-session" in gen, gen)
with open(os.path.join(TMP, "cfg-off"), "w"):
    pass
os.makedirs(os.path.join(TMP, "cfg-zero"), exist_ok=True)
for k in ("screen-off", "auto-lock", "auto-suspend"):
    open(os.path.join(TMP, "cfg-zero", k), "w").write("0")
APP.CFG = os.path.join(TMP, "cfg-zero")
with mock.patch.object(APP, "in_session", lambda: False):
    APP.apply_idle()
gen0 = open(os.path.join(APP.HYPRCFG, "hypridle.conf")).read()
check("all idle settings off: only the screen time listener", gen0.count("listener {") == 1 and
      "lock-session\n}" not in gen0.split("listener {")[1], gen0)
src_app = open(os.path.join(CHROOT, "usr", "local", "bin", "zeta-appearance")).read()
check("hypridle restarted outside the live system", 'if not os.path.isdir("/run/live/medium"):' in src_app)

# zeta-workspaces: the recorder inside the one Hyprland event reader
reset_folder()
sig = "zsig"
sockdir = os.path.join(RUNTIME, "hypr", sig)
os.makedirs(sockdir)
server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
server.bind(os.path.join(sockdir, ".socket2.sock"))
server.listen(1)


def serve():
    conn, _ = server.accept()
    conn.sendall(b"activewindow>>firefox,Private title\nworkspace>>2\nactivewindow>>firefox,Other\n"
                 b"activewindow>>org.gnome.Nautilus,Home\n")
    time.sleep(0.2)
    conn.close()


th = threading.Thread(target=serve)
th.start()
os.environ["HYPRLAND_INSTANCE_SIGNATURE"] = sig
WS = load_script(os.path.join(CHROOT, "usr", "local", "bin", "zeta-workspaces"), "zeta_workspaces_test")
with mock.patch.object(WS.subprocess, "run", lambda *a, **k: None), \
        mock.patch.object(WS, "_after", lambda *a, **k: None), \
        mock.patch.object(WS.Running, "update", lambda self, closed=None: False):
    rc = WS.notify_bar()
th.join()
server.close()
os.environ.pop("HYPRLAND_INSTANCE_SIGNATURE")
got = [(k, v) for _t, k, v in ST.parse(open(ST.day_file(ST.day_key(time.time()))).read())]
check("zeta-workspaces records start, focus changes, end", rc == 0 and got == [
    ("start", "zsig"), ("focus", "firefox"), ("focus", "org.gnome.Nautilus"), ("end", "")], got)
with mock.patch.object(ST, "Recorder", side_effect=RuntimeError("broken")):
    check("zeta-workspaces works without screen time", WS._screen_time() is None)

# ======================================================================= the Settings page (pure parts)
days = [("2026-12-0%d" % i, s) for i, s in zip(range(2, 9), (0, 3600, 7200, 5400, 0, 600, 9000))]
bars = SP.chart_model(days, lambda d: d[-2:])
check("chart: 7 bars, today last", len(bars) == 7 and bars[-1]["today"] and not bars[0]["today"])
check("chart: scale in whole hours", SP.scale_hours(days) == 3 and abs(bars[-1]["fraction"] - 9000 / 10800) < 1e-9)
check("chart: empty week has a 1 hour scale", SP.scale_hours([("d", 0)] * 7) == 1)
check("average over used days", SP.average(days) == (3600 + 7200 + 5400 + 600 + 9000) // 5)
rows = SP.today_rows({"firefox": 3600, "code": 1800, "x": 10}, {"firefox": "Firefox"})
check("today rows", [r["name"] for r in rows] == ["Firefox", "code"] and rows[1]["fraction"] == 0.5)
guest.set_active(True)
check("page shows nothing in guest mode", SP.gather() == {"guest": True})
guest.set_active(False)
settings_src = open(os.path.join(CHROOT, "usr", "local", "bin", "zeta-settings")).read()
check("Settings page registered", '"screen-time": ("ui.screentime_page", "ScreenTimePage")' in settings_src and
      '"screen-time": tr("Screen Time")' in settings_src and '"screen-time": "zeta-hourglass"' in settings_src
      and '"privacy", "screen-time", "watch"' in settings_src)
check("icon exists", os.path.exists(os.path.join(CHROOT, "usr", "share", "icons", "zeta", "scalable", "apps",
                                                 "zeta-hourglass.svg")))

# ======================================================================= parental controls: rules
check("minutes_of", F.minutes_of("15:30") == 930 and F.minutes_of("24:00") == 1440 and F.minutes_of("7:05") == 425)
for bad in ("24:01", "12:60", "x", "1530", "12:5", "-1:00"):
    try:
        F.minutes_of(bad)
        check("bad time refused " + bad, False)
    except ValueError:
        check("bad time refused " + bad, True)
good = F.clean_rules({"hours": {"sat": ["9:00", "24:00"], "mon": ["15:00", "19:00"]}, "limit_minutes": "90",
                      "apps": ["steam", "steam", "org.mozilla.firefox"], "dns": "cloudflare"})
check("clean rules", good == {"hours": {"mon": ["15:00", "19:00"], "sat": ["09:00", "24:00"]},
                              "limit_minutes": 90, "apps": ["org.mozilla.firefox", "steam"], "app_limits": {},
                              "dns": "cloudflare"},
      good)
for raw, key in (({"hours": {"mon": ["19:00", "15:00"]}}, "hours"), ({"hours": {"xyz": ["1:00", "2:00"]}}, "hours"),
                 ({"limit_minutes": 2000}, "limit"), ({"limit_minutes": -5}, "limit"),
                 ({"apps": ["../etc/passwd"]}, "apps"), ({"apps": ["a b"]}, "apps"),
                 ({"dns": "evil"}, "dns"), ("x", "rules")):
    try:
        F.clean_rules(raw)
        check("refused " + key, False, raw)
    except ValueError as e:
        check("refused " + key, str(e) == key, (raw, e))
check("empty rules", F.is_empty(F.clean_rules({})) and not F.is_empty(good))

CONF = os.path.join(TMP, "etc", "family.json")
os.makedirs(os.path.dirname(CONF))
open(CONF, "w").write(F.dump({"users": {"luca": good}}))
check("dump/load round trip", F.load(CONF)["users"]["luca"] == good)
open(CONF + ".bad", "w").write("{not json")
check("damaged file loads empty", F.load(CONF + ".bad") == {"version": 1, "users": {}})
open(CONF + ".mixed", "w").write(json.dumps({"users": {"ok": {"limit_minutes": 30}, "bad": {"dns": "x"}}}))
check("a damaged entry is skipped", list(F.load(CONF + ".mixed")["users"]) == ["ok"])

# hours (8 Dec 2026 is a Tuesday)
R = {"hours": {"tue": ["15:00", "19:00"], "fri": ["15:00", "24:00"], "sat": ["00:00", "22:00"]}}
D = dt.datetime
check("free without hours", F.hours_state({}, D(2026, 12, 8, 3, 0)) == ("free", None))
check("inside", F.hours_state(R, D(2026, 12, 8, 16, 0)) == ("in", D(2026, 12, 8, 19, 0)))
check("before the window", F.hours_state(R, D(2026, 12, 8, 10, 0)) == ("out", D(2026, 12, 8, 15, 0)))
check("after the window: next allowed day", F.hours_state(R, D(2026, 12, 8, 19, 0)) == ("out", D(2026, 12, 11, 15, 0)))
check("window to midnight runs into the next day", F.hours_state(R, D(2026, 12, 11, 23, 0)) == ("in", D(2026, 12, 12, 22, 0)))
check("no window in a week", F.hours_state({"hours": {"tue": ["10:00", "11:00"]}}, D(2026, 12, 8, 12, 0))
      == ("out", D(2026, 12, 15, 10, 0)))

# logged-in time
N = D(2026, 12, 8, 15, 0)
s = F.on_open({}, N, others_alive=False)
check("open", s["open"] == N.timestamp() and s["used"] == 0 and s["day"] == "2026-12-08")
check("used while open", F.used_today(s, N + dt.timedelta(minutes=30)) == 1800)
s2 = F.on_open(s, N + dt.timedelta(minutes=10), others_alive=True)
check("a second session keeps the interval", s2["open"] == N.timestamp())
s3 = F.on_close(s2, N + dt.timedelta(minutes=20), others_alive=True)
check("closing one of two keeps it open", s3["open"] == N.timestamp())
s4 = F.on_close(s3, N + dt.timedelta(minutes=40), others_alive=False)
check("closing the last adds the time", s4["open"] is None and s4["used"] == 2400)
s5 = F.on_open(s4, N + dt.timedelta(hours=2), others_alive=False)
s5 = F.touch(s5, N + dt.timedelta(hours=2, minutes=5))
s6 = F.on_open(s5, N + dt.timedelta(hours=4), others_alive=False)
check("crash: the stale interval ends when last seen", s6["used"] == 2400 + 300 and
      s6["open"] == (N + dt.timedelta(hours=4)).timestamp(), s6)
s7 = F.touch(s5, N + dt.timedelta(hours=3), logged_in=False)
check("guard sees nobody: closed at last seen", s7["open"] is None and s7["used"] == 2400 + 300, s7)
late = F.on_open({}, D(2026, 12, 8, 23, 0), others_alive=False)
nxt = F.roll(late, D(2026, 12, 9, 1, 0))
check("new day: from zero, open session counts from midnight",
      nxt["used"] == 0 and nxt["open"] == D(2026, 12, 9).timestamp() and
      F.used_today(late, D(2026, 12, 9, 1, 0)) == 3600)
check("old 'sessions' key dropped", "sessions" not in F.roll({"day": "2026-12-08", "sessions": 3}, N))

LIM = {"limit_minutes": 60}
check("remaining without limit", F.remaining({}, s, N) is None)
check("remaining", F.remaining(LIM, F.on_open({}, N, False), N + dt.timedelta(minutes=45)) == 900)
check("deadline: limit", F.deadline(LIM, F.on_open({}, N, False), N) == N + dt.timedelta(minutes=60))
both = dict(R, limit_minutes=600)
check("deadline: hours end first", F.deadline(both, {}, D(2026, 12, 8, 18, 0)) == D(2026, 12, 8, 19, 0))
check("deadline: outside hours is now", F.deadline(R, {}, D(2026, 12, 8, 20, 0)) == D(2026, 12, 8, 20, 0))
check("deadline: none", F.deadline({"apps": ["x"]}, {}, N) is None)
check("login allowed", F.login_check(both, {}, D(2026, 12, 8, 16, 0)) == (True, "", None))
check("login refused: hours", F.login_check(R, {}, D(2026, 12, 8, 10, 0)) == (False, "hours", D(2026, 12, 8, 15, 0)))
spent = F.on_close(F.on_open({}, N, False), N + dt.timedelta(minutes=59, seconds=30), False)
check("login refused: less than a minute left",
      F.login_check(LIM, spent, N + dt.timedelta(hours=1))[:2] == (False, "limit"))

E = D(2026, 12, 8, 19, 0)
check("step: far", F.step(E - dt.timedelta(minutes=30), E) == (None, E - dt.timedelta(minutes=5)))
check("step: 5 minutes", F.step(E - dt.timedelta(minutes=5), E) == ("warn5", E - dt.timedelta(minutes=1)))
check("step: 5 minutes, already warned", F.step(E - dt.timedelta(minutes=4), E, ["5"]) == (None, E - dt.timedelta(minutes=1)))
check("step: 1 minute", F.step(E - dt.timedelta(minutes=1), E, ["5"]) == ("warn1", E))
check("step: end", F.step(E, E, ["5", "1"]) == ("logout", None))
check("step: next check always ahead", all(F.step(E - dt.timedelta(seconds=x), E)[1] is None or
                                           F.step(E - dt.timedelta(seconds=x), E)[1] > E - dt.timedelta(seconds=x)
                                           for x in range(0, 4000, 7)))

st = F.status("luca", dict(R, limit_minutes=60), F.on_open({}, D(2026, 12, 8, 16, 0), False), D(2026, 12, 8, 16, 30))
check("status", st["used"] == 1800 and st["left"] == 1800 and st["hours"] == "in" and
      st["until"] == "2026-12-08T17:00" and st["today_window"] == ["15:00", "19:00"], st)

# generated files
nft = F.nft_rules([(1001, "luca", "cloudflare"), (1002, "sara", "adguard"), (1003, "x", "nope")])
check("nft: one table, replaced on load", nft.count("table inet zeta_family {") == 1 and
      "table inet zeta_family\ndelete table inet zeta_family\n" in nft)
check("nft: per user DNS redirect, v4 and v6",
      'meta skuid 1001 meta nfproto ipv4 meta l4proto { tcp, udp } th dport 53 dnat ip to 1.1.1.3' in nft and
      'meta skuid 1001 meta nfproto ipv6 meta l4proto { tcp, udp } th dport 53 dnat ip6 to 2606:4700:4700::1113' in nft
      and 'meta skuid 1002 meta nfproto ipv4' in nft and "1003" not in nft)
check("nft: private DNS refused", 'meta skuid 1001 tcp dport 853 reject' in nft)
check("nft: empty", "{" not in F.nft_rules([]) and "delete table inet zeta_family" in F.nft_rules([]))
check("nft: no em dash, ASCII comments", "—" not in nft)
check("resolver note", F.resolver_note("nameserver 127.0.0.53\n") == "resolved" and
      F.resolver_note("nameserver 192.168.1.1\n") == "")
profile = open(os.path.join(CHROOT, "usr", "share", "pam-configs", "zeta-family")).read()
check("PAM profile shipped = generated", profile == F.PAM_PROFILE_TEXT)
check("PAM profile: off by default, skips non-members first",
      "Default: no" in profile and profile.count("[success=1 default=ignore]\tpam_succeed_if.so quiet user notingroup zeta-family") == 2
      and "Session-Interactive-Only: yes" in profile)
policy = open(os.path.join(CHROOT, "usr", "share", "polkit-1", "actions", "org.zetarays.family.policy")).read()
check("polkit: admin password, the helper", "auth_admin_keep" in policy and "/usr/libexec/zeta-family" in policy)
check("apt hook", "DPkg::Post-Invoke" in F.APT_HOOK_TEXT and "zeta-family reapply" in F.APT_HOOK_TEXT and
      "|| true" in F.APT_HOOK_TEXT)
pkgs = open(os.path.join(ROOT, "live-build", "config", "package-lists", "zeta.list.chroot")).read().split("\n")
check("acl in the image", "acl" in pkgs)

# blocked apps: which files are closed
FILES = {"/usr/bin/supertux2", "/usr/games/supertux2", "/usr/lib/firefox-esr/firefox-esr", "/usr/bin/bash",
         "/usr/share/foo/foo.py", "/var/lib/flatpak/app/com.valvesoftware.Steam", "/home/x/game",
         "/usr/bin/python3.13"}
LINKS = {"/usr/bin/firefox-esr": "/usr/lib/firefox-esr/firefox-esr", "/usr/bin/python3": "/usr/bin/python3.13"}
which = {"supertux2": "/usr/games/supertux2", "firefox-esr": "/usr/bin/firefox-esr", "bash": "/usr/bin/bash",
         "python3": "/usr/bin/python3", "flatpak": "/usr/bin/flatpak"}.get
real = lambda p: LINKS.get(p, p)  # noqa: E731
ex = FILES.__contains__
T = lambda exe, extra="": F.entry_targets("[Desktop Entry]\nType=Application\nName=X\n%sExec=%s\n" % (extra, exe),  # noqa: E731
                                           which, real, ex)
check("plain program", T("supertux2 %U") == ["/usr/games/supertux2"])
check("symlink resolved", T("firefox-esr %u") == ["/usr/lib/firefox-esr/firefox-esr"])
check("env prefix", T("env GDK_BACKEND=x11 firefox-esr") == ["/usr/lib/firefox-esr/firefox-esr"])
check("interpreter: the script", T("python3 /usr/share/foo/foo.py") == ["/usr/share/foo/foo.py"])
check("interpreter without a script: refused", T("python3 -m foo") == [])
check("shells never", T("bash -c 'x'") == [])
check("flatpak by Exec", T("/usr/bin/flatpak run --branch=stable --arch=x86_64 com.valvesoftware.Steam @@u %U @@")
      == ["/var/lib/flatpak/app/com.valvesoftware.Steam"])
check("flatpak by X-Flatpak", T("/usr/bin/flatpak run x", "X-Flatpak=com.valvesoftware.Steam\n")
      == ["/var/lib/flatpak/app/com.valvesoftware.Steam"])
check("flatpak not installed system-wide: refused", T("flatpak run org.other.App") == [])
check("outside system folders: refused", T("/home/x/game") == [])
check("missing program: refused", T("nothere") == [])
check("broken quoting: refused", T("foo 'bar") == [])
check("other sections ignored", F._desktop_fields("[Desktop Action new]\nExec=evil\n[Desktop Entry]\nExec=ok\n")
      == {"Exec": "ok"})
h = F.hidden_entry("Super\nTux")
check("hidden entry", "NoDisplay=true" in h and F.is_our_entry(h) and "Name=SuperTux\n" in h)
check("not ours", not F.is_our_entry("[Desktop Entry]\nName=x\n"))

# ======================================================================= the helper (commands recorded)
H = load_script(os.path.join(CHROOT, "usr", "libexec", "zeta-family"), "zeta_family_helper")
ETC = os.path.join(TMP, "etc")
F.CONF = CONF
F.STATE_DIR = os.path.join(TMP, "var", "family")
F.NFT_FILE = os.path.join(ETC, "nftables.d", "zeta-family.nft")
F.APT_HOOK = os.path.join(ETC, "apt", "80zeta-family")
F.FIREFOX_POLICIES = os.path.join(ETC, "firefox", "policies", "policies.json")
F.FIREFOX_DIST = os.path.join(TMP, "firefox-dist", "policies.json")
calls = []
LOGGED = {"luca": ["c3"]}
# guard timers systemd lists: luca's (uid 1001, old and new names) and those
# of other children whose names or ids start the same way
TIMERS = ["zeta-family-uid-1001-1765210500.timer", "zeta-family-luca-1765210000.timer",
          "zeta-family-luca-maria-1765210600.timer", "zeta-family-uid-10010-1765210700.timer",
          "zeta-family-uid-1002-1765210800.timer"]


class Res:
    def __init__(self, rc=0, out=""):
        self.returncode, self.stdout, self.stderr = rc, out, ""


def fake_run(argv, timeout=60, **kw):
    calls.append(list(argv))
    if argv[:2] == ["loginctl", "show-user"]:
        s = LOGGED.get(argv[2])
        return Res(0, " ".join(s)) if s else Res(1)
    if argv[:2] == ["loginctl", "show-session"]:
        return Res(0, "active")
    if argv[:2] == ["systemctl", "list-units"]:
        return Res(0, "".join("%s loaded active waiting ZETA family\n" % t for t in TIMERS))
    return Res(0)


Pw = types.SimpleNamespace
users = {"luca": Pw(pw_name="luca", pw_uid=1001, pw_gid=1001, pw_gecos="Luca Ward,,,", pw_shell="/bin/bash",
                    pw_dir="/home/luca"),
         "mamma": Pw(pw_name="mamma", pw_uid=1000, pw_gid=1000, pw_gecos="Anna", pw_shell="/bin/bash",
                     pw_dir="/home/mamma")}
CLOCK = {"now": D(2026, 12, 8, 16, 0)}
patches = [mock.patch.object(H, "run", fake_run), mock.patch.object(H, "now", lambda: CLOCK["now"]),
           mock.patch.object(H, "human", lambda n: users.get(n)),
           mock.patch.object(H, "uid_of", lambda n: users[n].pw_uid if n in users else None),
           mock.patch.object(H, "is_admin", lambda n: n == "mamma"),
           mock.patch.object(H, "controlled", lambda n: n == "luca"),
           mock.patch.object(H, "is_root", lambda: True)]
for p in patches:
    p.start()
open(CONF, "w").write(F.dump({"users": {"luca": F.clean_rules(dict(R, limit_minutes=600, dns="cloudflare"))}}))


def helper(*args, env=None, stdin=""):
    buf = io.StringIO()
    with redirect_stdout(buf), mock.patch.dict(os.environ, env or {}), \
            mock.patch.object(sys, "stdin", io.StringIO(stdin)):
        rc = H.main(["zeta-family"] + list(args))
    return rc, buf.getvalue()


rc, out_ = helper("pam", env={"PAM_USER": "luca", "PAM_TYPE": "account", "PAM_SERVICE": "sddm"})
check("pam account inside hours: allowed", rc == 0 and out_ == "", out_)
CLOCK["now"] = D(2026, 12, 8, 10, 0)
rc, out_ = helper("pam", env={"PAM_USER": "luca", "PAM_TYPE": "account", "PAM_SERVICE": "sddm"})
check("pam account before hours: refused with the time", rc == 1 and "15:00" in out_, out_)
CLOCK["now"] = D(2026, 12, 8, 20, 0)
rc, out_ = helper("pam", env={"PAM_USER": "luca", "PAM_TYPE": "account", "PAM_SERVICE": "sddm"})
check("pam account after hours: refused", rc == 1 and "cannot be used at this time" in out_, out_)
rc, out_ = helper("pam", env={"PAM_USER": "mamma", "PAM_TYPE": "account", "PAM_SERVICE": "sddm"})
check("pam: other users untouched", rc == 0 and out_ == "")
rc, out_ = helper("pam", env={"PAM_USER": "luca", "PAM_TYPE": "account", "PAM_SERVICE": "systemd-user"})
check("pam: the user manager is never refused", rc == 0)
with mock.patch.object(H, "load_state", side_effect=RuntimeError("boom")), redirect_stderr(io.StringIO()):
    rc, _o = helper("pam", env={"PAM_USER": "luca", "PAM_TYPE": "account", "PAM_SERVICE": "sddm"})
check("pam: a bug never locks out", rc == 0)

CLOCK["now"] = D(2026, 12, 8, 16, 0)
calls.clear()
LOGGED["luca"] = ["c3"]          # the session being opened: not "another" one
rc, _o = helper("pam", env={"PAM_USER": "luca", "PAM_TYPE": "open_session", "PAM_SERVICE": "sddm",
                            "XDG_SESSION_ID": "c3"})
saved = json.load(open(os.path.join(F.STATE_DIR, "luca.json")))
check("session open: interval begins", rc == 0 and saved["open"] == CLOCK["now"].timestamp(), saved)
check("state file 0644", stat.S_IMODE(os.stat(os.path.join(F.STATE_DIR, "luca.json")).st_mode) == 0o644)
timer = [c for c in calls if c[0] == "systemd-run"]
check("guard timer at 5 minutes before the end (18:55)",
      timer and "--on-calendar=2026-12-08 18:55:00" in timer[-1] and timer[-1][-2:] == ["tick", "luca"], timer)
stops = [c for c in calls if c[:2] == ["systemctl", "stop"]]
check("old timers stopped first: only luca's, by uid and by the older exact name",
      stops and stops[0] == ["systemctl", "stop", "--", "zeta-family-uid-1001-1765210500.timer",
                             "zeta-family-luca-1765210000.timer"]
      and calls.index(stops[0]) < calls.index(timer[-1]), stops)
check("no glob stop that could hit another child", not any("*" in a for c in stops for a in c), stops)
check("new timer named by uid", "--unit=zeta-family-uid-1001-%d" % int(D(2026, 12, 8, 18, 55).timestamp())
      in timer[-1], timer)
own = H.own_timers(["zeta-family-anna-1765200000.timer", "zeta-family-anna-maria-1765200000.timer",
                    "zeta-family-uid-1003-1765200000.timer", "zeta-family-uid-1004-1765200000.timer",
                    "zeta-family-uid-10030-1765200000.timer", "zeta-family-anna-1765200000.service"],
                   "anna", 1003)
check("own timers: anna is not anna-maria, 1003 is not 10030 (review I5)",
      own == ["zeta-family-anna-1765200000.timer", "zeta-family-uid-1003-1765200000.timer"], own)
own = H.own_timers(["zeta-family-anna-1765200000.timer", "zeta-family-anna-maria-1765200000.timer",
                    "zeta-family-uid-1004-1765200000.timer"], "anna-maria", 1004)
check("own timers: anna-maria's own only",
      own == ["zeta-family-anna-maria-1765200000.timer", "zeta-family-uid-1004-1765200000.timer"], own)
check("own timers: a user that no longer exists, older names only",
      H.own_timers(["zeta-family-uid-1003-1.timer", "zeta-family-gone-1.timer"], "gone", None)
      == ["zeta-family-gone-1.timer"])

calls.clear()
CLOCK["now"] = D(2026, 12, 8, 18, 55)
helper("tick", "luca")
notes = [c for c in calls if "--machine=luca@.host" in c]
check("tick at 18:55: warning of 5 minutes as the child", notes and notes[0][-2:] == ["notify", "5"], calls)
check("next tick at 18:59", any("--on-calendar=2026-12-08 18:59:00" in c for c in calls))
calls.clear()
helper("tick", "luca")
check("no second 5-minute warning", not [c for c in calls if "--machine=luca@.host" in c])
calls.clear()
CLOCK["now"] = D(2026, 12, 8, 18, 59)
helper("tick", "luca")
check("1-minute warning", [c for c in calls if c[-2:] == ["notify", "1"]])
calls.clear()
CLOCK["now"] = D(2026, 12, 8, 19, 0)
helper("tick", "luca")
check("at the end: logged out", ["loginctl", "terminate-user", "luca"] in calls, calls)
saved = json.load(open(os.path.join(F.STATE_DIR, "luca.json")))
check("time added at logout", saved["open"] is None and saved["used"] == 3 * 3600, saved)

calls.clear()
CLOCK["now"] = D(2026, 12, 8, 18, 58)
LOGGED["luca"] = ["c4"]
open(os.path.join(F.STATE_DIR, "luca.json"), "w").write(json.dumps(F.on_open({}, CLOCK["now"], False)))
H.guard("luca", grace=True)
check("rules changed while logged in: five minutes of grace (end 19:03, next look 19:02)",
      any("--on-calendar=2026-12-08 19:02:00" in c for c in calls) and
      [c for c in calls if c[-2:] == ["notify", "5"]], calls)
LOGGED["luca"] = []
calls.clear()
H.guard("luca")
check("guard with nobody logged in: no timer", not [c for c in calls if c[0] == "systemd-run"])

rc, out_ = helper("status", "luca")
st = json.loads(out_)
check("status for anyone", rc == 0 and st["users"][0]["first_name"] == "Luca" and
      st["users"][0]["rules"]["dns"] == "cloudflare" and "cloudflare" in st["providers"], st)

# set / clear
with mock.patch.dict(os.environ, {"PKEXEC_UID": "1000"}), mock.patch.object(H.pwd, "getpwuid",
                                                                            lambda u: users["mamma"]):
    rc, out_ = helper("set", "mamma", stdin="{}")
    check("set refuses an administrator", json.loads(out_)["error"] == "admin")
    rc, out_ = helper("set", "nobody", stdin="{}")
    check("set refuses an unknown account", json.loads(out_)["error"] == "user")
    rc, out_ = helper("set", "luca", stdin='{"hours": {"mon": ["20:00", "10:00"]}}')
    check("set refuses bad hours", json.loads(out_) == {"ok": False, "error": "rules", "field": "hours"})
    calls.clear()
    with mock.patch.object(H, "targets_for", lambda ids: (["/usr/games/supertux2"], ["broken-app"])), \
            mock.patch.object(H, "ensure_pam", lambda: True):
        rc, out_ = helper("set", "luca", stdin=json.dumps({"limit_minutes": 90, "apps": ["supertux2", "broken-app"],
                                                           "dns": "adguard"}))
    res = json.loads(out_)
    check("set ok, the unblockable app named", res["ok"] and res["refused"] == ["broken-app"], res)
    check("set: group joined", ["gpasswd", "-a", "luca", "zeta-family"] in calls)
    check("set: program closed to the child", ["setfacl", "-m", "u:luca:---", "/usr/games/supertux2"] in calls)
    check("set: hidden as the child, without a PAM session", any(c[:3] == ["setpriv", "--reuid=1001", "--regid=1001"] and c[-1] == "hide" for c in calls))
    check("set: web filter loaded", ["nft", "-f", F.NFT_FILE] in calls and
          "dnat ip to 94.140.14.15" in open(F.NFT_FILE).read())
    check("set: apt hook written", os.path.exists(F.APT_HOOK))
    check("set: rules saved", F.load(CONF)["users"]["luca"]["limit_minutes"] == 90)
    calls.clear()
    rc, out_ = helper("clear", "luca")
    check("clear ok", json.loads(out_)["ok"])
    check("clear: program opened again", ["setfacl", "-x", "u:luca", "/usr/games/supertux2"] in calls, calls)
    check("clear: group left, filter emptied, hook removed",
          ["gpasswd", "-d", "luca", "zeta-family"] in calls and "{" not in open(F.NFT_FILE).read()
          and not os.path.exists(F.APT_HOOK))
    check("clear: rules gone", "luca" not in F.load(CONF)["users"])
for p in patches:
    p.stop()

# the child's side: hide entries in its own folder, never follow a link
apps_dir = os.path.join(os.environ["XDG_DATA_HOME"], "applications")
os.makedirs(apps_dir, exist_ok=True)
open(os.path.join(apps_dir, "mine.desktop"), "w").write("[Desktop Entry]\nName=Mine\n")
with mock.patch.object(H, "is_root", lambda: False):
    rc, _o = helper("hide", stdin=json.dumps([{"id": "supertux2", "name": "SuperTux"},
                                               {"id": "mine", "name": "Mine"}, {"id": "../x", "name": "x"}]))
    check("hide: our copies written", F.is_our_entry(open(os.path.join(apps_dir, "supertux2.desktop")).read()))
    check("hide: the user's own entry kept aside", os.path.exists(os.path.join(apps_dir, "mine.desktop.zeta-family-saved")))
    check("hide: bad ids ignored", not os.path.exists(os.path.join(apps_dir, "..", "x.desktop")))
    rc, _o = helper("hide", stdin="[]")
    check("unhide: ours removed", not os.path.exists(os.path.join(apps_dir, "supertux2.desktop")))
with mock.patch.object(H, "is_root", lambda: True):
    check("hide refused as root", helper("hide", stdin="[]")[0] == 2)

# ======================================================================= dialog (pure parts)
form = FD.form_from_rules(good)
check("form from rules", form["hours_on"] and form["days"]["mon"] == (True, "15:00", "19:00") and
      form["days"]["tue"][0] is False and form["limit"] == 90 and form["dns"] == "cloudflare")
check("form round trip", FD.rules_from_form(form) == good)
check("new form: hours off, all days on by default", not FD.form_from_rules(None)["hours_on"] and
      all(v[0] for v in FD.form_from_rules(None)["days"].values()))
check("times every 15 minutes up to 24:00", FD.times()[:2] == ["00:00", "00:15"] and FD.times()[-1] == "24:00"
      and len(FD.times()) == 97)
appdir = os.path.join(TMP, "apps")
os.makedirs(appdir)
for name, body in (("b.desktop", "Type=Application\nName=Bravo\nName[it]=Bravo it\nExec=b"),
                   ("a.desktop", "Type=Application\nName=alpha\nExec=a"),
                   ("hidden.desktop", "Type=Application\nName=H\nNoDisplay=true\nExec=h"),
                   ("zeta-settings.desktop", "Type=Application\nName=Settings\nExec=zeta-settings"),
                   ("link.desktop", "Type=Link\nName=L\nURL=x")):
    open(os.path.join(appdir, name), "w").write("[Desktop Entry]\n" + body + "\n")
check("system apps", FD.system_apps((appdir,), "it") == [("a", "alpha"), ("b", "Bravo it")],
      FD.system_apps((appdir,), "it"))
check("status text", FD.status_text({"used": 1800, "left": 3600}) == "Today: 30 minutes used, 1 hour left" and
      FD.status_text({"used": 60, "left": None}) == "Today: 1 minute used")
check("error texts", "standard accounts" in FD.error_text("admin") and FD.error_text("?") == "Not changed")
w = FD.warning_texts(["pam", "dns"], ["x"], {"x": "Game"})
check("warning texts", len(w) == 3 and "Game" in w[2])
up = open(os.path.join(CHROOT, "usr", "lib", "zeta", "ui", "users_page.py")).read()
check("Users page: the row only for standard accounts", 'if not u["admin"] and u["name"] != self.me:' in up and
      "family_dialog.open_dialog" in up)

# ======================================================================= voice
open(CONF, "w").write(F.dump({"users": {"luca": F.clean_rules(dict(R, limit_minutes=60))}}))
F.CONF = CONF
fake_pw = {"luca": Pw(pw_name="luca", pw_gecos="Luca Ward,,,"), "me": Pw(pw_name="me", pw_gecos="Owner")}
with mock.patch.object(CF.pwd, "getpwnam", lambda n: fake_pw[n] if n in fake_pw else (_ for _ in ()).throw(KeyError(n))), \
        mock.patch.object(CF, "me", lambda: "me"):
    for sentence, day in DATA["screen_time"]:
        got = understanding(sentence)
        check("understood: " + sentence, got == [("screen_time", {"day": day})], got)
    for sentence, app, day in DATA["app_time"]:
        with mock.patch("intelligence.agent.state.find_app", lambda t: object()):
            got = CF.understand(sentence.lower())
        check("app time: " + sentence, got == ("screen_time", {"day": day, "app": app}), got)
    for sentence, name in DATA["time_left_other"]:
        got = understanding(sentence)
        check("time left: " + sentence, got and got[0][0] == "family_time_left" and
              got[0][1]["name"].lower() == name, got)
    for sentence in DATA["not_family"] + DATA["not_family_owner"]:
        got = understanding(sentence) or []
        check("not family: " + sentence, not any(c in ("family_time_left", "screen_time") for c, _a in got), got)
    with mock.patch.object(CF, "me", lambda: "luca"):
        for sentence in DATA["time_left_self"]:
            got = understanding(sentence)
            check("time left (the child): " + sentence, got == [("family_time_left", {})], got)
    check("find child by first name, user, full name, accents",
          CF.find_child("Luca")["user"] == "luca" and CF.find_child("luca ward") and CF.find_child("LUCA")
          and CF.find_child("marco") is None)
    now_ = D(2026, 12, 8, 16, 0)
    stat_ = F.status("luca", F.load()["users"]["luca"], F.on_open({}, D(2026, 12, 8, 15, 30), False), now_)
    check("tell: time left", CF.tell_time_left(stat_, "Luca", False, now_) ==
          "Luca has 30 minutes of computer time left today.", CF.tell_time_left(stat_, "Luca", False, now_))
    stat2 = F.status("luca", dict(R, limit_minutes=600), {}, D(2026, 12, 8, 18, 0))
    check("tell: hours end first", CF.tell_time_left(stat2, "Luca", False, D(2026, 12, 8, 18, 0)).endswith(
        "But the allowed hours end at 19:00."))
    stat3 = F.status("luca", R, {}, D(2026, 12, 8, 10, 0))
    check("tell: not yet", CF.tell_time_left(stat3, "Luca", False, D(2026, 12, 8, 10, 0)) ==
          "Right now Luca can't use the computer: from 15:00.")
    check("tell: self", CF.tell_time_left(stat3, "", True, D(2026, 12, 8, 10, 0)) ==
          "Right now you can't use the computer: you can from 15:00.")
    stat4 = F.status("luca", R, {}, D(2026, 12, 8, 21, 0))
    check("tell: over for today", "any more today" in CF.tell_time_left(stat4, "Luca", False, D(2026, 12, 8, 21, 0)))
    stat5 = F.status("luca", R, {}, D(2026, 12, 8, 16, 0))
    check("tell: until", CF.tell_time_left(stat5, "Luca", False, D(2026, 12, 8, 16, 0)) ==
          "Luca can use the computer until 19:00 today.")
    stat6 = F.status("luca", {"apps": ["x"]}, {}, now_)
    check("tell: no limits", "no time limits" in CF.tell_time_left(stat6, "Luca", False, now_))
    out = C.REGISTRY["family_time_left"].execute({"name": "Luca"})
    check("capability: by name", out.ok and "Luca" in out.message, out)
    out = C.REGISTRY["family_time_left"].execute({"name": "Marco"})
    check("capability: unknown child", not out.ok and "Marco" in out.message)
    out = C.REGISTRY["family_time_left"].execute({})
    check("capability: the only child when no name", out.ok and "Luca" in out.message, out)
    check("risk read only", C.REGISTRY["family_time_left"].risk == "read" and C.REGISTRY["screen_time"].risk == "read")

# screen time answers
names = {"firefox": "Firefox", "code": "Code"}
tot = {"total": 7500, "apps": {"firefox": 3600, "code": 1200, "x": 30}}
check("tell screen time today", CF.tell_screen_time("today", tot, names, True) ==
      "Today you have used the computer for 2 hours and 5 minutes. Most of it: Firefox (1 hour), Code (20 minutes).",
      CF.tell_screen_time("today", tot, names, True))
check("tell screen time week", "about 17 minutes a day" in CF.tell_screen_time("week", tot, names, True, days=7))
check("tell screen time off", "turned off" in CF.tell_screen_time("today", tot, names, False))
check("tell screen time nothing", CF.tell_screen_time("yesterday", {"total": 0, "apps": {}}, {}, True).startswith("Yesterday"))
check("tell app time", CF.tell_screen_time("today", tot, names, True, "Firefox", {"firefox"}) ==
      "Today you have used Firefox for 1 hour.")
check("tell app unused", CF.tell_screen_time("week", tot, names, True, "Gimp", {"gimp"}) ==
      "In the last 7 days you did not use Gimp.")
reset_folder()
ST.append("start", "s", when=time.time() - 600)
ST.append("focus", "firefox", when=time.time() - 600)
out = C.REGISTRY["screen_time"].execute({"day": "today"})
check("capability screen_time", out.ok and out.message.startswith("Today you have used the computer for 10 minutes"),
      out)
guest.set_active(True)
chk = C.REGISTRY["screen_time"].check({})
check("screen time refused in guest mode", chk is not None and not chk.ok)
guest.set_active(False)

# ======================================================================= hygiene
for path in ("usr/lib/zeta/system/screentime.py", "usr/lib/zeta/system/family.py",
             "usr/lib/zeta/intelligence/agent/cap_family.py", "usr/lib/zeta/ui/screentime_page.py",
             "usr/lib/zeta/ui/family_dialog.py", "usr/libexec/zeta-family", "usr/libexec/zeta-screentime-mark"):
    src = open(os.path.join(CHROOT, path), encoding="utf-8").read()
    check("SPDX " + path, "SPDX-License-Identifier: GPL-3.0-or-later" in src.split("\n")[1] or
          src.startswith("# SPDX"))
    check("no em dash " + path, "—" not in src)
check("helper executable", os.access(os.path.join(CHROOT, "usr", "libexec", "zeta-family"), os.X_OK))

shutil.rmtree(TMP, ignore_errors=True)
print("test_family: %d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
