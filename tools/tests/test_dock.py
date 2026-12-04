#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Offline tests for the dock (usr/lib/zeta/system/dock.py, usr/local/bin/zeta-dock-state
and the focus-or-launch logic of system/applications.py).

    python3 tools/tests/test_dock.py

No Hyprland, Waybar or GTK needed: the app registry and the window list are
fakes. Checks the running-dot names, the "with dot" icon templates, the shell
helper that picks the icon, spacing CSS, moving icons, the click command
(focus or launch, old entries with a plain command), that the generated bar
configuration holds no literal accent color and that every dock icon has a
running state, and which window a dock click focuses or restores.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import types
import xml.etree.ElementTree as ET
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
CHROOT = os.path.normpath(os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot"))
LIB = os.path.join(CHROOT, "usr", "lib", "zeta")
BIN = os.path.join(CHROOT, "usr", "local", "bin")
STATE_SCRIPT = os.path.join(BIN, "zeta-dock-state")

TMP = tempfile.mkdtemp()
HOME = os.path.join(TMP, "home")
RUNTIME = os.path.join(TMP, "run")
os.makedirs(os.path.join(HOME, ".config", "zeta"))
os.makedirs(RUNTIME)
os.environ["HOME"] = HOME
os.environ["XDG_RUNTIME_DIR"] = RUNTIME
os.environ["PATH"] = BIN + os.pathsep + os.environ.get("PATH", "")
sys.path.insert(0, LIB)

from system import dock  # noqa: E402

failed = 0


def check(name, cond, detail=""):
    global failed
    if not cond:
        failed += 1
        print("FAIL", name, detail)


def app(id_, executable="", wm_class="", flatpak_id="", source="apt", icon="", custom_icon=False):
    return types.SimpleNamespace(id=id_, executable=executable, wm_class=wm_class,
                                 flatpak_id=flatpak_id, source=source, icon=icon,
                                 custom_icon=custom_icon, name=id_)


# ---------------------------------------------------------------- names
n = dock.window_names({"class": "org.gnome.TextEditor", "initialClass": "org.gnome.TextEditor"},
                      cmdline=["/usr/bin/gnome-text-editor"])
check("class whole", "org.gnome.texteditor" in n, n)
check("class last part", "texteditor" in n, n)
check("program", "gnome-text-editor" in n, n)
n = dock.window_names({"class": "org.zetarays.Settings"},
                      cmdline=["/usr/bin/python3", "-S", "/usr/local/bin/zeta-settings"])
check("python script program", "zeta-settings" in n and "python3" not in n, n)
n = dock.window_names({"class": ""}, cmdline=["/usr/bin/bwrap", "--args"])
check("generic names dropped", n == set(), n)

thunar = app("org.xfce.thunar.desktop", "/usr/bin/thunar")
check("app names: id and last part", {"org.xfce.thunar", "thunar"} <= dock.app_names(thunar))
flat = app("org.gimp.GIMP.desktop", "/usr/bin/flatpak", flatpak_id="org.gimp.GIMP", source="flatpak")
check("flatpak: no 'flatpak' name", "flatpak" not in dock.app_names(flat)
      and "org.gimp.gimp" in dock.app_names(flat))
synaptic = app("synaptic.desktop", "/usr/sbin/synaptic-pkexec")
check("names lowercase", all(x == x.lower() for x in dock.app_names(flat)))
check("window matches app",
      dock.window_names({"class": "Synaptic"}, cmdline=["/usr/sbin/synaptic"])
      & dock.app_names(synaptic))

check("entry names, plain command", dock.entry_names({"cmd": "env A=1 thunar --daemon"}) == {"thunar"})
check("entry names, zeta-app only", dock.entry_names({"cmd": "zeta-app launch gone"}) == set())

clients = [{"address": "0x1", "class": "foot", "mapped": True},
           {"address": "0x2", "class": "firefox-esr"},
           {"address": "0x3", "class": "thunar", "mapped": False}]
with mock.patch.object(dock, "_cmdline", lambda pid: []):
    r = dock.running_names(clients, skip={"0x2"})
check("running: closed and unmapped skipped", r == {"foot"}, r)

run_file = dock.running_file()
dock.write_running({"foot", "org.gnome.texteditor"})
check("running file", open(run_file).read() == "foot\norg.gnome.texteditor\n")

# ---------------------------------------------------------------- spacing, move
check("default spacing", dock.spacing() == dock.DEFAULT_SPACING)
dock.set_spacing(40)
check("spacing clamped", dock.spacing() == 16)
dock.SPACING_FILE.write_text("junk")
check("bad spacing file", dock.spacing() == dock.DEFAULT_SPACING)
css = dock.render_style(7)
check("odd spacing split", "margin-left: 3px" in css and "margin-right: 4px" in css, css)
check("zero spacing", "margin-left: 0px" in dock.render_style(0))
e = [{"cmd": "a"}, {"cmd": "b"}, {"cmd": "c"}]
check("move left", [x["cmd"] for x in dock.move(e, 1, -1)] == ["b", "a", "c"])
check("move right", [x["cmd"] for x in dock.move(e, 1, 1)] == ["a", "c", "b"])
check("move past the ends", dock.move(e, 0, -1) is None and dock.move(e, 2, 1) is None)
check("move keeps the original", [x["cmd"] for x in e] == ["a", "b", "c"])

# ---------------------------------------------------------------- dot templates
icons = os.path.join(TMP, "icons")
os.makedirs(icons)
svg1 = os.path.join(icons, "a.svg")
with open(svg1, "w") as f:
    f.write('<?xml version="1.0"?>\n<svg xmlns="http://www.w3.org/2000/svg" width="48" height="48" '
            'viewBox="0 0 48 48"><style>circle{fill:red}</style><rect width="48" height="48"/></svg>')
svg2 = os.path.join(icons, "b.svg")
with open(svg2, "w") as f:
    f.write('<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
            'width="32px" height="32px"><rect x="1" y="2" width="3" height="4"/></svg>')
svg3 = os.path.join(icons, "c.svg")
with open(svg3, "w") as f:
    f.write('<!DOCTYPE svg [<!ENTITY a "b">]><svg xmlns="http://www.w3.org/2000/svg"/>')
png = os.path.join(icons, "d.png")
with open(png, "wb") as f:
    f.write(b"\x89PNG\r\n\x1a\nfake")
for path in (svg1, svg2, png):
    t = dock.dot_template(path)
    check("template made " + path, t is not None and "@DOT@" in t)
    try:
        root = ET.fromstring(t.replace("@DOT@", "#123456"))
        check("template is 64x64 " + path, root.get("viewBox") == "0 0 64 64")
    except ET.ParseError as err:
        check("template is XML " + path, False, err)
t2 = dock.dot_template(svg2)
check("no viewBox: made from the size", 'viewBox="0 0 32 32"' in t2, t2)
check("inner rect attributes kept", 'x="1" y="2"' in t2, t2)
check("inline style beats the icon's own CSS", 'style="fill:@DOT@' in dock.dot_template(svg1))
check("entity file refused", dock.dot_template(svg3) is None)
check("png as data", "data:image/png;base64," in dock.dot_template(png))
check("template path changes with the icon",
      dock.dot_template_path(svg1) != dock.dot_template_path(svg2))

# ---------------------------------------------------------------- zeta-dock-state
SH = shutil.which("dash") or shutil.which("sh")


def state(*args):
    return subprocess.run([SH, STATE_SCRIPT] + list(args), capture_output=True, text=True,
                          env=dict(os.environ)).stdout.strip()


dock.write_dot_templates([svg1])
tpl = str(dock.dot_template_path(svg1))
check("template written", os.path.exists(tpl))
check("not running: plain icon", state(svg1, tpl, "thunar") == svg1)
out = state(svg1, tpl, "thunar", "foot")
check("running: dot copy (neutral without accent)", out.endswith("-8A8A8E.svg") and os.path.exists(out), out)
with open(os.path.join(HOME, ".config", "zeta", "accent-rendered"), "w") as f:
    f.write("#7C3AED\n")
out = state(svg1, tpl, "foot")
check("running: dot in the accent", out.endswith("-7C3AED.svg"), out)
check("dot color filled", "#7C3AED" in open(out).read() and "@DOT@" not in open(out).read())
check("no template: plain icon", state(svg1, tpl + ".missing", "foot") == svg1)
check("no names: plain icon", state(svg1, tpl) == svg1)
check("partial name is not a match", state(svg1, tpl, "foo") == svg1)
dock.write_dot_templates([svg2])
check("old templates and copies removed", not os.path.exists(tpl) and not os.path.exists(out))
state("clock")
clock = os.path.join(HOME, ".config", "waybar", "clock-colors.json")
try:
    today = json.load(open(clock))["clock"]["calendar"]["format"]["today"]
    check("clock today in the accent", "#7C3AED" in today, today)
except (OSError, ValueError, KeyError) as err:
    check("clock colors written", False, err)

# ---------------------------------------------------------------- click command, config
std = app("firefox-esr.desktop", "/usr/bin/firefox-esr", icon=svg1)
check("click: registry entry",
      dock.click_command({"app": std.id, "cmd": "zeta-app launch firefox-esr.desktop"}, std)
      == "zeta-app launch --focus firefox-esr.desktop")
check("click: old plain command kept for starting",
      dock.click_command({"cmd": "thunar"}, thunar)
      == "zeta-app launch --focus org.xfce.thunar.desktop --command thunar")
check("click: Mail keeps its own", dock.click_command(
    {"cmd": "zeta-mail", "status": "zeta-mail status"}, thunar) == "zeta-mail")
check("click: unknown command as is", dock.click_command({"cmd": "my-tool -x"}, None) == "my-tool -x")
check("click: a page of an app runs as is",
      dock.click_command({"cmd": "zeta-settings software-update"}, thunar) == "zeta-settings software-update")
check("page entry", dock.opens_page({"cmd": "zeta-settings software-update"})
      and not dock.opens_page({"cmd": "zeta-settings"})
      and not dock.opens_page({"cmd": "zeta-app launch foot.desktop"}))

apps = {"firefox-esr.desktop": std, "org.xfce.thunar.desktop": thunar}
registry = types.SimpleNamespace(
    find=lambda k: apps.get(k),
    from_command=lambda c: thunar if c.split()[0] == "thunar" else None,
    icon_file=lambda name: svg1)
with mock.patch.object(dock, "_app_registry", lambda: registry):
    entries = [{"app": std.id, "cmd": "zeta-app launch firefox-esr.desktop", "name": "Firefox", "icon": "x"},
               {"cmd": "thunar", "name": "Files", "icon": "x"},
               {"cmd": "zeta-mail", "name": "Mail", "icon": "x", "status": "zeta-mail status"},
               {"cmd": "my-tool", "name": "Tool", "icon": "x"}]
    cfg = dock.render_config(entries)
    text = json.dumps(cfg)
    for color in ("#3A8DFF", "#EDEDEA", "#7C3AED"):
        check("no literal color " + color, color.lower() not in text.lower())
    check("clock include", cfg.get("include") == [dock.CLOCK_COLORS])
    for i in range(len(entries)):
        m = cfg["image#dock%d" % i]
        check("running state on icon %d" % i,
              str(m.get("exec", "")).startswith(("zeta-dock-state ", "zeta-mail status"))
              and m.get("signal") == dock.DOCK_SIGNAL, m)
        check("right-click menu on icon %d" % i, m["on-click-right"] == "zeta-dock menu %d" % i)
    check("no timer polling", cfg["image#dock0"]["interval"] >= 3600)
    check("firefox click focuses", cfg["image#dock0"]["on-click"].startswith("zeta-app launch --focus"))
    check("unknown tool runs as is", cfg["image#dock3"]["on-click"] == "my-tool")

    dock.SPACING_FILE.write_text("12\n")
    with mock.patch.object(dock, "reload_waybar", lambda: None):
        check("apply", dock.apply(entries))
    check("dock.css written", "margin-left: 6px" in dock.STYLE.read_text())
    written = dock.WAYBAR.read_text()
    json.loads(written[written.index("{"):])
    check("templates for the dock icons", os.path.exists(str(dock.dot_template_path(svg1))))

# ---------------------------------------------------------------- focus or launch
# applications.py needs GTK's Gio/GLib only for things not used here: stubs
gi = types.ModuleType("gi")
gi.require_version = lambda *a: None
repo = types.ModuleType("gi.repository")
repo.Gio = mock.MagicMock()
repo.GLib = mock.MagicMock()
sys.modules.setdefault("gi", gi)
sys.modules.setdefault("gi.repository", repo)
try:
    from system import applications, windows  # noqa: E402
except Exception as err:  # noqa: BLE001
    applications = None
    print("SKIP focus-or-launch tests:", err)

if applications is not None:
    ws = [{"address": "0xa", "class": "firefox-esr", "focusHistoryID": 3, "workspace": {"name": "2"}},
          {"address": "0xb", "class": "firefox-esr", "focusHistoryID": 1, "workspace": {"name": "special:zetamin"}},
          {"address": "0xc", "class": "foot", "focusHistoryID": 0, "workspace": {"name": "1"}},
          {"address": "0xd", "class": "firefox-esr", "focusHistoryID": 2, "workspace": {"name": "1"}}]
    calls = []
    with mock.patch.object(dock, "_cmdline", lambda pid: []), \
            mock.patch.object(windows, "clients", lambda: list(ws)), \
            mock.patch.object(windows, "focus", lambda a: calls.append(("focus", a)) or True), \
            mock.patch.object(windows, "restore", lambda a: calls.append(("restore", a)) or True), \
            mock.patch.object(applications, "launch", lambda a, wait=False: calls.append(("launch", a.id)) or True), \
            mock.patch.object(applications.subprocess, "run",
                              lambda argv, **kw: calls.append(tuple(argv)) or types.SimpleNamespace(returncode=0)), \
            mock.patch.object(applications.subprocess, "Popen",
                              lambda argv, **kw: calls.append(tuple(argv))):
        got = [w["address"] for w in applications.windows_of(std)]
        check("windows of the app, most recent first", got == ["0xb", "0xd", "0xa"], got)
        r = applications.focus_or_launch(std)
        check("a visible window is focused (not the minimized one)",
              r == (True, "focus") and calls[-1] == ("focus", "0xd"), (r, calls))
        ws[:] = [w for w in ws if w["address"] in ("0xb", "0xc")]
        r = applications.focus_or_launch(std)
        check("only minimized: restored by zeta-minimize",
              r == (True, "restore") and calls[-1] == ("zeta-minimize", "restore", "0xb"), (r, calls))
        ws[:] = [w for w in ws if w["address"] == "0xc"]
        r = applications.focus_or_launch(std)
        check("no window: launched", r == (True, "launch") and calls[-1] == ("launch", std.id), (r, calls))
        r = applications.focus_or_launch(thunar, command="thunar")
        check("no window, old entry: its command", calls[-1] == ("sh", "-c", "thunar"), calls[-1])

# Software Update: the default uses the tile icon, and a dock saved with the
# bare glyph gets the tile too
check("software update tile by default",
      any(e["icon"] == "zeta-software-update" for e in dock.DEFAULT))
saved = os.path.join(TMP, "dock-saved.json")
with open(saved, "w") as f:
    json.dump([{"cmd": "zeta-settings software-update", "name": "Software Update", "icon": "zeta-update"}], f)
old_file, dock.DOCK_FILE = dock.DOCK_FILE, saved
check("saved bare glyph becomes the tile", dock.load_dock()[0]["icon"] == "zeta-software-update")
dock.DOCK_FILE = old_file
shutil.rmtree(TMP, ignore_errors=True)
if failed:
    print("%d check(s) failed" % failed)
    sys.exit(1)
print("dock: all checks passed")
