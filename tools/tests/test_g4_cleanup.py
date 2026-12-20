#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for the 6.0 cleanup G4 (from the AUD-5 review, no visible change):

  - lighter start: ZETA's window does not build the first start's
    introduction nor load the speech model, speech_text and voice_mood until
    they are needed; the resident Desktop loads system.download at the first
    drop only;
  - one copy of the shared helpers: popup.command_socket (zeta-minimize,
    zeta-switcher, zeta-emergency), i18n.minutes_label (Settings › Power and
    cap_settings), system.meminfo_gb (resources and the two engine runners),
    displays.exact (zeta-display-scale), ui/model_group.py (the two optional
    model groups of Settings › AI), settings_pages._modify_connection;
  - the functions only the tests used are gone.

No GTK: gi is a stand-in (recorded widgets, or a module that answers
anything for the import checks).

    python3 tools/tests/test_g4_cleanup.py
"""
import ast
import json
import os
import socket
import stat
import subprocess
import sys
import tempfile
import types

HERE = os.path.dirname(os.path.abspath(__file__))
CHROOT = os.path.normpath(os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot"))
ZETA = os.path.join(CHROOT, "usr", "lib", "zeta")
BIN = os.path.join(CHROOT, "usr", "local", "bin")
LIBEXEC = os.path.join(CHROOT, "usr", "libexec")
sys.path.insert(0, ZETA)
os.environ.setdefault("ZETA_I18N_DATA", os.path.join(CHROOT, "usr", "share", "zeta", "i18n-data"))
for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES"):
    os.environ.pop(name, None)
os.environ["LANG"] = "en_US.UTF-8"
TMP = tempfile.mkdtemp(prefix="zeta-g4-test-")

passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
        print("OK  ", name)
    else:
        failed += 1
        print("FAIL", name, detail)


def source(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def defined(path):
    return {n.name for n in ast.walk(ast.parse(source(path)))
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}


# ============================================================ the lighter start
# a gi that answers anything: the programs import, nothing is drawn
STUB = os.path.join(TMP, "stub")
os.makedirs(os.path.join(STUB, "gi"))
os.makedirs(os.path.join(STUB, "cairo"))
with open(os.path.join(STUB, "cairo", "__init__.py"), "w") as f:
    f.write("def __getattr__(name):\n    return type(name, (), {})\n")
with open(os.path.join(STUB, "gi", "__init__.py"), "w") as f:
    f.write("def require_version(*a, **k): pass\ndef require_foreign(*a, **k): pass\n")
with open(os.path.join(STUB, "gi", "repository.py"), "w") as f:
    f.write('''import sys, types
class _Meta(type):
    def __getattr__(cls, name):
        if name.startswith("__"): raise AttributeError(name)
        return _make(name)
    def __call__(cls, *a, **k): return _Inst()
    def __or__(cls, o): return cls
    __ror__ = __or__
class _Inst:
    def __getattr__(self, n):
        if n.startswith("__"): raise AttributeError(n)
        return _Inst()
    def __call__(self, *a, **k): return _Inst()
    def __or__(self, o): return self
    __ror__ = __or__
    def __iter__(self): return iter(())
    def __bool__(self): return False
    def __int__(self): return 0
    def __index__(self): return 0
_cache = {}
def _make(name):
    if name not in _cache:
        _cache[name] = _Meta(name, (object,), {})
    return _cache[name]
class _Mod(types.ModuleType):
    def __getattr__(self, name):
        if name.startswith("__"): raise AttributeError(name)
        return _make(name)
def __getattr__(name):
    mod = _Mod("gi.repository." + name)
    sys.modules["gi.repository." + name] = mod
    return mod
''')
PROBE = '''import json, runpy, sys
before = set(sys.modules)
sys.argv = [sys.argv[1]]
runpy.run_path(sys.argv[0], run_name="not_main")
print(json.dumps(sorted(set(sys.modules) - before)))
'''


def modules_at_start(program):
    env = dict(os.environ, PYTHONPATH=STUB + os.pathsep + ZETA)
    p = subprocess.run([sys.executable, "-c", PROBE, os.path.join(BIN, program)], env=env,
                       capture_output=True, text=True, timeout=60)
    try:
        return set(json.loads(p.stdout.strip().splitlines()[-1]))
    except (ValueError, IndexError):
        return {"<failed: %s>" % p.stderr.strip()[-300:]}


core_mods = modules_at_start("zeta-core")
check("zeta-core imports (stand-in GTK)", "intelligence.speech" in core_mods, sorted(core_mods)[:3])
for late in ("core.welcome_ui", "core.firstrun", "core.greeting", "intelligence.voice",
             "intelligence.speech_text", "intelligence.voice_mood"):
    check("zeta-core: %s is not loaded at start" % late, late not in core_mods)
desk_mods = modules_at_start("zeta-desktop")
check("zeta-desktop imports (stand-in GTK)", "system.context_menu" in desk_mods, sorted(desk_mods)[:3])
check("zeta-desktop: system.download only at the first drop", "system.download" not in desk_mods)

core = source(os.path.join(BIN, "zeta-core"))
check("zeta-core: no speech model loaded when the window opens", "_prepare_voice" not in core
      and "voice.preload()" not in core.split("def start_welcome")[0])
check("zeta-core: the introduction is built by --welcome only",
      "self.welcome = None" in core and "GLib.idle_add(win.start_welcome)" in core
      and "WelcomeRun(self)" in core.split("def start_welcome")[1].split("\n    def ")[0])
check("zeta-core: every use of the introduction allows for none",
      core.count("self.welcome.") == core.count("self._welcome_active() and self.welcome.typed")
      + core.count("self.welcome is not None and self.welcome.active()")
      + core.count("self.welcome.skip()") + core.count("self.welcome.closing()")
      + core.count("self.welcome.stop_listening()") + core.count("return self.welcome.start()"))
check("zeta-core: the microphone says «Getting ready…» while the model loads",
      'tr("Getting ready…"))' in core and "voice.loaded()" in core)

from intelligence import speech, voice  # noqa: E402
check("voice: nothing loaded before the first recording", voice.loaded() is False
      and voice.status()["loaded"] is False)
conv = source(os.path.join(ZETA, "intelligence", "conversation.py"))
listen = conv.split("    def _listen(self, done)")[1].split("\n    def ")[0]
check("conversation: she says she listens once the model is in memory",
      listen.index("voice.preload()") < listen.index('self._set_state("listening")'))
check("conversation: the model loads while the first answer is given",
      "threading.Thread(target=voice.preload" in conv.split("    def _open(self)")[1].split("\n    def ")[0])
check("speech: speech_text and voice_mood load with the first reply",
      "intelligence.speech_text" not in core_mods and hasattr(speech, "Stream")
      and "\nfrom .speech_text" not in source(speech.__file__)
      and "\nfrom . import voice_mood" not in source(speech.__file__))
check("speech: the cleaning still works", speech._clean("**Hello** `x = 1` world.", "en").strip() != "")

# ============================================================ one copy of each helper
# --- popup.command_socket: the three resident panels
from ui import popup  # noqa: E402

watched = []
fake_glib = types.SimpleNamespace(PRIORITY_HIGH=-100, IO_IN=1,
                                  io_add_watch=lambda fd, prio, cond, fn: watched.append((fd, prio, cond, fn)))
sys.modules["gi.repository"] = types.SimpleNamespace(GLib=fake_glib)
path = os.path.join(TMP, "panel.sock")
open(path, "w").close()                                   # a stale file is replaced
got = []
sock = popup.command_socket(path, lambda *a: got.append(a))
check("command socket: a datagram socket at the path, 0600",
      stat.S_ISSOCK(os.stat(path).st_mode) and stat.S_IMODE(os.stat(path).st_mode) == 0o600
      and sock.type == socket.SOCK_DGRAM)
check("command socket: non-blocking, watched on the main loop",
      sock.gettimeout() == 0.0 and watched and watched[0][0] == sock.fileno() and watched[0][1] == -100)
client = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
client.sendto(b"open", path)
check("command socket: a command arrives", sock.recv(64) == b"open")
client.close()
sock.close()
del sys.modules["gi.repository"]
for program in ("zeta-minimize", "zeta-switcher", "zeta-emergency"):
    text = source(os.path.join(BIN, program))
    check("%s: listens through popup.command_socket" % program,
          "popup.command_socket(SOCK, self._receive)" in text and ".bind(SOCK)" not in text)

# --- i18n.minutes_label: Settings › Power and ZETA's answers
from i18n import minutes_label  # noqa: E402

check("minutes: never", minutes_label(0) == "Never")
check("minutes: one minute", minutes_label(1) == "1 minute")
check("minutes: whole hours", minutes_label(60) == "1 hour" and minutes_label(120) == "2 hours")
check("minutes: not whole hours", minutes_label(90) == "90 minutes" and minutes_label(45) == "45 minutes")
for rel in ("ui/power_page.py", "intelligence/agent/cap_settings.py"):
    p = os.path.join(ZETA, rel)
    check("%s: uses i18n.minutes_label" % rel, "minutes_label(" in source(p)
          and not {"duration_label", "_minutes_label"} & defined(p))

# --- system.meminfo_gb: resources and the engine runners
import system  # noqa: E402
from intelligence import resources  # noqa: E402

meminfo = os.path.join(TMP, "meminfo")
with open(meminfo, "w") as f:
    f.write("MemTotal:       8000000 kB\nMemFree:  100 kB\nMemAvailable:   2097152 kB\n")
check("meminfo: a field in GB", system.meminfo_gb("MemAvailable", meminfo) == 2.0)
check("meminfo: missing field or file is 0", system.meminfo_gb("Nope", meminfo) == 0.0
      and system.meminfo_gb("MemTotal", os.path.join(TMP, "none")) == 0.0)
saved = resources.MEMINFO
resources.MEMINFO = meminfo
check("resources: still reads MEMINFO", resources.available_memory_gb() == 2.0
      and abs(resources.total_memory_gb() - 8000000 / 1048576) < 1e-9)
resources.MEMINFO = saved
for runner in ("zeta-ai-engine", "zeta-colibri-engine"):
    text = source(os.path.join(LIBEXEC, runner))
    check("%s: free memory through system.meminfo_gb" % runner,
          'meminfo_gb("MemAvailable") < SHORT_GB' in text and "available_gb" not in defined(os.path.join(LIBEXEC, runner)))

# --- displays.exact: zeta-display-scale
from system import displays  # noqa: E402

check("zeta-display-scale: the scale rule of system/displays.py",
      "from system.displays import exact" in source(os.path.join(BIN, "zeta-display-scale"))
      and "exact" not in defined(os.path.join(BIN, "zeta-display-scale"))
      and displays.exact(1920, 1080, 1.5) and not displays.exact(1366, 768, 1.5))

# --- settings_pages: IPv4 and IPv6 apply through one method
sp = os.path.join(ZETA, "ui", "settings_pages.py")
check("settings_pages: one nmcli modify for IPv4 and IPv6",
      source(sp).count('"nmcli", "connection", "modify"') == 1 and "_modify_connection" in defined(sp))

# --- ui/model_group.py: the optional models of Settings › AI, driven with recorded widgets


class _W:
    def __init__(self, *a, **kw):
        self.kw, self.children, self.handlers = kw, [], {}
        self.visible = kw.get("visible", True)
        self.sensitive, self.text, self.fraction, self.subtitle = True, "", None, kw.get("subtitle")
        self.responses, self.presented = [], False

    def add(self, child):
        self.children.append(child)

    add_suffix = add

    def connect(self, signal, fn, *args):
        self.handlers[signal] = (fn, args)

    def emit(self, signal, *extra):
        fn, args = self.handlers[signal]
        fn(self, *extra, *args)

    def set_visible(self, v):
        self.visible = v

    def set_sensitive(self, v):
        self.sensitive = v

    def set_text(self, t):
        self.text = t

    def set_fraction(self, f):
        self.fraction = f

    def pulse(self):
        pass

    def set_subtitle(self, t):
        self.subtitle = t

    def set_title(self, t):
        self.kw["title"] = t

    def set_active(self, v):
        self.kw["active"] = v

    def get_active(self):
        return self.kw.get("active", False)

    def add_response(self, key, label):
        self.responses.append(key)

    def set_response_appearance(self, *a):
        pass

    def present(self, _root):
        self.presented = True

    def get_root(self):
        return None


dialogs = []


def _dialog(**kw):
    d = _W(**kw)
    dialogs.append(d)
    return d


repo = types.ModuleType("gi.repository")
repo.Gtk = types.SimpleNamespace(Button=_W, ProgressBar=_W, Align=types.SimpleNamespace(CENTER=0))
repo.Adw = types.SimpleNamespace(PreferencesGroup=_W, ActionRow=_W, SwitchRow=_W, AlertDialog=_dialog,
                                 ResponseAppearance=types.SimpleNamespace(DESTRUCTIVE=2))
repo.GLib = types.SimpleNamespace(idle_add=lambda fn, *a: fn(*a))
repo.Gio = types.SimpleNamespace()
gi_mod = types.ModuleType("gi")
gi_mod.require_version = lambda *a: None
gi_mod.repository = repo
sys.modules["gi"] = gi_mod
sys.modules["gi.repository"] = repo
for name in [m for m in sys.modules if m.startswith("ui.") and m != "ui.popup"]:
    del sys.modules[name]

from ui import model_group  # noqa: E402
from intelligence import ollama_manager as og  # noqa: E402

model_group.bg = lambda work, done=None: done(work()) if done else work()
calls = []
og.download = lambda model, progress, stop: (calls.append(("download", model, stop())), progress("half", 0.5),
                                             (True, "Downloaded."))[2]
og.remove = lambda model: (calls.append(("remove", model)), (True, "Removed."))[1]
toasts, refreshed, after = [], [], []
mg = model_group.ModelGroup("m:1b", "Title", "Text", toasts.append)
mg.connect(lambda: refreshed.append(1), lambda progress: after.append(("downloaded", progress is mg.progress)),
           lambda out: after.append(("removed", out)), "Gone?")
check("model group: the row, Download, Remove and the progress row",
      mg.group.children == [mg.row, mg.progress_row] and mg.row.children == [mg.get, mg.remove]
      and mg.progress_row.children == [mg.bar, mg.cancel] and not mg.progress_row.visible
      and refreshed == [1])
mg.cancel.emit("clicked")
check("model group: Cancel asks the download to stop", mg.stop is True)
mg.get.emit("clicked")
check("model group: Download starts afresh, runs, then the page's step",
      calls[-1] == ("download", "m:1b", False) and after == [("downloaded", True)])
check("model group: after the download the toast, the refresh, the button back",
      toasts == ["Downloaded."] and refreshed == [1, 1] and mg.get.sensitive and not mg.progress_row.visible
      and (mg.bar.text, mg.bar.fraction) == ("half", 0.5))
og.download = lambda model, progress, stop: (False, "No room.")
mg.get.emit("clicked")
check("model group: a failed download only tells", toasts[-1] == "No room." and len(after) == 1)
mg.remove.emit("clicked")
d = dialogs[-1]
check("model group: Remove asks first", d.presented and d.responses == ["no", "yes"]
      and d.kw.get("body") == "Gone?" and calls[-1] != ("remove", "m:1b"))
d.emit("response", "no")
check("model group: «Cancel» removes nothing", calls[-1] != ("remove", "m:1b"))
d.emit("response", "yes")
check("model group: «Remove» removes, then the page's step and the toast",
      calls[-1] == ("remove", "m:1b") and after[-1] == ("removed", (True, "Removed."))
      and toasts[-1] == "Removed.")

from intelligence import vision  # noqa: E402
from search import semantic  # noqa: E402
from ui import semantic_settings, vision_settings  # noqa: E402

vision.vision_model = lambda: ""
g = vision_settings.build_group(toasts.append)
check("vision group: built on the shared group, Download shown",
      isinstance(g, _W) and g.children[0].children[0].visible and not g.children[0].children[1].visible)
semantic.installed = lambda: True
semantic.load_config = lambda: {"paused": False}
semantic.progress = lambda: (3, 10)
model_group.bg = lambda work, done=None: done(work()) if done else work()
semantic_settings._in_thread = model_group.bg
g = semantic_settings.build_group(toasts.append)
prepare = g.children[2]
check("semantic group: the switch under the shared rows, its progress shown",
      len(g.children) == 3 and prepare.visible and prepare.subtitle == "Documents ready: 3 of 10"
      and prepare.get_active())

# ============================================================ dead code is gone
GONE = {"core/firstrun.py": "should_run", "intelligence/models.py": "supports_tools",
        "intelligence/tidy.py": "folder_name", "search/semantic.py": "dequantize",
        "system/restore_points.py": "to_prune"}
for rel, name in GONE.items():
    check("%s: %s (only the tests used it) is gone" % (rel, name), name not in defined(os.path.join(ZETA, rel)))
check("search/semantic.py: cosine (only the tests used it) is gone",
      "cosine" not in defined(os.path.join(ZETA, "search", "semantic.py")))

print("\ntest_g4_cleanup: %d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
