#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for what leaves the computer, after the privacy review of 6.0
(.cache/v60/reports/aud-2.md, task PRIV-1):

  - Settings › Privacy (ui/privacy_page.py): the greeting's weather with its
    switch, zeta-mcp, Flathub, files ZETA downloads, the antivirus switch;
  - the greeting (core/greeting.py) asks for the weather only with its
    "weather" setting on; older settings files keep the weather;
  - the search panel's helper (zeta-search-answer) hands a web address or a
    task on the computer to ZETA's window before anything is done;
  - «I live in Turin» looks the town up only with looking online on;
  - guest mode writes nothing to actions.log;
  - «download <url>» (net.download): the address rules, redirects checked,
    the size limit, the suggested name;
  - the Monitor's map (monitor/geo.py): the project's User-Agent, a read
    limit, a private cache file;
  - /usr/libexec/zeta-antivirus-updates and its PolicyKit action.

No network: the only server is one on 127.0.0.1 started here, and every
other name is answered by a fake resolver.

    python3 tools/tests/test_privacy_outbound.py
"""
import http.server
import importlib.machinery
import json
import os
import socket
import stat
import subprocess
import sys
import tempfile
import threading
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
CHROOT = os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot")
sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))
os.environ.setdefault("ZETA_I18N_DATA", os.path.join(CHROOT, "usr", "share", "zeta", "i18n-data"))
TMP = os.path.realpath(tempfile.mkdtemp(prefix="zeta-privacy-outbound-test-"))
os.environ["HOME"] = TMP                       # nothing of the user's is read or written
for var, sub in (("XDG_CACHE_HOME", ".cache"), ("XDG_DATA_HOME", ".local/share"), ("XDG_CONFIG_HOME", ".config")):
    os.environ[var] = os.path.join(TMP, sub)
RUNTIME = os.path.join(TMP, "run")
os.makedirs(RUNTIME, mode=0o700)
os.environ["XDG_RUNTIME_DIR"] = RUNTIME
for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES"):
    os.environ.pop(name, None)
os.environ["LANG"] = "C"

from core import greeting  # noqa: E402
from intelligence import guest, memory as M, registry  # noqa: E402
from intelligence.agent import agent, capabilities as C  # noqa: E402
from intelligence.sources import net, places  # noqa: E402
from monitor import geo  # noqa: E402
from ui import privacy_page as PP  # noqa: E402

INLINE = json.load(open(os.path.join(HERE, "data", "search-inline.json"), encoding="utf-8"))
passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
        print("OK   " + name)
    else:
        failed += 1
        print("FAIL " + name + ("  (%s)" % (detail,) if detail != "" else ""))


def items_of(facts):
    return {i.key: i for s in PP.model(facts) for i in s.items}


# ================================================================ Settings › Privacy
BASE = {"web": True, "ddg": False, "live": False, "zeta_source": False,
        "weather": ("Forecasts", "forecasts.example"), "feeds": [], "feeds_added": 0,
        "antivirus": True, "antivirus_switch": True, "greeting_on": True, "greeting_weather": True,
        "mcp": False}
items = items_of(BASE)
gw = items["greeting_weather"]
check("greeting weather: a row with its own switch", gw.switch == PP.SWITCH_GREETING_WEATHER
      and gw.state == PP.ON and gw.sensitive)
check("greeting weather: says once a day and what is sent",
      "Once a day" in gw.what and "position" in gw.what, gw.what)
check("weather row: also the town you say you live in", "live in" in items["weather"].what)
items = items_of(dict(BASE, web=False))
check("greeting weather: off and greyed with looking online off",
      items["greeting_weather"].state == PP.OFF and not items["greeting_weather"].sensitive)
items = items_of(dict(BASE, greeting_on=False, greeting_weather=False))
check("greeting weather: off and greyed with the greeting off",
      items["greeting_weather"].state == PP.OFF and not items["greeting_weather"].sensitive)
items = items_of(dict(BASE, greeting_weather=False))
check("greeting weather: its switch off, still usable",
      items["greeting_weather"].state == PP.OFF and items["greeting_weather"].sensitive)
check("no greeting weather row without the weather service", "greeting_weather" not in
      items_of(dict(BASE, weather=None)))

items = items_of(BASE)
check("mcp: off without the key", items["mcp"].state == PP.OFF and items["mcp"].link == "ai")
check("mcp: says the app may send them on", "up to it" in items["mcp"].what, items["mcp"].what)
check("mcp: on with the key", items_of(dict(BASE, mcp=True))["mcp"].state == PP.ON)
check("web row: news, prices and versions", all(w in items["web"].what for w in ("news", "prices", "versions")))
check("books: the language too", "language" in items["books"].what)
check("models: and the download servers", "download servers" in items["models"].where)
check("downloads asked for, with the local-network rule", items["download"].state == PP.ASKED
      and "own network" in items["download"].what)
check("Flathub listed", items["flatpak"].where == "dl.flathub.org" and items["flatpak"].state == PP.ASKED)
av = items["antivirus"]
check("antivirus: a switch, and what ClamAV sends", av.switch == PP.SWITCH_ANTIVIRUS and av.sensitive
      and "random number" in av.what, av.what)
av = items_of(dict(BASE, live=True, antivirus=False))["antivirus"]
check("antivirus: greyed in the live session", av.state == PP.OFF and not av.sensitive)
av = items_of(dict(BASE, antivirus_switch=False))["antivirus"]
check("antivirus: no switch without the helper", av.switch == "")

# gather(): the key of zeta-mcp and the greeting's switch, read from the files
cfg = os.path.join(TMP, ".config", "zeta")
os.makedirs(cfg, exist_ok=True)
registry.save_settings({"web_lookup": True})
with mock.patch.object(PP, "_out", lambda cmd, timeout=5: ""):
    got = PP.gather()
check("gather: no key, mcp off", got["mcp"] is False)
check("gather: the greeting's weather on by default", got["greeting_on"] is True and got["greeting_weather"] is True)
open(PP.MCP_TOKEN, "w").close()
greeting.save_setting("weather", False)
with mock.patch.object(PP, "_out", lambda cmd, timeout=5: ""):
    got = PP.gather()
check("gather: the key, mcp on", got["mcp"] is True)
check("gather: the greeting's weather switched off", got["greeting_weather"] is False and got["greeting_on"] is True)
os.remove(PP.MCP_TOKEN)
check("the key path is zeta-mcp's", PP.MCP_TOKEN == __import__(
    "intelligence.agent.mcp_server", fromlist=["TOKEN_PATH"]).TOKEN_PATH)

# ================================================================ the greeting's weather
os.remove(greeting.SETTINGS_FILE)
check("greeting: weather on by default", greeting.load_settings()["weather"] is True)
with open(greeting.SETTINGS_FILE, "w") as f:
    json.dump({"enabled": True, "speak": True}, f)       # a 5.x file
check("greeting: an older file keeps the weather", greeting.load_settings() ==
      {"enabled": True, "speak": True, "weather": True})
asked = []
real_weather = greeting._weather
greeting._weather = lambda now, wait_network=False: asked.append(now) or ("Sunny.", "Forecast data")
from datetime import datetime  # noqa: E402
state = os.path.join(TMP, "greet-state.json")
common = dict(state_path=state, name="", agenda=[], notify=lambda g: None, say=lambda t: None,
              dnd=lambda: False, paused=lambda: False, wait=False, resume="")
g = greeting.run("unlock", now=datetime(2026, 12, 18, 8), settings={"enabled": True, "speak": False,
                                                                    "weather": False}, **common)
check("greeting: weather off, nothing asked", g is not None and not asked and "Sunny" not in g.body, g)
g = greeting.run("unlock", now=datetime(2026, 12, 19, 8), settings={"enabled": True, "speak": False}, **common)
check("greeting: weather on, asked once", g is not None and len(asked) == 1 and "Sunny" in g.body, g)
greeting._weather = real_weather
check("fetches_weather", greeting.fetches_weather({"enabled": True, "weather": True})
      and not greeting.fetches_weather({"enabled": False, "weather": True})
      and not greeting.fetches_weather({"enabled": True, "weather": False}))

# ================================================================ the search panel's helper
H = importlib.machinery.SourceFileLoader(
    "zeta_search_answer", os.path.join(CHROOT, "usr", "libexec", "zeta-search-answer")).load_module()
from intelligence.agent import cap_computer, understanding as U  # noqa: E402
real_understanding = U.understanding
U.understanding = lambda text: None
for text in ("summarize https://example.org/news", "what does example.org/about say?"):
    check("search panel: a web address goes to ZETA's window: " + text, H.route(text) == ("handoff", None))
tasks = [t for t, is_task in INLINE["tasks"] if is_task and cap_computer.understand(t) is not None]
check("search panel: there are task phrases to try", tasks, INLINE["tasks"])
for text in tasks:
    check("search panel: a task on the computer goes to ZETA's window: " + text,
          H.route(text) == ("handoff", None))
check("search panel: a plain question stays", H.route("what is the capital of France?") == ("ask", None))
U.understanding = real_understanding

# ================================================================ «I live in Turin»
geocoded = []
real_geocode = places.geocode
places.geocode = lambda name, lang="": geocoded.append(name) or []
registry.save_settings({"web_lookup": False})
M.set_town("Turin")
check("I live in X: nothing looked up with looking online off", not geocoded)
registry.save_settings({"web_lookup": True})
M.set_town("Turin")
for t in threading.enumerate():
    if t.name == "zeta-town":
        t.join(timeout=5)
check("I live in X: looked up with looking online on", geocoded == ["Turin"], geocoded)
places.geocode = real_geocode

# ================================================================ guest mode and actions.log
if os.path.exists(agent.LOG):
    os.remove(agent.LOG)
guest.start()
agent.write_log({"action": "test", "ok": True})
check("guest: actions.log not written", not os.path.exists(agent.LOG))
guest.stop()
agent.write_log({"action": "test", "ok": True})
check("owner: actions.log written, private", os.path.exists(agent.LOG)
      and stat.S_IMODE(os.stat(agent.LOG).st_mode) == 0o600)


# ================================================================ downloads (net.download)
class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *_a):
        pass

    def do_GET(self):
        global seen_agent
        seen_agent = self.headers.get("User-Agent", "")
        if self.path == "/file.bin":
            body = b"x" * 5000
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Content-Disposition", 'attachment; filename="../report.pdf"')
            self.end_headers()
            self.wfile.write(body)
        elif self.path == "/unsized":
            self.send_response(200)
            self.end_headers()                 # no length: counted while it arrives
            self.wfile.write(b"y" * 5000)
        elif self.path == "/away":
            self.send_response(302)
            self.send_header("Location", "http://localhost:%d/file.bin" % self.server.server_port)
            self.end_headers()
        elif self.path == "/here":
            self.send_response(302)
            self.send_header("Location", "/file.bin")
            self.end_headers()
        else:
            self.send_response(404)
            self.end_headers()


seen_agent = ""
server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
threading.Thread(target=server.serve_forever, daemon=True).start()
base = "http://127.0.0.1:%d" % server.server_port
out = os.path.join(TMP, "out.part")


def refused(fn):
    try:
        fn()
    except net.FetchError as e:
        return e.kind
    return ""


check("download: a local address not written by the user is refused",
      refused(lambda: net.download(base + "/file.bin", out, max_bytes=10_000)) == "refused")
name = net.download(base + "/file.bin", out, max_bytes=10_000, typed=True)
check("download: the local address the user wrote", os.path.getsize(out) == 5000)
check("download: the suggested name, without a path", name == "report.pdf", name)
check("download: the project's User-Agent", seen_agent.startswith("ZETA-RAYS") and "zetarays.org" in seen_agent,
      seen_agent)
check("download: too large by its length", refused(lambda: net.download(
    base + "/file.bin", out, max_bytes=1000, typed=True)) == "too_large")
check("download: too large while it arrives", refused(lambda: net.download(
    base + "/unsized", out, max_bytes=1000, typed=True)) == "too_large")
check("download: a redirect on the same host", net.download(base + "/here", out, max_bytes=10_000, typed=True)
      == "report.pdf")
check("download: a redirect to another local host is refused", refused(lambda: net.download(
    base + "/away", out, max_bytes=10_000, typed=True)) == "refused")
with mock.patch.object(net, "getaddrinfo", lambda *a, **k: [(socket.AF_INET, socket.SOCK_STREAM, 6, "",
                                                            ("10.0.0.5", 80))]):
    check("download: a public name that leads to the local network is refused", refused(lambda: net.download(
        "http://files.example.org/a.zip", out, max_bytes=10_000, typed=True)) == "refused")

dl = os.path.join(TMP, "Downloads")
os.makedirs(dl)
res = C.download_file({"url": base + "/file.bin", "location": dl})
check("download_file: saved, no .part left", res.ok and os.path.isfile(os.path.join(dl, "file.bin"))
      and not any(f.endswith(".part") for f in os.listdir(dl)), res.message)
res = C.download_file({"url": base + "/unsized", "location": dl})
check("download_file: within the limit", res.ok, res.message)
with mock.patch.object(C, "DOWNLOAD_MAX", 100):
    res = C.download_file({"url": base + "/file.bin", "location": dl})
check("download_file: the size limit, nothing left", not res.ok and "larger" in res.message
      and sorted(os.listdir(dl)) == ["file.bin", "unsized"], (res.message, os.listdir(dl)))
server.shutdown()

# ================================================================ the Monitor's map
sent = {}


class FakeResp:
    def __init__(self, body):
        self.body = body

    def read(self, n=-1):
        return self.body if n < 0 else self.body[:n]

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def fake_open(body):
    def opener(req, timeout=0):
        sent["agent"] = req.get_header("User-agent")
        return FakeResp(body)
    return opener


answer = json.dumps({"success": True, "ip": "8.8.8.8", "city": "Somewhere", "country": "X"}).encode()
with mock.patch("urllib.request.urlopen", fake_open(answer)):
    r = geo.lookup("8.8.8.8")
check("map: the project's User-Agent", (sent.get("agent") or "").startswith("ZETA-RAYS"), sent)
check("map: the answer read", r and r["city"] == "Somewhere", r)
check("map: the cache is private", stat.S_IMODE(os.stat(geo.CACHE).st_mode) == 0o600)
with mock.patch("urllib.request.urlopen", fake_open(b" " * (geo.MAX_BYTES + 10))):
    check("map: an oversized answer is dropped", geo.lookup("1.1.1.1") is None)

# ================================================================ the antivirus switch helper
HELPER = os.path.join(CHROOT, "usr", "libexec", "zeta-antivirus-updates")
POLICY = open(os.path.join(CHROOT, "usr", "share", "polkit-1", "actions",
                           "org.zetarays.antivirus-updates.policy"), encoding="utf-8").read()
check("helper: executable, valid shell", os.access(HELPER, os.X_OK)
      and subprocess.run(["sh", "-n", HELPER]).returncode == 0)
check("helper: anything but on/off refused", subprocess.run(["sh", HELPER, "maybe"], capture_output=True)
      .returncode == 2)
if os.getuid() != 0:
    check("helper: root only", subprocess.run(["sh", HELPER, "off"], capture_output=True).returncode == 1)
check("helper: the timer of Debian", "clamav-freshclam-once.timer" in open(HELPER).read()
      and PP.FRESHCLAM_TIMER == "clamav-freshclam-once.timer")
check("polkit: the helper, an administrator's password", "/usr/libexec/zeta-antivirus-updates</annotate>" in POLICY
      and "auth_admin_keep" in POLICY and PP.ANTIVIRUS_HELPER == "/usr/libexec/zeta-antivirus-updates")

# ================================================================ the documents
for lang in ("PRIVACY.md", "PRIVACY.it.md"):
    doc = open(os.path.join(CHROOT, "usr", "share", "zeta", "legal", lang), encoding="utf-8").read()
    for word in ("debian.pool.ntp.org", "dl.flathub.org", "mcp-token", "computer-memory.json", "rates.json",
                 "freshclam.dat", "/var/lib/zeta/recovery/", "Pocket", "16 GB"):
        check("%s names %s" % (lang, word), word in doc)
    check(lang + ": no em dash", "\u2014" not in doc)

import shutil  # noqa: E402

shutil.rmtree(TMP, ignore_errors=True)
print("test_privacy_outbound: %d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
