# SPDX-License-Identifier: GPL-3.0-or-later
"""Where ZETA's code is, for the computer benches (not shipped in the image).

setup(lib, data) puts ZETA's modules (usr/lib/zeta) on sys.path and its
language data in ZETA_I18N_DATA, and gives the process a temporary HOME so
nothing the session writes (actions.log, learned routines, speeds) lands
in the real one. Call it before importing anything of ZETA."""
import hashlib
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(HERE, "..", ".."))
CHROOT = os.path.join(ROOT, "live-build", "config", "includes.chroot")
LIB = os.path.join(CHROOT, "usr", "lib", "zeta")
DATA = os.path.join(CHROOT, "usr", "share", "zeta", "i18n-data")
SHOTS = os.path.join(ROOT, *json.load(open(os.path.join(HERE, "fixtures.json"), encoding="utf-8"))["_shots"])
WATCHED = ("intelligence/agent/computer.py", "intelligence/agent/cap_computer.py",
           "intelligence/agent/computer_memory.py", "system/computer_io.py")


def shown(path: str) -> str:
    """A path as written into a result: relative to the source tree, or
    only its last folders for a copy elsewhere (no home or temporary
    folder of the machine that ran the bench goes into a public file)."""
    rel = os.path.relpath(path, ROOT)
    if not rel.startswith(".."):
        return rel
    return os.path.join("(copy)", *path.rstrip(os.sep).split(os.sep)[-2:])


def setup(lib: str = "", data: str = "") -> dict:
    if lib and not os.path.isabs(lib) and not os.path.exists(lib):
        lib = os.path.join(ROOT, lib)          # a path read back from a result
    lib = os.path.abspath(lib or LIB)
    data = os.path.abspath(data or (os.path.join(os.path.dirname(lib), "i18n-data")
                                    if lib != LIB and os.path.isdir(os.path.join(os.path.dirname(lib), "i18n-data"))
                                    else DATA))
    sys.path.insert(0, lib)
    os.environ["ZETA_I18N_DATA"] = data
    home = os.path.realpath(tempfile.mkdtemp(prefix="zeta-computer-bench-"))
    os.environ["HOME"] = home
    os.environ["XDG_DATA_HOME"] = os.path.join(home, ".local", "share")
    os.environ["XDG_CONFIG_HOME"] = os.path.join(home, ".config")
    os.environ["XDG_STATE_HOME"] = os.path.join(home, ".local", "state")
    os.environ["XDG_RUNTIME_DIR"] = home
    for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES"):
        os.environ.pop(name, None)
    os.environ["LANG"] = "C"
    return {"lib": lib, "data": data, "home": home, "code": code_state(lib)}


def code_state(lib: str) -> dict:
    """md5, size and change time of the session's files: which code a
    result was measured on."""
    out = {}
    for rel in WATCHED:
        p = os.path.join(lib, rel)
        if os.path.exists(p):
            with open(p, "rb") as f:
                body = f.read()
            out[rel] = {"md5": hashlib.md5(body).hexdigest(), "lines": body.count(b"\n"),
                        "mtime": int(os.path.getmtime(p))}
        else:
            out[rel] = None
    return out
