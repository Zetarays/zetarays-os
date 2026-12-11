#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for the journal of what ZETA did and its Undo
(usr/lib/zeta/intelligence/agent/journal.py, agent/cap_undo.py, the hooks in
agent/agent.py and agent/understanding.py).

Nothing of the user's is touched: HOME is a temporary folder, and every
command the actions would run (gio trash, wpctl, nmcli, zeta-wallpaper,
Hyprland...) goes to a fake world kept in memory. The file actions are real,
on temporary files. What needs a real desktop (Hyprland windows, the Dock in
Waybar, real Wi-Fi and Bluetooth) is in the task report
(.cache/v50/reports/undo.md).

    python3 tools/tests/test_journal.py
"""
import json
import os
import shutil
import stat
import sys
import tempfile
import time
from urllib.parse import quote

HERE = os.path.dirname(os.path.abspath(__file__))
CHROOT = os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot")
sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))
os.environ.setdefault("ZETA_I18N_DATA", os.path.join(CHROOT, "usr", "share", "zeta", "i18n-data"))
TMP = os.path.realpath(tempfile.mkdtemp(prefix="zeta-journal-test-"))
os.environ["HOME"] = TMP                       # nothing of the user's is read or written
os.environ["XDG_DATA_HOME"] = os.path.join(TMP, ".local", "share")
os.environ.pop("XDG_CONFIG_HOME", None)
for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES"):
    os.environ.pop(name, None)
os.environ["LANG"] = "C"                       # the sentences below are checked in English

from intelligence.agent import agent, cap_undo as U, capabilities as C, journal as J  # noqa: E402
from intelligence.agent import state as S  # noqa: E402
from intelligence.agent.understanding import understanding  # noqa: E402

passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
    else:
        failed += 1
        print("FAIL", name, detail)


# ------------------------------------------------------------------ the fake world
class World:
    def __init__(self):
        self.volume, self.muted, self.brightness = 40, False, 50
        self.wifi, self.bt, self.night = True, False, False
        self.windows = [{"address": "0xa1", "class": "foot", "title": "Terminal", "fullscreen": 0,
                         "workspace": {"name": "1"}, "pid": 1234}]
        self.dock = [{"name": "Files", "cmd": "thunar"}, {"name": "Terminal", "cmd": "foot"}]
        self.trash_works = True
        self.calls = []


W = World()
TRASH = os.path.join(os.environ["XDG_DATA_HOME"], "Trash")
CFG = os.path.join(TMP, ".config", "zeta")
os.makedirs(CFG)


def fake_trash(path):
    """`gio trash`: the freedesktop Trash, as GLib writes it."""
    if not W.trash_works:
        return 1, "", "Trashing on system internal mounts is not supported"
    os.makedirs(os.path.join(TRASH, "files"), exist_ok=True)
    os.makedirs(os.path.join(TRASH, "info"), exist_ok=True)
    name, n = os.path.basename(path), 1
    while os.path.lexists(os.path.join(TRASH, "files", name)):
        n += 1
        name = "%s.%d" % (os.path.basename(path), n)
    with open(os.path.join(TRASH, "info", name + ".trashinfo"), "w") as f:
        f.write("[Trash Info]\nPath=%s\nDeletionDate=%s\n" % (quote(path), time.strftime("%Y-%m-%dT%H:%M:%S")))
    os.rename(path, os.path.join(TRASH, "files", name))
    return 0, "", ""


def wallpaper_json():
    try:
        with open(os.path.join(CFG, "wallpaper.json")) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def fake_run(cmd, timeout=10, input_=None, c_locale=False):
    W.calls.append(list(cmd))
    c = cmd[0]
    if c == "gio" and cmd[1] == "trash":
        return fake_trash(cmd[-1])
    if c == "wpctl" and cmd[1] == "get-volume":
        return 0, "Volume: %.2f%s" % (W.volume / 100, " [MUTED]" if W.muted else ""), ""
    if c == "wpctl" and cmd[1] == "set-mute":
        W.muted = cmd[3] == "1"
        return 0, "", ""
    if c == "zeta-volume":
        W.volume = int(cmd[2])
        return 0, "", ""
    if c == "brightnessctl":
        W.brightness = int(cmd[4].rstrip("%"))
        return 0, "", ""
    if c == "zeta-appearance":
        with open(os.path.join(CFG, "theme"), "w") as f:
            f.write(cmd[3] + "\n")
        return 0, "", ""
    if c == "zeta-night-light":
        if cmd[1] in ("on", "off", "toggle"):
            W.night = {"on": True, "off": False}.get(cmd[1], not W.night)
        return 0, json.dumps({"enabled": W.night, "active": W.night}), ""
    if c == "nmcli":
        if cmd[1:] == ["-t", "radio", "wifi"]:
            return 0, "enabled" if W.wifi else "disabled", ""
        if cmd[1:3] == ["radio", "wifi"]:
            W.wifi = cmd[3] == "on"
            return 0, "", ""
        if "device" in cmd:
            return 0, "wlan0:wifi:connected:Home", ""
    if c == "zeta-wallpaper":
        d = wallpaper_json()
        if cmd[1] == "reset":
            d.pop("path", None)
        elif cmd[1] == "set":
            src = cmd[2]
            if src.startswith("/usr/share/zeta/wallpapers/"):
                d["path"] = src
            else:                                 # copied, like the real command
                dest = os.path.join(CFG, "wallpaper-choice" + os.path.splitext(src)[1].lower())
                if os.path.abspath(src) != dest:
                    shutil.copyfile(src, dest)
                d["path"] = dest
        elif cmd[1] == "get":
            return 0, (d.get("path") or "/usr/share/zeta/wallpapers/zeta-pyramid-black.jpg") + "\nfill", ""
        with open(os.path.join(CFG, "wallpaper.json"), "w") as f:
            json.dump(d, f)
        return 0, "", ""
    if c == "zeta-minimize":
        for w in W.windows:
            if w["address"] == cmd[2]:
                w["workspace"] = {"name": "special:zetamin"}
        return 0, "", ""
    if c in ("pkill", "pgrep"):
        return 1, "", ""
    return 127, "", "%s is not faked" % c


def fake_dispatch(lua):
    W.calls.append(["dispatch", lua])
    if "fullscreen" in lua:
        for w in W.windows:
            if w["address"] in lua:
                full = 1 if "maximized" in lua else 2
                w["fullscreen"] = 0 if w["fullscreen"] == full else full
    return True


class FakeBluetooth:
    @staticmethod
    def adapter():
        return {"powered": W.bt}

    @staticmethod
    def set_power(on):
        W.bt = bool(on)


class FakeDock:
    @staticmethod
    def load_dock():
        return json.loads(json.dumps(W.dock))

    @staticmethod
    def save_dock(entries):
        W.dock = json.loads(json.dumps(entries))

    @staticmethod
    def apply(entries=None, reload=True):
        return True


class FakeWindowsModule:
    @staticmethod
    def restore(addr):
        for w in W.windows:
            if w["address"] == addr:
                w["workspace"] = {"name": "1"}
        return True


S.run = fake_run
U.RUN = fake_run
S.dispatch = fake_dispatch
S.windows = lambda: W.windows
S.active_window = lambda: next((w for w in W.windows if not w["workspace"]["name"].startswith("special:")), None)
S.app_of_window = lambda w: None
C._backlight = lambda: ("fake", W.brightness)
C._bt = lambda: FakeBluetooth
C._dock = lambda: FakeDock
import system  # noqa: E402
sys.modules["system.windows"] = FakeWindowsModule
system.windows = FakeWindowsModule

DOCS = os.path.join(TMP, "Documents")
DESK = os.path.join(TMP, "Desktop")
os.makedirs(DOCS)
os.makedirs(DESK)
YES = lambda request: True  # noqa: E731


def run(name, args, confirm=None):
    return agent.execute(name, dict(args), confirm, origin="local")


def latest():
    return J.recent(1)[0]


def fresh_journal():
    for p in (J.PATH, J.PATH + ".lock"):
        try:
            os.remove(p)
        except OSError:
            pass


def say(text):
    """What ZETA answers to a sentence, as assistant.local_command runs it."""
    actions = understanding(text)
    return agent.run_all(actions, YES) if actions else None


def write(path, text):
    with open(path, "w") as f:
        f.write(text)


# ------------------------------------------------------------------ the journal file
fresh_journal()
o = run("create_file", {"name": "first.txt", "location": DOCS, "text": "secret contents"})
check("create_file works on the fake home", o.ok, o.message)
check("journal: file created", os.path.isfile(J.PATH))
check("journal: private (0600)", stat.S_IMODE(os.stat(J.PATH).st_mode) == 0o600,
      oct(stat.S_IMODE(os.stat(J.PATH).st_mode)))
e = latest()
check("journal: entry fields", e.capability == "create_file" and e.ok and isinstance(e.time, float)
      and e.title == "I created ~/Documents/first.txt." and e.undo_label == "Move first.txt to the Trash",
      repr(e))
with open(J.PATH) as f:
    raw = f.read()
check("journal: no file contents in the journal", "secret contents" not in raw)
check("journal: actions.log is still written", os.path.isfile(agent.LOG))
with open(agent.LOG) as f:
    log_lines = f.read().splitlines()
check("journal: actions.log keeps its format", json.loads(log_lines[-1])["action"] == "create_file")

# read-only actions and the undo commands themselves are not written
n_before = len(J.recent(100))
run("current_time", {})
run("actions_today", {})
check("journal: read-only actions are not written", len(J.recent(100)) == n_before)

# the privacy override of the action log is used for the title too
J.record("create_file", {}, C.Outcome(True, "a quote from inside a document", {"log": "content-free line"}))
check("journal: title uses data['log']", latest().title == "content-free line", latest().title)
J.record("create_file", {}, C.Outcome(True, "x" * 400 + "\nsecond line"))
check("journal: title is one short line", len(latest().title) <= J.TITLE_LENGTH and "second" not in latest().title)
J.record("open_file", {}, C.Outcome(False, "I can't find it."))
check("journal: a failure is written, not undoable", latest().ok is False and latest().undo_label is None)

# corrupt lines are skipped
with open(J.PATH, "a") as f:
    f.write("{not json\n\n[1,2]\n" + json.dumps({"id": "broken"}) + "\n")
J.record("create_file", {}, C.Outcome(True, "after the damage"))
check("journal: corrupt lines skipped", J.recent(1)[0].title == "after the damage" and
      all(x.title for x in J.recent(100)))

# recent(): newest first, limit, since
all_entries = J.recent(100)
check("journal: newest first", all(a.time >= b.time for a, b in zip(all_entries, all_entries[1:])))
check("journal: limit", len(J.recent(2)) == 2 and len(J.recent()) <= 8)
check("journal: since in the future", J.recent(10, since=time.time() + 100) == [])
from datetime import datetime  # noqa: E402
check("journal: since as a datetime", len(J.recent(100, since=datetime.fromtimestamp(0))) == len(all_entries))

# permissions are put back
os.chmod(J.PATH, 0o644)
J.record("create_file", {}, C.Outcome(True, "permissions"))
check("journal: made private again", stat.S_IMODE(os.stat(J.PATH).st_mode) == 0o600)

# the cap: 500 entries, the oldest dropped
fresh_journal()
for i in range(J.MAX_ENTRIES + J.SLACK + 30):
    J.record("create_file", {}, C.Outcome(True, "entry %d" % i))
with open(J.PATH) as f:
    count = sum(1 for _ in f)
everything = J.recent(10_000)
check("journal: capped on disk", count <= J.MAX_ENTRIES + J.SLACK, str(count))
check("journal: at most 500 entries", len(everything) <= J.MAX_ENTRIES, str(len(everything)))
check("journal: the newest kept", everything[0].title == "entry %d" % (J.MAX_ENTRIES + J.SLACK + 29))
check("journal: the oldest dropped", all(x.title != "entry 0" for x in everything))
check("journal: still private after compaction", stat.S_IMODE(os.stat(J.PATH).st_mode) == 0o600)
fresh_journal()


# ------------------------------------------------------------------ undo: files
def undo_latest():
    return J.undo(latest_undoable().id)


def latest_undoable():
    return J.latest_undoable()


# create_file -> to the Trash
o = run("create_file", {"name": "notes.txt", "location": DOCS})
r = undo_latest()
check("undo create_file: moved to the Trash", r.ok and not os.path.exists(os.path.join(DOCS, "notes.txt"))
      and os.path.exists(os.path.join(TRASH, "files", "notes.txt")), r.message)
check("undo create_file: the entry is marked undone", J.recent(5)[1].undone and J.recent(5)[1].undo_label is None)
check("undo: its own entry", J.recent(1)[0].capability == "undo" and J.recent(1)[0].undo_label is None)
r2 = J.undo(J.recent(5)[1].id)
check("undo twice: refused", not r2.ok and "already" in r2.message, r2.message)
check("undo: unknown id", not J.undo("nope").ok)

# create_file changed afterwards -> refused
run("create_file", {"name": "draft.txt", "location": DOCS})
write(os.path.join(DOCS, "draft.txt"), "the user wrote something")
r = undo_latest()
check("undo create_file changed: refused", not r.ok and "changed" in r.message and
      os.path.exists(os.path.join(DOCS, "draft.txt")), r.message)
check("undo refused: the entry stays undoable", J.latest_undoable() is not None)

# create_folder: empty -> Trash; with files -> refused; already existing -> no undo
run("create_folder", {"name": "Trips", "location": DOCS})
r = undo_latest()
check("undo create_folder", r.ok and not os.path.isdir(os.path.join(DOCS, "Trips")), r.message)
run("create_folder", {"name": "Work", "location": DOCS})
write(os.path.join(DOCS, "Work", "a.txt"), "x")
r = undo_latest()
check("undo create_folder not empty: refused", not r.ok and "isn't empty" in r.message, r.message)
o = run("create_folder", {"name": "Work", "location": DOCS})
check("create_folder already there: no undo", o.ok and "undo" not in o.data and latest().undo_label is None)

# move_item -> back
write(os.path.join(DOCS, "report.txt"), "r")
o = run("move_item", {"item": os.path.join(DOCS, "report.txt"), "destination": DESK})
check("move_item: undo label", latest().undo_label == "Move report.txt back to ~/Documents", latest().undo_label)
r = undo_latest()
check("undo move_item", r.ok and os.path.exists(os.path.join(DOCS, "report.txt")) and
      not os.path.exists(os.path.join(DESK, "report.txt")), r.message)
# moved again by the user -> refused
run("move_item", {"item": os.path.join(DOCS, "report.txt"), "destination": DESK})
shutil.move(os.path.join(DESK, "report.txt"), os.path.join(TMP, "report.txt"))
r = undo_latest()
check("undo move_item, file moved away: refused", not r.ok and "no longer where I put it" in r.message, r.message)
shutil.move(os.path.join(TMP, "report.txt"), os.path.join(DESK, "report.txt"))
write(os.path.join(DOCS, "report.txt"), "a new file with the same name")
r = undo_latest()
check("undo move_item, name taken: refused", not r.ok and "already something called" in r.message and
      open(os.path.join(DOCS, "report.txt")).read() == "a new file with the same name", r.message)
os.remove(os.path.join(DOCS, "report.txt"))
r = undo_latest()
check("undo move_item after all", r.ok and os.path.exists(os.path.join(DOCS, "report.txt")), r.message)

# rename_item -> old name
o = run("rename_item", {"item": os.path.join(DOCS, "report.txt"), "new_name": "final"})
check("rename_item keeps the extension", os.path.exists(os.path.join(DOCS, "final.txt")), o.message)
r = undo_latest()
check("undo rename_item", r.ok and os.path.exists(os.path.join(DOCS, "report.txt")) and
      r.message == "I renamed final.txt back to report.txt.", r.message)

# copy_item -> the copy to the Trash, refused if the copy changed
o = run("copy_item", {"item": os.path.join(DOCS, "report.txt"), "destination": DESK})
r = undo_latest()
check("undo copy_item", r.ok and not os.path.exists(os.path.join(DESK, "report.txt")) and
      os.path.exists(os.path.join(DOCS, "report.txt")), r.message)
run("copy_item", {"item": os.path.join(DOCS, "report.txt"), "destination": DESK})
os.utime(os.path.join(DESK, "report.txt"), (1, 1))
r = undo_latest()
check("undo copy_item changed: refused", not r.ok and os.path.exists(os.path.join(DESK, "report.txt")), r.message)
os.makedirs(os.path.join(DOCS, "Album"))
write(os.path.join(DOCS, "Album", "p.jpg"), "p")
run("copy_item", {"item": os.path.join(DOCS, "Album"), "destination": DESK})
write(os.path.join(DESK, "Album", "added.txt"), "the user added this")
r = undo_latest()
check("undo copy_item of a folder that changed: refused", not r.ok and
      os.path.exists(os.path.join(DESK, "Album", "added.txt")), r.message)
os.remove(os.path.join(DESK, "Album", "added.txt"))
r = undo_latest()
check("undo copy_item of a folder", r.ok and not os.path.exists(os.path.join(DESK, "Album")) and
      os.path.exists(os.path.join(DOCS, "Album", "p.jpg")), r.message)

# delete_item (asks first, as before) -> restored from the Trash
o = run("delete_item", {"item": os.path.join(DOCS, "report.txt")})
check("delete_item still asks for confirmation", not o.ok and "Canceled" in o.message and
      os.path.exists(os.path.join(DOCS, "report.txt")), o.message)
o = run("delete_item", {"item": os.path.join(DOCS, "report.txt")}, YES)
check("delete_item with consent", o.ok and not os.path.exists(os.path.join(DOCS, "report.txt")), o.message)
check("delete_item: undo label", latest().undo_label == "Restore report.txt from the Trash", latest().undo_label)
r = undo_latest()
check("undo delete_item: restored", r.ok and open(os.path.join(DOCS, "report.txt")).read() == "r" and
      U.find_trashed(os.path.join(DOCS, "report.txt")) is None, r.message)
# emptied Trash -> refused
run("delete_item", {"item": os.path.join(DOCS, "report.txt")}, YES)
for n in os.listdir(os.path.join(TRASH, "files")):
    if n.startswith("report.txt"):
        os.remove(os.path.join(TRASH, "files", n))
r = undo_latest()
check("undo delete_item, Trash emptied: refused", not r.ok and "no longer in the Trash" in r.message, r.message)
# the newest of two items thrown away from the same place comes back
write(os.path.join(DOCS, "twin.txt"), "old")
run("delete_item", {"item": os.path.join(DOCS, "twin.txt")}, YES)
time.sleep(1.1)
write(os.path.join(DOCS, "twin.txt"), "new")
run("delete_item", {"item": os.path.join(DOCS, "twin.txt")}, YES)
r = undo_latest()
check("undo delete_item: the right one of two", r.ok and open(os.path.join(DOCS, "twin.txt")).read() == "new",
      r.message)

# the Trash cannot be used: nothing is deleted for good
run("create_file", {"name": "keep.txt", "location": DOCS})
W.trash_works = False
r = undo_latest()
check("undo without a Trash: nothing deleted", not r.ok and os.path.exists(os.path.join(DOCS, "keep.txt")),
      r.message)
W.trash_works = True
check("undo uses the Trash, never rm", all(c[:2] == ["gio", "trash"] for c in W.calls if c[0] in ("gio", "rm")))

# protected paths are never touched
PROT = os.path.join(TMP, "protected-paths")
write(PROT, "# NAS data\n%s\n" % DOCS)
U.PROTECTED_LIST = PROT
J.undo(J.latest_undoable().id)
r = J.undo(J.latest_undoable().id)
check("undo inside a protected path: refused", not r.ok and "protected" in r.message and
      os.path.exists(os.path.join(DOCS, "keep.txt")), r.message)
U.PROTECTED_LIST = os.path.join(TMP, "none")


# ------------------------------------------------------------------ undo: settings
fresh_journal()
o = run("set_volume", {"level": 70})
check("set_volume to 70", o.ok and W.volume == 70, o.message)
check("set_volume: undo label", latest().undo_label == "Volume back to 40%", latest().undo_label)
r = undo_latest()
check("undo set_volume", r.ok and W.volume == 40 and r.message == "Volume at 40%.", r.message)
run("set_volume", {"change": "+10"})
W.volume = 20                                   # changed by hand afterwards
r = undo_latest()
check("undo set_volume, changed since: refused", not r.ok and "changed again" in r.message and W.volume == 20,
      r.message)
run("set_volume", {"mute": True})
r = undo_latest()
check("undo mute", r.ok and not W.muted, r.message)
W.muted = True
run("set_volume", {"level": 60})                # unmutes too
r = undo_latest()
check("undo volume that had unmuted: muted again", r.ok and W.muted and W.volume == 20, r.message)
W.muted = False
n = len(J.recent(100))
o = run("set_volume", {})
check("asking the volume: no undo", o.ok and latest().undo_label is None)

run("set_brightness", {"level": 90})
r = undo_latest()
check("undo set_brightness", r.ok and W.brightness == 50, r.message)

write(os.path.join(CFG, "theme"), "dark\n")
run("set_theme", {"theme": "light"})
check("set_theme: undo label", latest().undo_label == "Back to the dark theme", latest().undo_label)
r = undo_latest()
check("undo set_theme", r.ok and open(os.path.join(CFG, "theme")).read().strip() == "dark", r.message)

run("night_light", {"on": True})
r = undo_latest()
check("undo night_light", r.ok and W.night is False, r.message)

run("wifi_off", {})
check("wifi_off: undo label", latest().undo_label == "Turn Wi-Fi back on", latest().undo_label)
r = undo_latest()
check("undo wifi_off", r.ok and W.wifi, r.message)
o = run("wifi_on", {})
check("wifi_on when already on: no undo", o.ok and latest().undo_label is None)

run("bluetooth_on", {})
r = undo_latest()
check("undo bluetooth_on", r.ok and W.bt is False, r.message)
run("bluetooth_on", {})
W.bt = False
r = undo_latest()
check("undo bluetooth_on, changed since: refused", not r.ok and "Bluetooth was changed again" in r.message,
      r.message)

# wallpaper: the earlier custom image survives zeta-wallpaper's single copy
pic_a = os.path.join(DOCS, "a.jpg")
pic_b = os.path.join(DOCS, "b.jpg")
write(pic_a, "AAAA")
write(pic_b, "BBBBBBBB")
fake_run(["zeta-wallpaper", "set", pic_a])
o = run("set_wallpaper", {"image": pic_b})
check("set_wallpaper", o.ok and open(wallpaper_json()["path"]).read() == "BBBBBBBB", o.message)
r = undo_latest()
check("undo set_wallpaper: the earlier image is back", r.ok and open(wallpaper_json()["path"]).read() == "AAAA",
      r.message)
fake_run(["zeta-wallpaper", "reset"])
run("set_wallpaper", {"image": pic_b})
r = undo_latest()
check("undo set_wallpaper: back to the default", r.ok and "path" not in wallpaper_json(), r.message)
check("wallpaper copies kept aside: a few at most",
      len(os.listdir(U.UNDO_DIR)) <= U.KEEP_WALLPAPERS if os.path.isdir(U.UNDO_DIR) else True)

# the Dock: the whole list comes back, in its order
state = U.before("dock_remove", {"app": "foot"})
W.dock = [W.dock[0]]
out = C.Outcome(True, "I removed Terminal from the dock.")
U.attach("dock_remove", {"app": "foot"}, out, state)
check("dock: undo data", out.data.get("undo", {}).get("op") == "dock")
r = U.revert(out.data["undo"])
check("undo dock_remove", r.ok and [d["cmd"] for d in W.dock] == ["thunar", "foot"], r.message)
state = U.before("dock_add", {"app": "x"})
W.dock = W.dock + [{"name": "X", "cmd": "x"}]
out = C.Outcome(True, "added")
U.attach("dock_add", {"app": "x"}, out, state)
W.dock = W.dock[:1]                               # the user changed the Dock again
r = U.revert(out.data["undo"])
check("undo dock_add, Dock changed since: refused", not r.ok and r.data.get("changed"), r.message)


# ------------------------------------------------------------------ undo: windows
fresh_journal()
o = run("minimize_window", {})
check("minimize_window (fake Hyprland)", o.ok, o.message)
check("minimize: undo label", latest().undo_label == "Bring back foot", latest().undo_label)
r = undo_latest()
check("undo minimize", r.ok and W.windows[0]["workspace"]["name"] == "1", r.message)
o = run("maximize_window", {})
check("maximize_window", o.ok and W.windows[0]["fullscreen"] == 1, o.message)
r = undo_latest()
check("undo maximize", r.ok and W.windows[0]["fullscreen"] == 0, r.message)
run("fullscreen_window", {})
W.windows[0]["fullscreen"] = 0                    # left full screen by itself
r = undo_latest()
check("undo fullscreen, changed since: refused", not r.ok and "changed again" in r.message, r.message)
run("minimize_window", {})
W.windows.clear()
r = undo_latest()
check("undo minimize, window closed: refused", not r.ok and "has been closed" in r.message, r.message)


# ------------------------------------------------------------------ irreversible actions
for name in ("empty_trash", "install_package", "remove_package", "shutdown_system", "restart_system",
             "logout", "download_file", "force_close_application", "close_application"):
    check("no undo for %s" % name, not U.undoable(name))
os.makedirs(os.path.join(TRASH, "files"), exist_ok=True)
write(os.path.join(TRASH, "files", "junk"), "j")
o = run("empty_trash", {})
check("empty_trash still asks for confirmation", not o.ok and os.path.exists(os.path.join(TRASH, "files", "junk")),
      o.message)
check("refused confirmation: the title says what", latest().title.startswith("Empty the Trash"), latest().title)
o = run("empty_trash", {}, YES)
check("empty_trash with consent: no undo", o.ok and latest().undo_label is None and "undo" not in o.data)


# ------------------------------------------------------------------ the W2-C form
fresh_journal()
write(os.path.join(CFG, "theme"), "dark\n")
J.record("text_size", {}, C.Outcome(True, "Text size: large.",
                                     {"undo": {"capability": "set_theme", "arguments": {"theme": "light"}}}))
check("capability-form undo: generic label", latest().undo_label == "Undo")
r = J.undo(latest().id)
check("capability-form undo runs it", r.ok and open(os.path.join(CFG, "theme")).read().strip() == "light", r.message)
J.record("x", {}, C.Outcome(True, "x", {"undo": {"capability": "no_such_thing", "arguments": {}}}))
check("capability-form undo: unknown capability", not J.undo(latest().id).ok)
write(os.path.join(TRASH, "files", "junk"), "j")
J.record("x", {}, C.Outcome(True, "x", {"undo": {"capability": "empty_trash", "arguments": {}}}))
r = J.undo(latest().id)
check("an inverse needing confirmation is refused", not r.ok and os.path.exists(os.path.join(TRASH, "files", "junk")),
      r.message)


# ------------------------------------------------------------------ voice and text
with open(os.path.join(HERE, "data", "journal.json"), encoding="utf-8") as f:
    PHRASES = json.load(f)                     # the sentences, in both languages
BARE = PHRASES["bare"]
fresh_journal()
for text in PHRASES["undo"]:
    check("understood as undo: %r" % text, understanding(text) == [("undo_last", {})], str(understanding(text)))
for text in PHRASES["today"]:
    check("understood as today's list: %r" % text, understanding(text) == [("actions_today", {})],
          str(understanding(text)))
for text in PHRASES["not_undo"]:
    got = understanding(text)
    check("not an undo: %r" % text, not got or got[0][0] not in ("undo_last", "actions_today"), str(got))
check("undo and another command: two actions",
      [a for a, _ in understanding(PHRASES["compound"]) or []][:1] == ["undo_last"])

r = say(BARE)
check("nothing to undo", r == "There's nothing I can undo from the last 10 minutes.", r)
run("create_file", {"name": "one.txt", "location": DOCS})
run("create_file", {"name": "two.txt", "location": DOCS})
r = say(BARE)
check("undo: the newest one", r == "I moved two.txt to the trash (it can be restored)." and
      os.path.exists(os.path.join(DOCS, "one.txt")), r)
r = say("undo")
check("undo again: the one before", r == "I moved one.txt to the trash (it can be restored).", r)
check("undo commands are not entries of their own", all(e.capability != "undo_last" for e in J.recent(100)))

# multi-step: each step is its own entry with its own Undo
r = agent.run_all([("create_file", {"name": "s1.txt", "location": DOCS}),
                   ("create_file", {"name": "s2.txt", "location": DOCS})], YES)
steps = [e for e in J.recent(2)]
check("multi-step: two entries, each undoable", len(steps) == 2 and all(e.undo_label for e in steps))
r = J.undo(steps[1].id)                         # the first step only
check("multi-step: undo one step", r.ok and not os.path.exists(os.path.join(DOCS, "s1.txt")) and
      os.path.exists(os.path.join(DOCS, "s2.txt")), r.message)

# older than 10 minutes: not reached by «undo»
run("create_file", {"name": "old.txt", "location": DOCS})
lines = [json.loads(x) for x in open(J.PATH)]
for x in lines:
    if "time" in x:
        x["time"] -= 3600
with open(J.PATH, "w") as f:
    f.write("".join(json.dumps(x) + "\n" for x in lines))
r = say(BARE)
check("undo: only the last 10 minutes", r.startswith("There's nothing") and
      os.path.exists(os.path.join(DOCS, "old.txt")), r)
check("the list still offers the Undo button", J.recent(1)[0].undo_label is not None)

# the bare Italian word while ZETA waits for the town of the weather means «never mind»
from intelligence.sources import places  # noqa: E402
places.ask_city("today", "")
got = understanding(BARE)
check("bare word with a question open: not an undo", not got or got[0][0] != "undo_last", str(got))
check("undo that with a question open: still an undo", understanding("undo that") == [("undo_last", {})])
places.answered()

# «what did you do today?»
fresh_journal()
run("create_file", {"name": "today.txt", "location": DOCS})
run("set_volume", {"level": 55})
J.undo(J.latest_undoable().id)
r = say(PHRASES["today_question"])
check("today's list", r.startswith("Today I did 3 things:") and "today.txt" in r and "(undone)" in r, r)
fresh_journal()
check("today's list, empty", say("what did you do today") == "I haven't done anything on the computer today.")

# zeta --actions
import io  # noqa: E402
import contextlib  # noqa: E402
run("create_file", {"name": "cli.txt", "location": DOCS})
buf = io.StringIO()
with contextlib.redirect_stdout(buf):
    rc = J.cli()
out = buf.getvalue()
check("zeta --actions", rc == 0 and "cli.txt" in out and "can be undone: Move cli.txt to the Trash" in out, out)
fresh_journal()
buf = io.StringIO()
with contextlib.redirect_stdout(buf):
    J.cli()
check("zeta --actions, empty", "hasn't done anything" in buf.getvalue(), buf.getvalue())

# the ZETA screen's fallback contract: the API names exist
check("API: recent/undo/Entry", callable(J.recent) and callable(J.undo) and
      {"id", "time", "title", "ok", "undo_label"} <= set(J.Entry.__dataclass_fields__))

shutil.rmtree(TMP, ignore_errors=True)
print("test_journal: %d passed, %d failed" % (passed, failed))
if failed:
    sys.exit(1)
print("OK")
