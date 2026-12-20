#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for the 6.0 wallpapers (WP-1, 18 December):

- the catalog: 18 wallpapers in the gallery order (5 Obsidian, 6 pyramids,
  5 logos, blue waves, green circuits), each on disk with a 384 px
  thumbnail, the five removed ones gone everywhere, Obsidian black the
  default (wallpapers.py, zeta-wallpaper, login screen);
- the names ZETA understands for them, in English and Italian;
- zeta-wallpaper: a 5.1 desktop on the Black pyramid moves once to Obsidian
  black, choosing it again sticks, a removed wallpaper shows the release one;
- Settings: the "Solid color" tile after the gallery opens the color picker
  (any color, no alpha) and applies the color chosen; it shows the solid
  color in use (fake GTK);
- the site: the home page shows only the five Obsidian (black 1600 px), the
  screenshots page all 18, and the wallpapers folder has exactly those.

    python3 tools/tests/test_wallpaper_gallery.py
"""
import importlib.machinery
import importlib.util
import json
import os
import re
import sys
import tempfile
import types

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..", "..")
CHROOT = os.path.join(ROOT, "live-build", "config", "includes.chroot")
SITE = os.path.join(ROOT, "site-zetarays")
sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))
os.environ.setdefault("ZETA_I18N_DATA", os.path.join(CHROOT, "usr", "share", "zeta", "i18n-data"))
TMP = os.path.realpath(tempfile.mkdtemp(prefix="zeta-wallgallery-test-"))
os.environ["HOME"] = TMP
os.environ.pop("XDG_CACHE_HOME", None)
for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES"):
    os.environ.pop(name, None)
os.environ["LANG"] = "C"

passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
    else:
        failed += 1
        print("FAIL", name, detail)


def load_file(name, path):
    loader = importlib.machinery.SourceFileLoader(name, path)
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    loader.exec_module(module)
    return module


OBSIDIAN = ["zeta-obsidian-%s.jpg" % c for c in ("black", "blue", "purple", "green", "red")]
PYRAMIDS = ["zeta-pyramid-%s.jpg" % c for c in ("black", "blue", "purple", "white", "green", "red")]
LOGOS = ["zeta-%s.jpg" % c for c in ("blue", "green", "red", "purple", "white")]
ORDER = OBSIDIAN + PYRAMIDS + LOGOS + ["zeta-blue-waves.jpg", "zeta-green-circuits.jpg"]
REMOVED = ["zeta-circuit-core.jpg", "zeta-goddess.jpg", "zeta-rays.jpg", "zeta-red-waves.jpg", "zeta-terminal.jpg"]
jpeg_size = load_file("check_site", os.path.join(ROOT, "tools", "check-site.py")).jpeg_size

# ================================================================ catalog
from system import wallpapers  # noqa: E402

files = [f for f, _n, _s in wallpapers.CATALOG]
check("catalog: 18 in the gallery order", files == ORDER, str(files))
check("catalog: Obsidian names", [n for f, n, _s in wallpapers.CATALOG][:5] ==
      ["Obsidian black", "Obsidian blue", "Obsidian purple", "Obsidian green", "Obsidian red"])
check("default: Obsidian black, first", os.path.basename(wallpapers.DEFAULT) == files[0] == "zeta-obsidian-black.jpg")
check("search names: exactly the catalog", list(wallpapers._DATA["search_names"]) == ORDER)
folder = os.path.abspath(os.path.join(CHROOT, "usr", "share", "zeta", "wallpapers"))
on_disk = sorted(f for f in os.listdir(folder) if f.endswith(".jpg"))
check("disk: the 18 and nothing else", on_disk == sorted(ORDER), str(on_disk))
for f in ORDER:
    check("4K: " + f, jpeg_size(os.path.join(folder, f)) == (3840, 2160), str(jpeg_size(os.path.join(folder, f))))
    check("thumbnail 384 px: " + f, jpeg_size(os.path.join(folder, "thumbnails", f)) == (384, 216))
check("removed: no thumbnail left", not any(os.path.exists(os.path.join(folder, "thumbnails", f)) for f in REMOVED))

# the names ZETA understands (data: tools/tests/data/wallpaper_gallery.json)
WallFolder = wallpapers.FOLDER
wallpapers.FOLDER, wallpapers.THUMBNAILS = folder, os.path.join(folder, "thumbnails")
with open(os.path.join(HERE, "data", "wallpaper_gallery.json"), encoding="utf-8") as f:
    DATA = json.load(f)
for text, want in DATA["search"].items():
    got = wallpapers.search(text)
    check("search %r" % text, (os.path.basename(got) if got else None) == want, str(got))
for text in DATA["not_colors"]:
    check("an Obsidian name is not a color: %r" % text, wallpapers.color_request(text) is None)
check("name of the default", wallpapers.name_of(os.path.join(folder, "zeta-obsidian-black.jpg")) == "Obsidian black")
wallpapers.FOLDER, wallpapers.THUMBNAILS = WallFolder, os.path.join(WallFolder, "thumbnails")

# ================================================================ zeta-wallpaper
ZW = load_file("zeta_wallpaper", os.path.join(CHROOT, "usr", "local", "bin", "zeta-wallpaper"))
ZW.apply = lambda: 0
check("release 6.0, Obsidian black", ZW.RELEASE == "6.0" and
      ZW.RELEASE_WALLPAPER == os.path.join(wallpapers.FOLDER, "zeta-obsidian-black.jpg"))
check("old release wallpapers", ZW.OLD_RELEASE_WALLPAPERS == {
    ZW.OFFICIAL_WALLPAPERS + f for f in ("zeta-circuit-core.jpg", "zeta-pyramid-blue.jpg", "zeta-pyramid-black.jpg")})
with open(os.path.join(CHROOT, "usr", "share", "sddm", "themes", "zeta", "theme.conf")) as f:
    check("login screen: the default", "background=%s\n" % wallpapers.DEFAULT in f.read())


def write(d):
    os.makedirs(os.path.dirname(ZW.CONF), exist_ok=True)
    with open(ZW.CONF, "w") as f:
        json.dump(d, f)


BLACK_PYRAMID = ZW.OFFICIAL_WALLPAPERS + "zeta-pyramid-black.jpg"
write({"path": BLACK_PYRAMID, "name": "zeta-pyramid-black.jpg", "mode": "fill", "release": "4.5"})
d = ZW.load()
check("5.1 on the Black pyramid: moves to the release wallpaper", "path" not in d and d["release"] == "6.0", str(d))
write({"path": BLACK_PYRAMID, "name": "zeta-pyramid-black.jpg", "mode": "fill", "release": "6.0"})
check("chosen again after the upgrade: it sticks", ZW.load().get("path") == BLACK_PYRAMID)
write({"path": "/home/u/cat.png", "name": "cat.png", "release": "4.5"})
check("own image kept by the upgrade", ZW.load().get("path") == "/home/u/cat.png")

# a removed wallpaper on disk no more: the release one is shown
ZW.RELEASE_WALLPAPER = os.path.join(folder, "zeta-obsidian-black.jpg")
for f in REMOVED:
    d = {"path": ZW.OFFICIAL_WALLPAPERS + f, "release": "6.0", "mode": "fit"}
    check("removed %s: release wallpaper" % f, ZW.current(d) == (ZW.RELEASE_WALLPAPER, "fit"), str(ZW.current(d)))

# ================================================================ Settings: Solid color tile
calls = {"run": [], "dialogs": []}


class _W:
    """A widget: remembers its classes, children, handlers and properties."""

    def __init__(self, *args, **kw):
        self.kw = kw
        self.css = list(kw.get("css_classes", []))
        self.children = []
        self.handlers = {}
        self.visible = True

    @classmethod
    def new(cls, *args):
        return cls()

    @classmethod
    def new_with_range(cls, *args):
        return cls()

    def __getattr__(self, name):
        return lambda *a, **k: None

    def append(self, child):
        self.children.append(child)

    add = add_suffix = add_row = append

    def connect(self, signal, fn, *args):
        self.handlers[signal] = (fn, args)

    def emit(self, signal):
        fn, args = self.handlers[signal]
        fn(self, *args)

    def get_css_classes(self):
        return list(self.css)

    def add_css_class(self, c):
        if c not in self.css:
            self.css.append(c)

    def remove_css_class(self, c):
        if c in self.css:
            self.css.remove(c)

    def set_visible(self, v):
        self.visible = v

    def get_first_child(self):
        return self.children[0] if self.children else None

    def remove(self, child):
        self.children.remove(child)


class _Dialog:
    def __init__(self, **kw):
        self.kw = kw
        calls["dialogs"].append(self)

    def choose_rgba(self, parent, initial, cancellable, callback):
        self.callback = callback
        self.initial = initial

    def choose_rgba_finish(self, result):
        if result is None:              # closed without choosing
            raise _GLibError()
        return result


class _RGBA:
    def __init__(self, red=0.0, green=0.0, blue=0.0):
        self.red, self.green, self.blue = red, green, blue

    def parse(self, text):
        h = text.lstrip("#")
        self.red, self.green, self.blue = (int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))
        return True


class _GLibError(Exception):
    pass


ns = types.SimpleNamespace
Gtk = ns(Box=_W, Button=_W, Image=_W, Label=_W, FlowBox=_W, ColorDialogButton=_W, ColorDialog=_Dialog,
         StringList=_W, CssProvider=_W, StyleContext=ns(add_provider_for_display=lambda *a: None),
         STYLE_PROVIDER_PRIORITY_APPLICATION=600, SelectionMode=ns(NONE=0),
         Align=ns(CENTER=3, START=1, END=2), Orientation=ns(VERTICAL=1, HORIZONTAL=0))
Adw = ns(PreferencesGroup=_W, EntryRow=_W, ActionRow=_W, ExpanderRow=_W, ComboRow=_W, SpinRow=_W, SwitchRow=_W)
Gdk = ns(RGBA=_RGBA, Display=ns(get_default=lambda: None))
gi_mod = types.ModuleType("gi")
gi_mod.require_version = lambda *a: None
repo = types.ModuleType("gi.repository")
repo.Gtk, repo.Adw, repo.Gdk, repo.GLib, repo.Gio = Gtk, Adw, Gdk, ns(Error=_GLibError), ns()
gi_mod.repository = repo
sys.modules["gi"] = gi_mod
sys.modules["gi.repository"] = repo
page_tools = types.ModuleType("ui.page_tools")
page_tools.bg = lambda work, done=None: done(work()) if done else work()
page_tools.run_quiet = lambda cmd, timeout=10: (calls["run"].append(cmd), True)[1]
page_tools.toast = lambda *a: None
sys.modules["ui.page_tools"] = page_tools

from system import wallpaper_choice as choice  # noqa: E402
from ui import wallpaper_colors as WC  # noqa: E402

state = {"d": {}}
choice.read = lambda path=None: state["d"]
group = WC.WallpaperColorsGroup()
tile = group.tile
check("tile: a gallery button named Solid color", "wallpaper-thumb" in tile.css and
      any(getattr(c, "kw", {}).get("label") == "Solid color" for c in tile.kw["child"].children))
check("tile: the palette blend and the + when no color is in use",
      "wallpaper-solid-any" in group.tile_color.css and group.tile_icon.visible and "selected" not in tile.css)
tile.emit("clicked")
dialog = calls["dialogs"][-1]
check("tile opens the color picker, without transparency", dialog.kw.get("with_alpha") is False and
      hasattr(dialog, "callback"))
check("picker starts from sage green when no color is in use", round(dialog.initial.red * 255) == 0x8A)
dialog.callback(dialog, _RGBA(0x12 / 255, 0x34 / 255, 0x56 / 255))
check("any color chosen is applied", calls["run"][-1] == ["zeta-wallpaper", "color", "123456"], str(calls["run"]))

state["d"] = {"kind": "color", "color": "123456"}
group.refresh()
check("tile shows the solid color in use, selected",
      "wallcolor-123456" in group.tile_color.css and "wallpaper-solid-any" not in group.tile_color.css
      and "selected" in tile.css and not group.tile_icon.visible, str(group.tile_color.css))
tile.emit("clicked")
check("picker starts from the color in use", round(calls["dialogs"][-1].initial.blue * 255) == 0x56)
n = len(calls["run"])
calls["dialogs"][-1].callback(calls["dialogs"][-1], None)
check("picker closed without choosing: nothing changes", len(calls["run"]) == n)
state["d"] = {"path": "/usr/share/zeta/wallpapers/zeta-obsidian-blue.jpg"}
group.refresh()
check("an image again: tile back to the blend, not selected",
      group.tile_color.css.count("wallpaper-solid-any") == 1 and not any(c.startswith("wallcolor-")
                                                                        for c in group.tile_color.css)
      and "selected" not in tile.css and group.tile_icon.visible, str(group.tile_color.css))
state["d"] = {"kind": "accent"}
group.refresh()
check("following the accent: tile not selected", "selected" not in tile.css)

# zeta-settings puts the tile right after the wallpapers of the gallery
with open(os.path.join(CHROOT, "usr", "local", "bin", "zeta-settings"), encoding="utf-8") as f:
    settings = f.read()
made = settings.index("self.wallpaper_colors = WallpaperColorsGroup(")
loop = settings.index("for i, (path, name, mini) in enumerate(wallpapers.listing()):")
attached = settings.index("gallery.attach(self.wallpaper_colors.tile, n % 4, n // 4, 1, 1)")
check("Settings: group made before the gallery, tile attached after the wallpapers", made < loop < attached)
check("Settings: tile style", ".wallpaper-solid-any { background: linear-gradient(" in settings)

# ================================================================ site
# The website lives in its own repository: on the build machine only.
def site_checks():
    with open(os.path.join(SITE, "index.html"), encoding="utf-8") as f:
        home = f.read()
    gallery = re.findall(r'<figure class="wallpaper[^"]*"><a href="wallpapers/([\w-]+\.jpg)" download><img '
                         r'src="wallpapers/thumbnails/([\w-]+\.jpg)" width="(\d+)"', home)
    check("home: only the five Obsidian", [g[0] for g in gallery] == OBSIDIAN, str(gallery))
    check("home: Obsidian black featured at 1600 px",
          '<figure class="wallpaper featured"><a href="wallpapers/zeta-obsidian-black.jpg"' in home and
          gallery and gallery[0][2] == "1600")
    with open(os.path.join(SITE, "screenshots", "index.html"), encoding="utf-8") as f:
        shots = f.read()
    linked = re.findall(r'<a href="/wallpapers/([\w-]+\.jpg)">', shots)
    check("screenshots: all 18 in the gallery order", linked == ORDER, str(linked))
    for f_, width in re.findall(r'src="/wallpapers/thumbnails/([\w-]+\.jpg)" srcset="[^"]*" sizes="[^"]*" alt="[^"]*" '
                                r'data-en-alt="[^"]*" loading="lazy" decoding="async" width="(\d+)"', shots):
        size = jpeg_size(os.path.join(SITE, "wallpapers", "thumbnails", f_))
        check("screenshots: thumbnail width of " + f_, size and size[0] == int(width), "%s %s" % (size, width))
    site_files = sorted(f for f in os.listdir(os.path.join(SITE, "wallpapers")) if f.endswith(".jpg"))
    site_thumbs = sorted(f for f in os.listdir(os.path.join(SITE, "wallpapers", "thumbnails")) if f.endswith(".jpg"))
    check("site folder: the 18 and their thumbnails", site_files == site_thumbs == sorted(ORDER), str(site_files))
    for f in ORDER:
        with open(os.path.join(SITE, "wallpapers", f), "rb") as a, open(os.path.join(folder, f), "rb") as b:
            check("site file same as the system's: " + f, a.read() == b.read())
    check("site: removed wallpapers not linked", not any("wallpapers/" + r in home + shots or
                                                        "thumbnails/" + r in home + shots for r in REMOVED))


if os.path.isdir(SITE):
    site_checks()
else:
    print("SKIP  site checks: no site-zetarays here")

print("OK wallpaper gallery: %d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
