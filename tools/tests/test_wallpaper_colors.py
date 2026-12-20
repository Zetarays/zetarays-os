#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for the 6.0 color wallpapers (W3-A):

- system/wallpaper_choice.py: colors, specs and their zeta-wallpaper
  arguments, recent colors, the gradient picture, the color behind the
  desktop labels;
- zeta-wallpaper: the new commands, `get`, what swaybg is given, the gradient
  picture made once, the screen size, the migration of the retired 5.1
  solid JPGs (idempotent);
- system/wallpapers.py: the palette, the names of a choice, color requests
  in English and Italian (data: tools/tests/data/wallpaper_colors.json);
- ZETA: understanding + set_wallpaper end to end, and Undo of a color.

No swaybg, no rsvg-convert, no Hyprland: they are fakes.

    python3 tools/tests/test_wallpaper_colors.py
"""
import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
CHROOT = os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot")
sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))
os.environ.setdefault("ZETA_I18N_DATA", os.path.join(CHROOT, "usr", "share", "zeta", "i18n-data"))
TMP = os.path.realpath(tempfile.mkdtemp(prefix="zeta-wallcolor-test-"))
os.environ["HOME"] = TMP
os.environ["XDG_RUNTIME_DIR"] = TMP
os.environ.pop("XDG_CACHE_HOME", None)
os.environ.pop("HYPRLAND_INSTANCE_SIGNATURE", None)
for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LC_TIME"):
    os.environ.pop(name, None)
os.environ["LANG"] = "C"

from system import wallpaper_choice as choice  # noqa: E402
from system import wallpapers  # noqa: E402

with open(os.path.join(HERE, "data", "wallpaper_colors.json"), encoding="utf-8") as f:
    DATA = json.load(f)
passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
    else:
        failed += 1
        print("FAIL", name, detail)


def load_command(name):
    path = os.path.join(CHROOT, "usr", "local", "bin", name)
    loader = importlib.machinery.SourceFileLoader(name.replace("-", "_"), path)
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    loader.exec_module(module)
    return module


# ================================================================ wallpaper_choice
check("hex6 with #", choice.hex6("#8a9a5b") == "8A9A5B")
check("hex6 without #", choice.hex6("8A9A5B") == "8A9A5B")
check("hex6 refuses", choice.hex6("8A9A5") is None and choice.hex6("green") is None and choice.hex6(None) is None)
check("mix halfway", choice.mix("000000", "FFFFFF") == "808080", choice.mix("000000", "FFFFFF"))
check("gradient defaults", choice.gradient("3a8dff", "7C3AED") ==
      {"from": "3A8DFF", "to": "7C3AED", "shape": "linear", "angle": 135})
check("gradient radial has no angle", choice.gradient("000000", "101935", "radial", 45) ==
      {"from": "000000", "to": "101935", "shape": "radial"})
check("gradient angle wraps", choice.gradient("000000", "FFFFFF", "linear", "450")["angle"] == 90)
check("gradient refuses", choice.gradient("000000", "nope") is None and
      choice.gradient("000000", "FFFFFF", "conic") is None and
      choice.gradient("000000", "FFFFFF", "linear", "up") is None)

d = {}
for c in ("111111", "222222", "333333", "444444", "555555", "666666", "777777", "888888", "999999"):
    choice.remember(d, c)
check("recent: newest first, 8 at most", choice.recent(d) ==
      ["999999", "888888", "777777", "666666", "555555", "444444", "333333", "222222"], str(d))
choice.remember(d, "555555", "AAAAAA")
check("recent: no repeats", choice.recent(d)[:3] == ["555555", "AAAAAA", "999999"] and len(choice.recent(d)) == 8,
      str(d))
check("recent: bad entries dropped", choice.recent({"recent": ["zz", "#abcdef", 3]}) == ["ABCDEF"])

d = {"path": "/x.jpg", "name": "x.jpg", "mode": "fit", "recent": ["123456"], "release": "4.5"}
choice.select(d, "color", color="8A9A5B")
check("select keeps mode, recent, release", d == {"kind": "color", "color": "8A9A5B", "mode": "fit",
                                                  "recent": ["123456"], "release": "4.5"}, str(d))
choice.select(d)
check("select image clears the color", "kind" not in d and "color" not in d and d["mode"] == "fit", str(d))

SPECS = [
    ({}, "", ["reset"]),
    ({"path": "/home/u/.config/zeta/wallpaper-choice.png"}, "/home/u/.config/zeta/wallpaper-choice.png",
     ["set", "/home/u/.config/zeta/wallpaper-choice.png"]),
    ({"kind": "color", "color": "8a9a5b"}, "color:8A9A5B", ["color", "8A9A5B"]),
    ({"kind": "gradient", "gradient": {"from": "3A8DFF", "to": "7C3AED", "shape": "linear", "angle": 135}},
     "gradient:3A8DFF:7C3AED:linear:135", ["gradient", "3A8DFF", "7C3AED", "linear", "135"]),
    ({"kind": "gradient", "gradient": {"from": "000000", "to": "101935", "shape": "radial"}},
     "gradient:000000:101935:radial", ["gradient", "000000", "101935", "radial"]),
    ({"kind": "accent"}, "accent", ["follow-accent", "on"]),
]
for saved, line, args in SPECS:
    check("spec of %s" % saved, choice.spec(saved) == line, choice.spec(saved))
    check("argv of %r" % line, choice.argv(line) == args, str(choice.argv(line)))
check("a broken color is the image choice", choice.spec({"kind": "color", "color": "nope", "path": "/p.jpg"}) == "/p.jpg")
check("unknown kind is an image", choice.kind({"kind": "video"}) == "image")
check("retired solid path is its color", choice.canonical(choice.OFFICIAL + "zeta-solid-purple.jpg") == "color:7C3AED")
check("retired solid path restores the color", choice.argv(choice.OFFICIAL + "zeta-solid-white.jpg") ==
      ["color", "FFFFFF"])
check("other official path is kept", choice.canonical(choice.OFFICIAL + "zeta-rays.jpg") ==
      choice.OFFICIAL + "zeta-rays.jpg")

# the accent: the user's choice, not the rendered one
os.makedirs(os.path.join(TMP, ".config", "zeta"), exist_ok=True)
with open(os.path.join(TMP, ".config", "zeta", "accent"), "w") as f:
    f.write("#c8102e\n")
check("accent kind draws the accent", choice.resolve({"kind": "accent"}) == ("color", "C8102E"))
check("backdrop of a color", choice.backdrop({"kind": "color", "color": "F3EBDD"}) == "#F3EBDD")
check("backdrop of a gradient is the middle", choice.backdrop(
    {"kind": "gradient", "gradient": {"from": "000000", "to": "FFFFFF", "shape": "radial"}}) == "#808080")
check("no backdrop for an image", choice.backdrop({"path": "/w.jpg"}) is None)

from system import desktop_look  # noqa: E402
check("labels: dark ink on cream", desktop_look.is_light(choice.backdrop({"kind": "color", "color": "F3EBDD"})))
check("labels: light ink on midnight", not desktop_look.is_light(choice.backdrop({"kind": "color", "color": "101935"})))

svg = choice.gradient_svg({"from": "000000", "to": "FFFFFF", "shape": "linear", "angle": 90}, 1920, 1080)
check("linear 90: left to right across the width", 'x1="0.0" y1="540.0" x2="1920.0" y2="540.0"' in svg, svg)
svg = choice.gradient_svg({"from": "000000", "to": "FFFFFF", "shape": "linear", "angle": 180}, 1920, 1080)
check("linear 180: top to bottom", 'x1="960.0" y1="0.0" x2="960.0" y2="1080.0"' in svg, svg)
svg = choice.gradient_svg({"from": "101935", "to": "7C3AED", "shape": "radial"}, 1920, 1080)
check("radial reaches the corners", 'r="1101.5"' in svg and 'stop-color="#101935"' in svg, svg)
check("file name says choice and size", choice.gradient_file_name(
    {"from": "000000", "to": "FFFFFF", "shape": "radial"}, 2560, 1440) ==
    "wallpaper-gradient-000000-FFFFFF-radial-2560x1440.png")

# ================================================================ zeta-wallpaper
ZW = load_command("zeta-wallpaper")
CONF = ZW.CONF
check("same file for both", CONF == choice.CONF == os.path.join(TMP, ".config", "zeta", "wallpaper.json"))


def write(d):
    with open(CONF, "w") as f:
        json.dump(d, f)


def saved():
    with open(CONF) as f:
        return json.load(f)


def wallpaper(*args):
    """zeta-wallpaper in this process: (exit code, stdout)."""
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
        rc = ZW.main(["zeta-wallpaper"] + list(args))
    return rc, out.getvalue()


ZW.apply = lambda: 0          # no swaybg here

# migration of the retired solid JPGs, idempotent
write({"path": ZW.OFFICIAL_WALLPAPERS + "zeta-solid-green.jpg", "name": "zeta-solid-green.jpg",
       "mode": "fill", "release": ZW.RELEASE})
saves = []
real_save = ZW.save
ZW.save = lambda d: (saves.append(dict(d)), real_save(d))
d = ZW.load()
check("retired solid green becomes the color", d == {"kind": "color", "color": "4CC94A", "mode": "fill",
                                                     "release": ZW.RELEASE}, str(d))
check("saved once", len(saves) == 1 and saved() == d, str(saves))
ZW.load()
ZW.load()
check("migration again: nothing written", len(saves) == 1, str(saves))
write({"path": ZW.OFFICIAL_WALLPAPERS + "zeta-solid-black.jpg", "name": "zeta-solid-black.jpg"})
d = ZW.load()
check("5.0 file without release: release and color in one save",
      d.get("kind") == "color" and d.get("color") == "000000" and d.get("release") == ZW.RELEASE
      and len(saves) == 2, str(d))
write({"path": ZW.OFFICIAL_WALLPAPERS + "zeta-pyramid-blue.jpg", "name": "zeta-pyramid-blue.jpg"})
check("4.0 release wallpaper still dropped", "path" not in ZW.load())
write({"path": "/home/u/cat.png", "name": "cat.png", "release": ZW.RELEASE})
n = len(saves)
check("own image untouched", ZW.load() == {"path": "/home/u/cat.png", "name": "cat.png", "release": ZW.RELEASE}
      and len(saves) == n)
ZW.save = real_save

# the commands
write({"release": ZW.RELEASE, "mode": "fit"})
rc, _o = wallpaper("color", "#8a9a5b")
check("color", rc == 0 and saved() == {"release": ZW.RELEASE, "mode": "fit", "kind": "color",
                                        "color": "8A9A5B", "recent": ["8A9A5B"]}, str(saved()))
check("get prints the spec and the mode", wallpaper("get") == (0, "color:8A9A5B\nfit\n"), str(wallpaper("get")))
check("bad color refused, choice kept", wallpaper("color", "salvia")[0] == 1 and saved()["color"] == "8A9A5B")
rc, _o = wallpaper("gradient", "3A8DFF", "7C3AED", "linear", "45")
check("gradient", rc == 0 and saved()["gradient"] == {"from": "3A8DFF", "to": "7C3AED", "shape": "linear",
                                                       "angle": 45}
      and saved()["recent"] == ["3A8DFF", "7C3AED", "8A9A5B"], str(saved()))
check("gradient get", wallpaper("get")[1].startswith("gradient:3A8DFF:7C3AED:linear:45\n"))
check("bad gradient refused", wallpaper("gradient", "3A8DFF")[0] == 1 and
      wallpaper("gradient", "3A8DFF", "7C3AED", "spiral")[0] == 1)
rc, _o = wallpaper("gradient", "000000", "101935", "radial")
check("radial gradient", rc == 0 and saved()["gradient"] == {"from": "000000", "to": "101935", "shape": "radial"})
rc, _o = wallpaper("follow-accent", "on")
check("follow the accent", rc == 0 and saved()["kind"] == "accent" and wallpaper("get")[1] == "accent\nfit\n",
      str(saved()))
rc, _o = wallpaper("follow-accent", "off")
check("stop following: the same color stays", rc == 0 and saved()["kind"] == "color"
      and saved()["color"] == "C8102E", str(saved()))
rc, _o = wallpaper("follow-accent", "off")
check("off again: nothing changes", rc == 0 and saved()["color"] == "C8102E")
check("follow-accent needs on or off", wallpaper("follow-accent")[0] == 1)
image = os.path.join(TMP, "cat.png")
with open(image, "wb") as f:
    f.write(b"\x89PNG fake")
rc, _o = wallpaper("set", image, "center")
check("an image clears the color", rc == 0 and "kind" not in saved() and "color" not in saved()
      and saved()["name"] == "cat.png" and saved()["mode"] == "center" and saved()["recent"][0] == "000000",
      str(saved()))
rc, _o = wallpaper("color", "FFFFFF")
rc, _o = wallpaper("reset")
check("reset: the release wallpaper, recent kept", rc == 0 and "kind" not in saved() and "path" not in saved()
      and saved()["recent"][0] == "FFFFFF", str(saved()))
check("unknown command: usage", wallpaper("paint")[0] == 1)

# what swaybg is given
check("swaybg: a color alone", ZW.swaybg_args({"kind": "color", "color": "8A9A5B"}) == ["-c", "#8A9A5B"])
check("swaybg: the accent", ZW.swaybg_args({"kind": "accent"}) == ["-c", "#C8102E"])
check("swaybg: image with a black border", ZW.swaybg_args({"path": image, "mode": "fit"}) ==
      ["-m", "fit", "-c", "#000000", "-i", image])
check("swaybg: missing image and no release wallpaper here", ZW.swaybg_args({"path": "/gone.jpg"}) is None)

renders = []


def fake_rsvg(cmd, input=None, **_k):
    renders.append(input)
    if cmd != ["rsvg-convert"]:
        raise OSError("unexpected")
    return subprocess.CompletedProcess(cmd, 0, b"PNG-" + input[:20], b"")


g = {"kind": "gradient", "gradient": {"from": "000000", "to": "101935", "shape": "radial"}}
os.makedirs(ZW.CACHE, exist_ok=True)
old = os.path.join(ZW.CACHE, "wallpaper-gradient-111111-222222-radial-1920x1080.png")
keep = os.path.join(ZW.CACHE, "other-file")
for p in (old, keep):
    open(p, "w").close()
with mock.patch.object(ZW.subprocess, "run", fake_rsvg), \
        mock.patch.object(ZW, "screen_size", lambda: (2560, 1440)):
    args = ZW.swaybg_args(g)
    picture = os.path.join(ZW.CACHE, "wallpaper-gradient-000000-101935-radial-2560x1440.png")
    check("swaybg: the gradient picture", args == ["-m", "fill", "-c", "#000000", "-i", picture], str(args))
    check("picture written", open(picture, "rb").read().startswith(b"PNG-<svg"))
    check("older gradient picture removed, other files kept", not os.path.exists(old) and os.path.exists(keep))
    ZW.swaybg_args(g)
    check("made once per choice", len(renders) == 1, str(len(renders)))


def broken_rsvg(cmd, **_k):
    raise subprocess.CalledProcessError(1, cmd)


with mock.patch.object(ZW.subprocess, "run", broken_rsvg), mock.patch.object(ZW, "screen_size", lambda: (800, 600)):
    check("no picture: the first color", ZW.swaybg_args(g) == ["-c", "#000000"])

from system import hypr_ipc  # noqa: E402
MONITORS = [{"width": 1920, "height": 1080, "transform": 0}, {"width": 2560, "height": 1440, "transform": 1}]
with mock.patch.object(hypr_ipc, "request_json", lambda *_a, **_k: MONITORS):
    check("screen size: the largest, rotated", ZW.screen_size() == (1440, 2560), str(ZW.screen_size()))
with mock.patch.object(hypr_ipc, "request_json", lambda *_a, **_k: None):
    check("screen size: fallback", ZW.screen_size() == ZW.FALLBACK_SCREEN)

# ================================================================ catalog and palette
check("palette: 24 colors", len(wallpapers.PALETTE) == 24, str(len(wallpapers.PALETTE)))
check("palette: valid and unique", len({c for c, _n in wallpapers.PALETTE}) == 24 and
      all(choice.hex6(c) == c for c, _n in wallpapers.PALETTE))
check("palette: ends with the five accents", [c for c, _n in wallpapers.PALETTE[-5:]] ==
      ["3A8DFF", "C8102E", "4CC94A", "7C3AED", "FFFFFF"])
check("palette: every color has voice names", all(c in wallpapers._COLORS["colors"] for c, _n in wallpapers.PALETTE))
check("no solid JPG in the catalog", not any(f.startswith("zeta-solid") for f, _n, _s in wallpapers.CATALOG))
folder = os.path.join(CHROOT, "usr", "share", "zeta", "wallpapers")
files = sorted(f for f in os.listdir(folder) if f.endswith(".jpg"))
thumbs = sorted(f for f in os.listdir(os.path.join(folder, "thumbnails")) if f.endswith(".jpg"))
check("image: 18 wallpapers, each with its thumbnail, all in the catalog",
      len(files) == 18 and files == thumbs and sorted(f for f, _n, _s in wallpapers.CATALOG) == files,
      str(files))
check("no search names for removed files", set(wallpapers._DATA["search_names"]) ==
      {f for f, _n, _s in wallpapers.CATALOG})
check("describe a color", wallpapers.describe("color:8A9A5B") == "Sage green (solid color)")
check("describe an unnamed color", wallpapers.describe("color:123456") == "#123456 (solid color)")
check("describe a gradient", wallpapers.describe("gradient:3A8DFF:7C3AED:linear:135") ==
      "Gradient from Blue to Purple")
check("describe the accent", wallpapers.describe("accent") == "Accent color (follows the accent)")
check("an image is not described", wallpapers.describe("/usr/share/zeta/wallpapers/zeta-rays.jpg") is None)

for text, want in DATA["requests"].items():
    got = wallpapers.color_request(text)
    check("request %r" % text, (got.spec if got else None) == want, got and got.spec)
r = wallpapers.color_request("blue and purple gradient")
check("request carries its arguments and name", r.argv == ["gradient", "3A8DFF", "7C3AED", "linear", "135"]
      and r.name == "Gradient from Blue to Purple")

# ================================================================ ZETA
from intelligence.agent import capabilities as C  # noqa: E402
from intelligence.agent import cap_undo  # noqa: E402
from intelligence.agent.understanding import understanding  # noqa: E402

check("Undo reads the same file", cap_undo.WALLPAPER_CONF == CONF)


def fake_run(cmd, timeout=10, input_=None, c_locale=False):
    if cmd and cmd[0] == "zeta-wallpaper":
        rc, out = wallpaper(*cmd[1:])
        return rc, out.strip(), ""
    return 1, "", "not here"


for sentence, want in DATA["sentences"].items():
    r = understanding(sentence)
    ok = bool(r) and r[0][0] == "set_wallpaper"
    check("understood: %r" % sentence, ok, str(r))
    if not ok:
        continue
    write({"release": ZW.RELEASE})
    with mock.patch.object(C.S, "run", fake_run):
        es = C.set_wallpaper(r[0][1])
    check("applied: %r" % sentence, es.ok and choice.spec(saved()) == want, "%s %s" % (es.message, saved()))
for sentence, want in DATA["not_colors"].items():
    r = understanding(sentence)
    with mock.patch.object(wallpapers, "FOLDER", folder), \
            mock.patch.object(wallpapers, "THUMBNAILS", os.path.join(folder, "thumbnails")):
        found = wallpapers.search(r[0][1]["image"]) if r and r[0][0] == "set_wallpaper" else None
    check("still an image: %r" % sentence, wallpapers.color_request(r[0][1]["image"]) is None
          and os.path.basename(found or "") == want, str(r))

# Undo: from a gradient back to a color, and to a retired solid saved by 5.1
cap_undo.RUN = fake_run
write({"release": ZW.RELEASE, "kind": "color", "color": "8A9A5B"})
state = cap_undo._before_wallpaper({})
check("Undo keeps the color", state == {"previous": "color:8A9A5B"}, str(state))
wallpaper("gradient", "3A8DFF", "7C3AED")
undo = cap_undo._after_wallpaper({}, None, state)
check("Undo entry", undo["previous"] == "color:8A9A5B" and undo["left"] == "gradient:3A8DFF:7C3AED:linear:135",
      str(undo))
es = cap_undo._op_wallpaper(undo)
check("Undo brings the color back", es.ok and choice.spec(saved()) == "color:8A9A5B", es.message)
es = cap_undo._op_wallpaper({"previous": ZW.OFFICIAL_WALLPAPERS + "zeta-solid-blue.jpg", "left": "color:8A9A5B"})
check("Undo to a retired 5.1 solid: its color", es.ok and choice.spec(saved()) == "color:3A8DFF", es.message)
wallpaper("follow-accent", "on")
es = cap_undo._op_wallpaper({"previous": "", "left": "accent"})
check("Undo to the release wallpaper", es.ok and choice.spec(saved()) == "", es.message)
es = cap_undo._op_wallpaper({"previous": "color:8A9A5B", "left": "accent"})
check("Undo refused after another change", not es.ok)

import shutil  # noqa: E402

shutil.rmtree(TMP, ignore_errors=True)
print("OK wallpaper colors: %d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
