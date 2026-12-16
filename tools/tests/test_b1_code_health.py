#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for the 5.1 code health pack (idea #24, no visible change):

  - system.locked: read, change and save a file as one step across
    processes (M9), used by registry.update_settings and others;
  - agent.state.fold: the one accent and case folding, byte-identical to
    the copies it replaced (inbox, news, cap_family, cap_inbox, cap_terminal
    and state.norm itself);
  - providers.base.local_request / local_json: the one Ollama client;
  - system.notify / notify_command: one wrapper, one fixed app name;
  - speech.say: the generation counter (M7), a Stop pressed while the voice
    starts is no longer lost;
  - memory.save_turn: a failure is logged once, not swallowed;
  - the fixed ".tmp" names are gone from the converted files.

No network, no synthesizer, no notification daemon: everything is faked.

    python3 tools/tests/test_b1_code_health.py
"""
import contextlib
import io
import json
import os
import re
import sys
import tempfile
import threading
import time
import unicodedata

HERE = os.path.dirname(os.path.abspath(__file__))
CHROOT = os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot")
ZETA = os.path.join(CHROOT, "usr", "lib", "zeta")
sys.path.insert(0, ZETA)
os.environ.setdefault("ZETA_I18N_DATA", os.path.join(CHROOT, "usr", "share", "zeta", "i18n-data"))
for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES"):
    os.environ.pop(name, None)
os.environ["LANG"] = "C"
TMP = tempfile.mkdtemp(prefix="zeta-b1-")
os.environ["HOME"] = TMP
os.environ["XDG_RUNTIME_DIR"] = TMP
os.environ["XDG_CONFIG_HOME"] = os.path.join(TMP, ".config")

passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
    else:
        failed += 1
        print("FAIL", name, detail)


# ================================================================ system.locked
import system  # noqa: E402

counter = os.path.join(TMP, "counter.json")
system.atomic_write(counter, json.dumps({"n": 0}))


def bump(times):
    for _ in range(times):
        with system.locked(counter):
            with open(counter) as f:
                n = json.load(f)["n"]
            time.sleep(0.001)               # a reader in between would lose a change
            system.atomic_write(counter, json.dumps({"n": n + 1}))


threads = [threading.Thread(target=bump, args=(20,)) for _ in range(6)]
for t in threads:
    t.start()
for t in threads:
    t.join()
with open(counter) as f:
    check("locked: no change lost with 6 writers", json.load(f)["n"] == 120)
check("locked: the lock is a hidden file next to it",
      os.path.exists(os.path.join(TMP, ".counter.json.lock")))
pid = os.fork()
if pid == 0:                                  # a second process: the same lock
    try:
        bump(30)
    finally:
        os._exit(0)
bump(30)
os.waitpid(pid, 0)
with open(counter) as f:
    check("locked: no change lost between two processes", json.load(f)["n"] == 180)
with system.locked(os.path.join(TMP, "no-such-folder", "deeper", "x.json")) as lk:
    check("locked: a missing folder is made", lk.fd is not None)
ro = os.path.join(TMP, "readonly")
os.makedirs(ro)
os.chmod(ro, 0o500)
try:
    with system.locked(os.path.join(ro, "x.json")) as lk:
        ran = True
    check("locked: no lock possible, the work still runs", ran and lk.fd is None)
finally:
    os.chmod(ro, 0o700)

from intelligence import registry  # noqa: E402

registry.save_settings({"a": 1})
got = registry.update_settings(lambda s: s.update(b=2))
check("update_settings: read, changed and saved", got == {"a": 1, "b": 2}
      and registry.load_settings() == {"a": 1, "b": 2})
reg = registry.Registry()
registry.save_settings(dict(registry.load_settings(), c=3))      # another program saved meanwhile
reg.set_option("ollama", "temperature", 0.5)
check("set_option keeps a setting saved by another program",
      registry.load_settings().get("c") == 3
      and registry.load_settings()["providers"]["ollama"]["temperature"] == 0.5
      and reg.settings == registry.load_settings())
reg.set_option("ollama", "temperature", None)
check("set_option: an empty value removes the option",
      "temperature" not in registry.load_settings()["providers"]["ollama"])
from intelligence import websearch  # noqa: E402

websearch.save_choice("no")
check("websearch.save_choice: no", registry.load_settings().get(websearch.SETTING_DECLINED) is True)
websearch.save_choice("always")
s = registry.load_settings()
check("websearch.save_choice: always", s.get(websearch.SETTING_ENABLED) is True
      and websearch.SETTING_DECLINED not in s and s.get("c") == 3)
before = registry.load_settings()
websearch.save_choice("yes")
check("websearch.save_choice: yes changes nothing", registry.load_settings() == before)

# ================================================================ fold
from intelligence.agent import state as S  # noqa: E402
from intelligence import inbox  # noqa: E402
from intelligence.sources import news  # noqa: E402
from intelligence.agent import cap_family, cap_inbox, cap_terminal  # noqa: E402


def old_plain(text):                          # inbox._plain, news._fold, cap_family._plain
    t = unicodedata.normalize("NFD", (text or "").lower())
    return "".join(c for c in t if unicodedata.category(c) != "Mn")


def old_norm(text):                           # state.norm
    t = unicodedata.normalize("NFD", (text or "").lower())
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", t).strip()


def old_cap_norm(text):                       # cap_inbox._norm, cap_terminal._norm
    t = unicodedata.normalize("NFD", (text or "").lower().replace("’", "'"))
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")
    return " ".join(t.split()).strip(" .,:;!?")


samples = ["", None, "Zürich", "  Ångström   SÃO?  ", "L’ÉTÉ dell’anno!", "İstanbul ẞ ǅ ﬁ Å",
           "tab\there\nnew nbsp", "Ελληνικά Ω", "日本語 テスト", "ä̈ q̃ é", "...?!"]
for cp_start in range(0, 0x30000, 512):
    chunk = "".join(chr(c) for c in range(cp_start, cp_start + 512) if not 0xD800 <= c <= 0xDFFF)
    samples.append(chunk)
    samples.append(" ’ ".join(chunk[i:i + 7] for i in range(0, len(chunk), 7)) + " .!")
bad = [repr(t)[:40] for t in samples
       if S.fold(t) != old_plain(t) or S.norm(t) != old_norm(t)
       or inbox._plain(t) != old_plain(t) or news._fold(t) != old_plain(t)
       or cap_family._plain(t) != old_plain(t)
       or cap_inbox._norm(t) != old_cap_norm(t) or cap_terminal._norm(t) != old_cap_norm(t)]
check("fold: byte-identical to every copy it replaced (%d texts, all of Unicode up to U+2FFFF)"
      % len(samples), not bad, bad[:3])
check("fold: lowercase, no accents, spaces kept", S.fold("  Zürich  Å ") == "  zurich  a ")

# ================================================================ the Ollama client
from intelligence.providers import base  # noqa: E402
from intelligence import ollama_manager  # noqa: E402
from search import semantic  # noqa: E402

opened = []


class FakeResponse:
    def __init__(self, body):
        self.body, self.reads, self.closed = body, [], False

    def read(self, n=None):
        self.reads.append(n)
        return self.body if n is None else self.body[:n]

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.closed = True
        return False


def fake_open(body):
    def opener(req, timeout):
        r = FakeResponse(body)
        opened.append((req, timeout, r))
        return r
    return opener


real_open = base.local_urlopen
try:
    base.local_urlopen = fake_open(b'{"models": [{"name": "m"}]}')
    data = base.local_json("http://127.0.0.1:11434/api/ps", 2.0)
    req, timeout, resp = opened[-1]
    check("local_json: a GET of the address, with its timeout", req == "http://127.0.0.1:11434/api/ps"
          and timeout == 2.0 and data == {"models": [{"name": "m"}]} and resp.closed and resp.reads == [None])
    base.local_json("http://127.0.0.1:11434/api/tags", 2.0, max_bytes=1024)
    check("local_json: reads at most max_bytes", opened[-1][2].reads == [1024])
    try:
        base.local_json("http://x/", 1.0, max_bytes=5)
        check("local_json: a cut reply is a ValueError", False)
    except ValueError:
        check("local_json: a cut reply is a ValueError", True)
    base.local_json("http://127.0.0.1:11434/api/embed", 9.0, data={"model": "e", "input": ["à"]})
    req, timeout, _r = opened[-1]
    check("local_json with data: a JSON POST", req.get_method() == "POST" and timeout == 9.0
          and req.data == json.dumps({"model": "e", "input": ["à"]}).encode()
          and req.get_header("Content-type") == "application/json"
          and req.full_url == "http://127.0.0.1:11434/api/embed")
    with base.local_request("http://127.0.0.1:11434/api/delete", {"model": "m"}, 60, "DELETE") as r:
        r.read()
    check("local_request: the method and the timeout", opened[-1][0].get_method() == "DELETE"
          and opened[-1][1] == 60)
    # the modules that used to have their own client go through it
    ollama_manager.version()
    check("ollama_manager: through the shared client", opened[-1][0] == ollama_manager.BASE + "/api/version"
          and opened[-1][1] == 3.0)
    ollama_manager._request("POST", "/api/show", {"model": "m"}, 2.0).read()
    check("ollama_manager._request: a JSON POST", opened[-1][0].get_method() == "POST"
          and opened[-1][0].full_url == ollama_manager.BASE + "/api/show")
    check("semantic.ollama_models: through the shared client", semantic.ollama_models() == ["m"]
          and opened[-1][1] == 2.0 and opened[-1][2].reads == [1 << 20])

    def refuse(req, timeout):
        raise OSError("connection refused")
    base.local_urlopen = refuse
    check("ollama_manager: Ollama down, empty answers", ollama_manager.version() == ""
          and ollama_manager.models() == [] and semantic.ollama_models() == [])
    try:
        semantic.OllamaEmbedder()._post({"model": "e", "input": []})
        check("embedder: Ollama down is an EmbedError", False)
    except semantic.EmbedError:
        check("embedder: Ollama down is an EmbedError", True)
finally:
    base.local_urlopen = real_open
windows_src = open(os.path.join(CHROOT, "usr", "local", "bin", "zeta-windows"), encoding="utf-8").read()
check("zeta-windows: no plain urlopen to Ollama (a proxy broke it)",
      "urllib.request.urlopen" not in windows_src and "local_request(" in windows_src
      and "local_json(" in windows_src)

# ================================================================ notify
spawned = []
real_spawn = system.spawn
system.spawn = lambda cmd: spawned.append(cmd) or True
try:
    check("notify: shown, not waited for", system.notify("Title", "Body", "zeta-app") is True
          and spawned[-1] == ["notify-send", "-a", "ZETA RAYS", "-i", "zeta-app", "Title", "Body"])
    system.notify("T", timeout_ms=2500, urgency="low")
    check("notify: urgency and time, the title last", spawned[-1] ==
          ["notify-send", "-a", "ZETA RAYS", "-u", "low", "-t", "2500", "T", ""])
finally:
    system.spawn = real_spawn
check("notify_command: extra options before the title",
      system.notify_command("T", "B", "i", extra=["-A", "go=Go", "-w"])
      == ["notify-send", "-a", "ZETA RAYS", "-i", "i", "-A", "go=Go", "-w", "T", "B"])
check("notify: one fixed app name", system.NOTIFY_APP == "ZETA RAYS"
      and all(system.notify_command("x", icon=i)[2] == "ZETA RAYS" for i in (None, "a")))
ran = []
real_run = system.subprocess.run


def fake_run(cmd, **kw):
    ran.append((cmd, kw))
    if cmd[-1] == "fail":
        raise OSError("no notify-send")


system.subprocess.run = fake_run
try:
    ok = system.notify("T", "B", wait=True)
    check("notify wait=True: waited for, at most 5 s", ok and ran[-1][1].get("timeout") == 5
          and ran[-1][0][:3] == ["notify-send", "-a", "ZETA RAYS"])
    check("notify: never raises", system.notify("T", "fail", wait=True) is False)
finally:
    system.subprocess.run = real_run
for rel in ("usr/local/bin/zeta-windows", "usr/local/bin/zeta-app", "usr/local/bin/zeta-mail",
            "usr/local/bin/zeta-clipboard", "usr/local/bin/zeta-text-capture",
            "usr/local/bin/zeta-appearance", "usr/lib/zeta/ui/app_menu.py",
            "usr/lib/zeta/system/capture.py"):
    src = open(os.path.join(CHROOT, rel), encoding="utf-8").read()
    check("notify wrapper used in " + rel, '"-a", "ZETA RAYS"' not in src)

# ================================================================ speech: M7
from intelligence import speech as SP  # noqa: E402

NO_GROUP = 2_000_000_000          # no such process group: killpg fails, the fake is terminated


class FakeProc:
    def __init__(self):
        self.killed = False

    def poll(self):
        return 0 if self.killed else None

    def terminate(self):
        self.killed = True

    kill = terminate


def reading():
    return SP._Reading(NO_GROUP, FakeProc())


ticket = SP.stop()
a = reading()
SP.stop()                                       # Stop pressed while `a` was starting
check("M7: a Stop during the start is not lost", SP._claim(a, ticket) is False
      and not a.running() and SP._proc is None)
ticket = SP.stop()
b = reading()
check("M7: no Stop meanwhile, the reading speaks", SP._claim(b, ticket) is True
      and SP._proc is b and b.running())
old_ticket, new_ticket = SP.stop(), SP.stop()
older, newer = reading(), reading()
check("M7: the newer say() claims first", SP._claim(newer, new_ticket) and SP._proc is newer)
check("M7: the older one, ready last, is stopped instead",
      SP._claim(older, old_ticket) is False and not older.running() and SP._proc is newer
      and newer.running())
c = reading()
check("M7: without a ticket a reading is always claimed (the streaming voice)",
      SP._claim(c) is True and SP._proc is c and not newer.running())
SP.stop()

watched, started = [], []


def start_then_stop(voice, text, *args, **kw):
    r = reading()
    started.append(r)
    SP.stop()                                   # the user presses Stop meanwhile
    return r


SP._natural_voice = lambda lang, name=None, _skip=(): {"engine": "piper", "name": "x", "rate": 22050,
                                                       "model": ""}
SP._start_voice = start_then_stop
SP._watch = lambda r, limit, on_done=None: watched.append(r)
said = SP.say("Hello there.")
check("M7: say() with a Stop during the start: no voice left", said and started
      and not started[0].running() and SP._proc is None)
check("M7: and it is still watched, so on_done runs", watched == started)

# ================================================================ memory.save_turn
from intelligence import memory as MEM, store  # noqa: E402

MEM.paused = lambda: False
real_save_turn = store.save_turn


def disk_full(*a, **k):
    raise OSError(28, "No space left on device")


store.save_turn = disk_full
try:
    m = MEM.Memory()
    m.enabled = True
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        m.save_turn("hi", "hello")
        m.save_turn("hi again", "hello again")
    lines = [line for line in err.getvalue().splitlines() if line]
    check("save_turn: a failure is logged once, the answer goes on",
          len(lines) == 1 and "could not be saved" in lines[0] and "No space" in lines[0], lines)
finally:
    store.save_turn = real_save_turn

# ================================================================ no fixed ".tmp" left
CONVERTED = [
    "usr/lib/zeta/ui/input_page.py", "usr/lib/zeta/ui/accessibility_page.py",
    "usr/lib/zeta/ui/watch_page.py", "usr/lib/zeta/ui/windows_page.py",
    "usr/lib/zeta/ui/language_page.py", "usr/lib/zeta/monitor/geo.py",
    "usr/lib/zeta/search/semantic.py", "usr/lib/zeta/system/applications.py",
    "usr/lib/zeta/system/desktop_look.py", "usr/lib/zeta/system/default_apps.py",
    "usr/lib/zeta/system/app_menu_prefs.py", "usr/lib/zeta/system/osk.py",
    "usr/lib/zeta/system/night_light.py", "usr/lib/zeta/system/capture.py",
    "usr/lib/zeta/system/avatar.py", "usr/lib/zeta/system/photos.py",
    "usr/lib/zeta/system/software_update.py", "usr/lib/zeta/system/windows.py",
    "usr/lib/zeta/system/displays.py", "usr/lib/zeta/system/restore_points.py",
    "usr/lib/zeta/system/game_mode.py", "usr/lib/zeta/system/fingerprint.py",
    "usr/libexec/zeta-watch", "usr/libexec/zeta-battery-limit", "usr/libexec/zeta-watch-notify",
    "usr/libexec/zeta-snapshot", "usr/libexec/zeta-root-login", "usr/libexec/zeta-language",
    "usr/local/bin/zeta-admin-paste", "usr/local/bin/zeta-server", "usr/local/bin/zeta-desktop",
    "usr/local/bin/zeta-shell", "usr/local/bin/zeta-wallpaper", "usr/local/bin/zeta-quicklook",
]
fixed = re.compile(r'''\+ ?"\.(?:zeta-)?tmp"|with_suffix\("\.tmp"\)|\.tmp\.png"|"/etc/[\w/.]+\.tmp"''')
for rel in CONVERTED:
    src = open(os.path.join(CHROOT, rel), encoding="utf-8").read()
    check("no fixed .tmp name in " + rel, not fixed.search(src), (fixed.search(src) or [""])[0])
dock = open(os.path.join(ZETA, "system", "dock.py"), encoding="utf-8").read()
check("dock: only the per-process name is left", 'with_suffix(".tmp")' not in dock)

import shutil  # noqa: E402

shutil.rmtree(TMP, ignore_errors=True)
print("test_b1_code_health: %d passed, %d failed" % (passed, failed))
if failed:
    sys.exit(1)
print("OK")
