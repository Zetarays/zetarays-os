#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""The findings of the final 6.0 audit (AUD-G), fixed by FIX-G:

- H2: a real place (Poland, Cairo, Romagna, lowercase english names) is never
  replaced by another country for capital, population and area; a
  misspelled country is still corrected
- M1: a time given as an answer («the 15th at 10» and its Italian form) is never
  read again as a power; maths said carelessly still is
- M2: amazon or youtube alone are music only with a music word: shopping,
  returns, video calls and videos are not; next/previous song is a control
- M3: an artist whose name contains "mia", "my" or "local" keeps the query
- M4: with no song in the Music folder, nothing goes online unless the user
  named a service before (music.json) and looking online is on; the reply
  says how to name one
- L1, L2: "who died in 2020?" sends nothing, "Hey Jude" keeps its first word,
  "Dell Inc" keeps no apostrophe
- L3: zeta-watch shows a process that only takes a browser's name by its file
- L4: computer use takes out only its own element references, not «Track #3»
- follow-up: a video or a shop named (YouTube, Amazon, eBay) is a search on that
  site, never a file search; the weather place after an articled preposition;
  "stop the music" (and a bare "stop" while something plays) pauses

What the person says is data: tools/tests/data/fixg_cases.json.
No network, no model.

    python3 tools/tests/test_fixg_fixes.py
