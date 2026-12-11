#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for «pick up where you left off» and scenes
(usr/lib/zeta/intelligence/resume.py, agent/cap_resume.py, the hooks in
agent/understanding.py and system/power.py).

Nothing of the user's is touched: HOME is a temporary folder; Hyprland's
client list, the installed apps, the .desktop files and every launch are
fakes kept in memory. What needs a real desktop (windows really opening and
moving to their workspace, the timer of zeta-session, log out) is in the task
report (.cache/v50/reports/resume.md).

    python3 tools/tests/test_resume.py
"""
import atexit
import json
import os
import shutil
import stat
import sys
import tempfile
import time
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
CHROOT = os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot")
sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))
os.environ.setdefault("ZETA_I18N_DATA", os.path.join(CHROOT, "usr", "share", "zeta", "i18n-data"))
# Not under /tmp: ZETA never remembers paths in /tmp, /var/tmp or /dev/shm
# (temporary folders), so a home there would hide every folder of the test.
# Linux puts tempfile's folders in /tmp; the test folder is used instead.
_BASE = (None if not os.path.realpath(tempfile.gettempdir()).startswith(("/tmp", "/var/tmp", "/dev/shm"))
       else os.path.dirname(os.path.abspath(__file__)))
TMP = os.path.realpath(tempfile.mkdtemp(prefix="zeta-resume-test-", dir=_BASE))
atexit.register(shutil.rmtree, TMP, True)
os.environ["HOME"] = TMP                       # nothing of the user's is read or written
os.environ["XDG_DATA_HOME"] = os.path.join(TMP, ".local", "share")
os.environ.pop("XDG_CONFIG_HOME", None)
for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES"):
    os.environ.pop(name, None)
os.environ["LANG"] = "C"                       # the answers below are checked in English

from intelligence import resume as R  # noqa: E402
from intelligence.agent import agent, cap_resume as CR, cap_undo as U, capabilities as C  # noqa: E402
from intelligence.agent import journal as J  # noqa: E402
from intelligence.agent.capabilities import Outcome  # noqa: E402
from intelligence.agent.understanding import understanding  # noqa: E402

DATA = json.load(open(os.path.join(HERE, "data", "resume.json"), encoding="utf-8"))
IT = DATA["run"]                               # the Italian values of the scene run
passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
    else:
        failed += 1
        print("FAIL", name, detail)


# ------------------------------------------------------------------ the fake world
class App:
    def __init__(self, aid, name):
        self.id, self.name = aid, name

    def __repr__(self):
        return "App(%s)" % self.id


APPS = {
    "firefox": App("firefox-esr", "Firefox"),
    "org.gnome.texteditor": App("org.gnome.TextEditor", "Text Editor"),
    "foot": App("foot", "Terminal"),
    "org.keepassxc.keepassxc": App("org.keepassxc.KeePassXC", "KeePassXC"),
    "thunar": App("thunar", "Files"),
    "mpv": App("mpv", "mpv Media Player"),
    "org.zetarays.core": App("zeta-core", "ZETA"),
    "blender": App("blender", "Blender"),
    "libreoffice": App("libreoffice-writer", "LibreOffice Writer"),
}
INFO = {
    "firefox-esr": {"Exec": "/usr/lib/firefox-esr/firefox-esr %u", "Categories": "Network;WebBrowser;",
                    "Name": "Firefox"},
    "org.gnome.TextEditor": {"Exec": "gnome-text-editor %U", "Categories": "GNOME;GTK;Utility;TextEditor;"},
    "foot": {"Exec": "foot", "Categories": "System;TerminalEmulator;"},
    "org.keepassxc.KeePassXC": {"Exec": "keepassxc %f", "Categories": "Utility;Security;Qt;"},
    "thunar": {"Exec": "thunar %F", "Categories": "System;Core;GTK;FileTools;FileManager;"},
    "mpv": {"Exec": "mpv --player-operation-mode=pseudo-gui -- %U", "Categories": "AudioVideo;"},
    "libreoffice-writer": {"Exec": "libreoffice --writer", "Categories": "Office;"},
    # blender: not installed any more (no .desktop file)
}
ROLES = {"browser": APPS["firefox"], "editor": APPS["org.gnome.texteditor"], "mail": App("thunderbird", "Thunderbird"),
         "firefox": APPS["firefox"], "libreoffice": APPS["libreoffice"], "mpv": APPS["mpv"]}


class World:
    def __init__(self):
        self.clients, self.launched, self.moves = [], [], []
        self.after_launch = []           # windows that appear once something is launched


W = World()


def fake_app_of(w):
    return APPS.get(str(w.get("class") or "").lower())


def fake_clients():
    return list(W.clients)


def fake_launch(argv):
    W.launched.append(list(argv))
    if W.after_launch:
        W.clients.extend(W.after_launch)
        W.after_launch = []


def fake_dispatch(lua):
    W.moves.append(lua)
    return True


def fake_find_app(text, roles=True):
    return ROLES.get(R._norm(text))


SIG = "abc123_1765180000_42"
R.CLIENTS = fake_clients
R.APP_OF = fake_app_of
R.FIND_APP = fake_find_app
R.DESKTOP_INFO = lambda aid: dict(INFO.get(aid, {}), _path="/usr/share/applications/%s.desktop" % aid) \
    if aid in INFO else {}
R.DESKTOP_ACTIVE = lambda: True
R.SIGNATURE = lambda: SIG
R.DISPATCH = fake_dispatch
R.LAUNCH = fake_launch
R.WHICH = lambda prog: "/usr/bin/" + os.path.basename(prog)
R.SLEEP = lambda s: None
R._owned_by_user = lambda pid: int(pid) != 999          # pid 999: an app started as administrator

DOCS = os.path.join(TMP, "Documents")
os.makedirs(DOCS)
os.makedirs(os.path.join(TMP, ".config", "secret"))
for name in ("notes.txt", "report.odt", "Passwords.kdbx", "old.txt"):
    open(os.path.join(DOCS, name), "w").write("x")
open(os.path.join(TMP, ".config", "secret", "token.txt"), "w").write("x")
os.makedirs(os.path.join(TMP, ".config"), exist_ok=True)
open(os.path.join(TMP, ".config", "user-dirs.dirs"), "w").write('XDG_DOCUMENTS_DIR="$HOME/Documents"\n')

START = 1765180000.0


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.123456Z")


def bookmark(path, t, private=False, app="Text Editor"):
    return ('<bookmark href="file://%s" added="%s" modified="%s" visited="%s"><info><metadata owner="http://freedesktop.org">'
            '<mime:mime-type type="text/plain"/><bookmark:applications><bookmark:application name="%s" exec="x %%u" '
            'modified="%s" count="1"/></bookmark:applications>%s</metadata></info></bookmark>'
            % (path.replace(" ", "%20"), iso(t), iso(t), iso(t), app, iso(t), "<bookmark:private/>" if private else ""))


os.makedirs(os.environ["XDG_DATA_HOME"], exist_ok=True)
with open(R.XBEL, "w") as f:
    f.write('<?xml version="1.0" encoding="UTF-8"?>\n<xbel version="1.0" '
            'xmlns:bookmark="http://www.freedesktop.org/standards/desktop-bookmarks" '
            'xmlns:mime="http://www.freedesktop.org/standards/shared-mime-info">\n')
    f.write(bookmark(os.path.join(DOCS, "notes.txt"), START + 100) + "\n")
    f.write(bookmark(os.path.join(DOCS, "report.odt"), START + 200, app="LibreOffice") + "\n")
    f.write(bookmark(os.path.join(DOCS, "Passwords.kdbx"), START + 300, app="KeePassXC") + "\n")
    f.write(bookmark(os.path.join(DOCS, "old.txt"), START - 5000) + "\n")
    f.write(bookmark(os.path.join(TMP, ".config", "secret", "token.txt"), START + 50) + "\n")
    f.write(bookmark(os.path.join(DOCS, "notes.txt").replace("notes", "gone"), START + 60) + "\n")
    f.write(bookmark(os.path.join(DOCS, "report.odt").replace("report", "private"), START + 70, private=True) + "\n")
    f.write("</xbel>\n")
open(os.path.join(DOCS, "private.odt"), "w").write("x")

os.makedirs(os.path.dirname(R.MINIMIZED), exist_ok=True)
with open(R.MINIMIZED, "w") as f:
    json.dump({"0xm1": {"workspace": "3", "title": "x", "class": "mpv"}}, f)


def client(addr, cls, title, ws, focus=5, pid=100, **kw):
    d = {"address": addr, "class": cls, "initialClass": cls, "title": title, "initialTitle": title,
         "workspace": {"id": int(ws) if str(ws).isdigit() else -98, "name": str(ws)},
         "focusHistoryID": focus, "pid": pid, "mapped": True}
    d.update(kw)
    return d


DESKTOP = [
    client("0x1", "firefox", "Wikipedia, the free encyclopedia — Mozilla Firefox", 1, focus=0),
    client("0x2", "firefox", "Bank account login — Mozilla Firefox Private Browsing", 2, focus=1),
    client("0x3", "firefox", "Mail — Mozilla Firefox", 2, focus=6),
    client("0x4", "foot", "ssh root@server: rm -rf /tmp/x", 1, focus=2),
    client("0x5", "org.keepassxc.KeePassXC", "Passwords.kdbx - KeePassXC", 2, focus=3),
    client("0x6", "thunar", "Documents - Thunar", 1, focus=4),
    client("0x7", "org.gnome.TextEditor", "notes.txt (~/Documents) - Text Editor", 2, focus=7),
    client("0xm1", "mpv", "holiday.mkv - mpv", "special:zetamin", focus=8),
    client("0x9", "org.zetarays.Core", "ZETA", 1, focus=9),
    client("0xa", "blender", "Untitled - Blender", 3, focus=10),
    client("0xb", "libreoffice", "Root window", 1, focus=11, pid=999),
    client("0xc", "libreoffice", "hidden", 1, focus=12, mapped=False),
]

# ------------------------------------------------------------------ 1. the snapshot and its privacy rules
apps = R.snapshot(DESKTOP, since=START, minimized=R._minimized_state())
ids = [a["id"] for a in apps]
check("snapshot: apps, most recent first", ids == ["firefox-esr", "foot", "org.keepassxc.KeePassXC", "thunar",
                                                  "org.gnome.TextEditor", "mpv", "blender"], ids)
by = {a["id"]: a for a in apps}
ff = by["firefox-esr"]
check("firefox on the workspace of its latest window", ff["workspace"] == "1", ff)
check("private window left out entirely", not any("Bank" in t or "Private" in t for t in ff["titles"]), ff["titles"])
check("normal firefox titles kept", ff["titles"] == ["Wikipedia, the free encyclopedia — Mozilla Firefox",
                                                     "Mail — Mozilla Firefox"], ff["titles"])
check("terminal: no title", by["foot"]["titles"] == [] and by["foot"]["kind"] == "terminal", by["foot"])
kp = by["org.keepassxc.KeePassXC"]
check("password manager: no title, no document", kp["titles"] == [] and kp["documents"] == [] and kp["kind"] == "password", kp)
check("file manager folder from the title", by["thunar"]["folders"] == [DOCS], by["thunar"])
te = by["org.gnome.TextEditor"]
check("document open in the editor (xbel + title)", te["documents"] == [os.path.join(DOCS, "notes.txt")], te)
check("minimized window back on its workspace", by["mpv"]["workspace"] == "3", by["mpv"])
check("ZETA itself not saved", "zeta-core" not in ids)
check("administrator window and unmapped window not saved", "libreoffice-writer" not in ids)
recent = [d["path"] for d in R.recent_files(START)]
check("recent files: used in this session only", os.path.join(DOCS, "old.txt") not in recent, recent)
check("recent files: no hidden folder, no key file, no private entry, no missing file",
      recent == [os.path.join(DOCS, "report.odt"), os.path.join(DOCS, "notes.txt")], recent)
check("folder_from_title: unknown name", R.folder_from_title("Nowhere - Thunar") is None)
check("folder_from_title: home", R.folder_from_title(os.path.basename(TMP) + " - Thunar") == TMP)
check("folder_from_title: absolute path", R.folder_from_title(DOCS + " - Thunar") == DOCS)
check("folder_from_title: hidden folder refused", R.folder_from_title(os.path.join(TMP, ".config") + " - Thunar") is None)
check("private titles in Italian too", R.is_private_window({"title": IT["private_title"]}))
check("private class", R.is_private_window({"class": "firefox-private", "title": "x"}))
check("kind by keywords", R.kind_of("seahorse-like", "x", {"Keywords": "keyring;password;"}) == "password")
check("session start from the signature", R.session_start(SIG) == START)

# ------------------------------------------------------------------ 2. save, the file, the records
W.clients = list(DESKTOP)
now = START + 3600
rec = R.save("logout", now=now)
check("save returns the record", rec is not None and rec["reason"] == "logout" and len(rec["apps"]) == 7, rec)
mode = stat.S_IMODE(os.stat(R.SESSIONS).st_mode)
check("sessions.json is private (0600)", mode == 0o600, oct(mode))
raw = open(R.SESSIONS, encoding="utf-8").read()
for secret in ("Bank", "ssh root", "rm -rf", "Passwords.kdbx", "token.txt", "Private Browsing", "Root window"):
    check("never stored: %s" % secret, secret not in raw)
before = os.stat(R.SESSIONS).st_mtime_ns
time.sleep(0.01)
R.save("timer", now=now + 600)
check("timer save with nothing changed writes nothing", os.stat(R.SESSIONS).st_mtime_ns == before)
W.clients = DESKTOP[:1]
R.save("timer", now=now + 1200)
check("timer save with a change writes it", len(R.load_records()[-1]["apps"]) == 1)
W.clients = list(DESKTOP)
R.save("logout", now=now + 1300)
# a new session the next day: its own record; an empty desktop at its start is not written
SIG = "abc123_1765270000_7"
R.SIGNATURE = lambda: SIG
W.clients = []
check("empty desktop at the start of a session: nothing written", R.save("timer", now=now + 86400) is None)
check("one record so far", len(R.load_records()) == 1)
prev = R.previous()
check("previous(): the record of the earlier session", prev is not None and prev["session"] != SIG and len(prev["apps"]) == 7)
yday = R.of_day(-1, now=now + 86400)
check("of_day(-1): yesterday's record", yday is not None and yday["key"] == prev["key"])
check("of_day(-2): none", R.of_day(-2, now=now + 86400) is None)
# the cap on records
saved_path = R.SESSIONS
for i in range(R.MAX_RECORDS + 5):
    SIG = "x_%d_%d" % (1765300000 + i, i)
    W.clients = DESKTOP[:1]
    R.save("logout", now=now + 200000 + i * 10)
check("at most MAX_RECORDS records", len(R.load_records()) == R.MAX_RECORDS, len(R.load_records()))
open(saved_path, "w").write("{broken")
check("a damaged file counts as empty", R.load_records() == [])
# back to the two sessions of the scenario
os.remove(saved_path)
SIG = "abc123_1765180000_42"
W.clients = list(DESKTOP)
R.save("logout", now=now)
SIG = "abc123_1765270000_7"

# ------------------------------------------------------------------ 3. telling
text = R.describe(R.previous(), now=now)
check("describe: the apps", "Firefox" in text and "Text Editor" in text and "Files" in text, text)
check("describe: documents and folders", "notes.txt" in text and "Documents" in text, text)
check("describe: workspace", "(workspace 1)" in text, text)
check("describe: no terminal or password title", "ssh" not in text and "kdbx" not in text, text)
check("describe: yesterday", R.describe(R.of_day(-1, now=now + 86400), now=now + 86400).startswith("Yesterday at"))
check("describe: nothing for yesterday", R.describe(None, yesterday=True) == "I didn't note anything for yesterday.")
W.clients = [client("0x50", "firefox", "x", 1)]
s = R.summary()
check("summary: the apps not open now", s is not None and s.startswith("Last time you had Terminal, KeePassXC, Files")
      and "Firefox" not in s and "With 1 document." in s, s)

# ------------------------------------------------------------------ 4. reopening
argvs, handed = R.expand_exec("thunar %F", ["/a b", "/c"])
check("expand_exec %F", argvs == [["thunar", "/a b", "/c"]] and handed, argvs)
argvs, handed = R.expand_exec("keepassxc %f", ["/a", "/b"])
check("expand_exec %f: one launch per file", argvs == [["keepassxc", "/a"], ["keepassxc", "/b"]] and handed, argvs)
argvs, handed = R.expand_exec("libreoffice --writer", ["/a"])
check("expand_exec without a field code: alone, files not handed", argvs == [["libreoffice", "--writer"]] and not handed)
argvs, handed = R.expand_exec("flatpak run org.x.Y @@u %U @@", ["/a"])
check("expand_exec flatpak markers", argvs == [["flatpak", "run", "org.x.Y", "@@u", "/a", "@@"]], argvs)
argvs, handed = R.expand_exec("app --name=%c --file=%f %i %%", ["/a"], name="App", icon="app")
check("expand_exec inline codes", argvs == [["app", "--name=App", "--file=/a", "--icon", "app", "%"]], argvs)
check("expand_exec broken quoting", R.expand_exec("app 'unclosed", []) == ([], False))

W.clients = [client("0x50", "firefox", "already here", 1)]
W.launched, W.moves = [], []
W.after_launch = [client("0x60", "org.gnome.TextEditor", "notes.txt - Text Editor", 1),
                  client("0x61", "thunar", "Documents - Thunar", 1),
                  client("0x62", "mpv", "mpv", 3)]
result = R.restore(R.previous(), wait=0.5)
names = [o["name"] for o in result["opened"]]
check("restore: firefox already open", result["already"] == ["Firefox"], result)
check("restore: blender not installed", result["failed"] == ["Blender"], result)
check("restore: opened the rest", names == ["Terminal", "KeePassXC", "Files", "Text Editor", "mpv Media Player"], names)
check("restore: the editor gets its document",
      ["gnome-text-editor", os.path.join(DOCS, "notes.txt")] in W.launched, W.launched)
check("restore: Files gets its folder", ["thunar", DOCS] in W.launched, W.launched)
check("restore: KeePassXC without any file", ["keepassxc"] in W.launched, W.launched)
check("restore: the editor's window moved to workspace 2",
      any('workspace = "2"' in m and "0x60" in m for m in W.moves), W.moves)
check("restore: a window already on its workspace is not moved", not any("0x62" in m for m in W.moves), W.moves)
ok, said = R.tell_restore(result)
check("tell_restore", ok and said.startswith("I reopened Terminal, KeePassXC, Files (1 folder), Text Editor (1 document) and mpv")
      and "Already open: Firefox." in said and "I couldn't reopen Blender" in said, said)
W.clients = [client("0x%x" % i, c, t, 1) for i, (c, t) in enumerate(
    [("firefox", "t"), ("foot", "t"), ("org.keepassxc.KeePassXC", "t"), ("thunar", "Documents - Thunar"),
     ("org.gnome.TextEditor", "notes.txt - Text Editor"), ("mpv", "t")])]
ok, said = R.tell_restore(R.restore(R.previous(), wait=0))
check("everything still open but the missing app", not ok and said.startswith("Already open: Firefox, Terminal")
      and "Blender" in said, said)
W.clients[4] = client("0x4", "org.gnome.TextEditor", "other.txt - Text Editor", 1)
W.launched = []
ok, said = R.tell_restore(R.restore(R.previous(), wait=0))
check("an open app gets back the document none of its windows shows",
      W.launched == [["gnome-text-editor", os.path.join(DOCS, "notes.txt")]]
      and said.startswith("I reopened Text Editor (1 document)."), (W.launched, said))
ok, said = R.tell_restore({"record": None})
check("no record yet", not ok and said.startswith("I don't have a saved session yet"), said)
ok, said = R.tell_restore({"record": {"apps": []}})
check("nothing was open", ok and "nothing to reopen" in said, said)

# ------------------------------------------------------------------ 5. understanding (Italian and English)
for sentence, cap, args in DATA["understand"]:
    got = understanding(sentence)
    check("understand %r" % sentence, got == [(cap, args)], got)
for sentence in DATA["not_mine"]:
    got = CR.understand(sentence)
    check("not mine %r" % sentence, got is None, got)

# ------------------------------------------------------------------ 6. scene lists
for text, want_apps, want_steps, want_unknown in DATA["items"]:
    got = R.parse_items(text)
    check("items %r" % text, got["apps"] == want_apps and [s["capability"] for s in got["steps"]] == want_steps
          and got["unknown"] == want_unknown, got)
got = R.parse_items("luce notturna")
check("a switch in a list means on", got["steps"][0]["arguments"] == {"on": True}, got)
got = R.parse_items("il browser, luce notturna e volume al 30")
check("volume level kept", got["steps"][1]["arguments"] == {"level": 30}, got)
check("scene names: articles and quotes", R.scene_key(IT["article_name"]) == IT["work"])

# ------------------------------------------------------------------ 7. scenes: store, ready ones, run, journal, undo
names = sorted(s["name"] for s in R.scenes())
check("three ready scenes (English names in English)", names == ["movie", "study", "work"], names)
check("a ready scene answers to its Italian name", R.find_scene(IT["work"])["ready"] == "work")
check("ready scene calls", R.scene_calls(R.find_scene("film")) == [
    ("do_not_disturb", {"on": True}), ("set_theme", {"theme": "dark"}), ("set_volume", {"level": 70})])
check("apps come after the settings", R.scene_calls(R.find_scene("work"))[-2:] == [
    ("open_application", {"app": "browser"}), ("open_application", {"app": "mail"})])

CALLS = []
STATE = {"dnd": False, "volume": 40}


def fake_cap(name):
    def run(args):
        CALLS.append((name, dict(args)))
        if name == "do_not_disturb":
            old = STATE["dnd"]
            STATE["dnd"] = bool(args.get("on"))
            return Outcome(True, "Do Not Disturb is on." if STATE["dnd"] else "Do Not Disturb is off.",
                           {"undo": {"capability": "do_not_disturb", "arguments": {"on": old}}})
        if name == "set_volume":
            old = STATE["volume"]
            if "level" in args:
                STATE["volume"] = int(args["level"])
            return Outcome(True, "Volume %d%%." % STATE["volume"],
                           {"undo": {"capability": "set_volume", "arguments": {"level": old}}})
        return Outcome(True, "%s is open." % args.get("app", name))
    return run


for name in ("do_not_disturb", "set_volume", "set_theme", "open_application", "night_light"):
    C.REGISTRY[name].execute = fake_cap(name)
U.before = lambda name, args: None                    # no real state is read for undo here
os.makedirs(os.path.dirname(J.PATH), exist_ok=True)

es = agent.execute("create_scene", {"name": IT["work"], "items": IT["work_items"]})
check("create_scene over the ready one", es.ok and es.message.startswith("I replaced the scene " + IT["work"]), es.message)
store = json.load(open(R.SCENES, encoding="utf-8"))
check("scenes.json written", store["scenes"][0]["apps"] == ["firefox", "libreoffice"]
      and store["scenes"][0]["steps"][0]["capability"] == "do_not_disturb", store)
check("scenes.json private", stat.S_IMODE(os.stat(R.SCENES).st_mode) == 0o600)
check("the user's scene hides the ready one", sorted(s["name"] for s in R.scenes()) == sorted([IT["work"], "movie", "study"]))
CALLS.clear()
es = agent.execute("activate_scene", {"name": IT["work_said"]})
check("activate_scene: the right calls, in order", CALLS == [
    ("do_not_disturb", {"on": True}), ("open_application", {"app": "firefox"}),
    ("open_application", {"app": "libreoffice"})], CALLS)
check("activate_scene: answer", es.ok and es.message.startswith("Scene %s: 3 of 3 steps done." % IT["work"]), es.message)
entries = J.recent(10)
caps = [e.capability for e in entries]
check("journal: each step is its own entry", caps[:4] == ["activate_scene", "open_application", "open_application",
                                                         "do_not_disturb"], caps)
dnd = entries[3]
check("journal: the setting step has its Undo", dnd.undo_label is not None, dnd)
check("journal: the scene entry itself has no Undo", entries[0].undo_label is None)
out = J.undo(dnd.id)
check("undo of a scene step", out.ok and STATE["dnd"] is False and CALLS[-1] == ("do_not_disturb", {"on": False}),
      (out, CALLS[-1]))

# undo of the scene creation: the ready scene comes back
create_entry = next(e for e in J.recent(20) if e.capability == "create_scene")
out = J.undo(create_entry.id)
check("undo create_scene: the ready scene is back", out.ok and R.find_scene(IT["work"]).get("ready") == "work",
      (out, R.find_scene(IT["work"])))
# a new scene, then delete it, then undo the delete
NEW = IT["new_name"].lower()
es = agent.execute("create_scene", {"name": IT["new_name"], "items": IT["new_items"]})
check("create a new scene", es.ok and es.message.startswith("I created the scene %s: %s, mpv Media Player"
                                                            % (NEW, IT["new_said"])), es.message)
es = agent.execute("delete_scene", {"name": NEW})
check("delete_scene", es.ok and R.find_scene(NEW) is None, es.message)
del_entry = J.recent(1)[0]
out = J.undo(del_entry.id)
check("undo delete_scene", out.ok and R.find_scene(NEW) is not None, out)
# deleting a ready scene hides it for good; undo brings it back
es = agent.execute("delete_scene", {"name": "film"})
check("delete a ready scene", es.ok and R.find_scene("movie") is None and "movie" in
      json.load(open(R.SCENES))["removed_ready"])
out = J.undo(J.recent(1)[0].id)
check("undo: the ready scene is back", out.ok and R.find_scene("film") is not None, out)
# undo refused when the scene changed again
agent.execute("create_scene", {"name": "gioco", "items": "mpv"})
first = J.recent(1)[0]
agent.execute("create_scene", {"name": "gioco", "items": "firefox"})
out = J.undo(first.id)
check("undo refused when the scene changed again", not out.ok and R.find_scene("gioco")["apps"] == ["firefox"], out)
es = agent.execute("activate_scene", {"name": IT["unknown"]})
check("unknown scene", not es.ok and "Your scenes:" in es.message, es.message)
es = agent.execute("create_scene", {"name": IT["empty"], "items": "xyzzy, plugh"})
check("a list with nothing recognized", not es.ok and R.find_scene(IT["empty"]) is None, es.message)
es = agent.execute("list_scenes", {})
check("list_scenes", es.ok and "• work: Do Not Disturb, Firefox, Thunderbird" in es.message
      and "• gioco: Firefox" in es.message, es.message)
check("list_scenes not in the journal (read only)", J.recent(1)[0].capability != "list_scenes")

# ------------------------------------------------------------------ 8. the hooks before the session ends
SAVES = []
real_save = R.save
R.save = lambda reason="timer", now=None: SAVES.append(reason)
for cap in ("logout", "restart_system", "shutdown_system"):
    check("%s notes the open apps first" % cap, getattr(C.REGISTRY[cap].execute, "_notes_session", False))
import intelligence.agent.capabilities as CAPS  # noqa: E402
real_power_action = CAPS._power_action
CAPS._power_action = lambda op, msg: Outcome(True, msg)
es = C.REGISTRY["shutdown_system"].execute({})
check("shutdown: saved before", SAVES == ["shutdown"] and es.ok, SAVES)
CAPS._power_action = real_power_action
R.save = real_save

from system import power  # noqa: E402
ORDER = []
power.run = lambda cmd, timeout=6, check=False: ORDER.append(("run", list(cmd))) or ""
power.spawn = lambda cmd: ORDER.append(("spawn", list(cmd))) or True
power.logout()
power.poweroff()
power.reboot()
check("power.py: the note comes before the action", ORDER == [
    ("run", ["/usr/libexec/zeta-resume", "save", "logout"]), ("spawn", ["hyprctl", "dispatch", "hl.dsp.exit()"]),
    ("run", ["/usr/libexec/zeta-resume", "save", "shutdown"]), ("spawn", ["systemctl", "poweroff"]),
    ("run", ["/usr/libexec/zeta-resume", "save", "restart"]), ("spawn", ["systemctl", "reboot"])], ORDER)
ORDER.clear()
power.lock = lambda: ORDER.append(("lock",))
power.can_suspend = lambda: True
power.suspend()
check("power.py: suspend locks, notes, then sleeps", [o[0] for o in ORDER] == ["lock", "run", "spawn"]
      and ORDER[1][1][-1] == "suspend", ORDER)

# a closed lid, an idle suspend or "systemctl suspend" do not go through
# power.py: hypridle's before_sleep_cmd notes the open apps (after the lock)
import importlib.machinery  # noqa: E402
import importlib.util  # noqa: E402
NOTE = "/usr/libexec/zeta-resume save suspend"
skel_idle = open(os.path.join(CHROOT, "etc", "skel", ".config", "hypr", "hypridle.conf")).read()
check("skel hypridle: sleep notes the open apps after the lock",
      "before_sleep_cmd = /usr/libexec/zeta-screentime-mark sleep; loginctl lock-session; " + NOTE in skel_idle)
_loader = importlib.machinery.SourceFileLoader("zeta_appearance_resume_test",
                                               os.path.join(CHROOT, "usr", "local", "bin", "zeta-appearance"))
APP = importlib.util.module_from_spec(importlib.util.spec_from_loader(_loader.name, _loader))
_loader.exec_module(APP)
APP.HYPRCFG = os.path.join(TMP, "hyprcfg")
APP.CFG = os.path.join(TMP, "cfg-none")
APP.in_session = lambda: False
APP.apply_idle()
gen_idle = open(os.path.join(APP.HYPRCFG, "hypridle.conf")).read()
check("generated hypridle: sleep notes the open apps after the lock",
      "before_sleep_cmd = /usr/libexec/zeta-screentime-mark sleep; loginctl lock-session; " + NOTE in gen_idle,
      gen_idle)
check("the sleep note is one command with a fixed path, no user input",
      NOTE.split()[0] == "/usr/libexec/zeta-resume" and os.path.isfile(os.path.join(CHROOT, NOTE.split()[0][1:])))
check("cli save suspend is a known reason", "suspend" in open(os.path.join(
    CHROOT, "usr", "libexec", "zeta-resume")).read())

# guest mode: nothing noted, the owner's sessions stay closed
os.environ["XDG_RUNTIME_DIR"] = os.path.join(TMP, "run")
os.makedirs(os.path.join(TMP, "run", "zeta"))
open(os.path.join(TMP, "run", "zeta", "guest"), "w").close()
check("guest mode: save notes nothing", R.save("logout") is None)
check("guest mode: a sleep notes nothing either", R.save("suspend") is None)
es = agent.execute("last_session", {})
check("guest mode: last_session refused", not es.ok and "guest mode" in es.message, es.message)
es = agent.execute("resume_session", {})
check("guest mode: resume_session refused", not es.ok and "guest mode" in es.message, es.message)
os.remove(os.path.join(TMP, "run", "zeta", "guest"))
es = agent.execute("last_session", {"day": "yesterday"})
check("last_session yesterday", es.ok and es.message.startswith(("Yesterday at", "I didn't note")), es.message)

# the command line
R.DESKTOP_ACTIVE = lambda: False
check("cli save without a desktop: nothing, exit 0", R.cli(["save", "timer"]) == 0)
check("cli unknown command", R.cli(["frobnicate"]) == 2)

print("test_resume: %d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
