#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for the 6.0 follow-ups of parental controls and of ZETA's languages:

  - app time limits: the rules (system/family.py), the window classes of an
    app, the session side kept by the screen time recorder
    (system/screentime.py AppLimits: one timer only while a limited app is
    in front, warnings at five and one minute, windows closed at the end,
    closed again at once, five minutes of grace when the rules change,
    recorded also in guest mode or with screen time off), the marker
    script and the Settings dialog (pure parts);
  - Firefox's secure DNS off and locked while a family filter is on
    (family.firefox_policies and the helper, with temporary paths);
  - "Always reply in the system language" uses the system language also
    when ZETA has no catalog for it (Czech replies on a Czech system);
  - the area card of zeta-text-capture has a Stop that ends the turn.

Nothing of the user's or of the system is touched: HOME, XDG_RUNTIME_DIR and
every /etc path are temporary folders; commands are recorded, not run.

    python3 tools/tests/test_family_followups.py
"""
import datetime as dt
import importlib.machinery
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import types
from contextlib import redirect_stdout
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
CHROOT = os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot")
TMP = os.path.realpath(tempfile.mkdtemp(prefix="zff-"))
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
sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))
os.environ.setdefault("ZETA_I18N_DATA", os.path.join(CHROOT, "usr", "share", "zeta", "i18n-data"))

import system  # noqa: E402
from intelligence import guest  # noqa: E402
from system import family as F, screentime as ST, windows  # noqa: E402
from ui import family_dialog as FD  # noqa: E402

passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
        print("OK", name)
    else:
        failed += 1
        print("FAIL", name, detail)


# ======================================================================= rules
r = F.clean_rules({"apps": ["steam"], "app_limits": {"supertux2": 30, "steam": 60, "org.kde.kpat": 90}})
check("app limits kept, sorted, a blocked app has none",
      r["app_limits"] == {"org.kde.kpat": 90, "supertux2": 30}, r)
check("old rules without app limits load with none", F.clean_rules({"limit_minutes": 60})["app_limits"] == {})
check("app limits alone are not empty rules", not F.is_empty(F.clean_rules({"app_limits": {"a": 15}})))
for bad in ({"a": 0}, {"a": 1441}, {"a": "30"}, {"a": True}, {"../x": 30}, ["a"], {"a b": 5}):
    try:
        F.clean_rules({"app_limits": bad})
        check("refused app limits %r" % (bad,), False)
    except ValueError as e:
        check("refused app limits %r" % (bad,), str(e) == "app_limits", e)

# ======================================================================= window classes
GAME = "[Desktop Entry]\nType=Application\nName=SuperTux\nName[it]=SuperTux it\nExec=supertux2 %f\n" \
       "StartupWMClass=SuperTux2Game\n"
cls = F.app_classes("org.example.supertux", GAME)
check("classes: id, its last part, program, StartupWMClass",
      cls == {"org.example.supertux", "supertux", "supertux2", "supertux2game"}, cls)
check("classes: an interpreter is not a class",
      "python3" not in F.app_classes("tool", "[Desktop Entry]\nExec=python3 /usr/bin/tool\n"))
check("classes: flatpak is not a class",
      F.app_classes("org.x.Game", "[Desktop Entry]\nExec=flatpak run org.x.Game\n") == {"org.x.game", "game"})
check("window match", F.is_app_window("SuperTux2", cls) and F.is_app_window("org.example.SuperTux", cls)
      and not F.is_app_window("foot", cls) and not F.is_app_window("", cls))
check("seconds of one app", F.app_seconds({"supertux2": 600, "SuperTux2Game": 60, "foot": 900}, cls) == 660)

# ======================================================================= the session side
ETC = os.path.join(TMP, "etc")
os.makedirs(ETC)
CONF = os.path.join(ETC, "family.json")
APPS = os.path.join(TMP, "apps")
os.makedirs(APPS)
open(os.path.join(APPS, "game.desktop"), "w").write(GAME)
ME = ST._account()


def write_rules(rules):
    open(CONF, "w").write(F.dump({"users": {ME: F.clean_rules(rules)}} if rules is not None else {}))


class FakeTimer:
    made = []

    def __init__(self, delay, fn, args=()):
        self.delay, self.fn, self.args, self.cancelled, self.daemon = delay, fn, args, False, False
        FakeTimer.made.append(self)

    def start(self):
        pass

    def cancel(self):
        self.cancelled = True


notes, closed = [], []
CLIENTS = [{"address": "0xa", "class": "supertux2"}, {"address": "0xb", "class": "foot"},
           {"address": "0xc", "class": "SuperTux2Game"}]
today = dt.date.today()
NOON = time.mktime(dt.datetime(today.year, today.month, today.day, 12, 0).timetuple())
patches = [mock.patch.object(F, "APPS_DIRS", (APPS,)), mock.patch.object(ST.threading, "Timer", FakeTimer),
           mock.patch.object(system, "notify", lambda title, text="", **kw: notes.append(text)),
           mock.patch.object(windows, "clients", lambda: CLIENTS),
           mock.patch.object(windows, "close", lambda addr=None: closed.append(addr))]
for p in patches:
    p.start()

write_rules({"app_limits": {"game": 30}})
limits = ST.AppLimits(conf=CONF)
rec = ST.Recorder("sig", limits)
FLAG = ST.required_flag()
check("rules read once, flag for the marker", limits.active(NOON) and os.path.exists(FLAG))
rec.start(now=NOON - 3600)
rec.event("activewindow>>supertux2,level 1", now=NOON - 3600)
first = FakeTimer.made[-1] if FakeTimer.made else None
check("limited app in front: one timer, 25 minutes to the warning",
      first is not None and abs(first.delay - 1500) < 2 and not notes, [t.delay for t in FakeTimer.made])
rec.event("activewindow>>foot,~", now=NOON - 3600 + 1200)
check("another app in front: the timer is stopped", first.cancelled and len(FakeTimer.made) == 1)
rec.event("activewindow>>foot,~", now=NOON - 3600 + 1300)
check("an app without a limit: no timer", len(FakeTimer.made) == 1)
rec.event("activewindow>>supertux2,level 2", now=NOON)
t = FakeTimer.made[-1]
check("back to it: 20 minutes used, timer at 5 minutes before the end", abs(t.delay - 300) < 2, t.delay)
with mock.patch.object(ST.time, "time", lambda: NOON + 300):
    t.fn(*t.args)
check("five minutes left: warning", len(notes) == 1 and "SuperTux closes in 5 minutes" in notes[0], notes)
t = FakeTimer.made[-1]
check("then a timer at one minute before", abs(t.delay - 240) < 2, t.delay)
with mock.patch.object(ST.time, "time", lambda: NOON + 540):
    t.fn(*t.args)
t = FakeTimer.made[-1]
check("one minute left: warning, then a timer at the end",
      len(notes) == 2 and "1 minute" in notes[1] and abs(t.delay - 60) < 2, (notes, t.delay))
with mock.patch.object(ST.time, "time", lambda: NOON + 600):
    t.fn(*t.args)
check("time over: its windows close, the others stay", closed == ["0xa", "0xc"], closed)
check("time over: told", "The time for SuperTux is over for today." in notes[-1], notes)
n_timers = len(FakeTimer.made)
rec.event("activewindow>>foot,~", now=NOON + 650)
rec.event("activewindow>>SuperTux2Game,menu", now=NOON + 700)
check("opened again the same day: closed at once, no timer",
      closed[2:] == ["0xa", "0xc"] and len(FakeTimer.made) == n_timers, closed)
stale = FakeTimer.made[-1]
rec.event("activewindow>>foot,~", now=NOON + 710)
with mock.patch.object(ST.time, "time", lambda: NOON + 720):
    stale.fn(*stale.args)
check("a late timer for an app no longer in front does nothing", len(closed) == 4, closed)

# recorded also when screen time is off or in guest mode
ST.set_enabled(False)
guest.set_active(True)
rec.event("activewindow>>supertux2,x", now=NOON + 800)
lines = ST.read_day(ST.day_key(NOON))
check("limits: recorded with screen time off and in guest mode",
      lines[-1] == (int(NOON + 800), "focus", "supertux2") and not any(k == "pause" for _t, k, _v in lines), lines)
MARK = os.path.join(CHROOT, "usr", "libexec", "zeta-screentime-mark")
# The marker writes at the real time: its line is taken out again after the
# check, so the rest does not depend on the hour the test runs at (before
# midday it was a lock in the middle of the simulated session).
_day = ST.day_file(ST.day_key(time.time()))
_before = open(_day).read() if os.path.exists(_day) else None
subprocess.run(["sh", MARK, "lock"], env=dict(os.environ))
check("marker: writes while the limits need it", ST.read_day(ST.day_key(time.time()))[-1][1] == "lock")
if _before is None:
    os.remove(_day)
else:
    with open(_day, "w") as f:
        f.write(_before)
guest.set_active(False)
ST.set_enabled(True)

# rules changed during the session: five minutes of grace
closed.clear()
time.sleep(0.01)
write_rules({"app_limits": {"game": 15}})
os.utime(CONF, ns=(time.time_ns(), time.time_ns()))
rec.event("activewindow>>foot,~", now=NOON + 900)
rec.event("activewindow>>supertux2,x", now=NOON + 1000)
t = FakeTimer.made[-1]
check("new rules mid-session: no closing at once, five minutes of grace",
      not closed and not t.cancelled and abs(t.delay - 140) < 2, (closed, t.delay))
write_rules(None)
rec.event("activewindow>>supertux2,x", now=NOON + 1100)
check("limits removed: no timer left, flag gone",
      not limits.active(NOON + 1100) and not os.path.exists(FLAG) and FakeTimer.made[-1].cancelled)
ST.set_enabled(False)
n_lines = len(ST.read_day(ST.day_key(NOON)))
rec.event("activewindow>>code,x", now=NOON + 1200)
check("without limits, screen time off means nothing written again", len(ST.read_day(ST.day_key(NOON))) == n_lines)
ST.set_enabled(True)
rec.end(now=NOON + 1300)
write_rules({"app_limits": {"game": 30}})
with mock.patch.object(F, "CONF", CONF):
    check("Screen Time page: required with app limits", ST.required())
    write_rules({"limit_minutes": 60})
    check("Screen Time page: not required without", not ST.required())
for p in patches:
    p.stop()

# ======================================================================= the dialog
check("choices: allowed, the limits, blocked", FD.app_choices() == [0, 15, 30, 45, 60, 90, 120, 180, 240, -1])
check("choices: a limit set by hand is offered", 50 in FD.app_choices(50) and FD.app_choices(50)[-1] == FD.BLOCKED)
check("choice labels", FD.choice_label(0) == "Allowed" and FD.choice_label(-1) == "Blocked" and
      FD.choice_label(90) == "1 hour and 30 minutes a day", FD.choice_label(90))
check("summary", FD.apps_summary(0, 0) == "None blocked" and FD.apps_summary(2, 0) == "Blocked: 2" and
      FD.apps_summary(0, 3) == "With a time limit: 3" and
      FD.apps_summary(1, 2) == "Blocked: 1, with a time limit: 2")
rules = F.clean_rules({"apps": ["steam"], "app_limits": {"game": 45}, "dns": "adguard"})
form = FD.form_from_rules(rules)
check("form round trip with app limits", form["app_limits"] == {"game": 45} and FD.rules_from_form(form) == rules,
      FD.rules_from_form(form))
src = open(os.path.join(CHROOT, "usr", "lib", "zeta", "ui", "family_dialog.py")).read()
check("dialog: one choice per app (no more switches)", "row.set_title(name)" in src and "SwitchRow(title=name" not in src)

# ======================================================================= Firefox
DIST = {"policies": {"Homepage": {"URL": "file:///start"}, "DisableTelemetry": True}}
data, state = F.firefox_policies(DIST, None, True, {})
check("filter on, no system file: Firefox's own policies plus secure DNS off and locked",
      data["policies"]["Homepage"] == DIST["policies"]["Homepage"] and
      data["policies"]["DNSOverHTTPS"] == {"Enabled": False, "Locked": True} and state["ours"], data)
check("the distribution policies are not changed", "DNSOverHTTPS" not in DIST["policies"])
check("filter off, our file: deleted", F.firefox_policies(DIST, data, False, state) == (None, {}))
THEIRS = {"policies": {"BlockAboutConfig": True, "DNSOverHTTPS": {"Enabled": True, "ProviderURL": "https://x"}}}
data, state = F.firefox_policies(DIST, THEIRS, True, {})
check("filter on, the administrator's file: kept, their secure DNS saved",
      data["policies"]["BlockAboutConfig"] and "Homepage" not in data["policies"] and not state["ours"] and
      state["saved"] == THEIRS["policies"]["DNSOverHTTPS"], (data, state))
again, state2 = F.firefox_policies(DIST, data, True, state)
check("applied again: the saved value stays", state2 == state and again == data)
back, st3 = F.firefox_policies(DIST, data, False, state)
check("filter off: their file as it was", back == THEIRS and st3 == {}, back)
check("filter off and no file: nothing", F.firefox_policies(DIST, None, False, {}) == (None, {}))
check("filter_on", F.filter_on({"users": {"a": {"dns": ""}, "b": {"dns": "adguard"}}}) and
      not F.filter_on({"users": {"a": {"dns": ""}}}))


def load_script(path, name):
    loader = importlib.machinery.SourceFileLoader(name, path)
    spec = importlib.util.spec_from_loader(name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


H = load_script(os.path.join(CHROOT, "usr", "libexec", "zeta-family"), "zeta_family_helper_ff")


class Res:
    returncode, stdout, stderr = 0, "", ""


Pw = types.SimpleNamespace
child = Pw(pw_name="luca", pw_uid=1001, pw_gid=1001, pw_gecos="Luca", pw_shell="/bin/bash", pw_dir="/home/luca")
POL = os.path.join(ETC, "firefox", "policies", "policies.json")
DIST_FILE = os.path.join(TMP, "dist", "policies.json")
os.makedirs(os.path.dirname(DIST_FILE))
json.dump(DIST, open(DIST_FILE, "w"))
hp = [mock.patch.object(F, "CONF", CONF), mock.patch.object(F, "STATE_DIR", os.path.join(TMP, "var")),
      mock.patch.object(F, "NFT_FILE", os.path.join(ETC, "nft", "f.nft")),
      mock.patch.object(F, "APT_HOOK", os.path.join(ETC, "apt", "80zeta-family")),
      mock.patch.object(F, "FIREFOX_POLICIES", POL), mock.patch.object(F, "FIREFOX_DIST", DIST_FILE),
      mock.patch.object(H, "run", lambda *a, **k: Res()), mock.patch.object(H, "is_root", lambda: True),
      mock.patch.object(H, "human", lambda n: child if n == "luca" else None),
      mock.patch.object(H, "is_admin", lambda n: False), mock.patch.object(H, "caller", lambda: "mamma"),
      mock.patch.object(H, "sessions_of", lambda *a: []), mock.patch.object(H, "hide_for", lambda *a: None)]
for p in hp:
    p.start()
open(CONF, "w").write(F.dump({}))


def helper(*args, stdin=""):
    buf = io.StringIO()
    with redirect_stdout(buf), mock.patch.object(sys, "stdin", io.StringIO(stdin)):
        H.main(["zeta-family"] + list(args))
    return json.loads(buf.getvalue().strip().splitlines()[-1])


res = helper("set", "luca", stdin=json.dumps({"app_limits": {"game": 30}}))
check("helper: app limits alone saved, no Firefox policy", res["ok"] and not os.path.exists(POL) and
      F.load(CONF)["users"]["luca"]["app_limits"] == {"game": 30}, res)
check("helper: no apt hook for app limits alone", not os.path.exists(F.APT_HOOK))
res = helper("set", "luca", stdin=json.dumps({"dns": "cloudflare"}))
pol = json.load(open(POL))
check("helper: filter on writes the Firefox policy", res["ok"] and not res["warnings"] and
      pol["policies"]["DNSOverHTTPS"] == F.DOH_OFF and pol["policies"]["Homepage"]["URL"] == "file:///start", pol)
check("helper: apt hook rebuilds it after updates", os.path.exists(F.APT_HOOK) and
      "reapply" in open(F.APT_HOOK).read())
json.dump({"policies": {"Homepage": {"URL": "file:///new"}}}, open(DIST_FILE, "w"))
H.main(["zeta-family", "reapply"])
check("helper: reapply follows a new start page", json.load(open(POL))["policies"]["Homepage"]["URL"] ==
      "file:///new" and json.load(open(POL))["policies"]["DNSOverHTTPS"] == F.DOH_OFF)
res = helper("clear", "luca")
check("helper: no filter left, policy file and hook removed", res["ok"] and not os.path.exists(POL) and
      not os.path.exists(F.APT_HOOK) and not os.path.exists(os.path.join(F.STATE_DIR, "firefox.json")))
json.dump(THEIRS, open(POL, "w"))
helper("set", "luca", stdin=json.dumps({"dns": "adguard"}))
helper("clear", "luca")
check("helper: the administrator's own file comes back unchanged", json.load(open(POL)) == THEIRS)
open(POL, "w").write("{broken")
res = helper("set", "luca", stdin=json.dumps({"dns": "adguard"}))
check("helper: a damaged file is left alone and reported", open(POL).read() == "{broken" and
      "dns" in res["warnings"], res)
for p in hp:
    p.stop()

# ======================================================================= reply language
import i18n  # noqa: E402
with mock.patch.dict(os.environ, {"LANG": "cs_CZ.UTF-8"}):
    from intelligence import registry as R
    check("Czech system: ZETA's texts in English, the system language Czech",
          i18n.language() == "en" and i18n.system_language() == "cs")
    check("always reply in the system language: Czech", R.always_language({"reply_language": "system"}) == "Czech")
    check("follow the question: no fixed language", R.always_language({"reply_language": "auto"}) == "")
    check("reply code: system setting", R.reply_language_code("what is this?", {"reply_language": "system"}) == "cs")
    check("reply code: clear question", R.reply_language_code("what is this about?", {}) == "en")
    check("reply code: unclear question, the system language", R.reply_language_code("???", {}) == "cs")
    with mock.patch.object(R, "LANGUAGES_FILE", os.path.join(CHROOT, "usr", "share", "zeta", "languages.json")):
        check("label of the system language", R.language_label("cs") == "Čeština", R.language_label("cs"))
        check("label of Traditional Chinese is its own", R.language_label("zh-TW") != R.language_label("zh"),
              (R.language_label("zh"), R.language_label("zh-TW")))
with mock.patch.dict(os.environ, {"LANG": "xx_YY.UTF-8"}):
    check("unknown code: English", R.always_language({"reply_language": "system"}) == "English")
vis = open(os.path.join(CHROOT, "usr", "lib", "zeta", "intelligence", "vision.py")).read()
check("area answers: reply_language_code, provider of the turn",
      "reply_language or reply_language_code(question)" in vis and "base = texts.turn_provider()" in vis)

# ======================================================================= the area card's Stop
cap = open(os.path.join(CHROOT, "usr", "local", "bin", "zeta-text-capture")).read()
check("Stop button while the answer is written", 'self.stop_button = Gtk.Button(label=tr("Stop")' in cap and
      "self.stop_button.set_visible(True)" in cap and "self.stop_button.set_visible(False)" in cap)
check("the job runs as a turn with its own token", "with turn(token):" in cap and "self.token.cancel()" in cap)
check("explain in the system language", "reply_language=system_language()" in cap)

from intelligence.providers.base import CancelToken, turn, turn_token  # noqa: E402
token = CancelToken()
with turn(token):
    from intelligence import texts
    with mock.patch("intelligence.registry.Registry.resolve_default",
                    lambda self: types.SimpleNamespace(cancel_token=None)):
        prov = texts.turn_provider()
check("a provider made inside the card's turn stops with its Stop", prov.cancel_token is token and
      turn_token() is None)

shutil.rmtree(TMP, ignore_errors=True)
print("test_family_followups: %d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
