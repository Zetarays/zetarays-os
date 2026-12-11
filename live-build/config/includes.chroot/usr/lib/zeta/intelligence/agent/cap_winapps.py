# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA Core capabilities: Windows programs (5.0).

  run_windows_program(file?)      confirm: «install this Windows program»,
                                  «open setup.exe». Without a name: the newest
                                  .exe or .msi in Downloads or on the Desktop.
                                  When Wine (or its 32-bit part) is missing the
                                  confirmation shows what gets installed and
                                  its size, and the install runs in a terminal
                                  (pkexec asks for the password); afterwards
                                  the file opens again. With Wine the file runs
                                  in its own prefix (/usr/libexec/zeta-wine
                                  install), and a notification tells what is in
                                  the app menu.
  install_wine(bits?)             confirm: Wine from the system's sources, the
                                  size shown first; bits "64" leaves out the
                                  32-bit part on amd64.
  list_windows_programs()         read: the Windows programs set up here, with
                                  the space each one takes.
  remove_windows_program(program) confirm: its processes end, its menu entries
                                  go, its prefix goes to the Trash (refused in
                                  guest mode).
  windows_help(topic)             read: how Windows programs work here
                                  ("programs"), games and Steam ("games",
                                  "steam"): Steam is explained, never installed,
                                  and no software source is turned on.

