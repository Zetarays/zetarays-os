#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""FX-UI (19 Dec): the UI bugs the 6.0 screenshot pass found (VM-S, B1-B9).

- B1: in ZETA mode a confirmation card pushed Cancel/Allow and the field
  below a 1280x800 screen. The face gets small while a question is open
  (core/screen.stage_heights) and the card's text scrolls.
- B2: emblem-ok-symbolic is in no shipped icon theme.
- B3/B3b: Adw.ComboRow ellipsized the edition and the Italian mode name.
- B5: Gdk.keyval_from_name("SPACE") is VoidSymbol: «Shift+Super+0xffffff».
- B8: mako draws no action buttons, and critical notifications went away.
- B9: the text-capture card's answer was clipped.
- The two speed estimates (Check This Computer, Settings › AI) disagreed.

GTK is not needed: gi is replaced by a stand-in.

    python3 tools/tests/test_fxui_fixes.py
"""
import os
import re
import sys
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.realpath(os.path.join(HERE, "..", ".."))
IC = os.path.join(ROOT, "live-build", "config", "includes.chroot")
LIB = os.path.join(IC, "usr", "lib", "zeta")
sys.path.insert(0, LIB)
sys.modules.setdefault("gi", mock.MagicMock())
sys.modules.setdefault("gi.repository", mock.MagicMock())

from core import screen  # noqa: E402

passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
        print("ok   " + name)
    else:
        failed += 1
        print("FAIL " + name + ("  " + str(detail) if detail else ""))


def read(*parts):
    with open(os.path.join(IC, *parts), encoding="utf-8") as f:
        return f.read()


# --- B1: the stage shares its height with an open question
# what the stage needs besides the face, the answer and the question text
# (top row, names, state, the "You" pill, the card's title and buttons, the
# bar with its margins), measured on the 1280x800 screenshot: 470 points
OTHER = 470
for w, h in ((1280, 800), (1366, 768), (1280, 720)):
    lay = screen.layout(w, h)
    face, answer, question = screen.stage_heights(h, lay, True)
    idle_face = screen.stage_heights(h, lay, False)[0]
    check("%dx%d: the face is smaller while a question is open" % (w, h), face < idle_face,
          (face, idle_face))
    check("%dx%d: face + question + the rest fit on the screen" % (w, h), face + question + OTHER <= h,
          (face, question, h))
    check("%dx%d: the question text keeps room for a plan of 3 steps" % (w, h), question >= 90, question)
lay = screen.layout(1280, 800)
check("no question: the face keeps the pyramid's height",
      screen.stage_heights(800, lay, False)[0] == lay.pyramid_height)

zm = read("usr", "lib", "zeta", "core", "zeta_mode.py")
check("ZETA mode follows the questions added to its slot", "observe_children" in zm and "self._fit()" in zm)
core = read("usr", "local", "bin", "zeta-core")
start = core.index("def inline():")
inline = core[start:core.index("def show():", start)]
check("the inline confirmation's text scrolls, its buttons stay outside",
      "ScrolledWindow" in inline and "question_height()" in inline
      and inline.index("scroll.set_child(text)") < inline.index("btns = Gtk.Box"))

# --- B2: no icon that the image does not ship
found = []
for top, _dirs, files in os.walk(IC):
    for name in files:
        path = os.path.join(top, name)
        try:
            with open(path, encoding="utf-8") as f:
                if "emblem-ok-symbolic" in f.read():
                    found.append(os.path.relpath(path, IC))
        except (UnicodeDecodeError, OSError):
            pass
check("emblem-ok-symbolic is used nowhere", not found, found)
check("zeta-check's «Ready» uses object-select-symbolic",
      '"ready": ("object-select-symbolic"' in read("usr", "local", "bin", "zeta-check"))
check("«ZETA RAYS is up to date» uses object-select-symbolic",
      'tr("ZETA RAYS is up to date"), action, "object-select-symbolic"'
      in read("usr", "lib", "zeta", "ui", "update_page.py"))

# --- B3 / B3b: whole texts in the two combo rows
enc = read("usr", "lib", "zeta", "ui", "encyclopedia_group.py")
check("the edition is the row's subtitle, whole", "use_subtitle=True" in enc and "set_subtitle_lines(0)" in enc)
check("the edition list shows whole titles", "set_list_factory(whole_text_factory())" in enc)
cu = read("usr", "lib", "zeta", "ui", "computer_use_group.py")
check("the Mode row shows the mode name whole", "mode.set_factory(whole_text_factory())" in cu)
tools = read("usr", "lib", "zeta", "ui", "page_tools.py")
fac = tools[tools.index("def whole_text_factory"):tools.index("def bar_progress")]
body = fac.split('"""')[2]
check("the factory's label neither ellipsizes nor wraps", "Gtk.Label(xalign=0)" in body
      and "ellipsize" not in body and "wrap" not in body)

