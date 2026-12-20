#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for the 6.0 cleanup Q4-C (intelligence/ and search/, no visible change):

  - lighter start of ZETA: the modules that only do the work of one
    capability (calendar files, phone link, restore points, battery limit,
    game mode, hotspot, on-screen keyboard, live captions, ZETA using the
    computer, the brain download) are bound with intelligence.lazy and load
    at their first use; «from intelligence.sources import weather» no longer
    loads lookup, the encyclopedia, the news and the web page reader; email,
    XML and the thread pool load when a mail or a feed is read;
  - one copy of the shared helpers: the 16 kHz audio format and recorder
    (pcm.py), the guest-mode refusal and the yes/no argument (capabilities),
    the ticks of a plan or a computer session (agent.Ticks), the date words
    (timeparse), the protected-paths check (system.protected), the JSON
    headers of the public sources, the models folder, file_size, page_of;
  - the JSON files of nudges, rules, routines and the weather and news caches
    go through system.load_json / save_json: broken files give the defaults,
    the files written keep their text and permissions;
  - no module puts /usr/lib/zeta on sys.path again (some did at every call).

    python3 tools/tests/test_q4c_cleanup.py
"""
import array
import glob
import json
import os
import random
import re
import stat
import subprocess
import sys
import tempfile
import threading
from datetime import date
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
CHROOT = os.path.normpath(os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot"))
ZETA = os.path.join(CHROOT, "usr", "lib", "zeta")
sys.path.insert(0, ZETA)
os.environ.setdefault("ZETA_I18N_DATA", os.path.join(CHROOT, "usr", "share", "zeta", "i18n-data"))
for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES"):
    os.environ.pop(name, None)
os.environ["LANG"] = "C"
TMP = tempfile.mkdtemp(prefix="zeta-q4c-")
HOME = os.path.join(TMP, "home")
os.makedirs(HOME)
os.environ["HOME"] = HOME
os.environ["XDG_RUNTIME_DIR"] = os.path.join(TMP, "run")
os.makedirs(os.environ["XDG_RUNTIME_DIR"])
os.umask(0o022)

passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
        print("OK  ", name)
    else:
        failed += 1
        print("FAIL", name, detail)


def loaded_after(code: str) -> set:
    """The modules a fresh interpreter has after running `code`."""
    probe = code + "\nimport sys, importlib.util, json\n" \
        "print(json.dumps(sorted(n for n, m in sys.modules.items()" \
        " if m is not None and type(m) is not importlib.util._LazyModule)))"
    env = dict(os.environ, PYTHONPATH=ZETA, PYTHONDONTWRITEBYTECODE="1")
    r = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, env=env, timeout=120)
    if r.returncode:
        print(r.stderr[-1500:])
        return set()
    return set(json.loads(r.stdout.strip().splitlines()[-1]))


# ------------------------------------------------------------------ lazy_module
from intelligence.lazy import lazy_module  # noqa: E402

name = "intelligence.sources.sun"
sys.modules.pop(name, None)
sun = lazy_module("..sources.sun", "intelligence.agent")
import importlib.util  # noqa: E402
check("lazy: not executed before the first use", type(sun) is importlib.util._LazyModule)
from intelligence.sources import sun as again  # noqa: E402
check("lazy: the same object any import gets", again is sun and sys.modules[name] is sun)
results = []
threads = [threading.Thread(target=lambda: results.append(callable(sun.request))) for _ in range(8)]
for t in threads:
    t.start()
for t in threads:
    t.join()
check("lazy: loaded once, from several threads at once", results == [True] * 8 and type(sun) is not
      importlib.util._LazyModule)
check("lazy: an imported module is returned as it is", lazy_module("intelligence.sources.sun") is sun)
try:
    lazy_module("intelligence.no_such_module")
    check("lazy: a missing module raises at once", False)
except ModuleNotFoundError:
    check("lazy: a missing module raises at once", True)
with mock.patch.object(sun, "request", lambda *a: "patched"):
    check("lazy: mock.patch reaches the real module", sys.modules[name].request() == "patched")

# ------------------------------------------------------------------ what loads when
heavy_backends = {"intelligence.agenda", "intelligence.agent.computer", "intelligence.phone",
                  "intelligence.captions", "intelligence.brain", "intelligence.model_store",
                  "system.battery_limit", "system.restore_points", "system.snapshots", "system.game_mode",
                  "system.hotspot", "system.osk", "email.policy", "xml.etree.ElementTree",
                  "concurrent.futures", "intelligence.sources.encyclopedia"}
mods = loaded_after("from intelligence.assistant import Assistant")
check("assistant import works", "intelligence.assistant" in mods and "intelligence.agent.cap_safety" in mods)
check("assistant import: execution-only modules not loaded", not (mods & heavy_backends),
      sorted(mods & heavy_backends))
mods = loaded_after("from intelligence.sources import weather\nweather.weekday")
not_wanted = {"intelligence.sources.lookup", "intelligence.sources.encyclopedia", "intelligence.sources.news",
              "intelligence.sources.webpage", "intelligence.timeparse"}
check("weather (greeting, Today page) alone", "intelligence.sources.weather" in mods and not (mods & not_wanted),
      sorted(mods & not_wanted))
mods = loaded_after("from intelligence.agent import capabilities as C\n"
                    "assert C.REGISTRY['game_mode_on'] and C.REGISTRY['create_restore_point']\n"
                    "from intelligence.agent import cap_devices\n"
                    "cap_devices.G.__file__")
check("lazy backend loads at its first use", "system.game_mode" in mods and "system.osk" not in mods)

# ------------------------------------------------------------------ pcm
from intelligence import captions, pcm, voice, wake  # noqa: E402


def old_level(data):
    samples = array.array("h")
    samples.frombytes(data[: len(data) // 2 * 2])
    return sum(map(abs, samples)) // len(samples) if samples else 0


rnd = random.Random(7)
blobs = [b"", b"\x01", bytes(3200)] + [bytes(rnd.randrange(256) for _ in range(rnd.randrange(1, 900)))
                                       for _ in range(40)]
check("pcm.level = the three old copies", all(pcm.level(b) == old_level(b) for b in blobs))
check("one format", (voice.RATE, voice.CHUNK, wake.RATE, wake.CHUNK, captions.RATE, captions.CHUNK)
      == (16000, 3200) * 3)
check("wake and captions share pcm.level", wake.level is pcm.level and captions.level is pcm.level)
with mock.patch.object(pcm.shutil, "which", lambda n: "/usr/bin/" + n):
    w = wake.recorder_command("echo-src")
    c = captions.recorder_command()
    v = voice._recorder("echo-src")
check("wake recorder unchanged", w == ["pw-record", "--raw", "--rate=16000", "--channels=1", "--format=s16", "-P",
                                       '{ application.name = "ZETA" application.icon-name = "zeta-ai" '
                                       'application.id = "zeta-wake" node.name = "zeta-wake" '
                                       'media.name = "zeta-wake" }', "--target", "echo-src", "-"], w)
check("captions recorder unchanged", c[:6] == ["pw-record", "--raw", "--rate=16000", "--channels=1",
                                               "--format=s16", "-P"] and c[-1] == "-" and "--target" not in c
      and 'stream.capture.sink = "true"' in c[6], c)
check("voice recorder unchanged", v == ["pw-record", "--raw", "--rate=16000", "--channels=1", "--format=s16", "-P",
                                        voice.STREAM_PROPERTIES, "--target", "echo-src", "-"], v)
with mock.patch.object(pcm.shutil, "which", lambda n: None if n == "pw-record" else "/usr/bin/" + n):
    check("voice falls back to parec", voice._recorder()[0] == "parec")
    check("no pw-record: no wake recorder", wake.recorder_command() is None)

# ------------------------------------------------------------------ shared capability helpers
from intelligence import guest  # noqa: E402
from intelligence.agent import agent as AG, capabilities as C  # noqa: E402

guest.set_active(True)
refused = C.guest_check({})
check("guest_check refuses in guest mode", refused is not None and not refused.ok
      and refused.data == {"log": "guest mode"} and refused.message == guest.refusal())
for cap in ("find_document", "open_latest_download", "create_restore_point", "restore_point_choice",
            "screen_time", "apply_correction", "add_rule", "resume_session"):
    out = C.REGISTRY[cap].check({}) if C.REGISTRY[cap].check else None
    check("guest mode: %s refused before it runs" % cap, out is not None and not out.ok
          and "guest mode" in out.data.get("log", ""), out)
guest.set_active(False)
check("guest_check lets it run otherwise", C.guest_check({}) is None)
check("flag", [C.flag(v) for v in (True, "yes", " On ", "1", "TRUE", False, "no", "", None, 0, 2)]
      == [True] * 5 + [False] * 5 + [True])
shown = []
ticks = AG.Ticks(shown.append)
ticks("one")
ticks("two")
check("Ticks: kept and shown, new line after the first", ticks.lines == ["one", "two"] and shown == ["one", "\ntwo"])


def broken(_text):
    raise RuntimeError("window gone")


ticks = AG.Ticks(broken)
ticks("still kept")
check("Ticks: a closed window does not stop the work", ticks.lines == ["still kept"])

# ------------------------------------------------------------------ date words
from intelligence import timeparse as T  # noqa: E402
from intelligence.sources import weather  # noqa: E402

days = [date(2026, 12, 14 + i) for i in range(7)]
check("weekday names: timeparse = weather", [T.weekday_name(d) for d in days] == [weather.weekday(d) for d in days])
check("month name", T.month_name(date(2026, 3, 1)) == "March")
check("capital", T.capital("friday 3") == "Friday 3" and T.capital("") == "")
out = C.current_time({})
check("current_time still says the day", out.ok and T.weekday_name(date.today()) in out.message, out.message)

# ------------------------------------------------------------------ protected paths
from intelligence import phone  # noqa: E402
from system import protected  # noqa: E402

shop = os.path.join(TMP, "nas", "shop")
os.makedirs(shop)
listing = os.path.join(TMP, "protected-paths")
with open(listing, "w") as f:
    f.write("# test\n%s/nas  # NAS\n" % TMP)
inside_file = os.path.join(shop, "a.txt")
check("phone uses system.protected", phone._protected(inside_file, listing)
      and not phone._protected(os.path.join(TMP, "a.txt"), listing))
lists = []
for mod in ("intelligence.repair", "intelligence.resume", "intelligence.reminders", "intelligence.tidy",
            "intelligence.agent.cap_media", "intelligence.agent.cap_undo", "intelligence.agent.cap_archives",
            "search.indexer"):
    m = __import__(mod, fromlist=["x"])
    lists.append(m.PROTECTED_LIST)
check("one protected-paths list path", set(lists) == {protected.LIST}, lists)

# ------------------------------------------------------------------ constants and small helpers
from intelligence import brain, encyclopedia_download, engines, model_store, ollama_manager, websearch  # noqa: E402
from intelligence.agent import cap_compute  # noqa: E402
from intelligence.sources import keyless, places  # noqa: E402
from search import indexer  # noqa: E402

check("one models folder", model_store.STORE == ollama_manager.MODELS_DIR == engines.MODELS_DIR)
check("one JSON request header", websearch.JSON_HEADERS["Accept"] == "application/json"
      and websearch.JSON_HEADERS["User-Agent"] == websearch.USER_AGENT
      and not any(hasattr(m, "_HEADERS") for m in (keyless, places, weather, websearch)))
check("file_size", brain.file_size(listing) == os.path.getsize(listing) and brain.file_size(TMP + "/none") == 0
      and not hasattr(encyclopedia_download, "_size"))
check("page_of", [indexer.page_of(o, [2, 5]) for o in (0, 1, 3, 4, 6)] == [1, 1, 2, 2, 3])
check("cap_compute: no shadowed name", isinstance(cap_compute._SPLIT_WORDS, dict)
      and isinstance(cap_compute._SPLIT, re.Pattern))
sources_text = ""
for p in glob.glob(os.path.join(ZETA, "intelligence", "**", "*.py"), recursive=True) + \
        glob.glob(os.path.join(ZETA, "search", "*.py")):
    with open(p, encoding="utf-8") as f:
        sources_text += f.read()
check("nobody puts /usr/lib/zeta on sys.path any more", "sys.path.insert" not in sources_text
      and "sys.path.append" not in sources_text)
check("one guest refusal", sources_text.count('Outcome(False, guest.refusal(), {"log": "guest mode"})') == 1)
check("one copy of the audio level", sources_text.count("samples.frombytes(") == 1)

# ------------------------------------------------------------------ JSON files
from intelligence import nudges, routines, rules  # noqa: E402
from intelligence.sources import news  # noqa: E402

bad = {"missing": None, "empty": b"", "broken": b"{", "bad utf-8": b"\xff\xfe", "list": b"[1]",
       "null": b"null", "string": b'"x"'}
for label, content in bad.items():
    p = os.path.join(TMP, "bad-%s.json" % label.replace(" ", "-"))
    if content is not None:
        with open(p, "wb") as f:
            f.write(content)
    check("%s file: defaults" % label,
          nudges.settings(p) == nudges.DEFAULTS and nudges.load_state(p) == {} and rules.load_rules(p) == []
          and rules.load_state(p) == {} and routines.load_data(p) == {"days": {}}
          and weather._disk(p) == {} and news._disk(p) == {})
p = os.path.join(TMP, "good.json")
with open(p, "w") as f:
    json.dump({"enabled": False, "per_day": 3, "rules": [{"id": "a", "trigger": {}, "actions": []}, {"id": 1}],
               "entries": {"k": {"fetched": 1}}, "feeds": {"u": []}, "days": {"d": {}}}, f)
check("valid files read as before", not nudges.settings(p)["enabled"] and nudges.settings(p)["per_day"] == 3
      and [r["id"] for r in rules.load_rules(p)] == ["a"] and weather._disk(p) == {"k": {"fetched": 1}}
      and news._disk(p) == {"u": []} and routines.load_data(p)["days"] == {"d": {}})
for label, save, data, text in (
        ("nudges state", nudges.save_state, {"a": "Ω"}, '{"a": "Ω"}'),
        ("rules state", rules.save_state, {"a": "Ω"}, '{"a": "\\u03a9"}'),
        ("routines", routines.save_data, {"days": {}, "a": "Ω"}, '{"days": {}, "a": "Ω"}')):
    folder = os.path.join(TMP, label.replace(" ", "-"), "deep")
    path = os.path.join(folder, "s.json")
    result = save(data, path)
    with open(path, encoding="utf-8") as f:
        written = f.read()
    check("%s: same text, private file and folder" % label, written == text
          and stat.S_IMODE(os.stat(path).st_mode) == 0o600 and stat.S_IMODE(os.stat(folder).st_mode) == 0o700
          and result in (None, True), (written, oct(os.stat(path).st_mode)))

print("test_q4c_cleanup: %d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
