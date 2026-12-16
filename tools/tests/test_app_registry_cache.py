#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""When the app registry (usr/lib/zeta/system/applications.py) reads every
.desktop file again: only when an app folder or hidden-apps.json changes,
not when any other setting is saved in ~/.config/zeta (the search panel
asks for the list at every key typed).

A small stand-in for GLib replaces PyGObject: only _signature() is tested.

    python3 tools/tests/test_app_registry_cache.py
"""
import os
import sys
import tempfile
import time
import types

HERE = os.path.dirname(os.path.abspath(__file__))
CHROOT = os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot")
sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))
os.environ.setdefault("ZETA_I18N_DATA", os.path.join(CHROOT, "usr", "share", "zeta", "i18n-data"))
TMP = tempfile.mkdtemp(prefix="zeta-apps-cache-")
os.environ["HOME"] = TMP
os.environ["LANG"] = "C"
for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES"):
    os.environ.pop(name, None)
USER_DATA = os.path.join(TMP, ".local", "share")
SYSTEM_DATA = os.path.join(TMP, "usr", "share")
for d in (USER_DATA, SYSTEM_DATA):
    os.makedirs(os.path.join(d, "applications"))
CFG = os.path.join(TMP, ".config", "zeta")
os.makedirs(CFG)


class _Anything:
    def __getattr__(self, name):
        return _Anything()

    def __call__(self, *a, **k):
        return _Anything()


GLib = types.SimpleNamespace(
    get_user_data_dir=lambda: USER_DATA,
    get_system_data_dirs=lambda: [SYSTEM_DATA],
    get_user_special_dir=lambda which: None,
    UserDirectory=types.SimpleNamespace(DIRECTORY_DOWNLOAD=1, DIRECTORY_DESKTOP=2),
    Error=Exception,
)
gi = types.ModuleType("gi")
gi.require_version = lambda *a: None
repo = types.ModuleType("gi.repository")
repo.GLib = GLib
repo.Gio = _Anything()
sys.modules.update({"gi": gi, "gi.repository": repo})

from system import applications as A  # noqa: E402

failed = 0


def check(name, cond, detail=""):
    global failed
    print(("ok    " if cond else "FAIL  ") + name + ("" if cond else "  " + repr(detail)))
    if not cond:
        failed += 1


def later():
    time.sleep(0.02)          # a new mtime even on file systems with coarse times


check("the registry looks at the XDG app folders",
      [d for d, _t in A._signature()][:2] == [os.path.join(USER_DATA, "applications"),
                                             os.path.join(SYSTEM_DATA, "applications")])
s0 = A._signature()
later()
with open(os.path.join(CFG, "theme.tmp"), "w") as f:
    f.write("dark\n")
os.replace(os.path.join(CFG, "theme.tmp"), os.path.join(CFG, "theme"))   # an atomic save
check("another setting saved in ~/.config/zeta: the app list stays valid", A._signature() == s0)
later()
A._write_hidden({"foot.desktop"})
s1 = A._signature()
check("hidden-apps.json created: the list is read again", s1 != s0)
later()
A._write_hidden({"foot.desktop", "thunar.desktop"})
s2 = A._signature()
check("hidden-apps.json changed: the list is read again", s2 != s1)
later()
os.remove(A.HIDDEN_APPS_FILE)
check("hidden-apps.json removed: the list is read again", A._signature() != s2)
s3 = A._signature()
later()
with open(os.path.join(USER_DATA, "applications", "new.desktop"), "w") as f:
    f.write("[Desktop Entry]\nName=New\nExec=true\nType=Application\n")
check("an app installed in a folder: the list is read again", A._signature() != s3)

print("%d failed" % failed)
sys.exit(1 if failed else 0)