# --- B5: key names as Hyprland writes them
from ui import shortcuts_group as sg  # noqa: E402

KEYS = {"space": 0x20, "j": 0x6A, "J": 0x4A, "Return": 0xFF0D, "Print": 0xFF61}


def keyval_from_name(name):
    return KEYS.get(name, sg.VOID_SYMBOL)


with mock.patch.object(sg.Gdk, "keyval_from_name", keyval_from_name), \
        mock.patch.object(sg.Gdk, "keyval_to_lower", lambda k: k + 0x20 if 0x41 <= k <= 0x5A else k):
    check("SPACE is the space key", sg.key_value("SPACE") == 0x20, hex(sg.key_value("SPACE")))
    check("J is j", sg.key_value("J") == 0x6A)
    check("RETURN is Return", sg.key_value("RETURN") == 0xFF0D)
    check("PRINT is Print", sg.key_value("PRINT") == 0xFF61)
    check("an unknown name is 0, not VoidSymbol", sg.key_value("NOSUCHKEY") == 0)
    with mock.patch.object(sg.Gtk, "accelerator_get_label", lambda k, m: "label:%x" % k), \
            mock.patch.object(sg.shortcuts, "parse", lambda keys: ({"SUPER", "SHIFT"}, "SPACE")):
        out = sg.label("SUPER + SHIFT + SPACE")
    check("the label is GTK's for the space key", out == "label:20", out)

# --- B8: critical notifications stay; the text says to click
mako = read("etc", "skel", ".config", "mako", "config")
crit = re.search(r"^\[urgency=critical\]\n((?:[^\[\n].*\n)*)", mako, re.M)
check("mako: critical notifications have no timeout", crit and "default-timeout=0" in crit.group(1),
      crit and crit.group(1))
check("mako: the critical section comes before the modes",
      mako.index("[urgency=critical]") < mako.index("[mode=do-not-disturb]"))
check("mako: Do Not Disturb still lets critical ones through",
      "[mode=do-not-disturb urgency=critical]" in mako and "max-history" in mako)
upd = read("usr", "libexec", "zeta-update-check")
check("the notification says to click it",
      'tr("Click this notification to go back to before the update.")' in upd)
check("the click is still the default action", '"default=" + tr("Go back to before the update")' in upd)
import glob  # noqa: E402
for lang in ("it", "en"):
    for path in glob.glob(os.path.join(ROOT, ".cache", "v60", "manual", lang, "07-*.html")):
        with open(path, encoding="utf-8") as f:
            lines = f.read().split("\n")
        at = [i for i, line in enumerate(lines) if 'data-shot="update-check-notify"' in line]
        para = lines[at[0] - 1] if at else ""
        check("manual %s: the notification is clicked, the button is in Settings" % lang,
              para.lower().count("click") >= 2 and "</b> button opens" not in para, para[:120])

print("\n%d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
