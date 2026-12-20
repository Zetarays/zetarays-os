#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for the transparency level (6.0): usr/lib/zeta/system/transparency.py,
the values zeta-appearance writes for the notifications, the line zeta-accent
evaluates for colors.css and the terminal, and the terminal templates.

A 5.1 configuration (switch on, no level file) must give exactly the 5.1
values; the switch off (or Reduce transparency) makes every surface solid.

    python3 tools/tests/test_transparency.py
"""
import importlib.machinery
import importlib.util
import os
import re
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
CHROOT = os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot")
ZETA = os.path.abspath(os.path.join(CHROOT, "usr", "lib", "zeta"))
HOME = tempfile.mkdtemp(prefix="zeta-transparency-")
os.environ["HOME"] = HOME
os.environ.pop("HYPRLAND_INSTANCE_SIGNATURE", None)
os.environ.setdefault("ZETA_I18N_DATA", os.path.join(CHROOT, "usr", "share", "zeta", "i18n-data"))
sys.path.insert(0, ZETA)
CFG = os.path.join(HOME, ".config", "zeta")
os.makedirs(CFG)

from system import transparency as T  # noqa: E402

passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
        print("OK", name)
    else:
        failed += 1
        print("FAIL", name, detail)


def put(key, value):
    with open(os.path.join(CFG, key), "w") as f:
        f.write(value)


def drop(key):
    try:
        os.remove(os.path.join(CFG, key))
    except OSError:
        pass


# ---------------------------------------------------------------- the level
import system  # noqa: E402
check("module reads the test home (system.appearance_value)", system.APPEARANCE_DIR == CFG, system.APPEARANCE_DIR)
for good in ("0", "5", "50", "100"):
    check("valid level " + good, T.valid_level(good))
for bad in ("", "-1", "101", "5.5", "abc", " 50", "1e2"):
    check("invalid level %r" % bad, not T.valid_level(bad))

check("no files: switch on", T.is_on())
check("no level file: default", T.level() == T.DEFAULT_LEVEL == 50)
put("transparency-level", "garbage")
check("bad level file: default", T.level() == 50)
put("transparency-level", "80\n")
check("level read with newline", T.level() == 80)
drop("transparency-level")

# ---------------------------------------------------------------- 5.1 look
FIVE_ONE = {("glass", False): "0.78", ("glass", True): "0.82",
            ("surface", False): "0.94", ("surface", True): "0.96",
            ("terminal", False): "0.96", ("terminal", True): "0.96"}
for (surface, light), want in FIVE_ONE.items():
    got = "%.2f" % T.opacity(surface, light)
    check("default %s %s = 5.1" % (surface, "light" if light else "dark"), got == want, got)
check("notifications default = EE (5.1)",
      T.alpha_byte(T.opacity("notification")) == "EE"
      and T.alpha_byte(T.opacity("notification", True)) == "EE")

# ---------------------------------------------------------------- the scale
for surface in T.BASE:
    for light in (False, True):
        values = [T.opacity(surface, light, True, lvl) for lvl in range(0, 101, 5)]
        tag = "%s %s" % (surface, "light" if light else "dark")
        check("level 0 solid: " + tag, values[0] == 1.0, values[0])
        check("more level, less opaque: " + tag,
              all(a > b for a, b in zip(values, values[1:])), values)
        check("level 100 still readable (>= 0.5): " + tag, values[-1] >= 0.5, values[-1])
        check("switch off solid: " + tag, T.opacity(surface, light, False, 100) == 1.0)
check("alpha byte solid", T.alpha_byte(1.0) == "FF")
check("alpha byte clear", T.alpha_byte(0.0) == "00")

# ---------------------------------------------------------------- saved values
check("shell vars default dark",
      T.shell_vars() == "GLASS_A=0.78\nSURFACE_A=0.94\nTERMINAL_A=0.96", T.shell_vars())
check("shell vars default light",
      T.shell_vars(True) == "GLASS_A=0.82\nSURFACE_A=0.96\nTERMINAL_A=0.96", T.shell_vars(True))
put("transparency-level", "100")
check("shell vars at 100", T.shell_vars() == "GLASS_A=0.56\nSURFACE_A=0.88\nTERMINAL_A=0.92",
      T.shell_vars())
check("terminal: the user's choice wins while on", T.terminal(0.8) == 0.8)
check("terminal: system value without a choice", abs(T.terminal() - 0.92) < 1e-9, T.terminal())
put("transparency", "0")
check("switch off: shell vars solid",
      T.shell_vars() == "GLASS_A=1.00\nSURFACE_A=1.00\nTERMINAL_A=1.00", T.shell_vars())
check("switch off: the user's terminal choice is solid too", T.terminal(0.8) == 1.0)
put("transparency", "1")
drop("transparency-level")

# ------------------------------------------- the line zeta-accent evaluates
accent = open(os.path.join(CHROOT, "usr", "local", "bin", "zeta-accent"), encoding="utf-8").read()
m = re.search(r'^eval "\$\(/usr/bin/python3 -c .*?\n.*?\n', accent, re.M | re.S)
check("zeta-accent: eval line found", m is not None)
SNIPPET = (m.group(0) if m else "") + \
    "GLASS_A=${GLASS_A:-1}; SURFACE_A=${SURFACE_A:-1}; TERMINAL_A=${TERMINAL_A:-1}\n"
check("zeta-accent: solid fallback after the eval", SNIPPET.strip().splitlines()[-1] in accent)


def accent_vars(theme, lib=ZETA):
    script = SNIPPET.replace('"/usr/lib/zeta"', '"%s"' % lib)
    out = subprocess.run(["bash", "-c", 'THEME=%s\n%s\necho "$GLASS_A $SURFACE_A $TERMINAL_A"'
                          % (theme, script)], capture_output=True, text=True,
                         env=dict(os.environ, HOME=HOME))
    return out.stdout.strip()


check("zeta-accent dark default", accent_vars("dark") == "0.78 0.94 0.96", accent_vars("dark"))
check("zeta-accent light default", accent_vars("light") == "0.82 0.96 0.96", accent_vars("light"))
put("transparency-level", "0")
check("zeta-accent level 0", accent_vars("dark") == "1.00 1.00 1.00", accent_vars("dark"))
drop("transparency-level")
check("zeta-accent: module missing = solid", accent_vars("dark", "/nonexistent") == "1 1 1",
      accent_vars("dark", "/nonexistent"))
for name in ("GLASS", "SURFACE"):
    check("zeta-accent: %s uses the level in both themes" % name,
          accent.count('%s="rgba(' % name) == 2 and accent.count(",$%s_A)\"" % name) == 2)

# ---------------------------------------------------------------- terminal templates
for theme in ("dark", "light"):
    tpl = open(os.path.join(CHROOT, "usr", "share", "zeta", "terminal", theme + ".ini.in"),
               encoding="utf-8").read()
    out = subprocess.run(["sed", "-e", "s/^alpha=ALPHA$/alpha=0.92/"], input=tpl,
                         capture_output=True, text=True).stdout
    check("template %s: one alpha placeholder" % theme, tpl.count("alpha=ALPHA\n") == 1)
    check("template %s: filled by zeta-accent's sed" % theme,
          "alpha=0.92\n" in out and "ALPHA" not in out)
check("zeta-accent fills the template alpha", 's/^alpha=ALPHA$/alpha=$TERMINAL_A/' in accent)

# ---------------------------------------------------------------- zeta-appearance
path = os.path.join(CHROOT, "usr", "local", "bin", "zeta-appearance")
loader = importlib.machinery.SourceFileLoader("zeta_appearance", path)
spec = importlib.util.spec_from_loader("zeta_appearance", loader)
A = importlib.util.module_from_spec(spec)
loader.exec_module(A)

check("appearance: level key with default 50", A.get("transparency-level") == "50")
put("transparency-level", "300")
check("appearance: out of range level = default", A.get("transparency-level") == "50")
put("transparency-level", "70")
check("appearance: level read", A.get("transparency-level") == "70")
check("appearance: old terminal rewrite is gone", not hasattr(A, "apply_terminal_transparency"))


def mako_background():
    A.apply_notifications()
    text = open(os.path.join(HOME, ".config", "mako", "config"), encoding="utf-8").read()
    return re.search(r"^background-color=(\S+)$", text, re.M).group(1)


drop("transparency-level")
check("5.1 config (on, no level): notifications as in 5.1", mako_background() == "#141416EE",
      mako_background())
put("theme", "light")
check("5.1 config light: notifications as in 5.1", mako_background() == "#FFFFFFEE",
      mako_background())
put("theme", "dark")
put("transparency-level", "0")
check("level 0: solid notifications", mako_background() == "#141416FF", mako_background())
put("transparency-level", "100")
check("level 100: notifications", mako_background() == "#141416DD", mako_background())
put("transparency", "0")
check("switch off: solid notifications", mako_background() == "#141416FF", mako_background())

calls = []
A.apply_hypr_env = lambda: calls.append("hypr")
A.apply_notifications = lambda: calls.append("mako")
A._run = lambda cmd, env=None: calls.append(" ".join(cmd))
A.apply = lambda *a, **k: calls.append("everything")
for key, value in (("transparency", "1"), ("transparency-level", "35")):
    calls.clear()
    rc = A.main(["zeta-appearance", "set", key, value])
    check("set %s: only what transparency needs" % key,
          rc == 0 and calls == ["hypr", "mako", "zeta-accent"], calls)
rc = A.main(["zeta-appearance", "set", "transparency-level", "101"])
check("set: a level over 100 is refused", rc == 1 and A.get("transparency-level") == "35")

import shutil  # noqa: E402

shutil.rmtree(HOME, ignore_errors=True)
print("transparency: %d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
