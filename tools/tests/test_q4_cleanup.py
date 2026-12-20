#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for the 6.0 cleanup Q4-A (system/*.py and ui/*.py, no visible change):

  - lighter start: the Desktop no longer loads urllib.request (http.client,
    ssl, email) at login, the menu and search no longer load hashlib and
    tempfile; the download of a dropped address still works (local server);
  - the JSON files of 20 modules go through system.load_json / save_json:
    missing, broken and wrong-type files give the defaults, the files written
    have the same text and permissions as before;
  - system.run instead of hand-made subprocess calls (night light, on-screen
    keyboard, update reminder, desktop database, package queries, firewall
    and privacy pages): same results with fake tools;
  - the menus and the clipboard ask Hyprland through its socket
    (hypr_ipc.query_json), no hyprctl process;
  - one copy of the shared helpers: page_tools.toast / appearance_value /
    bar_progress, the /sys readers of gpu.py.

No GTK, no Hyprland: gi is a stub, Hyprland and the tools are fakes.

    python3 tools/tests/test_q4_cleanup.py
"""
import ast
import http.server
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
CHROOT = os.path.normpath(os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot"))
ZETA = os.path.join(CHROOT, "usr", "lib", "zeta")
sys.path.insert(0, ZETA)
os.environ.setdefault("ZETA_I18N_DATA", os.path.join(CHROOT, "usr", "share", "zeta", "i18n-data"))
for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES"):
    os.environ.pop(name, None)
os.environ["LANG"] = "C"
TMP = tempfile.mkdtemp(prefix="zeta-q4-")
HOME = os.path.join(TMP, "home")
os.makedirs(HOME)
os.environ["HOME"] = HOME
os.environ["XDG_RUNTIME_DIR"] = os.path.join(TMP, "run")
os.makedirs(os.environ["XDG_RUNTIME_DIR"])
os.environ.pop("HYPRLAND_INSTANCE_SIGNATURE", None)
os.umask(0o022)

passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
        print("OK  ", name)
    else:
        failed += 1
        print("FAIL", name, detail)


# gi stub: applications.py and software_update.py use GLib/Gio only in
# functions not called here
GI_STUB = '''
import sys, types
from unittest import mock
gi = types.ModuleType("gi"); gi.require_version = lambda *a: None
repo = types.ModuleType("gi.repository"); repo.Gio = mock.MagicMock(); repo.GLib = mock.MagicMock()
sys.modules.setdefault("gi", gi); sys.modules.setdefault("gi.repository", repo)
'''
exec(GI_STUB)


def fresh_modules(code):
    """sys.modules of a fresh interpreter after running code (a set of names)."""
    prog = ("import sys; sys.path.insert(0, %r)\n%s\n%s\nprint(' '.join(sorted(sys.modules)))"
            % (ZETA, GI_STUB, code))
    r = subprocess.run([sys.executable, "-c", prog], capture_output=True, text=True, timeout=60,
                       env=dict(os.environ))
    return set(r.stdout.split()), r.stderr


# ================================================================ lighter start
mods, err = fresh_modules("from system import download")
check("the Desktop's download module does not load urllib.request at import",
      "system.download" in mods and "urllib.request" not in mods and "http.client" not in mods,
      err[-300:])
mods, err = fresh_modules("from system import applications")
check("the menu's applications module does not load hashlib or tempfile at import",
      "system.applications" in mods and "hashlib" not in mods and "tempfile" not in mods,
      (sorted(m for m in mods if m in ("hashlib", "tempfile")), err[-300:]))
mods, err = fresh_modules("from system import clipboard")
check("the clipboard module does not load the Hyprland socket code at import",
      "system.clipboard" in mods and "system.hypr_ipc" not in mods, err[-300:])

# ================================================================ download still works
from system import download  # noqa: E402

DESK = os.path.join(TMP, "Desktop")
os.makedirs(DESK)


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/photo.png":
            body, kind = b"\x89PNG fake", "image/png"
        else:
            body, kind = b"<html><title>A &amp; B</title></html>", "text/html"
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_a):
        pass


server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
threading.Thread(target=server.serve_forever, daemon=True).start()
base = "http://127.0.0.1:%d" % server.server_address[1]
ok, msg, path = download.from_url(base + "/photo.png", DESK)
check("download: a file is saved with its name and content",
      ok and path and os.path.basename(path) == "photo.png" and open(path, "rb").read() == b"\x89PNG fake",
      (ok, msg, path))
ok, msg, path = download.from_url(base + "/page", DESK)
check("download: a page becomes a link named after its title",
      ok and path and os.path.basename(path) == "A & B.html", (ok, msg, path))
server.shutdown()
server.server_close()
ok, msg, path = download.from_url("http://127.0.0.1:%d/x" % server.server_address[1], DESK, timeout=5)
check("download: a refused connection is a readable message",
      not ok and path is None and msg == "The website refused the connection.", msg)
ok, msg, path = download.from_url("ftp://example.org/x", DESK)
check("download: other schemes are refused", not ok and "not an address" in msg, msg)
ok, msg, path = download.from_url("data:text/plain,hello", DESK)
check("download: data: addresses are decoded", ok and open(path, "rb").read() == b"hello", (ok, msg))

# ================================================================ JSON files
from system import (capture, context_menu, displays, dock, family, gpu,  # noqa: E402
                    notifications, osk, restore_points, shortcuts, templates, update_check, windows)
from system import applications, software_update  # noqa: E402

BROKEN = [None, b"", b"{", b"\xff\xfe", b"null", b"[1, 2]", b'"text"', b"3"]


def put(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if os.path.exists(path):
        os.remove(path)
    if data is not None:
        with open(path, "wb") as f:
            f.write(data)


def written(path):
    with open(path, "rb") as f:
        return f.read(), stat.S_IMODE(os.stat(path).st_mode)


def loads_default(label, fn, path, default, extra=(), cases=None):
    bad = []
    for data in (BROKEN if cases is None else cases) + list(extra):
        put(path, data)
        got = fn()
        if got != default:
            bad.append((data, got))
    check(label + ": missing, broken or wrong-type file = default", not bad, bad)


p = os.path.join(TMP, "a", "state.json")
loads_default("gpu.load_state", lambda: gpu.load_state(p), p, {})
loads_default("restore_points.read_state", lambda: restore_points.read_state(p), p, {})
loads_default("shortcuts.load", lambda: shortcuts.load(p), p, {})
loads_default("templates._load_state", lambda: templates._load_state(p), p, set())
loads_default("update_check.read_problem", lambda: update_check.read_problem(p), p, None)
loads_default("family.load", lambda: family.load(p), p, {"version": 1, "users": {}})
loads_default("context_menu.load (no uca.xml)", lambda: context_menu.load(p, os.path.join(TMP, "no-uca.xml")),
              p, dict.fromkeys(context_menu.ITEMS, True))
put(p, b'{"%s": false}' % context_menu.ITEMS[0].encode())
check("context_menu.load: a saved choice is read", context_menu.load(p)[context_menu.ITEMS[0]] is False)
loads_default("windows._load", windows._load, windows.STATE, {})
loads_default("software_update.load_state", software_update.load_state, software_update.STATE_FILE, {})
loads_default("osk.read_visible", osk.read_visible, osk.runtime_state_path(), False, [b'{"visible": 1}'])
loads_default("notifications.cleared_mark", notifications.cleared_mark, notifications._marker(), (0, 0),
              [b'{"pid": "x"}'])
loads_default("displays.load_memory", displays.load_memory, displays.MEMORY_FILE,
              {"displays": {}, "primary": None})
NOT_LIST = [None, b"", b"{", b"\xff\xfe", b"null", b"{}", b'"text"', b"3", b"[]"]
loads_default("dock.load_dock", dock.load_dock, str(dock.DOCK_FILE), list(dock.DEFAULT), cases=NOT_LIST)
loads_default("capture.load_settings", capture.load_settings, capture._settings_path(),
              dict(capture.DEFAULTS))
loads_default("applications._read_hidden", applications._read_hidden, applications.HIDDEN_APPS_FILE, set(),
              cases=NOT_LIST[:-1] + [b'{"a": 1}'])
loads_default("applications.orphans_pending", applications.orphans_pending, applications.ORPHANS_FILE, False,
              cases=[None, b"", b"{", b"\xff\xfe", b"null", b"{}", b"[]"])
root = os.path.join(TMP, "root")
loads_default("gpu.read_notice", lambda: gpu.read_notice(root), os.path.join(root, gpu.NOTICE), None)

put(p, b'{"version": 1, "users": {"bob": {}}}')
check("family.load: a saved user is read", list(family.load(p)["users"]) == ["bob"])
put(p, b'{"seeded": ["document", "nonsense"]}')
check("templates._load_state: known kinds only", templates._load_state(p) == {"document"})
put(displays.MEMORY_FILE, b"{}")
check("displays.load_memory: an empty memory gets its displays table",
      displays.load_memory() == {"displays": {}})
put(str(dock.DOCK_FILE), b'[{"cmd": "a", "menu": "zeta-mail menu"}, {"x": 1}, '
                         b'{"cmd": "b", "icon": "zeta-update"}]')
got = dock.load_dock()
check("dock.load_dock: old entries are migrated, invalid ones dropped",
      [e["cmd"] for e in got] == ["a", "b"] and "menu" not in got[0] and "actions" in got[0]
      and got[1]["icon"] == "zeta-software-update", got)
put(capture._settings_path(), b'{"delay": 3, "unknown": 1, "format": 5}')
check("capture.load_settings: valid keys kept, wrong types ignored",
      capture.load_settings()["delay"] == 3 and "unknown" not in capture.load_settings())
put(notifications._marker(), b'{"pid": 5, "id": "7"}')
check("notifications.cleared_mark: numbers read", notifications.cleared_mark() == (5, 7))
put(osk.runtime_state_path(), b'{"visible": true}')
check("osk.read_visible: true", osk.read_visible() is True)
put(applications.IGNORED_APPIMAGES_FILE, b'["/b.AppImage"]')
applications._ignore_appimage("/a.AppImage")
check("applications: the ignored AppImages list is kept sorted",
      written(applications.IGNORED_APPIMAGES_FILE)[0] == b'[\n "/a.AppImage",\n "/b.AppImage"\n]'
      and applications._ignored_appimages() == {"/a.AppImage", "/b.AppImage"})


def saves(label, fn, path, data, text, mode, folder_mode=None):
    if os.path.exists(path):
        os.remove(path)
    folder = os.path.dirname(path)
    if folder_mode is not None:
        shutil.rmtree(folder, ignore_errors=True)
    fn()
    content, perms = written(path)
    ok = content == text.encode("utf-8") and perms == mode
    if folder_mode is not None:
        ok = ok and stat.S_IMODE(os.stat(folder).st_mode) == folder_mode
    check(label + ": same text and permissions as before", ok, (content, oct(perms)))


q = os.path.join(TMP, "w", "sub", "state.json")
data = {"b": 1, "a": ["é"]}
saves("restore_points.write_state", lambda: restore_points.write_state(data, q), q, data,
      json.dumps(data), 0o644)
saves("update_check.save_problem", lambda: update_check.save_problem(data, q), q, data,
      json.dumps(data), 0o644)
saves("restore_points.write_choice", lambda: restore_points.write_choice("x", 5.0, True),
      restore_points._choice_path(), None, '{"name": "x", "time": 5.0, "ask": true}', 0o600)
saves("windows._save", lambda: windows._save(data), windows.STATE, data, json.dumps(data), 0o644)
saves("software_update.save_state", lambda: software_update.save_state(data),
      software_update.STATE_FILE, data, json.dumps(data, indent=1, sort_keys=True), 0o644)
saves("dock.save_dock", lambda: dock.save_dock([{"cmd": "é"}]), str(dock.DOCK_FILE), None,
      json.dumps([{"cmd": "é"}], indent=2, ensure_ascii=False), 0o644)
saves("capture.save_settings", lambda: capture.save_settings({"delay": 3}), capture._settings_path(), None,
      json.dumps({k: ({"delay": 3}).get(k, v) for k, v in capture.DEFAULTS.items()}), 0o644)
saves("applications._write_hidden", lambda: applications._write_hidden({"b", "a"}),
      applications.HIDDEN_APPS_FILE, None, '[\n "a",\n "b"\n]', 0o644)
saves("notifications.mark_cleared", lambda: notifications.mark_cleared(5, "7"), notifications._marker(),
      None, '{"pid": 5, "id": 7}', 0o644, folder_mode=0o700)
saves("osk.write_visible", lambda: osk.write_visible(1), osk.runtime_state_path(), None,
      '{"visible": true}', 0o644, folder_mode=0o700)
check("restore_points.write_state keeps 0644 over an existing 0600 file",
      (os.chmod(q, 0o600), restore_points.write_state({}, q), written(q)[1])[2] == 0o644)
update_check.save_problem(None, q)
check("update_check.save_problem(None) removes the file", not os.path.exists(q))

# ================================================================ system.run call sites
BIN = os.path.join(TMP, "bin")
os.makedirs(BIN)
LOG = os.path.join(TMP, "calls.log")


def fake(name, body):
    path = os.path.join(BIN, name)
    with open(path, "w") as f:
        f.write("#!/bin/sh\necho \"$0 $*\" >> %s\n%s\n" % (LOG, body))
    os.chmod(path, 0o755)


os.environ["PATH"] = BIN + os.pathsep + os.environ["PATH"]
from system import night_light, open_with  # noqa: E402

fake("pgrep", "exit 0")
check("night_light.running: pgrep found it", night_light.running() is True)
fake("pgrep", "exit 1")
check("night_light.running: pgrep did not", night_light.running() is False)
fake("pkill", "exit 1")
open(LOG, "w").close()
with mock.patch.object(night_light.time, "sleep", lambda s: None):
    night_light.stop()
check("night_light.stop: pkill sent to our wlsunset", "pkill -x -u %d wlsunset" % os.getuid()
      in open(LOG).read(), open(LOG).read())
open(LOG, "w").close()
osk.refresh_bar()
check("osk.refresh_bar: the bar's signal", "pkill -RTMIN+%d -x waybar" % osk.BAR_SIGNAL in open(LOG).read())
fake("update-desktop-database", "exit 0")
apps_dir = os.path.join(TMP, "apps")
os.makedirs(apps_dir)
open(os.path.join(apps_dir, "x.desktop"), "w").close()
open(LOG, "w").close()
check("open_with.refresh_mime_cache: update-desktop-database ran on the folder",
      open_with.refresh_mime_cache(apps_dir) is True
      and "update-desktop-database -q " + apps_dir in open(LOG).read(), open(LOG).read())
fake("update-desktop-database", "exit 1")
os.utime(os.path.join(apps_dir, "x.desktop"))
check("open_with.refresh_mime_cache: False when it fails", open_with.refresh_mime_cache(apps_dir) is False)
fake("systemctl", "exit 0")
check("software_update.set_reminder: True when systemctl succeeds", software_update.set_reminder(True) is True)
fake("systemctl", "exit 1")
check("software_update.set_reminder: False when it fails", software_update.set_reminder(False) is False)
fake("dpkg-query", 'echo "LC_ALL=$LC_ALL"')
check("applications._output: the tool runs in English", applications._output(["dpkg-query", "-W"]).strip()
      == "LC_ALL=C.UTF-8")
fake("dpkg-query", "echo out; exit 1")
check("applications._output: a failed tool gives \"\"", applications._output(["dpkg-query", "-W"]) == "")
check("applications._output: a missing tool gives \"\"", applications._output(["no-such-tool-q4"]) == "")

from ui import privacy_page  # noqa: E402

fake("timedatectl", 'echo "  yes  $LC_ALL"')
check("privacy_page._out: stripped output, in English",
      privacy_page._out(["timedatectl", "show"]) == "yes  C.UTF-8")
check("privacy_page._out: a missing tool gives \"\"", privacy_page._out(["no-such-tool-q4"]) == "")

# ================================================================ Hyprland through the socket
from system import clipboard, hypr_ipc  # noqa: E402
from ui import popup  # noqa: E402

asked = []


def fake_query(answers):
    def query(command, timeout=5.0):
        asked.append((command, timeout))
        return answers.get(command)
    return query


with mock.patch.object(hypr_ipc, "query_json", fake_query({"activewindow": {"class": " foot ", "address": "0x1"}})):
    check("clipboard.active_window: class and address", clipboard.active_window() == ("foot", "0x1"))
for answer in (None, [], {}):
    with mock.patch.object(hypr_ipc, "query_json", fake_query({"activewindow": answer})):
        check("clipboard.active_window: no window for %r" % (answer,), clipboard.active_window() == ("", ""))
MONS = [{"name": "A", "x": 0, "y": 0, "width": 1920, "height": 1080, "scale": 1},
        {"name": "B", "x": 1920, "y": 0, "width": 2560, "height": 1440, "scale": 2, "focused": True}]
asked.clear()
with mock.patch.object(hypr_ipc, "query_json", fake_query({"cursorpos": {"x": 2000, "y": 10}, "monitors": MONS})):
    got = popup._cursor_monitor()
check("popup._cursor_monitor: cursor relative to its monitor", got == (80, 1280.0, "B"), got)
check("popup._cursor_monitor: asks cursorpos and monitors with the 2 s limit",
      asked == [("cursorpos", 2), ("monitors", 2)], asked)
for cur, mons in ((None, MONS), ({"x": 1}, None), ([], MONS)):
    with mock.patch.object(hypr_ipc, "query_json", fake_query({"cursorpos": cur, "monitors": mons})):
        check("popup._cursor_monitor: no answer = (0, None, None)", popup._cursor_monitor() == (0, None, None))
for name in ("ui/popup.py", "system/clipboard.py"):
    src = open(os.path.join(ZETA, name), encoding="utf-8").read()
    check("no hyprctl -j process in " + name, '"hyprctl", "-j"' not in src)

# ================================================================ one copy of the helpers
UI = os.path.join(ZETA, "ui")


def defs(path):
    tree = ast.parse(open(path, encoding="utf-8").read())
    return {n.name for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.ClassDef))}


for name in ("update_page.py", "settings_pages.py", "font_page.py", "displays_page.py"):
    d = defs(os.path.join(UI, name))
    check("no own toast copy in ui/" + name, not d & {"toast", "_toast", "_notice"}, d & {"toast", "_toast", "_notice"})
owners = [n for n in sorted(os.listdir(UI)) if n.endswith(".py") and "appearance_value" in defs(os.path.join(UI, n))]
owners += ["system/" + n for n in sorted(os.listdir(os.path.join(UI, "..", "system")))
           if n.endswith(".py") and "appearance_value" in defs(os.path.join(UI, "..", "system", n))]
check("appearance_value is defined once (system/__init__.py, F1)", owners == ["system/__init__.py"], owners)
src = open(os.path.join(UI, "model_group.py"), encoding="utf-8").read()
check("the download progress of ui/model_group.py uses page_tools.bar_progress",
      "bar_progress(self.bar)" in src and ".pulse()" not in src)
for name in ("semantic_settings.py", "vision_settings.py"):
    src = open(os.path.join(UI, name), encoding="utf-8").read()
    check("ui/%s downloads through ui/model_group.py (G4)" % name,
          "ModelGroup(" in src and ".pulse()" not in src and "og.download" not in src)
for name in ("update_page.py", "account_page.py"):
    src = open(os.path.join(UI, name), encoding="utf-8").read()
    check("ui/%s: threads through page_tools.bg" % name, "threading.Thread(target=lambda" not in src)

# appearance_value (system; page_tools and system/transparency.py import it)
import system  # noqa: E402
system.APPEARANCE_DIR = os.path.join(HOME, ".config", "zeta")
appearance_value = system.appearance_value
cfg = os.path.join(HOME, ".config", "zeta")
os.makedirs(cfg, exist_ok=True)
put(os.path.join(cfg, "cursor-size"), b" 32\n")
put(os.path.join(cfg, "animations"), b"\n")
check("appearance_value: the stripped value", appearance_value("cursor-size", "24") == "32")
check("appearance_value: empty file = default", appearance_value("animations", "1") == "1")
check("appearance_value: missing file = default", appearance_value("nothing-here", "x") == "x")

from system import hardware_check  # noqa: E402

check("hardware_check reads /sys with gpu's readers",
      hardware_check._read is gpu._read and hardware_check._at is gpu._at)
from system import network  # noqa: E402

check("network: the dead connect_wifi wrapper is gone, connect_wifi_outcome stays",
      not hasattr(network, "connect_wifi") and callable(network.connect_wifi_outcome))

print("\ntest_q4_cleanup: %d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