The logic is in intelligence/winapps.py; the words in i18n-data/winapps.json.
understand() is the local rule (agent/understanding.py). Installing and
removing cannot be undone and keep asking for confirmation.
"""
from __future__ import annotations

import os
import re

from i18n import ntr, tr
from i18n_data import load

from . import state as S
from .capabilities import Outcome, capabilities

_W = load("winapps")
_R = {k: re.compile(_W[k]) for k in ("run_file", "run_this", "list", "remove", "remove_named",
                                     "install_wine", "help_programs", "help_steam")}
_GAMES = re.compile(_W["help_games"])
RECENT_DAYS = 7          # «this .exe»: one downloaded or saved in the last week


def _wa():
    from .. import winapps
    return winapps


# ================================================================ the local rule
def understand(t):
    """(capability, arguments) or None. `t` as understanding.py gives it:
    lowercase, no accents, polite words removed."""
    t = " ".join((t or "").replace("’", "'").split()).strip(" .,:;!?")
    if not t:
        return None
    if _R["help_steam"].search(t):
        return "windows_help", {"topic": "steam"}
    if _GAMES.search(t):
        return "windows_help", {"topic": "games"}
    if _R["help_programs"].search(t):
        return "windows_help", {"topic": "programs"}
    m = _R["install_wine"].fullmatch(t)
    if m:
        return "install_wine", ({"bits": "32"} if m.group("bits") else {})
    if _R["list"].fullmatch(t):
        return "list_windows_programs", {}
    m = _R["remove"].fullmatch(t)
    if m:
        return "remove_windows_program", ({"program": m.group("program").strip()}
                                          if m.group("program") else {})
    m = _R["remove_named"].fullmatch(t)
    if m and _wa().find_program(m.group("program")):
        return "remove_windows_program", {"program": m.group("program").strip()}
    m = _R["run_file"].fullmatch(t)
    if m:
        return "run_windows_program", {"file": m.group("file").strip()}
    if _R["run_this"].fullmatch(t):
        return "run_windows_program", {}
    return None


# ================================================================ run / install a program
def _the_file(args):
    """(path, None) or (None, Outcome)."""
    from . import capabilities as C
    name = (args.get("file") or "").strip()
    if name:
        path, err = C._single_item(name)
        if err:
            return None, err
        return path, None
    import time
    folders = [d for d in (C.folder_of("downloads"), C.folder_of("desktop")) if d]
    path = _wa().latest_windows_file(folders, since=time.time() - RECENT_DAYS * 86400)
    if not path:
        return None, Outcome(False, tr("Which file? I found no .exe or .msi downloaded in the last days. "
                                       "Tell me its name, or double-click it."))
    return path, None


def _check_run(args):
    W = _wa()
    path, err = _the_file(args)
    if err:
        return err
    if not os.path.isfile(path):
        return Outcome(False, tr("“{name}” isn't a file.").format(name=os.path.basename(path)))
    info = W.inspect(path)
    st = W.state()
    p = W.plan(info, st)
    if p["action"] == "unsupported":
        return Outcome(False, W.refusal_text(p))
    args["_path"], args["_plan"] = path, p
    if p["action"] == "install":
        args["_sizes"] = W.plan_sizes(p)
    return None


def _preview_run(args):
    W = _wa()
    p, path = args.get("_plan") or {}, args.get("_path") or args.get("file", "")
    base = os.path.basename(path)
    if p.get("action") == "install":
        return W.offer_text(p, args.get("_sizes") or {}) + " " + \
            tr("Then “{file}” opens again.").format(file=base)
    try:
        where = W.prefix_path(W.program_name(path)).replace(S.HOME, "~", 1)
    except ValueError:
        where = W.ROOT.replace(S.HOME, "~", 1)
    return tr("Run the Windows program “{file}” in its own space ({path}). Run only programs you "
              "trust.").format(file=base, path=where)


@capabilities("run_windows_program", "Runs or installs a Windows program (.exe or .msi file) with Wine, "
              "each one in its own space; installs Wine first if needed.",
              {"file": "the .exe or .msi file (optional)"}, risk="confirm", check=_check_run,
              preview=_preview_run)
def run_windows_program(args):
    if "_plan" not in args:
        err = _check_run(args)
        if err:
            return err
    W = _wa()
    p, path = args["_plan"], args["_path"]
    if p["action"] == "install":
        argv = W.install_wine_argv(p, then_open=path)
        if not argv:
            return Outcome(False, tr("I couldn't prepare the installation of Wine."))
        S.launch(argv)
        return Outcome(True, tr("The installation of Wine started in a terminal: it asks for your password. "
                                "Then “{file}” opens again.").format(file=os.path.basename(path)),
                       {"in_progress": True})
    S.launch([W.HELPER, "install", path])
    return Outcome(True, tr("“{file}” is starting in its own space. When it ends, a notification tells "
                            "you what is in the app menu.").format(file=os.path.basename(path)),
                   {"in_progress": True, "path": path})


# ================================================================ Wine itself
def _check_wine(args):
    W = _wa()
    st = W.state()
    p = W.wine_plan(st, "64" if str(args.get("bits", "")).strip() == "64" else "")
    if p["action"] == "run":
        return Outcome(True, tr("Wine is already installed: double-click a .exe or .msi file to run it."))
    if p["action"] == "unsupported":
        return Outcome(False, tr("Wine from the system isn't available for this kind of processor."))
    args["_plan"], args["_sizes"] = p, W.plan_sizes(p)
    return None


@capabilities("install_wine", "Installs Wine, which runs Windows programs (asks for the password).",
              {"bits": "64 to leave out the 32-bit part (optional)"}, risk="confirm", check=_check_wine,
              preview=lambda a: _wa().offer_text(a.get("_plan") or {}, a.get("_sizes") or {}))
def install_wine(args):
    if "_plan" not in args:
        err = _check_wine(args)
        if err:
            return err
    argv = _wa().install_wine_argv(args["_plan"])
    if not argv:
        return Outcome(False, tr("I couldn't prepare the installation of Wine."))
    S.launch(argv)
    return Outcome(True, tr("The installation of Wine started in a terminal: it asks for your password, and "
                            "a notification tells you how it went."), {"in_progress": True})


# ================================================================ the programs set up here
@capabilities("list_windows_programs", "Lists the Windows programs installed with Wine.", {}, risk="read")
def list_windows_programs(args):
    W = _wa()
    progs = W.list_programs()
    if not progs:
        return Outcome(True, tr("There are no Windows programs installed here."))
    from ..repair import tree_size
    parts = []
    for m in progs:
        size, _n = tree_size(W.prefix_path(m["name"]), limit=2_000_000)
        parts.append(tr("{name} ({size})").format(name=m.get("label") or m["name"], size=W.size_text(size)))
    return Outcome(True, ntr("One Windows program: {list}.", "{n} Windows programs: {list}.",
                             len(parts)).format(n=len(parts), list=", ".join(parts)),
                   {"programs": [m["name"] for m in progs]})


def _check_remove(args):
    from .. import guest
    if guest.active():
        return Outcome(False, guest.refusal(), {"log": "guest mode"})
    W = _wa()
    progs = W.list_programs()
    if not progs:
        return Outcome(False, tr("There are no Windows programs installed here."))
    words = (args.get("program") or "").strip()
    if not words:
        if len(progs) == 1:
            m = progs[0]
        else:
            return Outcome(False, tr("Which one? The Windows programs here are: {list}.").format(
                list=", ".join(x.get("label") or x["name"] for x in progs)))
    else:
        m = W.find_program(words)
        if m is None:
            return Outcome(False, tr("There's no Windows program called “{name}”. The ones here are: "
                                     "{list}.").format(name=words, list=", ".join(
                                         x.get("label") or x["name"] for x in progs)))
    args["_name"] = m["name"]
    args["_removal"] = W.removal_plan(m["name"])
    return None


@capabilities("remove_windows_program", "Removes a Windows program installed with Wine (its folder goes to "
              "the Trash).", {"program": "the program's name"}, risk="confirm", check=_check_remove,
              preview=lambda a: _wa().removal_text(a["_removal"]) if a.get("_removal") else "")
def remove_windows_program(args):
    if "_name" not in args:
        err = _check_remove(args)
        if err:
            return err
    W = _wa()
    apps = _registry_apps(args["_removal"]["entries"])
    ok, message = W.remove(args["_name"])
    if ok:
        _forget_apps(apps)
    return Outcome(ok, message)


def _registry_apps(entries):
    """The app registry's view of the menu entries (read before they go):
    their Dock icons and Desktop shortcuts are cleaned up afterwards."""
    try:
        import sys
        if "/usr/lib/zeta" not in sys.path:
            sys.path.insert(0, "/usr/lib/zeta")
        from system import applications as reg
    except Exception:  # noqa: BLE001 - no GTK here: nothing to clean up
        return []
    out = []
    for p in entries:
        a = reg.find(os.path.basename(p))
        if a is not None:
            out.append(a)
    return out


def _forget_apps(apps):
    if not apps:
        return
    from system import applications as reg
    for a in apps:
        try:
            reg.after_uninstall(a)
        except Exception:  # noqa: BLE001 - the Dock or the Desktop must not stop the answer
            pass


# ================================================================ help
@capabilities("windows_help", "How to use Windows programs and games here (Wine, Steam).",
              {"topic": "programs, games or steam"}, risk="read")
def windows_help(args):
    W = _wa()
    topic = (args.get("topic") or "programs").strip().lower()
    st = W.state()
    if topic in ("games", "steam"):
        from system import packages
        text = W.steam_text(st, packages.repository())
        if topic == "games":
            text = tr("Simple Windows games run like any Windows program: double-click their installer.") + \
                " " + text
        return Outcome(True, text)
    return Outcome(True, W.programs_help(st))
