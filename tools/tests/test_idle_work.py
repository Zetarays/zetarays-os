#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Less work on an idle desktop (5.1 optimization pass):

- zeta-index: the hourly pass skips the walk over every folder while the
  watcher keeps the index fresh, at most 6 hours in a row, and never while
  work waits for a later pass (OCR allowance spent, old PDFs to read again);
- zeta-workspaces: Waybar is signalled in-process (no pkill per event), its
  pid remembered and checked, /proc searched again only after a restart;
- zeta-watchdog: the bar processes are counted without starting anything,
  and the full zeta-bar check only runs when needed or every 10 minutes;
- system/editor_mode.py: the text editor follower lives inside zeta-minimize
  (no resident process of its own); zeta-session no longer starts it.

    python3 tools/tests/test_idle_work.py
"""
import importlib.machinery
import importlib.util
import os
import signal
import subprocess
import sys
import tempfile
import time
import types
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
CHROOT = os.path.abspath(os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot"))
sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))
os.environ.setdefault("ZETA_I18N_DATA", os.path.join(CHROOT, "usr", "share", "zeta", "i18n-data"))
TMP = tempfile.mkdtemp(prefix="zeta-idle-work-")
os.environ["HOME"] = TMP
os.environ["LANG"] = "C"
for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES"):
    os.environ.pop(name, None)

if not hasattr(signal, "SIGRTMIN"):       # macOS: the Linux value, for the tests only
    signal.SIGRTMIN = 34
passed = failed = 0


def check(name, cond, detail=None):
    global passed, failed
    if cond:
        passed += 1
    else:
        failed += 1
        print("FAIL", name, "" if detail is None else detail)


def load_script(path, name):
    loader = importlib.machinery.SourceFileLoader(name, path)
    spec = importlib.util.spec_from_loader(name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


BIN = os.path.join(CHROOT, "usr", "local", "bin")

# ======================================================================= zeta-index
ZI = load_script(os.path.join(BIN, "zeta-index"), "zeta_index_test")
I = ZI.indexer
os.makedirs(str(I.CACHE), exist_ok=True)
calls = []


def fake_reindex(full=False, report=None):
    calls.append(full)
    if report is not None:
        report["pending"] = PENDING[0]
    return {"added": 0, "updated": 0, "removed": 0}


PENDING = [False]
WATCHER = [True]


class _Lock:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def run_hourly(argv=("zeta-index",)):
    env = dict(os.environ, INVOCATION_ID="x")
    with mock.patch.dict(os.environ, env), \
            mock.patch.object(I, "reindex", fake_reindex), \
            mock.patch.object(I, "run_lock", lambda: _Lock()), \
            mock.patch.object(I, "status", lambda: {"building": False}), \
            mock.patch.object(ZI, "_watcher_active", lambda: WATCHER[0]), \
            mock.patch.object(ZI, "_start_watcher", lambda: None), \
            mock.patch.object(ZI, "_from_hourly_unit", lambda: True), \
            mock.patch("builtins.print"):
        return ZI.main(list(argv))


stamp = str(ZI.WALK_STAMP)
if os.path.exists(stamp):
    os.unlink(stamp)
calls.clear()
run_hourly()
check("index: no stamp yet, the hour walks", calls == [False], calls)
check("index: a complete pass leaves the stamp", os.path.exists(stamp))
calls.clear()
run_hourly()
check("index: watcher on, recent walk: skipped", calls == [], calls)
WATCHER[0] = False
run_hourly()
check("index: watcher off: walks", calls == [False], calls)
WATCHER[0] = True
calls.clear()
old = time.time() - ZI.WALK_EVERY_WITH_WATCHER - 60
os.utime(stamp, (old, old))
run_hourly()
check("index: after 6 hours it walks anyway", calls == [False], calls)
future = time.time() + 3600
os.utime(stamp, (future, future))
calls.clear()
run_hourly()
check("index: a stamp in the future (clock moved back) is not trusted", calls == [False], calls)
PENDING[0] = True
os.unlink(stamp)                             # the pass after the stamp expired
calls.clear()
run_hourly()
check("index: work left for later removes the stamp", calls == [False] and not os.path.exists(stamp))
calls.clear()
run_hourly()
check("index: and the next hour walks again", calls == [False], calls)
PENDING[0] = False
run_hourly()
calls.clear()
run_hourly(("zeta-index", "--full"))
check("index: --full always walks", calls == [True], calls)
calls.clear()
with mock.patch.object(I, "reindex", fake_reindex), mock.patch.object(I, "run_lock", lambda: _Lock()), \
        mock.patch.object(ZI, "_watcher_active", lambda: True), \
        mock.patch.object(ZI, "_start_watcher", lambda: None), mock.patch("builtins.print"), \
        mock.patch.dict(os.environ, {}, clear=False):
    os.environ.pop("INVOCATION_ID", None)
    ZI.main(["zeta-index"])
check("index: run by hand it always walks", calls == [False], calls)
# started from another service (VMware Tools, a user unit): INVOCATION_ID is
# set, but it is not the hourly unit, so it walks (5.1 VMware run, SPOT-04)
calls.clear()
with mock.patch.object(I, "reindex", fake_reindex), mock.patch.object(I, "run_lock", lambda: _Lock()), \
        mock.patch.object(I, "status", lambda: {"building": False}), \
        mock.patch.object(ZI, "_watcher_active", lambda: True), \
        mock.patch.object(ZI, "_start_watcher", lambda: None), mock.patch("builtins.print"), \
        mock.patch.dict(os.environ, {"INVOCATION_ID": "vmtoolsd"}):
    ZI.main(["zeta-index"])
check("index: started from another service it walks", calls == [False], calls)
cg = tempfile.NamedTemporaryFile("w", delete=False, suffix=".cgroup")
cg.write("0::/user.slice/user-1000.slice/user@1000.service/app.slice/zeta-index.service\n")
cg.close()
real_open = open


def open_cgroup(path, *a, **k):
    return real_open(cg.name if path == "/proc/self/cgroup" else path, *a, **k)


with mock.patch("builtins.open", open_cgroup):
    check("index: the hourly unit is recognised by its cgroup", ZI._from_hourly_unit())
with real_open(cg.name, "w") as f:
    f.write("0::/system.slice/open-vm-tools.service\n")
with mock.patch("builtins.open", open_cgroup):
    check("index: another service is not the hourly unit", not ZI._from_hourly_unit())
os.unlink(cg.name)
semantic_calls = []
fake_semantic = types.SimpleNamespace(update_todo_flag=lambda: semantic_calls.append(1))
with mock.patch.dict(sys.modules, {"search.semantic": fake_semantic}):
    import search
    with mock.patch.object(search, "semantic", fake_semantic, create=True):
        calls.clear()
        run_hourly()
check("index: a skipped hour still updates the search-by-meaning flag",
      calls == [] and semantic_calls == [1], (calls, semantic_calls))

# reindex reports pending work (the real function, on a small home)
home = tempfile.mkdtemp(prefix="zeta-idle-home-")
docs = os.path.join(home, "Documents")
os.makedirs(docs)
with open(os.path.join(docs, "a.txt"), "w") as f:
    f.write("hello world")
cache = os.path.join(home, ".cache", "zeta")
os.makedirs(cache)
from pathlib import Path  # noqa: E402
with mock.patch.object(I, "CACHE", Path(cache)), mock.patch.object(I, "DB", Path(cache) / "index.db"), \
        mock.patch.object(I, "STATE", Path(cache) / "index-state.json"), \
        mock.patch.object(I, "LOCK", Path(cache) / "index.lock"), \
        mock.patch.object(I, "ordered_roots", lambda: [(docs, False)]), \
        mock.patch.object(I, "on_ac_power", lambda: True):
    rep = {}
    I.reindex(report=rep)
    check("reindex: the first pass is never complete (first build)", rep.get("pending") is True, rep)
    rep = {}
    I.reindex(report=rep)
    check("reindex: an ordinary pass with nothing left is complete", rep.get("pending") is False, rep)
    with mock.patch.object(I, "_index_one", lambda *a: "later"):
        with open(os.path.join(docs, "b.txt"), "w") as f:
            f.write("more")
        rep = {}
        I.reindex(report=rep)
    check("reindex: a file left for later makes it pending", rep.get("pending") is True, rep)
    stats = I.reindex()
    check("reindex: without report the result is unchanged", set(stats) == {"added", "updated", "removed"}, stats)

# ======================================================================= zeta-workspaces
WS = load_script(os.path.join(BIN, "zeta-workspaces"), "zeta_workspaces_idle_test")
check("workspaces: no pkill left", "pkill" not in open(os.path.join(BIN, "zeta-workspaces")).read()
      .split("def signal_bar")[1].replace("«pkill", ""))
killed, scans = [], []
alive = {111}


def fake_is_bar(pid):
    return pid in alive


def fake_find():
    scans.append(1)
    return sorted(alive)


with mock.patch.object(WS, "_is_my_waybar", fake_is_bar), mock.patch.object(WS, "_find_bars", fake_find), \
        mock.patch.object(WS.os, "kill", lambda pid, sig: killed.append((pid, sig))):
    WS._bar_pids = []
    WS.signal_bar(10)
    WS.signal_bar(12)
    check("workspaces: /proc searched once, then the pid is remembered", len(scans) == 1, scans)
    check("workspaces: SIGRTMIN+n to the bar",
          killed == [(111, signal.SIGRTMIN + 10), (111, signal.SIGRTMIN + 12)], killed)
    alive.clear()
    alive.add(222)                          # the bar was restarted
    killed.clear()
    WS.signal_bar(14)
    check("workspaces: a restarted bar is found again", len(scans) == 2 and killed == [(222, signal.SIGRTMIN + 14)],
          (scans, killed))
    alive.clear()
    killed.clear()
    WS.signal_bar(10)
    check("workspaces: no bar, no signal and no error", killed == [])
with mock.patch.object(WS.os, "listdir", side_effect=OSError("no /proc")):
    check("workspaces: no /proc: nothing found, no exception", WS._find_bars() == [])
with mock.patch.object(WS.os, "kill", side_effect=ProcessLookupError()), \
        mock.patch.object(WS, "_is_my_waybar", lambda pid: True):
    WS._bar_pids = [333]
    try:
        WS.signal_bar(10)
        ok = True
    except OSError:
        ok = False
    check("workspaces: a bar gone between check and signal is ignored", ok)
check("workspaces: only this user's bar", "st_uid == os.getuid()" in open(os.path.join(BIN, "zeta-workspaces")).read())
ran = []
t = WS._after(0.01, lambda: ran.append(1))
t.join(1)
check("workspaces: _after runs a function", ran == [1])

# ======================================================================= zeta-watchdog
WD = os.path.join(BIN, "zeta-watchdog")
wd = open(WD).read()
check("watchdog: bash syntax", subprocess.run(["bash", "-n", WD]).returncode == 0)
loop = wd.split("while true; do", 1)[1]
check("watchdog: the full bar check is not every minute any more",
      "count_mine waybar" in loop and "round % 100" in loop and "$BAR_SUSPECT" in loop)
check("watchdog: the count needs no subshell", "$(count_mine" not in wd)
fn = wd.split("count_mine() {", 1)[1].split("\n}", 1)[0]
if os.path.isdir("/proc/self"):
    script = ("mine() { return 0; }\npid_alive() { return 0; }\ncount_mine() {" + fn +
              "\n}\ncount_mine definitely-not-running-zz\necho $COUNT\n")
    out = subprocess.run(["bash", "-c", script], capture_output=True, text=True).stdout.strip()
    check("watchdog: count_mine counts nothing that is not running", out == "0", out)

# ======================================================================= editor mode
from system import editor_mode  # noqa: E402
check("editor: schemes", editor_mode.SCHEMES == {"light": "zeta-paper", "dark": "zeta-night"})
session = open(os.path.join(BIN, "zeta-session")).read()
check("editor: no resident follower in the session", "follow-editor" not in session)
mini = open(os.path.join(BIN, "zeta-minimize")).read()
check("editor: zeta-minimize runs the follower", "editor_mode.watch()" in mini and "self._editor" in mini)


class FakeSettings:
    def __init__(self, variant):
        self.values = {"style-variant": variant, "style-scheme": "x"}
        self.handlers = []

    def get_string(self, k):
        return self.values[k]

    def set_string(self, k, v):
        self.values[k] = v

    def connect(self, sig, fn):
        self.handlers.append((sig, fn))


class FakeSource:
    def __init__(self, have):
        self.have = have

    def lookup(self, name, _rec):
        return object() if self.have else None


def fake_gio(have, settings):
    return types.SimpleNamespace(
        SettingsSchemaSource=types.SimpleNamespace(get_default=lambda: FakeSource(have)),
        Settings=types.SimpleNamespace(new=lambda _name: settings))


written = []
with mock.patch.object(editor_mode, "_remember", lambda v: written.append(v)):
    st = FakeSettings("dark")
    gi_repo = types.SimpleNamespace(Gio=fake_gio(True, st))
    with mock.patch.dict(sys.modules, {"gi.repository": gi_repo, "gi": types.SimpleNamespace(repository=gi_repo)}):
        got = editor_mode.watch()
    check("editor: a forced dark mode becomes the black page", got is st and written == ["dark"] and
          st.values == {"style-variant": "follow", "style-scheme": "zeta-night"}, (written, st.values))
    check("editor: listens to the key", st.handlers and st.handlers[0][0] == "changed::style-variant")
    st.values["style-variant"] = "light"
    st.handlers[0][1](st, "style-variant")
    check("editor: the light button becomes the white page", written[-1] == "light" and
          st.values == {"style-variant": "follow", "style-scheme": "zeta-paper"}, st.values)
    st.values["style-variant"] = "follow"
    st.handlers[0][1](st, "style-variant")
    check("editor: follow is left alone", written == ["dark", "light"])
    gi_repo2 = types.SimpleNamespace(Gio=fake_gio(False, None))
    with mock.patch.dict(sys.modules, {"gi.repository": gi_repo2, "gi": types.SimpleNamespace(repository=gi_repo2)}):
        check("editor: not installed: nothing", editor_mode.watch() is None)
with mock.patch.dict(os.environ, {"HOME": TMP}):
    target = os.path.join(TMP, ".config", "zeta", "editor-theme")
    with mock.patch.object(editor_mode, "CHOICE", target):
        editor_mode._remember("light")
    check("editor: the choice is saved where Settings reads it", open(target).read() == "light")

# ======================================================================= zeta-panels
import re  # noqa: E402
panels_src = open(os.path.join(BIN, "zeta-panels")).read()
check("panels: executable", os.access(os.path.join(BIN, "zeta-panels"), os.X_OK))
check("panels: python syntax", compile(panels_src, "zeta-panels", "exec") is not None)
order = re.search(r"^PANELS = \((.*?)\)", panels_src, re.M | re.S).group(1)
names = re.findall(r'"(zeta-[a-z-]+)"', order)
check("panels: all five", sorted(names) == sorted(["zeta-launcher", "zeta-control-center", "zeta-power-menu",
                                                     "zeta-search", "zeta-clipboard"]), names)
check("panels: the launcher and search come after the shared panel style",
      max(names.index("zeta-control-center"), names.index("zeta-power-menu"), names.index("zeta-clipboard"))
      < min(names.index("zeta-launcher"), names.index("zeta-search")), names)
for mark in ("ZETA_LAYER_PRELOADED", "ZETA_LAUNCHER_PRELOADED", "ZETA_SEARCH_PRELOADED"):
    check("panels: the module re-exec mark %s is set" % mark, mark in panels_src)
for prog in names:
    src = open(os.path.join(BIN, prog)).read()
    check("panels: %s has start_hidden" % prog, "def start_hidden(self" in src)
    check("panels: %s main part only when run as a program" % prog,
          re.search(r'^if __name__ == "__main__":\n    sys.exit\(App\(\).run', src, re.M) is not None)


def css_of(prog):
    src = open(os.path.join(BIN, prog)).read()
    i = src.index("\nCSS = ")
    return src[i:src.index('"""', src.index('"""', i) + 3)]


for prog in ("zeta-launcher", "zeta-search"):
    css = re.sub(r"/\*.*?\*/", "", css_of(prog), flags=re.S)
    bare = []
    for block in re.finditer(r"([^{}]+)\{", css):
        for sel in block.group(1).split(","):
            sel = " ".join(sel.split()).replace('CSS = """', "").strip()
            if sel and not sel.startswith(("window.", ".")):
                bare.append(sel)
    check("panels: %s has no bare element rule (it would restyle the other panels)" % prog, not bare, bare)
