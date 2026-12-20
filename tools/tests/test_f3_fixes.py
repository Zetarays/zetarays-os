#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for the F3 fixes of the AUD-4a review (6.0): algebra only for real
maths, nothing about the user sent online, user text never a regex
replacement, sources that keep their deadlines and their facts, downloads
that stop, the terminal that never reports another shell's command, and
the duplicated code made one.

Nothing leaves the computer: every request function is replaced, SymPy is
not needed (its presence is faked where the routing depends on it).

    python3 tools/tests/test_f3_fixes.py
"""
import http.client
import io
import json
import os
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from datetime import date, datetime
from email.message import Message
from unittest import mock
from zoneinfo import ZoneInfo

ROOT = os.path.realpath(tempfile.mkdtemp(prefix="zeta-f3-"))
os.environ["HOME"] = ROOT
os.environ["XDG_CONFIG_HOME"] = os.path.join(ROOT, ".config")
os.environ["XDG_CACHE_HOME"] = os.path.join(ROOT, ".cache")
os.environ["XDG_DATA_HOME"] = os.path.join(ROOT, ".local", "share")
os.environ["XDG_RUNTIME_DIR"] = ROOT
for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LC_TIME", "LC_MONETARY", "LC_MEASUREMENT"):
    os.environ.pop(name, None)
os.environ["LANG"] = "C"

HERE = os.path.dirname(os.path.abspath(__file__))
CHROOT = os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot")
sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))
os.environ.setdefault("ZETA_I18N_DATA", os.path.join(CHROOT, "usr", "share", "zeta", "i18n-data"))
with open(os.path.join(HERE, "data", "f3_cases.json"), encoding="utf-8") as _f:
    CASES = json.load(_f)                 # the sentences: Italian lives in data, not in code

from i18n_data import load  # noqa: E402
from intelligence import websearch as WS  # noqa: E402
from intelligence.agent import capabilities as C  # noqa: E402
from intelligence.agent import cap_compute as K  # noqa: E402
from intelligence.agent import cap_terminal as CT  # noqa: E402
from intelligence.agent.understanding import understanding  # noqa: E402
from intelligence.calc import symbolic, symbolic_worker  # noqa: E402
from intelligence.providers import base  # noqa: E402
from intelligence.sources import (holidays as H, keyless as KL, lookup as L, net,  # noqa: E402
                                  rates as R, sun, wikidata as WD)

passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
        print("ok   " + name)
    else:
        failed += 1
        print("FAIL " + name + ("  %r" % (detail,) if detail != "" else ""))


# ===================================================== H3: words are not algebra
with mock.patch.object(symbolic, "available", lambda: True):
    for said in CASES["not_algebra"]:
        got = understanding(said)
        check("H3 not algebra: %r" % said, not got or all(a[0] != "compute" for a in got), got)
    for said in CASES["algebra"]:
        got = understanding(said)
        check("H3 still maths: %r" % said, bool(got) and got[0][0] == "compute", got)
for word in CASES["glued_words"]:
    try:
        symbolic.parse(word)
        check("H3 a function glued to a constant is a word: %s" % word, False)
    except symbolic.Unreadable:
        check("H3 a function glued to a constant is a word: %s" % word, True)
check("H3 «sinx» is still sin(x)", symbolic.parse("sinx") == ["fn", "sin", ["sym", "x"]])
check("H3 a lone constant is never evaluated", K._evaluate_request("e") is None and K._evaluate_request("pi") is None)

# ===================================================== M14: algebra answers have a length
out = io.StringIO()
with mock.patch.object(symbolic_worker, "answer", lambda r: {"ok": True, "result": "x" * 225000}), \
        mock.patch.object(symbolic_worker, "_limits", lambda: None), \
        mock.patch.object(sys, "stdin", io.StringIO('{"op": "expand"}')), mock.patch.object(sys, "stdout", out):
    symbolic_worker.main()
check("M14 the worker refuses a huge answer", json.loads(out.getvalue()) == {"ok": False, "error": "too_long"},
      out.getvalue()[:80])
import system  # noqa: E402
with mock.patch.object(symbolic, "available", lambda: True), \
        mock.patch.object(system, "run", lambda *a, **k: '{"ok": true, "result": "%s"}\n' % ("x" * 20000)):
    try:
        symbolic.run({"op": "expand", "trees": [["sym", "x"]]})
        check("M14 run(): an overlong reply is refused", False)
    except symbolic.Failed as e:
        check("M14 run(): an overlong reply is refused", e.kind == "too_long", e.kind)
check("M14 said plainly", "too long" in K._symbolic_failure("too_long"))

# ===================================================== M4: user text is never a replacement string
for said in CASES["backslashes"]:
    try:
        understanding(said)
        check("M4 a backslash does not break understanding(): %r" % said, True)
    except Exception as e:  # noqa: BLE001
        check("M4 a backslash does not break understanding(): %r" % said, False, e)
from intelligence.agent import understanding as U  # noqa: E402
prev = type("Step", (), {"said": ["open C:\\Users\\q\\1"]})()
with mock.patch.object(U, "one", lambda text, raw: ("open_folder", {"path": raw})):
    got = U._on_object(CASES["object_word_chunk"], prev)
check("M4 the object is put back as written", got is not None and got[1]["path"].endswith(prev.said[0][5:]), got)

# ===================================================== Q4-C: articles of _time_zone in the data
check("Q4-C the articles of a place are language data", "time_place_articles" in load("understanding"))
check("Q4-C «the Tokyo» and «la Tokyo»: Asia/Tokyo", C._time_zone("the tokyo") == "Asia/Tokyo"
      and C._time_zone(CASES["time_zone_article"]) == "Asia/Tokyo")

# ===================================================== H4: nothing about the user goes online
PERSONAL = CASES["personal_questions"] + CASES["personal_questions_cased"] + CASES["personal_questions_audf"]
for said in PERSONAL:
    r = L.route(said)
    check("H4/H1 no online route: %r" % said, r is None or r.name in ("sun", "holidays"), r)
for said, subject in CASES["public_subjects"]:
    r = L.route(said)
    check("H4 a public subject still routes: %r" % said, r is not None and r.subject == subject, r)
for said in CASES["personal_subjects"] + CASES["personal_subjects_cased"]:
    check("H4/H1 not a subject: %r" % said, L.subject_of(said) == "")
check("H4 reported speech is not a personal event", not WS.about_the_user(CASES["reported_speech"]))
# AUD-5 M1: a first-person word in a public question or a title is not about the user
for said, (name, kind, subject) in CASES["public_routes"]:
    r = L.route(said)
    check("M1 a title keeps its route: %r" % said, r == L.Route(name, kind, subject), r)
asked = []


def ask(query, *_a):
    """A search service that only notes what it was sent (a request made in
    a lookup thread is seen even when its exception would be swallowed)."""
    asked.append(query)
    return []


def web_search(said):
    asked.clear()
    WS._CACHE.clear()                    # the same words twice: asked again, not cached
    return WS.lookup(said, {"web_lookup": True}, compact=True)


with mock.patch.object(WS, "_wikipedia", ask), mock.patch.object(WS, "_duckduckgo", ask):
    for said in CASES["public_questions"] + CASES["public_questions_audf"]:
        check("M1 public, not about the user: %r" % said, not WS.about_the_user(said))
        web_search(said)
        check("M1 the web search still asks: %r" % said, bool(asked), asked)
    for said in PERSONAL:
        got = web_search(said)
        check("H4/H1 the web search sends nothing: %r" % said, got == ([], True) and not asked, asked)
sent = []
from intelligence.sources import wikidata  # noqa: E402
with mock.patch.object(wikidata, "lookup", lambda *a, **k: None), \
        mock.patch.object(WS, "lookup", lambda q, *a, **k: (sent.append(q), ([], True))[1]):
    question = CASES["fact_with_tail"]
    r = L.route(question)
    L.fetch(r, question, {}, "en")
check("H4 the Wikipedia fallback sends the subject only", sent == [r.subject], (sent, r))

# ===================================================== M6 and L12: get_json
class _Cut:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self, n=-1):
        raise http.client.IncompleteRead(b"{\"a\"", 100)


with mock.patch.object(base, "open_url", lambda *a, **k: _Cut()):
    try:
        base.get_json("https://example.org/x", {}, timeout=2, max_bytes=100)
        check("M6 a reply cut short is an OSError", False)
    except OSError:
        check("M6 a reply cut short is an OSError", True)
    except Exception as e:  # noqa: BLE001
        check("M6 a reply cut short is an OSError", False, type(e).__name__)
built = []
real_build = urllib.request.build_opener
with mock.patch.object(urllib.request, "build_opener", lambda *h: (built.extend(h), real_build(*h))[1]):
    try:
        base.open_url(urllib.request.Request("https://127.0.0.1:9/"), read_timeout=0.5)
    except OSError:
        pass
from system.https_only import HttpsRedirects  # noqa: E402
check("L12 get_json's redirects stay on https", any(isinstance(h, HttpsRedirects) for h in built), built)

from intelligence import sources as SRC  # noqa: E402
with mock.patch.object(SRC.lookup, "local", mock.Mock(side_effect=ValueError("broken package"))), \
        mock.patch.object(SRC, "online", lambda s=None: False), \
        mock.patch.object(SRC.encyclopedia, "lookup", lambda t: []):
    try:
        got = SRC.context(type("A", (), {})(), "public holidays", {})
        check("M6 a broken holiday lookup does not stop the turn", got is None, got)
    except Exception as e:  # noqa: BLE001
        check("M6 a broken holiday lookup does not stop the turn", False, e)

# ===================================================== M7 and M8: Wikidata
def _claim(item):
    return {"rank": "normal", "mainsnak": {"snaktype": "value", "datavalue": {"value": {"id": item}}}}


def fake_wikidata(found_at):
    """Three candidates; the statement asked is found at request `found_at`."""
    count = [0]

    def get(site, url, token=None, max_bytes=0):
        count[0] += 1
        if "wbsearchentities" in url:
            return {"search": [{"id": "Q%d" % i, "label": "c%d" % i} for i in (1, 2, 3)]}
        if "wbgetentities" in url:
            return {"entities": {"Q99": {"labels": {"en": {"value": "Ada"}}}}}
        if count[0] == found_at:
            return {"claims": {url.split("property=")[1].split("&")[0]: [_claim("Q99")]}}
        return {"claims": {}}
    return get, count


get, count = fake_wikidata(found_at=7)
with mock.patch.object(KL, "wikimedia", get):
    src = WD.lookup("creator", "something", "en")
check("M7 a fact found late keeps its name (one request kept for it)", src is not None and "Ada" in src.snippet
      and count[0] <= WD.MAX_REQUESTS, (src, count))
get, count = fake_wikidata(found_at=99)
with mock.patch.object(KL, "wikimedia", get):
    try:
        src = WD.lookup("creator", "something", "en")
        check("M7 the budget used up: no fact, no error (the fallback goes on)", src is None and count[0] <= WD.MAX_REQUESTS, count)
    except OSError as e:
        check("M7 the budget used up: no fact, no error (the fallback goes on)", False, e)


def _born(year):
    return {"rank": "normal", "mainsnak": {"snaktype": "value", "datavalue": {
        "value": {"time": "%s-01-01T00:00:00Z" % year, "precision": 9}}}}


chosen = WD.choose("P569", [_born("-0044"), _born("-0753"), _born("+0014")])
check("M8 BC dates in order: 753 BC is the earliest", chosen and chosen[0].raw["time"].startswith("-0753"), chosen)

# ===================================================== M9, M10, L12: holidays
from intelligence.sources import places  # noqa: E402
saved = type("P", (), {"country": CASES["saved_country"]})()
with mock.patch.dict(os.environ, {"LANG": "en_US.UTF-8"}), mock.patch.object(places, "load", lambda: saved):
    code, _year, _next = H.parse(CASES["holidays_plain"], "en", date(2026, 12, 18))
check("M9 the saved town's country before the language setting", code == "IT", code)
for said in CASES["holidays_next_year"]:
    _code, year, next_only = H.parse(said, "en", date(2026, 12, 18))
    check("M10 «next year» is 2027, not the next holiday: %r" % said, year == 2027 and not next_only, (year, next_only))
check("L12 «u.s.» names the United States", H.country_in(CASES["holidays_us"], "en") == "US")

# ===================================================== M11 and L11: a download stops
class _Resp:
    def __init__(self, chunks, token=None):
        self.chunks, self.token = list(chunks), token

    def getheader(self, name, default=None):
        return default

    def read(self, n=-1):
        item = self.chunks.pop(0) if self.chunks else b""
        if isinstance(item, Exception):
            raise item
        if item == "cancel":
            self.token.cancel()
            return b""
        return item


def run_download(resp, path, **kw):
    def follow(url, local_host, headers, deadline, token, take, idle=0.0):
        resp.token = token
        return take(resp, None)
    with mock.patch.object(net, "_follow", follow), mock.patch.object(net, "split_address",
                                                                      lambda u: ("https", "example.org", 443, "/")):
        return net.download("https://example.org/f", path, max_bytes=10 ** 6, **kw)


dest = os.path.join(ROOT, "f.bin")
try:
    run_download(_Resp([b"abc", ConnectionResetError(104, "reset")]), dest)
    check("L11 a dropped connection is not a disk error", False)
except net.FetchError as e:
    check("L11 a dropped connection is not a disk error", e.kind != "disk", e.kind)
except ConnectionResetError:
    check("L11 a dropped connection is not a disk error", True)
try:
    run_download(_Resp([b"abc"]), os.path.join(ROOT, "missing", "f.bin"))
    check("L11 a folder that can't be written is a disk error", False)
except net.FetchError as e:
    check("L11 a folder that can't be written is a disk error", e.kind == "disk", e.kind)
with mock.patch.object(net, "DOWNLOAD_SECONDS", -1):
    try:
        run_download(_Resp([b"abc"] * 3), dest)
        check("M11 the whole download has a time limit", False)
    except net.FetchError as e:
        check("M11 the whole download has a time limit", e.kind == "timeout", e.kind)
turn = base.CancelToken()
try:
    run_download(_Resp([b"abc", "cancel"]), dest, token=turn)
    check("M11 «stop» ends a download, never a cut file taken as whole", False)
except base.Canceled:
    check("M11 «stop» ends a download, never a cut file taken as whole", True)
seen = {}
with mock.patch.object(net, "download", lambda url, tmp, **kw: (seen.update(kw), open(tmp, "wb").write(b"x"), "")[2]):
    os.makedirs(os.path.join(ROOT, "Downloads"), exist_ok=True)
    token = base.CancelToken()
    with base.turn(token):
        C.download_file({"url": "https://example.org/a.iso", "location": os.path.join(ROOT, "Downloads")})
check("M11 the download gets the turn's token (the stop button)", seen.get("token") is token, seen)

# ===================================================== M12: one deadline for a lookup
def slow_fetch(r, text, settings, lang, token=None):
    token.wait(5)
    raise base.Canceled()


with mock.patch.object(L, "LOOKUP_SECONDS", 0.2), mock.patch.object(L, "fetch", slow_fetch), \
        mock.patch.object(L, "route", lambda t: L.Route("wikidata", "born", "Ada Lovelace")):
    started = time.monotonic()
    got = L.context("when was Ada Lovelace born", {"web_lookup": True}, base.CancelToken())
    check("M12 a slow lookup gives up at its deadline", got is None and time.monotonic() - started < 2,
          time.monotonic() - started)
    parent = base.CancelToken()
    threading.Timer(0.05, parent.cancel).start()
    try:
        L.context("when was Ada Lovelace born", {"web_lookup": True}, parent)
        check("M12 the user's «stop» still stops the turn", False)
    except base.Canceled:
        check("M12 the user's «stop» still stops the turn", True)

# ===================================================== M13, L7, L8: the terminal's own command
PROC = os.path.join(ROOT, "proc")
os.makedirs(os.path.join(PROC, "101"))
os.symlink("/home/u/src", os.path.join(PROC, "101", "cwd"))
TABLE = {100: (1, "foot", 0), 101: (100, "bash", 0)}
NOW = time.time()


def rows(*sessions):
    return [("make", 2, "/home/u/src", NOW - 10 * i, s) for i, s in enumerate(sessions, 1)]


with mock.patch.object(CT, "PROC", PROC), mock.patch.object(CT, "started_at", lambda *a: NOW - 600):
    with mock.patch.object(CT, "atuin_commands", lambda since: rows("a", "b")):
        check("M13 two shells in this folder: never guessed",
              CT.last_command({"pid": 100}, now=NOW, table=TABLE, clients=[]) is None)
    with mock.patch.object(CT, "atuin_commands", lambda since: [("make", 2, "/elsewhere", NOW - 5, "b")]):
        check("M13 another folder's command is not reported",
              CT.last_command({"pid": 100}, now=NOW, table=TABLE, clients=[]) is None)
    with mock.patch.object(CT, "atuin_commands", lambda since: rows("a", "a")):
        got = CT.last_command({"pid": 100}, now=NOW, table=TABLE, clients=[], run=lambda *a, **k: (1, "", ""))
        check("M13 one shell here: its failed command", got and got["command"] == "make" and got["exit"] == 2, got)
    plain = os.path.join(ROOT, "bash_history")
    with open(plain, "w") as f:
        f.write("ls\nrm -rf build\n")
    with mock.patch.object(CT, "atuin_commands", lambda since: []), mock.patch.dict(CT.HISTORY_FILES, {"bash": plain}):
        check("L8 a history line without its time is not reported",
              CT.last_command({"pid": 100}, now=NOW, table=TABLE, clients=[]) is None)
check("L7 a window with no pid takes no shell", CT.shell_of(0, {1: (0, "systemd", 0), 5: (1, "bash", 0)}, [])
      == (None, None))

# ===================================================== L9, L10, L12 small ones
check("L9 «ago» and «fa» are compute.json words", "date_ago" in load("compute") and K._DATE_AGO.search("3 days ago"))
for day, lon in ((date(9999, 12, 31), 9.0), (date(1, 1, 1), -120.0)):
    try:
        sd = sun.times(day, 45.0, lon, ZoneInfo("Europe/Rome"))
        check("L10 sun times on %s" % day, sd.day == day and (sd.sunrise is not None or sd.polar))
    except (OverflowError, ValueError) as e:
        check("L10 sun times on %s" % day, False, e)
berlin = ZoneInfo("Europe/Berlin")
at = datetime(2026, 12, 17, 15, 0, tzinfo=berlin).timestamp()
check("L12 rates fetched before 16:15 are new at 16:15 the same day",
      R.next_publication(at) == datetime(2026, 12, 17, 16, 15, tzinfo=berlin).timestamp())
cache = os.path.join(ROOT, "rates.json")
old = R.Rates(date(2026, 12, 16), {"EUR": 1.0, "USD": 1.05}, at)
R._memory[cache] = old
fetched = []
with mock.patch.object(R.net, "fetch", lambda *a, **k: (fetched.append(1), (_ for _ in ()).throw(
        net.FetchError("offline", "offline")))[1]):
    R.get(cache_file=cache, now=at + 2 * 3600)
check("L12 after the day's publication the rates are asked again", fetched == [1], fetched)

# ===================================================== duplicated code made one
from intelligence import guest  # noqa: E402
with mock.patch.object(guest, "active", lambda: True):
    for name in ("daily_summary", "check_mail", "unblock_address"):
        cap = C.REGISTRY.get(name)
        out = cap.check({}) if cap is not None and cap.check else None
        check("dup: %s refused in guest mode by guest_check" % name, out is not None and not out.ok, name)
msg = Message()
msg["Retry-After"] = "120"
WS.PAUSES.note("openlibrary.org", urllib.error.HTTPError("u", 429, "later", msg, None))
check("dup: one record of «later» for every service", 110 < KL.paused("openlibrary.org") <= 120)
WS.PAUSES.clear()
check("dup: one language check", WS.language_code("it") == "it" and WS.language_code("../x") == ""
      and WS.language_code(None) == "")
L._route.cache_clear()
for _i in range(5):
    L.route(CASES["public_subjects"][0][0])
info = L._route.cache_info()
check("dup: route() worked out once per question", info.misses == 1 and info.hits == 4, info)

print("test_f3_fixes: %d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
