#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""The offline encyclopedia (6.0): reading Wikipedia's ZIM files
(intelligence/sources/encyclopedia.py), the download after the click
(intelligence/encyclopedia_download.py, /usr/libexec/zeta-encyclopedia) and
the Settings group (ui/encyclopedia_group.py, read, not run: no GTK here).

python3-libzim is not on the build computer and nothing may be downloaded:
the module `libzim` is a fake written here after the API of python3-libzim
3.6 (Debian 13), with the articles of data/encyclopedia.json. The download
server is a local http.server with the metalink redirect of
download.kiwix.org, ranges and damaged files on request. Before the click
every network call and every program start is refused and recorded.

    python3 tools/tests/test_encyclopedia.py
"""
import ast
import hashlib
import http.server
import json
import os
import socket
import sys
import tempfile
import threading
import time
import types
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..", "..")
CHROOT = os.path.join(ROOT, "live-build", "config", "includes.chroot")
ZETA = os.path.join(CHROOT, "usr", "lib", "zeta")
sys.path.insert(0, ZETA)
os.environ.setdefault("ZETA_I18N_DATA", os.path.join(CHROOT, "usr", "share", "zeta", "i18n-data"))
TMP = tempfile.mkdtemp(prefix="zeta-encyclopedia-test-")
os.environ["HOME"] = TMP                       # nothing of the user's is read or written
os.environ["XDG_CONFIG_HOME"] = os.path.join(TMP, ".config")
os.environ["XDG_CACHE_HOME"] = os.path.join(TMP, ".cache")
for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES"):
    os.environ.pop(name, None)
os.environ["LANG"] = "C"

DATA = json.load(open(os.path.join(HERE, "data", "encyclopedia.json"), encoding="utf-8"))
Q, WORDS = DATA["questions"], DATA["words"]

passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
        print("OK  ", name)
    else:
        failed += 1
        print("FAIL", name, detail)


# --- no network and no program before the click ----------------------------------------
CALLS = []


def refuse(what):
    def call(*a, **_k):
        CALLS.append((what, str(a[0])[:80] if a else ""))
        raise OSError("refused by the test: %s" % what)
    return call


real = {"urlopen": urllib.request.urlopen, "connect": socket.create_connection,
        "getaddrinfo": socket.getaddrinfo}
urllib.request.urlopen = refuse("urlopen")
socket.create_connection = refuse("connect")
socket.getaddrinfo = refuse("getaddrinfo")

import system  # noqa: E402

system.spawn = refuse("spawn")


# --- a fake python3-libzim 3.6 ------------------------------------------------------------
BOOKS = {}            # path of a ZIM file -> its fixture
API = {"new": False}  # True: the later API (get_results, result objects)
SLOW = {"seconds": 0.0}


class _Item:
    def __init__(self, html):
        self.content = memoryview(html.encode("utf-8"))
        self.mimetype = "text/html"
        self.size = len(self.content)


class _Entry:
    def __init__(self, book, path):
        self.book, self.path = book, path
        self.is_redirect = path in book["redirects"]
        target = book["redirects"].get(path, path)
        self.title = target.replace("_", " ") if not self.is_redirect else path.replace("_", " ")

    def get_redirect_entry(self):
        return _Entry(self.book, self.book["redirects"][self.path])

    def get_item(self):
        return _Item(self.book["articles"][self.book["redirects"].get(self.path, self.path)])


class Archive:
    def __init__(self, path):
        if SLOW["seconds"]:
            time.sleep(SLOW["seconds"])
        if path not in BOOKS:
            raise RuntimeError("not a ZIM file")
        self.book = BOOKS[path]
        self.has_fulltext_index = True

    def get_metadata(self, name):
        if name == "Date":
            return self.book["date"].encode()
        raise RuntimeError(name)

    def _paths(self):
        return list(self.book["articles"]) + list(self.book["redirects"])

    def has_entry_by_path(self, path):
        return path in self._paths()

    def get_entry_by_path(self, path):
        if path not in self._paths():
            raise KeyError(path)
        return _Entry(self.book, path)

    def has_entry_by_title(self, title):
        return self.has_entry_by_path(title.replace(" ", "_"))

    def get_entry_by_title(self, title):
        return self.get_entry_by_path(title.replace(" ", "_"))


class _Result:
    def __init__(self, path):
        self.path = path


class _Results:
    def __init__(self, paths):
        self.paths = paths

    def _get(self, start, n):
        for p in self.paths[start:start + n]:
            yield _Result(p) if API["new"] else p

    def __getattr__(self, name):
        if name == ("get_results" if API["new"] else "getResults"):
            return self._get
        raise AttributeError(name)


class SuggestionSearcher:
    def __init__(self, archive):
        self.archive = archive

    def suggest(self, text):
        low = text.lower()
        return _Results([p for p in self.archive._paths() if low in p.replace("_", " ").lower()])


class Query:
    def set_query(self, text):
        self.text = text
        return self


class Searcher:
    def __init__(self, archive):
        self.archive = archive

    def search(self, query):
        words = query.text.lower().split()
        return _Results([p for p, html in self.archive.book["articles"].items()
                         if all(w in html.lower() for w in words)])


for name, attrs in (("libzim", {}), ("libzim.reader", {"Archive": Archive}),
                    ("libzim.suggestion", {"SuggestionSearcher": SuggestionSearcher}),
                    ("libzim.search", {"Query": Query, "Searcher": Searcher})):
    module = types.ModuleType(name)
    module.__dict__.update(attrs)
    sys.modules[name] = module

from intelligence import brain, encyclopedia_download as D, websearch as W  # noqa: E402
from intelligence import sources as SRC  # noqa: E402
from intelligence.sources import encyclopedia as E  # noqa: E402

FOLDER = D.STATE_DIR
check("the encyclopedia lives in this user's cache folder",
      FOLDER == os.path.join(TMP, ".cache", "zeta", "encyclopedia"), FOLDER)


def install(lang, flavour="nopic", date="2026-11"):
    os.makedirs(FOLDER, exist_ok=True)
    path = os.path.join(FOLDER, "wikipedia_%s_all_%s_%s.zim" % (lang, flavour, date))
    with open(path, "wb") as f:
        f.write(b"ZIM")
    BOOKS[path] = DATA["books"][lang]
    return path


def ask(text):
    return E.lookup(text)


# --- the text of an article -----------------------------------------------------------------
it = DATA["books"]["it"]["articles"]
text, facts = E.article(it["Colosseo"])
lines = text.splitlines()
check("text: the introduction, without the note marks", WORDS["intro"] in text and "[1]" not in text)
check("text: the key facts of the infobox, as one line", facts == WORDS["facts"], facts)
check("text: a list is one line", WORDS["list"] in lines, lines)
check("text: headings on their own line", WORDS["heading"] in lines)
for word in WORDS["gone"]:
    check("text: %r is left out" % word, word not in text + facts)
part, _body = E.excerpt(it["Colosseo"], Q["colosseo"], 600)
check("excerpt: the opening, then the key facts, within the limit",
      part.splitlines()[1] == WORDS["facts"] and WORDS["intro"] in part.splitlines()[0] and len(part) <= 600, part)
energy = E.article(DATA["books"]["en"]["articles"]["Mass–energy_equivalence"])[0]
check("text: a formula once, from its picture's text", energy.count("E=mc^{2}") == 1, energy)
check("text: a visible formula from its MathML alttext, not its parts",
      "a^{2}+b^{2}=c^{2}" in energy and " z q" not in energy, energy)
check("text: an exponent keeps its caret", "10^16 joules" in energy, energy)
check("text: broken HTML does not raise", E.article("<p>one <b>two <i>three</p></div>") == ("one two three", ""))
check("text: nothing from nothing", E.article("") == ("", ""))

# --- before anything is installed: nothing, and no network ------------------------------------
check("nothing installed: no source", ask(Q["colosseo"]) == [])
check("nothing installed: no encyclopedia", D.installed() == [] and D.for_language("it") == [])

# --- finding the article ---------------------------------------------------------------------
IT = install("it")
check("installed: listed with language, edition and date",
      [(b["lang"], b["flavour"], b["date"]) for b in D.installed()] == [("it", "nopic", "2026-11")])
reader = E.LibzimReader(IT)
check("find: the exact title", E.find_article(reader, "Colosseo") == ("Colosseo", "Colosseo"))
check("find: a lowercase name gets its capitals", E.find_article(reader, "federico fellini") ==
      ("Federico Fellini", "Federico_Fellini"))
check("find: a redirect leads to its article", E.find_article(reader, "Anfiteatro Flavio") ==
      ("Colosseo", "Colosseo"))
check("find: a subject the edition lacks", E.find_article(reader, "Ipazia di Alessandria") is None)
check("find: the edition's date", reader.date() == "2026-11-16")

src = ask(Q["colosseo"])
check("lookup: one source for a question about a thing", len(src) == 1, src)
s = src[0]
check("lookup: cited as Wikipedia offline with the edition",
      s.title == "Colosseo, Wikipedia (offline, 2026-11)", s.title)
check("lookup: the article's address, for the licence", s.url == "https://it.wikipedia.org/wiki/Colosseo")
check("lookup: the edition's date, not today's", s.retrieved == "2026-11-16")
check("lookup: never kept in the store (it is here already)", s.keep is False and s.site == E.SITE)
check("lookup: introduction and key facts within the limit",
      WORDS["intro"] in s.snippet and "Inaugurazione" in s.snippet and len(s.snippet) <= E.EXCERPT_CHARS,
      s.snippet)
check("lookup: a redirect is followed", ask(Q["anfiteatro"])[0].title.startswith("Colosseo,"))

# follow-ups read the same article
src = ask(Q["fellini"])
check("lookup: a person", src and src[0].title.startswith("Federico Fellini,"))
follow = ask(Q["follow"])
check("follow-up: the same article, the passage that answers",
      follow and WORDS["born"] in follow[0].snippet, follow)
check("follow-up: and again", WORDS["died"] in ask(Q["follow_death"])[0].snippet)
check("follow-up: a question naming someone else is not one", ask(Q["follow_other"]) == [])
W._topic.update(title="Other", lang="en", url="https://en.wikipedia.org/wiki/Other", time=time.monotonic())
check("follow-up: an online article read later is the topic instead", ask(Q["follow"]) == [])
W.forget_topic()
check("lookup: an answer from here forgets the online topic",
      ask(Q["fellini"]) and W.topic() is None)

capital = ask(Q["capital"])
check("lookup: a fact about a place reads its article's key facts",
      capital and WORDS["capital"] in capital[0].snippet, capital)
entropy = ask(Q["entropy"])
check("lookup: «what is X» with an article before the name",
      entropy and WORDS["entropy"] in entropy[0].snippet, entropy)
check("lookup: a time-sensitive question is never answered from an old edition", ask(Q["sensitive"]) == [])
check("lookup: not a question about a thing", ask(Q["poem"]) == [])
check("lookup: a subject the edition lacks", ask(Q["unknown"]) == [])

# two editions: the question's language first, then the other one
EN = install("en", "mini", "2026-06")
check("languages: an English question reads the English edition",
      ask(Q["energy"])[0].url == "https://en.wikipedia.org/wiki/Mass%E2%80%93energy_equivalence")
check("languages: full-text search when no title matches",
      ask(Q["energy_search"])[0].title.startswith("Mass–energy equivalence,"))
check("languages: an English question about a subject only the Italian edition has",
      ask(Q["fellini_en"])[0].url == "https://it.wikipedia.org/wiki/Federico_Fellini")
check("languages: the order", [b["lang"] for b in D.for_language("en")] == ["en", "it"])

# the later python-libzim API (get_results, result objects)
API["new"] = True
check("libzim: the later result API works too", ask(Q["energy_search"]) != [])
API["new"] = False

# the time limit, one lookup at a time
E.LOOKUP_SECONDS, SLOW["seconds"] = 0.3, 1.0
started = time.monotonic()
check("time limit: a slow file gives no source", ask(Q["colosseo"]) == [])
check("time limit: kept", time.monotonic() - started < 0.9, time.monotonic() - started)
check("time limit: one at a time", ask(Q["colosseo"]) == [])
SLOW["seconds"] = 0.0
time.sleep(1.0)
E.LOOKUP_SECONDS = 4.0
check("time limit: the next lookup works again", ask(Q["colosseo"]) != [])
BOOKS.pop(IT)
check("a damaged file gives no source, no error", ask(Q["colosseo"]) == [])
BOOKS[IT] = DATA["books"]["it"]


# --- the hook in sources.context ------------------------------------------------------------
class Fake:
    _token = None
    _given_sources = None


ONLINE = []


def online_lookup(*a, **_k):
    ONLINE.append(a[0])
    return [], True


W.lookup = online_lookup
SRC.weather.last = lambda: None
SRC.webpage.last = lambda: None
got = SRC.context(Fake(), Q["colosseo"], {"web_lookup": False})
check("context: with looking online off, the offline encyclopedia answers",
      got and got[0] == "sources" and got[1][0].site == E.SITE, got)
check("context: off and nothing offline: the usual flow", SRC.context(Fake(), Q["poem"], {"web_lookup": False})
      is None)
got = SRC.context(Fake(), Q["fellini"], {"web_lookup": True})
check("context: online on, the offline encyclopedia first", got and got[1][0].site == E.SITE and not ONLINE)
SRC.context(Fake(), Q["unknown"], {"web_lookup": True})
check("context: not offline, then online", ONLINE == ["Ipazia di Alessandria"], ONLINE)

# --- the Settings offer: sizes, disk, languages -----------------------------------------------
check("offer: Italian system: Italian then English", D.languages("it") == ["it", "en"])
check("offer: other systems: English", D.languages("de") == ["en"] and D.languages("en") == ["en"])
options = D.choices("it", 20_000_000_000)
check("offer: four editions with sizes",
      [(o["lang"], o["flavour"]) for o in options] == [("it", "mini"), ("it", "nopic"), ("en", "mini"),
                                                         ("en", "nopic")])
check("offer: the largest that fits comes first", options[D.default_choice(options)]["flavour"] == "nopic")
small = D.choices("it", 6_000_000_000)
check("offer: little space, the short edition", small[D.default_choice(small)]["flavour"] == "mini")
none = D.choices("it", 1_000_000)
check("offer: no space, the smallest, marked as not fitting",
      none[D.default_choice(none)]["flavour"] == "mini" and not any(o["fits"] for o in none))
check("offer: the title", D.choice_title(options[1]) == "Italian, full articles without pictures (10.7 GB)",
      D.choice_title(options[1]))
check("offer: the installed one", D.installed_title(D.installed()[0]) ==
      "Wikipedia in Italian, 2026-11 edition (0.0 GB)", D.installed_title(D.installed()[0]))
check("status: downloading", D.status_text({"state": "downloading", "done": 2e9, "total": 1.07e10}) ==
      "Downloading the encyclopedia: 2.0 of 10.7 GB.")
check("status: disk", "needs 12.7 GB" in D.status_text({"state": "failed", "reason": "disk", "need": 12.7e9}))

# --- nothing went out before the click -------------------------------------------------------
check("before the click: no network call and no program started", CALLS == [], CALLS)


def calls_of(path, attr):
    """(function names) enclosing every call of `<something>.attr(...)` in a file."""
    tree = ast.parse(open(path, encoding="utf-8").read())
    found = []

    def walk(node, where):
        for child in ast.iter_child_nodes(node):
            inside = child.name if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) else where
            if (isinstance(child, ast.Call) and isinstance(child.func, ast.Attribute)
                    and child.func.attr == attr and isinstance(child.func.value, ast.Name)
                    and child.func.value.id == "E"):
                found.append(where)
            walk(child, inside)
    walk(tree, "")
    return found


GROUP = os.path.join(ZETA, "ui", "encyclopedia_group.py")
check("click: the download starts only in the button's click handler", calls_of(GROUP, "start") == ["clicked"])
group = open(GROUP, encoding="utf-8").read()
check("click: that handler is connected to the button's click", 'button.connect("clicked", clicked)' in group)
users = []
for folder, _dirs, files in os.walk(CHROOT):
    for f in files:
        path = os.path.join(folder, f)
        try:
            body = open(path, encoding="utf-8").read()
        except (UnicodeDecodeError, OSError):
            continue
        if "zeta-encyclopedia" in body or "encyclopedia_download.start" in body or ".run(" in body and \
                "encyclopedia_download" in body:
            users.append(os.path.relpath(path, CHROOT))
check("click: nothing else starts the download (no unit, timer or autostart)",
      sorted(users) == ["usr/lib/zeta/intelligence/encyclopedia_download.py",
                        "usr/lib/zeta/ui/encyclopedia_group.py", "usr/libexec/zeta-encyclopedia"],
      users)

# start(): the worker, with the edition, through brain.start
STARTED = []
system.spawn = lambda cmd: STARTED.append(cmd) or True
brain.live_session = lambda: False
check("start: the worker with language and edition", D.start("it", "nopic") and
      STARTED == [[D.WORKER, "it", "nopic"]], STARTED)
check("start: anything else is refused", not D.start("xx", "nopic") and not D.start("it", "maxi")
      and len(STARTED) == 1)
brain.live_session = lambda: True
check("start: refused in the live session", not D.start("it", "mini")
      and brain.read_state(FOLDER).get("reason") == "live")
brain.live_session = lambda: False

# --- the metalink -------------------------------------------------------------------------------
BODY = os.urandom(3 * 1024 * 1024 + 4321)
SHA = hashlib.sha256(BODY).hexdigest()
NAME = "wikipedia_it_all_mini_2026-12.zim"


def metalink(name=NAME, size=None, sha=SHA):
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<metalink xmlns="urn:ietf:params:xml:ns:metalink">\n'
            '  <generator>MirrorBrain/2.19.0</generator>\n  <file name="%s">\n    <size>%d</size>\n'
            '    <hash type="md5">00</hash>\n    <hash type="sha-256">%s</hash>\n'
            '    <pieces length="4194304" type="sha-1"><hash>aa</hash></pieces>\n'
            '    <url location="nl" priority="1">https://mirror.example/zim/wikipedia/%s</url>\n'
            '  </file>\n</metalink>\n' % (name, len(BODY) if size is None else size, sha, name))


plan = D.parse_metalink(metalink(), "it", "mini")
check("metalink: name, size, digest", plan == {"name": NAME, "size": len(BODY), "digest": "sha256:" + SHA}, plan)


def meta_error(text, lang="it", flavour="mini"):
    try:
        D.parse_metalink(text, lang, flavour)
    except D.EncyclopediaError as e:
        return e.kind
    return ""


check("metalink: another language is refused", meta_error(metalink(), "en") == "meta")
check("metalink: another edition is refused", meta_error(metalink(), "it", "nopic") == "meta")
check("metalink: a strange name is refused", meta_error(metalink("../../x.zim")) == "meta")
check("metalink: no SHA-256 is refused", meta_error(metalink(sha="x")) == "meta")
check("metalink: an absurd size is refused", meta_error(metalink(size=10 ** 13)) == "meta")
check("metalink: the permanent address", D.metalink_url("it", "nopic") ==
      "https://download.kiwix.org/zim/wikipedia_it_all_nopic.zim.meta4")

# --- https only, also across redirects (SEC-1, AUD-1 L10) ------------------------------------------
import email.message  # noqa: E402
import io  # noqa: E402
import urllib.error  # noqa: E402
import urllib.response  # noqa: E402
from intelligence import model_store  # noqa: E402
from system import https_only  # noqa: E402

handler = https_only.HttpsRedirects()
start = urllib.request.Request("https://download.kiwix.org/zim/wikipedia_it_all_mini.zim.meta4")
try:
    handler.redirect_request(start, None, 302, "Found", {}, "http://mirror.example/x.meta4")
    check("redirect: https to http refused", False)
except urllib.error.HTTPError as e:
    check("redirect: https to http refused", e.code == 302 and "https only" in str(e.reason))
check("redirect: https to https followed", handler.redirect_request(
    start, None, 302, "Found", {}, "https://mirror.example/x.meta4").full_url == "https://mirror.example/x.meta4")
check("redirect: plain http (only the tests' local server) stays as before", handler.redirect_request(
    urllib.request.Request("http://127.0.0.1/a"), None, 301, "Moved", {}, "http://127.0.0.1/b") is not None)
check("the metalink and the file use the https-only opener",
      D.open_url is https_only.open_url and model_store.open_url is https_only.open_url)
REDIRECT = {}


class FakeHttps(urllib.request.BaseHandler):
    """download.kiwix.org over "https": the permanent address redirects to REDIRECT["to"]."""
    handler_order = 100

    def https_open(self, req):
        headers = email.message.Message()
        if req.full_url.endswith("wikipedia_it_all_mini.zim.meta4"):
            headers["Location"] = REDIRECT["to"]
            resp = urllib.response.addinfourl(io.BytesIO(b""), headers, req.full_url, 302)
        else:
            resp = urllib.response.addinfourl(io.BytesIO(metalink().encode()), headers, req.full_url, 200)
        resp.msg = "Found" if resp.code == 302 else "OK"
        return resp


saved_opener = https_only._OPENER
https_only._OPENER = urllib.request.build_opener(https_only.HttpsRedirects, FakeHttps)
REDIRECT["to"] = "http://evil.example/zim/wikipedia/%s.meta4" % NAME
try:
    D.fetch_metalink("it", "mini", "test")
    check("metalink: a redirect to plain http is refused", False)
except D.EncyclopediaError as e:
    check("metalink: a redirect to plain http is refused", e.kind == "http", e.detail)
REDIRECT["to"] = "https://download.kiwix.org/zim/wikipedia/%s.meta4" % NAME
check("metalink: a redirect that stays on https is followed",
      D.fetch_metalink("it", "mini", "test")["name"] == NAME)
https_only._OPENER = saved_opener

# --- the download (a local Kiwix) -----------------------------------------------------------------
urllib.request.urlopen = real["urlopen"]
socket.create_connection = real["connect"]
socket.getaddrinfo = real["getaddrinfo"]
MODE = {}
SEEN = []


class Kiwix(http.server.BaseHTTPRequestHandler):
    def log_message(self, *_a):
        pass

    def do_GET(self):
        if self.path == "/zim/wikipedia_it_all_mini.zim.meta4":         # the permanent address
            self.send_response(301)
            self.send_header("Location", "/zim/wikipedia/%s.meta4" % NAME)
            self.end_headers()
            return
        if self.path == "/zim/wikipedia/%s.meta4" % NAME:
            body = metalink().encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path == "/zim/wikipedia/" + NAME:                       # on to a mirror
            self.send_response(302)
            self.send_header("Location", "/mirror/" + NAME)
            self.end_headers()
            return
        if self.path != "/mirror/" + NAME:
            self.send_error(404)
            return
        SEEN.append(self.headers.get("Range"))
        body = bytes(len(BODY)) if MODE.pop("corrupt", False) else BODY
        start = 0
        rng = self.headers.get("Range", "")
        if rng.startswith("bytes="):
            start = int(rng[6:].split("-")[0])
            self.send_response(206)
            self.send_header("Content-Range", "bytes %d-%d/%d" % (start, len(body) - 1, len(body)))
        else:
            self.send_response(200)
        self.send_header("Content-Length", str(len(body) - start))
        self.end_headers()
        pause = MODE.pop("pause", False)
        try:
            for i in range(start, len(body), 256 * 1024):
                self.wfile.write(body[i:i + 256 * 1024])
                if pause and i >= 1024 * 1024:
                    brain.pause(FOLDER)
                    pause = False
                    time.sleep(0.3)
        except (BrokenPipeError, ConnectionResetError):
            pass


server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Kiwix)
threading.Thread(target=server.serve_forever, daemon=True).start()
SITE = "http://127.0.0.1:%d/zim" % server.server_address[1]
OLD = install("it", "mini", "2026-08")
open(os.path.join(FOLDER, "wikipedia_it_all_nopic_2026-01.zim.partial"), "wb").write(b"old part")
D.free_space = lambda _d=FOLDER: 10 ** 12

MODE["pause"] = True
code = D.run("it", "mini", site=SITE, user_agent="test")
state = brain.read_state(FOLDER)
partial = os.path.join(FOLDER, NAME + ".partial")
check("download: paused on request, the part kept", code == 0 and state["state"] == "paused"
      and 0 < os.path.getsize(partial) < len(BODY), state)
check("download: the part of another edition is deleted",
      not os.path.exists(os.path.join(FOLDER, "wikipedia_it_all_nopic_2026-01.zim.partial")))
os.unlink(os.path.join(FOLDER, "pause"))
have = os.path.getsize(partial)
code = D.run("it", "mini", site=SITE, user_agent="test")
state = brain.read_state(FOLDER)
final = os.path.join(FOLDER, NAME)
check("download: resumed with a range from where it stopped", SEEN[-1] == "bytes=%d-" % have, SEEN)
check("download: done, checked, named", code == 0 and state["state"] == "done"
      and open(final, "rb").read() == BODY and not os.path.exists(partial), state)
check("download: the older edition of the language is deleted, the other language kept",
      not os.path.exists(OLD) and os.path.exists(EN) and os.path.exists(IT) is False, os.listdir(FOLDER))
n = len(SEEN)
check("download: already here, nothing downloaded", D.run("it", "mini", site=SITE, user_agent="t") == 0
      and len(SEEN) == n and brain.read_state(FOLDER)["state"] == "done")

os.unlink(final)
MODE["corrupt"] = True
code = D.run("it", "mini", site=SITE, user_agent="test")
state = brain.read_state(FOLDER)
check("download: a damaged file is deleted and reported", code == 1 and state["reason"] == "digest"
      and not os.path.exists(partial) and not os.path.exists(final), state)
D.free_space = lambda _d=FOLDER: 1000
code = D.run("it", "mini", site=SITE, user_agent="test")
check("download: not enough space, nothing downloaded", code == 1 and brain.read_state(FOLDER)["reason"] == "disk"
      and not os.path.exists(partial))
check("download: the failure in words", "needs" in D.status_text(brain.read_state(FOLDER)))
code = D.run("it", "nopic", site=SITE, user_agent="test")
check("download: an edition the server lacks", code == 1 and brain.read_state(FOLDER)["reason"] == "http")
lock, n = brain.take_lock(FOLDER), len(SEEN)
check("download: one at a time", D.run("it", "mini", site=SITE, user_agent="t") == 0 and len(SEEN) == n)
os.close(lock)

# --- removing ---------------------------------------------------------------------------------------
D.remove()
check("remove: every file of the encyclopedia is gone", os.listdir(FOLDER) == [], os.listdir(FOLDER))
check("remove: no source any more", ask(Q["energy"]) == [])

server.shutdown()
print("\n%d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