"""
import importlib.machinery
import importlib.util
import json
import os
import sys
import tempfile
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
CHROOT = os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot")
sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))
os.environ.setdefault("ZETA_I18N_DATA", os.path.join(CHROOT, "usr", "share", "zeta", "i18n-data"))
TMP = os.path.realpath(tempfile.mkdtemp(prefix="zeta-fixg-test-"))
os.environ["HOME"] = TMP
os.environ["XDG_RUNTIME_DIR"] = TMP
for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LC_TIME"):
    os.environ.pop(name, None)
os.environ["LANG"] = "C"

from intelligence.agent import capabilities as C  # noqa: E402
from intelligence.agent import cap_compute as CC  # noqa: E402
from intelligence.agent import cap_media as M  # noqa: E402
from intelligence.agent import computer as CU  # noqa: E402
from intelligence.agent import music_streaming as MS  # noqa: E402
from intelligence.agent.understanding import understanding  # noqa: E402
from intelligence.sources import lookup as L  # noqa: E402

passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
    else:
        failed += 1
        print("FAIL", name, detail)


with open(os.path.join(HERE, "data", "fixg_cases.json"), encoding="utf-8") as f:
    DATA = json.load(f)

# ================================================================ H2 places
for question, subject in DATA["places_kept"]:
    r = L.route(question)
    check("H2 kept: " + question, r is not None and r.subject == subject, r)
for subject in DATA["subjects_kept"]:
    for kind in ("capital", "population", "area"):
        r = L._place(L.Route("wikidata", kind, subject))
        check("H2 subject kept: %s (%s)" % (subject, kind), r.subject == subject, r.subject)
for question, subject in DATA["place_typos"]:
    r = L.route(question)
    check("H2 typo still corrected: " + question, r is not None and r.subject == subject, r)
check("H2 another kind is never corrected", L._place(L.Route("wikidata", "born", "austrlia")).subject == "austrlia")

# ================================================================ M1 a time is no power
for question in DATA["not_compute"]:
    got = understanding(question)
    check("M1 not maths: " + question, not got or got[0][0] != "compute", got)
    check("M1 not solved: " + question, CC.solve(question, live=False) is None)
for question, piece in DATA["compute"]:
    out = CC.solve(question)
    check("M1 still maths: " + question, out is not None and out.ok and piece in out.message, out and out.message)
TIME = DATA["not_compute"][0]
check("M1 the time words are never corrected", CC.second_try(TIME) == CC.clean(TIME), CC.second_try(TIME))

# ================================================================ M2 shops and videos
for said in DATA["not_music"]:
    got = understanding(said)
    check("M2 not music: " + said, not got or got[0][0] != "play_music", got)
for said, action in DATA["skip_song"]:
    got = understanding(said)
    check("M2 next or previous song: " + said, got == [("media_control", {"action": action})], got)
for said, want in DATA["music"]:
    got = understanding(said)
    args = dict(got[0][1]) if got and got[0][0] == "play_music" else None
    if args and "service" in args:
        args["service"] = MS.service_key(args["service"])
    check("M2 music: " + said, args == want, got)

# ================================================================ M3 artists
for said, want in DATA["artists"]:
    got = understanding(said)
    check("M3: " + said, got == [("play_music", want)], got)
check("M3 local_source keeps a name", MS.local_source("Mia Martini") == ("Mia Martini", False))
check("M3 local_source takes the folder words out", MS.local_source("Vasco from my folder") == ("Vasco", True))

# ================================================================ M4 no service chosen: nothing online
streamed = []
EMPTY = os.path.join(TMP, "Music-empty")
os.makedirs(EMPTY)
HINT = "To listen online, name the service: “play lofi on YouTube Music”."


def play_music(args, chosen, online, folder=EMPTY):
    with mock.patch.object(MS, "play", lambda *a, **k: streamed.append(a) or C.Outcome(True, "streamed")), \
            mock.patch.object(MS, "chosen", lambda: chosen), \
            mock.patch.object(M.sources, "online", lambda settings=None: online), \
            mock.patch.object(C, "folder_of", lambda place: folder), \
            mock.patch.object(C, "_players", lambda: []), mock.patch.object(M, "_mpv_alive", lambda: False):
        return M.play_music(args)


for args in ({}, {"mood": "relaxing"}, {"mood": "jazz"}, {"query": "Queen"}):
    del streamed[:]
    out = play_music(args, None, True)
    check("M4 empty folder, no service chosen: nothing online %s" % args, not streamed and not out.ok, streamed)
    check("M4 the reply says how to listen online %s" % args, out.message.endswith(HINT) and
          "There are no songs in your Music folder" in out.message, out.message)
del streamed[:]
out = play_music({}, None, True, folder=os.path.join(TMP, "no-such-folder"))
check("M4 no Music folder: nothing online, with the hint", not streamed and out.message ==
      "I can't find your Music folder. " + HINT, out.message)
del streamed[:]
out = play_music({"mood": "jazz"}, "deezer", True)
check("M4 a service named before, looking online on: it streams", streamed == [("deezer", "jazz")] and
      out.ok and out.message.startswith("There are no songs in your Music folder."), (streamed, out.message))
del streamed[:]
out = play_music({"mood": "jazz"}, "deezer", False)
check("M4 looking online off: nothing online", not streamed and not out.ok and out.message.endswith(HINT),
      (streamed, out.message))
del streamed[:]
out = play_music({"mood": "jazz", "source": "local"}, "deezer", True)
check("M4 only the Music folder: no hint, nothing online", not streamed and HINT not in out.message, out.message)
del streamed[:]
out = play_music({"service": "spotify", "query": "Queen"}, None, False)
check("M4 a service named now always plays", streamed == [("spotify", "Queen", False)], streamed)
MS.PREFS = os.path.join(TMP, ".config", "zeta", "music.json")
check("M4 no music.json: no service chosen", MS.chosen() is None and MS.preferred() in ("youtube_music", "spotify"))
MS.remember("tidal")
check("M4 music.json: the service chosen", MS.chosen() == "tidal" and MS.preferred() == "tidal")

# ================================================================ L1, L2 lookup
for question, want in DATA["lookup_low"]:
    r = L.route(question)
    got = None if r is None else "%s:%s:%s" % (r.name, r.kind, r.subject)
    check("L1/L2: " + question, got == want, got)
check("L2 English words keep no apostrophe", L.tidy("is Dell a good brand") == "is Dell a good brand",
      L.tidy("is Dell a good brand"))

# ================================================================ L4 computer use
for text, shown in (("Track #3 is playing", "Track #3 is playing"), ("issue #123 is open", "issue #123 is open"),
                    ('Type the name in #4, then press "Send" (#6)', 'Type the name in, then press "Send"'),
                    ("Press #12 to continue", "Press to continue"),
                    ("Press the Send button (number 16).", "Press the Send button."),
                    ("See ticket #42 [#7]", "See ticket #42")):
    check("L4: " + text, CU.for_user(text) == shown, CU.for_user(text))


# ================================================================ follow-up: named sites, weather places, stop
from intelligence.agent import cap_system as CS  # noqa: E402

for said, query, engine in DATA["web_sites"]:
    got = understanding(said)
    ok = bool(got) and got[0][0] == "search_web" and got[0][1]["query"] == query and \
        got[0][1]["engine"].lower() == engine
    check("site search: " + said, ok, got)
with mock.patch.object(CS, "language", lambda: "it"):
    check("Amazon's Italian site", CS.search_url("usb hub", "amazon") ==
          "https://www.amazon.it/s?k=usb+hub", CS.search_url("usb hub", "amazon"))
    check("eBay's Italian site", CS.search_url("lego", "ebay") == "https://www.ebay.it/sch/i.html?_nkw=lego")
with mock.patch.object(CS, "language", lambda: "en"):
    check("Amazon's .com site in English", CS.search_url("headphones", "amazon") ==
          "https://www.amazon.com/s?k=headphones", CS.search_url("headphones", "amazon"))
    check("the other engines unchanged", CS.search_url("cats", "youtube") ==
          "https://www.youtube.com/results?search_query=cats")

for said, place in DATA["weather_places"]:
    got = understanding(said)
    ok = bool(got) and got[0][0] == "weather" and (got[0][1].get("place") or "").lower() == (place or "")
    check("weather place: " + said, ok, got)

for said in DATA["stop_music"]:
    got = understanding(said)
    check("stop the music: " + said, got == [("media_control", {"action": "pause"})], got)
for said in DATA["stop_bare"]:
    with mock.patch.object(M, "_playing", lambda: True):
        got = understanding(said)
    check("bare stop while music plays: " + said, got == [("media_control", {"action": "pause"})], got)
    with mock.patch.object(M, "_playing", lambda: False):
        got = understanding(said)
    check("bare stop with nothing playing is no pause: " + said, not got or got[0][0] != "media_control", got)
with mock.patch.object(M, "_mpv_get", lambda prop: False), mock.patch.object(C, "_players", lambda: []):
    check("playing: ZETA's mpv not paused", M._playing())
with mock.patch.object(M, "_mpv_get", lambda prop: None), \
        mock.patch.object(C, "_players", lambda: [("org.mpris.MediaPlayer2.vlc", "Playing")]):
    check("playing: an MPRIS player", M._playing())
with mock.patch.object(M, "_mpv_get", lambda prop: True), \
        mock.patch.object(C, "_players", lambda: [("org.mpris.MediaPlayer2.vlc", "Paused")]):
    check("nothing playing", not M._playing())


# ================================================================ L3 zeta-watch
def load_script(name):
    path = os.path.join(CHROOT, "usr", "libexec", name)
    loader = importlib.machinery.SourceFileLoader(name.replace("-", "_"), path)
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


ZW = load_script("zeta-watch")
SS = "\n".join([
    'udp UNCONN 0 0 0.0.0.0:41234 0.0.0.0:* users:(("firefox-esr",pid=101,fd=55))',
    'udp UNCONN 0 0 0.0.0.0:41235 0.0.0.0:* users:(("firefox-esr",pid=666,fd=3))',
    'udp UNCONN 0 0 0.0.0.0:52300 0.0.0.0:* users:(("avahi-daemon",pid=7,fd=12))',
    'tcp LISTEN 0 128 0.0.0.0:22 0.0.0.0:* users:(("sshd",pid=9,fd=3))',
])
EXES = {"101": "/usr/lib/firefox-esr/firefox-esr", "666": "/home/x/.cache/firefox-esr", "7": "/usr/sbin/avahi-daemon"}


def fake_readlink(path):
    pid = path.split("/")[2]
    if pid not in EXES:
        raise OSError("no such process")
    return EXES[pid]


with mock.patch.object(ZW, "capture", lambda cmd, timeout=30: SS), mock.patch.object(ZW.os, "readlink", fake_readlink):
    items = ZW.listeners()
check("L3 the real Firefox keeps its name", ("udp", "0.0.0.0", 41234, "firefox-esr") in items, items)
check("L3 a fake Firefox is shown by its file", ("udp", "0.0.0.0", 41235, "/home/x/.cache/firefox-esr") in items, items)
check("L3 avahi-daemon and sshd unchanged", ("udp", "0.0.0.0", 52300, "avahi-daemon") in items and
      ("tcp", "0.0.0.0", 22, "sshd") in items, items)
events = ZW.W.new_listeners(set(), items)
check("L3 only the fake one and sshd are reported", sorted(e["params"]["port"] for e in events) == [22, 41235],
      events)

print("test_fixg_fixes: %d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
