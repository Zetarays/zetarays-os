#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for privacy (5.0): ZETA's guest mode (intelligence/guest.py,
agent/cap_privacy.py and the hooks in memory.py, agent.py, assistant.py,
understanding.py), the model of Settings › Privacy (ui/privacy_page.py: what
leaves the computer, what uses the microphone and the camera) and the bar's
privacy module (Waybar config, system/dock.py).

Nothing of the user's is touched: HOME and XDG_RUNTIME_DIR are temporary
folders. GTK is not needed. What needs a real desktop (Waybar showing the
sign, the Settings page, the Control Center tile) is in the task report
(.cache/v50/reports/privacy.md). The Italian sentences are in
tools/tests/data/privacy.json.

    python3 tools/tests/test_privacy.py
"""
import json
import os
import re
import shutil
import stat
import sys
import tempfile
import types
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..", "..")
CHROOT = os.path.join(ROOT, "live-build", "config", "includes.chroot")
sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))
os.environ.setdefault("ZETA_I18N_DATA", os.path.join(CHROOT, "usr", "share", "zeta", "i18n-data"))
TMP = os.path.realpath(tempfile.mkdtemp(prefix="zeta-privacy-test-"))
os.environ["HOME"] = TMP                       # nothing of the user's is read or written
os.environ["XDG_DATA_HOME"] = os.path.join(TMP, ".local", "share")
RUNTIME = os.path.join(TMP, "run")
os.makedirs(RUNTIME, mode=0o700)
os.environ["XDG_RUNTIME_DIR"] = RUNTIME
os.environ.pop("XDG_CONFIG_HOME", None)
for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES"):
    os.environ.pop(name, None)
os.environ["LANG"] = "C"                       # the replies below are checked in English

from intelligence import guest, memory as M, store  # noqa: E402
from intelligence.agent import agent, capabilities as C, cap_privacy as P  # noqa: E402
from intelligence.agent import journal as J  # noqa: E402
from intelligence.agent.understanding import understanding  # noqa: E402
from intelligence.providers.base import Message  # noqa: E402
from ui import privacy_page as PP  # noqa: E402

DATA = json.load(open(os.path.join(HERE, "data", "privacy.json"), encoding="utf-8"))
passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
    else:
        failed += 1
        print("FAIL", name, detail)


# ---------------------------------------------------------------- guest state
check("off at first", not guest.active() and guest.since() is None)
check("start", guest.start() and guest.active())
flag = guest.flag_path()
check("flag in the runtime folder", flag == os.path.join(RUNTIME, "zeta", "guest"))
check("flag private", stat.S_IMODE(os.stat(flag).st_mode) == 0o600
      and stat.S_IMODE(os.stat(os.path.dirname(flag)).st_mode) == 0o700)
check("since", isinstance(guest.since(), float))
check("start twice", guest.start() and guest.active())
check("stop", guest.stop() and not guest.active())
check("stop twice", guest.stop() and not guest.active())
check("chip off", guest.chip() == "")
guest.start()
check("chip on", guest.chip() == "Guest")
guest.stop()
with mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": ""}):
    check("no runtime folder: cannot start", not guest.start() and not guest.active())
    check("no runtime folder: off is fine", guest.stop())

holder = types.SimpleNamespace()
check("changed: first look, off", guest.changed(holder) is False)
guest.start()
check("changed: began", guest.changed(holder) is True)
check("changed: same", guest.changed(holder) is False)
guest.stop()
check("changed: ended", guest.changed(holder) is True)

# ---------------------------------------------------------------- memory refuses
check("paused follows guest (off)", not M.paused())
guest.start()
check("paused follows guest (on)", M.paused())
guest.stop()
os.makedirs(os.path.join(RUNTIME, "zeta"), exist_ok=True)
open(os.path.join(RUNTIME, "zeta", M.PAUSE_FLAG), "w").close()
check("the older pause flag still pauses", M.paused())
os.remove(os.path.join(RUNTIME, "zeta", M.PAUSE_FLAG))

mem = M.Memory()
mem.save_turn("owner question", "owner answer")
store.add_fact("I live in Turin", slot="home")
check("owner history saved", [m.content for m in mem.load_history()] == ["owner question", "owner answer"])
check("owner facts recalled", mem.recall("where do I live, Turin?") != [])
guest.start()
mem.save_turn("guest question", "guest answer")
check("guest: history not read", mem.load_history() == [])
check("guest: facts not recalled", mem.recall("where do I live, Turin?") == [])
check("guest: nothing learned", mem.learn("my daughter is called Giulia") == [])
check("guest: owner's name not used", M.user_name() == "")
guest.stop()
check("guest turn never saved", [m.content for m in mem.load_history()] == ["owner question", "owner answer"])
check("no fact learned while guest", not any("Giulia" in f.text for f in store.list_facts()))

# ---------------------------------------------------------------- the guard on capabilities
names = P.guarded()
for need in ("remember_fact", "list_memories", "forget_memory", "forget_everything", "set_user_name",
             "add_reminder", "add_timer", "add_alarm", "list_reminders", "cancel_reminder",
             "add_note", "list_notes", "delete_note", "find_in_files", "open_found",
             "undo_last", "actions_today", "add_event", "open_calendar", "install_calendar"):
    check("guarded: " + need, need in names, names)
if "last_session" in C.REGISTRY:
    check("guarded: last_session", "last_session" in names)
for free in ("guest_mode", "open_application", "set_volume", "system_info", "log_out", "restart",
             "resume_session"):
    check("not guarded: " + free, free not in names)
check("install again changes nothing", P.install() == [])

REMINDERS_DB = os.path.join(TMP, ".local", "share", "zeta", "reminders.db")
guest.start()
for name, args in (("add_note", {"text": "gate code 4521"}), ("list_notes", {}),
                   ("list_reminders", {}), ("find_in_files", {"text": "mortgage"}),
                   ("undo_last", {}), ("actions_today", {}), ("list_memories", {}),
                   ("forget_everything", {})):
    asked = []
    out = agent.execute(name, args, confirm=lambda r: asked.append(r) or True)
    check("guest refuses " + name, not out.ok and "guest mode" in out.message, out.message)
    check("no confirmation asked for " + name, not asked)
check("no reminders file written while guest", not os.path.exists(REMINDERS_DB))
# the owner's calendar (5.0 review, I4): a guest neither adds events to it
# nor learns its name (often the e-mail address of an online account)
from intelligence import agenda as AG  # noqa: E402
_eds = (AG.eds_ready, AG.eds_add)
eds_calls = []
AG.eds_ready = lambda: True
AG.eds_add = lambda lines: (eds_calls.append(lines) or {"ok": True, "calendar": "owner@example.org",
                                                       "source": "s", "fingerprint": "f"})
asked = []
out = agent.execute("add_event", {"text": "thursday at 10 dentist"}, confirm=lambda r: asked.append(r) or True)
check("guest refuses add_event", not out.ok and "guest mode" in out.message, out.message)
check("guest: no event written, no confirmation asked", not eds_calls and not asked, (eds_calls, asked))
check("guest: the calendar's name never shown", "owner@example.org" not in out.message)
guest.stop()
from intelligence.agent import cap_calendar as CAL  # noqa: E402
out = CAL.add_event({"text": "thursday at 10 dentist"})
check("owner: the event is added, the calendar's name not shown nor kept",
      out.ok and eds_calls and "owner@example.org" not in out.message
      and "owner@example.org" not in repr(out.data), (out.message, out.data))
check("owner: the day list shows no calendar name", "Work" not in CAL.event_line(
    {"all_day": False, "summary": "Call", "start": __import__("datetime").datetime(2026, 12, 10, 16),
     "end": __import__("datetime").datetime(2026, 12, 10, 17), "calendar": "Work"}))
AG.eds_ready, AG.eds_add = _eds
out = agent.execute("add_note", {"text": "gate code 4521"})
check("owner: the note is kept", out.ok and os.path.exists(REMINDERS_DB), out.message)
out = agent.execute("list_notes", {})
check("owner: the note is read", out.ok and "4521" in out.message, out.message)

# ---------------------------------------------------------------- the journal
touched = []


def _touch(args):
    touched.append(1)
    return C.Outcome(True, "Touched.")


C.REGISTRY["test_touch"] = C.Capability("test_touch", "test", {}, [], "normal", _touch)
before = len(J.recent(limit=None))
agent.execute("test_touch", {})
check("owner: the journal records", len(J.recent(limit=None)) == before + 1)
guest.start()
agent.execute("test_touch", {})
check("guest: the action runs", len(touched) == 2)
check("guest: the journal is not written", len(J.recent(limit=None)) == before + 1)
guest.stop()
del C.REGISTRY["test_touch"]

from core import screen  # noqa: E402
check("ZETA screen: the journal column while off", screen.journal() is not None)
guest.start()
check("ZETA screen: no journal column while guest", screen.journal() is None
      and screen.actions_since(0) == [])
guest.stop()

# ---------------------------------------------------------------- guest mode by voice
for sentence, state in DATA["guest"]:
    got = understanding(sentence)
    check("understood: " + sentence, got == [("guest_mode", {"state": state})], got)
for sentence in DATA["none"]:
    got = understanding(sentence) or []
    check("not guest mode: " + sentence, all(n != "guest_mode" for n, _a in got), got)

out = agent.execute("guest_mode", {"state": "status"})
check("status off", out.ok and not guest.active() and "off" in out.message, out.message)
out = agent.execute("guest_mode", {"state": "on"})
check("on by voice", out.ok and guest.active(), out.message)
out = agent.execute("guest_mode", {"state": "on"})
check("on again", out.ok and "already" in out.message)
out = agent.execute("guest_mode", {"state": "off"})
check("never off by voice", not out.ok and guest.active() and "switch" in out.message, out.message)
out = agent.execute("guest_mode", {"state": "status"})
check("status on", out.ok and "on" in out.message)
guest.stop()
out = agent.execute("guest_mode", {"state": "off"})
check("off when already off", out.ok and not guest.active())

# ---------------------------------------------------------------- the turn (Assistant._respond's screen)
from intelligence.assistant import Assistant  # noqa: E402

fake = types.SimpleNamespace(memory=M.Memory(), _clean=Assistant._clean,
                             history=[Message("user", "owner question"), Message("assistant", "owner answer")])
check("screen: nothing while off", guest.screen(fake, DATA["remember"]) is None
      and len(fake.history) == 2)
guest.start()
check("screen: memory command refused", guest.screen(fake, DATA["remember"]) == guest.refusal())
check("screen: owner's conversation dropped", fake.history == [])
check("screen: list memories refused", guest.screen(fake, DATA["list_memories"]) == guest.refusal())
check("screen: document question refused", guest.screen(fake, DATA["document"]) == guest.refusal())
check("screen: a note goes to the guarded agent", guest.screen(fake, DATA["note"]) in (None, guest.refusal()))
check("screen: plain question goes on", guest.screen(fake, DATA["plain"]) is None)
fake.history.append(Message("user", "guest question"))
guest.stop()
check("screen: after guest mode, the owner's conversation is back",
      guest.screen(fake, DATA["plain"]) is None
      and [m.content for m in fake.history] == ["owner question", "owner answer"])


class FakeProvider:
    cancel_token = None
    config = types.SimpleNamespace(system="", context=4096)

    def available(self):
        return False


a = Assistant(provider=FakeProvider())
guest.start()
reply = a.respond(DATA["remember"])
check("assistant: memory command refused while guest", reply == guest.refusal(), reply)
check("assistant: nothing remembered", not any("Giulia" in f.text for f in store.list_facts()))
reply = a.respond(DATA["note"])
check("assistant: note refused while guest", "guest mode" in reply, reply)
guest.stop()

# ---------------------------------------------------------------- what leaves the computer (model)
facts = {"web": False, "ddg": True, "live": False, "zeta_source": True,
         "weather": ("Forecasts", "forecasts.example"),
         "feeds": [("ANSA", "ansa.it")], "feeds_added": 2,
         "auto_updates": True, "reminder": False, "antivirus": True, "clock": True,
         "map": False, "suricata": False}
sections = PP.model(facts)
items = {i.key: i for s in sections for i in s.items}
check("two sections", [s.title for s in sections] == ["ZETA", "System"])
check("web off", items["web"].state == PP.OFF and items["web"].switch == PP.SWITCH_WEB)
check("ddg off and greyed with the web off", items["ddg"].state == PP.OFF and not items["ddg"].sensitive)
for key in ("weather", "news", "pages"):
    check(key + " off with the web off", items[key].state == PP.OFF)
check("models only when asked", items["models"].state == PP.ASKED)
check("recovery image only when asked, from the release server",
      items["recovery"].state == PP.ASKED and items["recovery"].where == "download.zetarays.org"
      and items["recovery"].link == "recovery")
check("feeds: names and how many added", "ANSA (ansa.it)" in items["news"].where
      and "2 feeds you added" in items["news"].where, items["news"].where)
check("updates source", "zetarays.org" in items["updates"].where)
check("system rows", all(k in items for k in ("auto_updates", "reminder", "antivirus", "clock", "map")))
check("no suricata row when not installed", "suricata" not in items)
check("map has its switch", items["map"].switch == PP.SWITCH_MAP)
check("links to the pages with the switches", items["auto_updates"].link == "software-update"
      and items["clock"].link == "datetime" and items["weather"].link == "ai")
facts.update(web=True, auto_updates=None, clock=None, map=None, antivirus=None, reminder=None,
             feeds=[], feeds_added=0, suricata=True)
items = {i.key: i for s in PP.model(facts) for i in s.items}
check("web on", items["web"].state == PP.ON and "DuckDuckGo" in items["web"].where)
check("ddg on", items["ddg"].state == PP.ON and items["ddg"].sensitive)
check("weather when asked", items["weather"].state == PP.ASKED)
check("unknown states leave their rows out",
      not any(k in items for k in ("auto_updates", "reminder", "antivirus", "clock", "map")))
check("suricata row when installed", "suricata" in items)
check("no feed chosen", items["news"].where == "No feed chosen")
check("no web filter row without parental controls", "family_dns" not in items)
facts.update(family_dns=["AdGuard DNS Family"])
items = {i.key: i for s in PP.model(facts) for i in s.items}
check("web filter row: the service only", items["family_dns"].where == "AdGuard DNS Family"
      and items["family_dns"].state == PP.ON and items["family_dns"].link == "screen-time")
check("subtitle", PP.subtitle(items["models"]).splitlines() ==
      ["Only when you ask", "To: registry.ollama.ai and its download servers", "Sent: The name of the model"])

# gather() from the settings files of a temporary home (no GTK here: the
# update rows have no state; no timedatectl: no clock row)
cfg = os.path.join(TMP, ".config", "zeta")
os.makedirs(cfg, exist_ok=True)
from intelligence import registry  # noqa: E402
registry.save_settings({"web_lookup": False, "web_lookup_ddg": True,
                        "news_feeds_added": [{"name": "My secret blog", "url": "https://private.example.org/feed"}],
                        "news_feeds": ["https://private.example.org/feed"]})
json.dump({"name": "Torino", "latitude": 45.07, "longitude": 7.69, "timezone": "Europe/Rome"},
          open(os.path.join(cfg, "place.json"), "w"))
with mock.patch.object(PP, "_out", lambda cmd, timeout=5: ""):
    got = PP.gather()
check("gather: web switch read", got["web"] is False and got["ddg"] is True)
check("gather: the added feed only counted", got["feeds"] == [] and got["feeds_added"] == 1, got)
check("gather: no web filter without /etc/zeta/family.json rules", got["family_dns"] == [], got)
text = json.dumps([[i.__dict__ for i in s.items] for s in PP.model(got)], ensure_ascii=False)
check("page: no personal data", "Torino" not in text and "secret" not in text and "private.example" not in text)
check("page: no user path", TMP not in text and "/home/" not in text and "~/" not in text)

# ---------------------------------------------------------------- microphone, camera, screen
def node(i, cls, **props):
    return {"id": i, "type": "PipeWire:Interface:Node", "info": {"props": dict(props, **{"media.class": cls})}}


def link(out_id, in_id):
    return {"id": 900 + in_id, "type": "PipeWire:Interface:Link",
            "info": {"output-node-id": out_id, "input-node-id": in_id}}


objs = [node(30, "Audio/Source", **{"node.name": "alsa_input.pci"}),
        node(40, "Stream/Input/Audio", **{"application.name": "Firefox"}),
        node(41, "Stream/Input/Audio", **{"application.name": "Meter", "stream.monitor": "true"}),
        node(42, "Stream/Output/Audio", **{"application.name": "Music"}),
        node(43, "Stream/Input/Audio", **{"node.name": "ZETA"}),
        node(50, "Video/Source", **{"node.name": "v4l2_input.pci-0000_00_14.0-usb-0_1_1.0",
                                    "device.api": "v4l2"}),
        node(51, "Stream/Input/Video", **{"application.name": "chromium"}),
        node(52, "Video/Source", **{"node.name": "xdpw_stream", "media.name": "xdpw_stream"}),
        node(53, "Stream/Input/Video", **{"application.name": "Firefox"}),
        node(54, "Stream/Input/Video", **{"application.name": "obs"}),
        node(55, "Stream/Input/Audio", **{}),
        link(50, 51), link(52, 53), {"type": "PipeWire:Interface:Client"}, "junk"]
rows = PP.in_use(objs, ["cheese", "pipewire", "chromium", "cheese"])
check("in use", rows == sorted([("Firefox", PP.MICROPHONE), ("ZETA", PP.MICROPHONE),
                                ("Chromium", PP.CAMERA), ("Firefox", PP.SCREEN), ("Obs", PP.VIDEO),
                                ("Unknown program", PP.MICROPHONE), ("Cheese", PP.CAMERA_DIRECT)],
                               key=lambda r: (r[0].casefold(), r[1])), rows)
check("nothing in use", PP.in_use([], []) == [])
for kind in (PP.MICROPHONE, PP.CAMERA, PP.SCREEN, PP.VIDEO, PP.CAMERA_DIRECT):
    check("kind text " + kind, PP.kind_text(kind) and PP.kind_text(kind) != kind)

proc = os.path.join(TMP, "proc")
for pid, comm, targets in (("100", "cheese", ["/dev/null", "/dev/video0"]), ("101", "bash", ["/dev/pts/1"]),
                           ("102", "zoom", ["/dev/video12"]), ("self", "x", ["/dev/video0"])):
    os.makedirs(os.path.join(proc, pid, "fd"))
    open(os.path.join(proc, pid, "comm"), "w").write(comm + "\n")
    for n, t in enumerate(targets):
        os.symlink(t, os.path.join(proc, pid, "fd", str(n)))
os.makedirs(os.path.join(proc, "103"))                # a process whose fds cannot be read
check("camera holders", sorted(PP.video_holders(proc)) == ["cheese", "zoom"], PP.video_holders(proc))
check("guest subtitle", PP.guest_subtitle(False, None) == "Off"
      and PP.guest_subtitle(True, None).startswith("On"))

# ---------------------------------------------------------------- the bar
WAYBAR = os.path.join(CHROOT, "etc", "skel", ".config", "waybar")
text = open(os.path.join(WAYBAR, "config.jsonc"), encoding="utf-8").read()
try:
    bar = json.loads(re.sub(r"(?m)^\s*//.*$", "", text))
except ValueError as e:
    bar = {}
    check("skel config.jsonc is valid JSON without its comments", False, e)


def privacy_ok(cfg, where):
    mod = cfg.get("privacy") or {}
    check(where + ": privacy in modules-right", "privacy" in cfg.get("modules-right", []))
    check(where + ": microphone and screen/camera", [m.get("type") for m in mod.get("modules", [])]
          == ["audio-in", "screenshare"], mod)
    check(where + ": only options of Waybar 0.12", set(mod) <= {"icon-spacing", "icon-size",
                                                            "transition-duration", "modules",
                                                            "expand", "on-click"}, sorted(mod))
    check(where + ": click opens Settings › Privacy", mod.get("on-click") == "zeta-settings privacy")


privacy_ok(bar, "skel")
style = open(os.path.join(WAYBAR, "style.css"), encoding="utf-8").read()
check("style for the sign", "#privacy-item.audio-in" in style and "#privacy-item.screenshare" in style)

from system import dock  # noqa: E402
registry_stub = types.SimpleNamespace(find=lambda k: None, from_command=lambda c: None,
                                      icon_file=lambda name: "")
with mock.patch.object(dock, "_app_registry", lambda: registry_stub):
    generated = json.loads(json.dumps(dock.render_config([])))
privacy_ok(generated, "dock.py")

# ---------------------------------------------------------------- ZETA's microphone stream is named
from intelligence import voice  # noqa: E402
with mock.patch.object(voice.shutil, "which", lambda n: "/usr/bin/" + n):
    cmd = voice._recorder()
check("pw-record names ZETA", "-P" in cmd and json.loads(cmd[cmd.index("-P") + 1])["application.name"] == "ZETA",
      cmd)
check("pw-record writes to stdout", cmd[-1] == "-")

# ---------------------------------------------------------------- the Settings page is registered
settings_text = open(os.path.join(CHROOT, "usr", "local", "bin", "zeta-settings"), encoding="utf-8").read()
check("zeta-settings knows the page", '"privacy": ("ui.privacy_page", "PrivacyPage")' in settings_text
      and '"privacy"' in settings_text.split("SECTIONS = ")[1].split("\n\n")[0])
check("guest flag cleared at login", "zeta/guest" in open(
    os.path.join(CHROOT, "usr", "local", "bin", "zeta-desktop-session"), encoding="utf-8").read())

# 14 Dec: the Control Center tile says when guest mode did not switch (it
# swallowed every error before). The function is read from the script without GTK.
import ast  # noqa: E402
_cc = open(os.path.join(CHROOT, "usr", "local", "bin", "zeta-control-center"), encoding="utf-8").read()
_fn = next(n for n in ast.parse(_cc).body if isinstance(n, ast.FunctionDef) and n.name == "set_guest")
_ns = {"tr": lambda t: t, "sys": types.SimpleNamespace(stderr=open(os.devnull, "w"))}
exec(compile(ast.Module(body=[_fn], type_ignores=[]), "zeta-control-center", "exec"), _ns)
check("control center: guest mode switched, no message", _ns["set_guest"](True) == "" and guest.active())
check("control center: and back", _ns["set_guest"](False) == "" and not guest.active())
with mock.patch.object(guest, "set_active", lambda on: False):
    check("control center: a failed switch is said", _ns["set_guest"](True) == "Couldn't turn on guest mode.")


def _boom(on):
    raise RuntimeError("no runtime folder")


with mock.patch.object(guest, "set_active", _boom):
    check("control center: an error is said too", _ns["set_guest"](False) == "Couldn't turn off guest mode.")
check("control center: the tile shows the message", "error = set_guest(on)" in _cc)

guest.stop()
shutil.rmtree(TMP, ignore_errors=True)
print("test_privacy: %d passed, %d failed" % (passed, failed))
if failed:
    sys.exit(1)
print("OK")