check("panels: the launcher's search field has its own class",
      'add_css_class("zeta-launcher-search")' in open(os.path.join(BIN, "zeta-launcher")).read()
      and ".zeta-search {" not in css_of("zeta-launcher"))
session = open(os.path.join(BIN, "zeta-session")).read()
check("panels: the session starts zeta-panels, then the single panels if it ends",
      re.search(r"\( sleep 6\n  zeta-panels >/dev/null 2>&1\n.*\n  for p in zeta-launcher", session) is not None)

# popup: one base style per process, every color provider reloaded together
from ui import popup  # noqa: E402


class FakeProvider:
    def __init__(self):
        self.loads = []

    def load_from_path(self, path):
        self.loads.append(("path", path))

    def load_from_string(self, text):
        self.loads.append(("string", text[:20]))


added = []
fake_gtk = types.SimpleNamespace(
    CssProvider=FakeProvider,
    StyleContext=types.SimpleNamespace(add_provider_for_display=lambda d, p, prio: added.append((p, prio))),
    STYLE_PROVIDER_PRIORITY_APPLICATION=600,
    Settings=types.SimpleNamespace(get_default=lambda: types.SimpleNamespace(set_property=lambda *a: None)))
fake_gdk = types.SimpleNamespace(Display=types.SimpleNamespace(get_default=lambda: "display"))
gi_repo = types.SimpleNamespace(Gtk=fake_gtk, Gdk=fake_gdk)
with mock.patch.dict(sys.modules, {"gi.repository": gi_repo, "gi": types.SimpleNamespace(repository=gi_repo)}), \
        mock.patch.object(popup, "_colors", None), mock.patch.object(popup, "_style", None), \
        mock.patch.object(popup, "_extra", []), mock.patch.object(popup, "_color_providers", []), \
        mock.patch.object(popup, "_refresh_icons", lambda: None):
    popup.load_css(".cc-a { }")
    popup.load_css(".pm-b { }")
    popup.load_css(".qp-c { }")
    check("popup: colors and base style once, then one provider per panel", len(added) == 5, added)
    check("popup: the panels' own rules after the base (later wins)",
          [prio for _p, prio in added] == [600, 601, 601, 601, 601])
    launcher_colors = FakeProvider()
    popup.follow_theme(launcher_colors, "@define-color accent #000;")
    check("popup: a new provider is loaded at once", len(launcher_colors.loads) == 1)
    check("popup: and registered with the others", len(popup._color_providers) == 2)
    before = [len(p.loads) for p, _d in popup._color_providers]
    with mock.patch.object(popup, "_theme_stamp", lambda: ("changed",)):
        popup.follow_theme()
    after = [len(p.loads) for p, _d in popup._color_providers]
    check("popup: a theme change reloads every color provider of the process",
          all(a == b + 1 for a, b in zip(after, before)), (before, after))
    with mock.patch.object(popup, "_theme_stamp", lambda: ("changed",)):
        popup.follow_theme(launcher_colors)
    check("popup: no reload while the theme is the same", [len(p.loads) for p, _d in popup._color_providers] == after)
    with mock.patch.object(popup, "_theme_stamp", lambda: ("again",)), \
            mock.patch.object(popup, "_is_light", lambda: True):
        popup.reload()
    check("popup: reload() reloads them all", [len(p.loads) for p, _d in popup._color_providers] ==
          [a + 1 for a in after])

print("test_idle_work: %d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
