#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for music on streaming services (6.0, agent/music_streaming.py
through play_music in cap_media.py): the routing in Italian and English,
each service's search address, the ARM fallback to the Spotify web player,
the remembered service, the stop on sign-in, cookie and payment pages, no
press outside the service's own hosts or outside the web page, Esc, the
Spotify app, the MPRIS controls on the player that plays, and the local
music requests unchanged.

No D-Bus, no browser, no accessibility bus: busctl goes through a fake
state.run, programs through a fake state.launch, the accessibility bus
(system/ui.py) through a fake music_streaming._ui. What the person says is
data: tools/tests/data/music_streaming.json.

    python3 tools/tests/test_music_streaming.py
"""
import json
import os
import socket
import sys
import tempfile
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
CHROOT = os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot")
sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))
os.environ.setdefault("ZETA_I18N_DATA", os.path.join(CHROOT, "usr", "share", "zeta", "i18n-data"))
TMP = os.path.realpath(tempfile.mkdtemp(prefix="zeta-music-streaming-test-"))
os.environ["HOME"] = TMP
os.environ["XDG_RUNTIME_DIR"] = TMP
for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LC_TIME"):
    os.environ.pop(name, None)
os.environ["LANG"] = "C"

from intelligence.agent import capabilities as C  # noqa: E402
from intelligence.agent import cap_media as M  # noqa: E402
from intelligence.agent import music_streaming as MS  # noqa: E402
from intelligence.agent import state as S  # noqa: E402
from intelligence.agent.understanding import understanding  # noqa: E402
from system import computer_io as IO  # noqa: E402

passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
    else:
        failed += 1
        print("FAIL", name, detail)


with open(os.path.join(HERE, "data", "music_streaming.json"), encoding="utf-8") as f:
    DATA = json.load(f)

MS.PREFS = os.path.join(TMP, ".config", "zeta", "music.json")
MS.WAIT, MS.VERIFY, MS.STEP, MS.NO_BUS = 0.6, 0.5, 0.05, 0.3

# ================================================================ routing
for said, cap, want in DATA["understood"]:
    got = understanding(said)
    ok = bool(got) and len(got) == 1 and got[0][0] == cap
    if ok:
        args = dict(got[0][1])
        if "service" in args:
            args["service"] = MS.service_key(args["service"])
        ok = args == want
    check("understood: " + said, ok, str(got))
for said, cap in DATA["not_streaming"]:
    got = understanding(said)
    name = got[0][0] if got else None
    ok = name == cap and not (name == "play_music" and ("service" in got[0][1] or "query" in got[0][1]))
    check("not streaming: " + said, ok, str(got))
for mood, query in DATA["stream_queries"]:
    check("search words for the mood " + mood, MS.stream_query(mood) == query, MS.stream_query(mood))
check("service names", MS.service_key("YouTube Music") == "youtube_music" and MS.service_key("Spotify") ==
      "spotify" and MS.service_key("apple_music") == "apple_music" and MS.service_key("napster") is None)
check("query fillers", MS.clean_query("un po' di jazz") == "jazz" and MS.clean_query("something") == "" and
      MS.clean_query("La Bamba") == "La Bamba")

# ================================================================ the addresses
URLS = {"spotify": "https://open.spotify.com/search/Bohemian%20Rhapsody",
        "youtube_music": "https://music.youtube.com/search?q=Bohemian%20Rhapsody",
        "apple_music": "https://music.apple.com/search?term=Bohemian%20Rhapsody",
        "amazon_music": "https://music.amazon.com/search/Bohemian%20Rhapsody",
        "deezer": "https://www.deezer.com/search/Bohemian%20Rhapsody",
        "tidal": "https://tidal.com/search?q=Bohemian%20Rhapsody"}
for key, url in URLS.items():
    check("search address: " + key, MS.search_url(key, "Bohemian  Rhapsody") == url, MS.search_url(key, "Bohemian Rhapsody"))
    check("home page: " + key, MS.search_url(key, "") == MS.SERVICES[key][2])
    check("its own host: " + key, MS.page_kind(key, url) == "service", MS.page_kind(key, url))
check("query encoded", MS.search_url("deezer", "AC/DC & co?") == "https://www.deezer.com/search/AC%2FDC%20%26%20co%3F")
check("Amazon's regional site", MS.page_kind("amazon_music", "https://music.amazon.it/search/queen") == "service")

# ================================================================ the pages
KINDS = [("youtube_music", "https://consent.youtube.com/m?continue=x", "cookies"),
         ("youtube_music", "https://accounts.google.com/ServiceLogin", "signin"),
         ("spotify", "https://accounts.spotify.com/it/login", "signin"),
         ("tidal", "https://login.tidal.com/authorize", "signin"),
         ("amazon_music", "https://www.amazon.it/ap/signin?x=1", "signin"),
         ("deezer", "https://www.deezer.com/it/login", "signin"),
         ("spotify", "https://open.spotify.com/premium", "payment"),
         ("apple_music", "https://music.apple.com/subscribe", "payment"),
         ("youtube_music", "https://evil.example/music.youtube.com", "elsewhere"),
         ("youtube_music", "http://music.youtube.com/search?q=x", "elsewhere"),
         ("youtube_music", "https://music.youtube.com.evil.example/search", "elsewhere"),
         ("youtube_music", "about:blank", "loading"),
         ("youtube_music", "about:neterror?e=dnsNotFound", "offline")]
for service, url, kind in KINDS:
    check("page %s is %s" % (url, kind), MS.page_kind(service, url) == kind, MS.page_kind(service, url))

DOC = [3, 0]
CHROME = [{"path": [0, 1], "role": "push button", "name": "Play Tab", "state": "", "box": [10, 10, 20, 20]}]


def item(path_tail, name, role="push button", state="", y=300):
    return {"path": DOC + path_tail, "role": role, "name": name, "state": state, "box": [100, y, 40, 40]}


def page(url, items, ok=True):
    return {"ok": ok, "url": url, "doc_path": DOC, "frame": [0, 0, 1200, 900], "items": CHROME + items, "text": ""}


YT = "https://music.youtube.com/search?q=Bohemian%20Rhapsody"
RESULTS = [item([1], "Sign in", "link", y=20), item([2], "Play", y=860), item([3], "Shuffle"),
           item([4], "Play next"), item([5], "Play Bohemian Rhapsody"), item([6], "Play Another One")]
verdict, best = MS.read_page("youtube_music", page(YT, RESULTS), "Bohemian Rhapsody")
check("the result that names the query", verdict == "play" and best["name"] == "Play Bohemian Rhapsody", str(best))
verdict, best = MS.read_page("youtube_music", page(YT, RESULTS[:4]), "Queen")
check("a bare Play low on the page is the player bar; Play next only queues; then Shuffle",
      verdict == "play" and best["name"] == "Shuffle", str(best))
verdict, best = MS.read_page("youtube_music", page(YT, RESULTS[:5]), "Queen")
check("any result's Play before Shuffle", verdict == "play" and best["name"] == "Play Bohemian Rhapsody", str(best))
verdict, best = MS.read_page("youtube_music", page(YT, [item([1], "Riproduci", y=200)] + RESULTS), "Queen")
check("a bare Play in the page, any language", verdict == "play" and best["name"] == "Riproduci", str(best))
verdict, best = MS.read_page("youtube_music", page(YT, [item([1], "Play Jazz Radio", "link"),
                                                       item([2], "Play Jazz Radio")]), "jazz")
check("a button before a link of the same name (the link opens a page)", verdict == "play" and
      best["role"] == "push button", str(best))
verdict, best = MS.read_page("youtube_music", page(YT, [item([1], "Play Queen", state="disabled")]), "Queen")
check("a disabled button is not pressed", verdict == "none", str(best))
verdict, best = MS.read_page("youtube_music", page(YT, []), "x")
check("the browser's own Play Tab is never pressed", verdict == "none", str(best))
verdict, _ = MS.read_page("youtube_music", page(YT, RESULTS + [item([9], "Accept all")]), "Bohemian Rhapsody")
check("a cookie banner stops it", verdict == "cookies", verdict)
for words in ("Refuse", "ACCEPT COOKIES", "Reject"):
    verdict, _ = MS.read_page("deezer", page("https://www.deezer.com/search/jazz", RESULTS + [item([9], words)]), "x")
    check("a cookie banner stops it: " + words, verdict == "cookies", verdict)
verdict, best = MS.read_page("spotify", page("https://open.spotify.com/search/x",
                                             RESULTS + [item([9], "Cookie Settings"), item([10], "Cookies", "link")]), "x")
check("a footer's «Cookie Settings» is not a banner", verdict == "play", verdict)
check("Spotify's log-in dialog address", MS.page_kind("spotify", "https://open.spotify.com/search/x#login") == "signin")
verdict, _ = MS.read_page("spotify", page("https://open.spotify.com/search/x",
                                          RESULTS + [item([9], "Password", "password text", "password")]), "x")
check("a password field stops it", verdict == "signin", verdict)
verdict, _ = MS.read_page("youtube_music", page("https://evil.example/", RESULTS), "Bohemian Rhapsody")
check("no press outside the service's hosts", verdict == "elsewhere", verdict)

# ================================================================ a fake desktop
BUS = {}
CALLS, LAUNCHED, UI = [], [], []
SCRIPT = {"pages": [], "after": None, "plays": True}


def fake_run(cmd, timeout=10, input_=None, c_locale=False):
    CALLS.append(cmd)
    if cmd[:2] == ["busctl", "--user"]:
        if "ListNames" in cmd:
            return 0, json.dumps({"type": "as", "data": [["org.freedesktop.DBus"] + list(BUS)]}), ""
        if "get-property" in cmd:
            name, prop = cmd[4], cmd[-1]
            v = BUS.get(name, {}).get(prop)
            if v is None:
                return 1, "", "no such property"
            return 0, json.dumps({"type": "s", "data": v}), ""
        if cmd[2] == "call":
            name, method = cmd[3], cmd[6]
            if name in BUS and method in ("Pause", "PlayPause"):
                BUS[name]["PlaybackStatus"] = "Paused"
            return (0, "", "") if name in BUS else (1, "", "no such name")
    return 0, "", ""


FIREFOX_WINDOW = {"address": "0x1", "pid": 4242, "class": "firefox-esr", "title": "YouTube Music", "focusHistoryID": 0}
SPOTIFY_WINDOW = {"address": "0x2", "pid": 4343, "class": "Spotify", "title": "Spotify", "focusHistoryID": 0}
WINDOWS = [FIREFOX_WINDOW]


def fake_ui(command, window, **arguments):
    UI.append((command, window.get("class") if window else None, arguments))
    if command == "press":
        if SCRIPT["plays"]:
            BUS["org.mpris.MediaPlayer2.firefox.instance_1_7"] = {
                "PlaybackStatus": "Playing", "Metadata": {"xesam:title": {"type": "s", "data": "Bohemian Rhapsody"}}}
        return {"ok": True, "name": arguments.get("name")}
    pages = SCRIPT["pages"]
    if SCRIPT["after"] is not None and any(c[0] == "press" for c in UI):
        return SCRIPT["after"]
    return pages.pop(0) if len(pages) > 1 else (pages[0] if pages else {"ok": False, "error": "no-app"})


def which(spotify):
    return lambda name: {"firefox-esr": "/usr/bin/firefox-esr", "spotify": spotify}.get(name)


def desktop(spotify=None, machine="x86_64"):
    return [mock.patch.object(S, "run", fake_run),
            mock.patch.object(S, "launch", lambda cmd, **k: LAUNCHED.append(cmd)),
            mock.patch.object(S, "desktop_active", lambda: True),
            mock.patch.object(S, "windows", lambda: list(WINDOWS)),
            mock.patch.object(MS, "_ui", fake_ui),
            mock.patch.object(MS, "_sleep", lambda s: None),
            mock.patch.object(MS.shutil, "which", which(spotify)),
            mock.patch.object(MS.platform, "machine", lambda: machine),
            mock.patch.object(IO, "_hypr", lambda msg, timeout=3.0: None)]


class Many:
    def __init__(self, patches):
        self.patches = patches

    def __enter__(self):
        for p in self.patches:
            p.__enter__()

    def __exit__(self, *exc):
        for p in reversed(self.patches):
            p.__exit__(*exc)


def reset(pages, after=None, plays=True):
    BUS.clear()
    del CALLS[:], LAUNCHED[:], UI[:]
    SCRIPT.update(pages=list(pages), after=after, plays=plays)


def pressed():
    return [c for c in UI if c[0] == "press"]


# ================================================================ the preference
check("no preference, no Spotify app: YouTube Music", MS.preferred() == "youtube_music")
with Many(desktop(spotify="/usr/bin/spotify")):
    check("no preference, the Spotify app installed: Spotify", MS.preferred() == "spotify")
with Many(desktop(spotify="/usr/bin/spotify", machine="aarch64")):
    check("on ARM there is no Spotify app", MS.spotify_app() is None and MS.preferred() == "youtube_music")

# ================================================================ YouTube Music, started
with Many(desktop()):
    reset([{"ok": True, "url": "about:blank", "doc_path": DOC, "items": [], "frame": [0, 0, 1200, 900]},
           page(YT, RESULTS)])
    es = M.play_music({"service": "YouTube Music", "query": "Bohemian Rhapsody"})
    check("YouTube Music: playing", es.ok and es.message == "I'm playing Bohemian Rhapsody on YouTube Music.",
          es.message)
    check("Firefox opened on the search", LAUNCHED and LAUNCHED[0] == ["firefox-esr", "--new-tab", YT],
          str(LAUNCHED))
    check("the result's own Play pressed, by its path and name",
          pressed() and pressed()[0][2] == {"path": DOC + [5], "name": "Play Bohemian Rhapsody"}, str(pressed()))
    with open(MS.PREFS, encoding="utf-8") as f:
        check("the service remembered", json.load(f) == {"service": "youtube_music"})
    check("the preference file is private", oct(os.stat(MS.PREFS).st_mode & 0o777) == "0o600")

    # the MPRIS controls reach the player that plays, not another one
    BUS["org.mpris.MediaPlayer2.vlc"] = {"PlaybackStatus": "Paused", "Metadata": {}}
    es = M.now_playing({})
    check("«what am I listening to» names the browser's song", es.ok and "Bohemian Rhapsody" in es.message and
          "firefox" in es.message, es.message)
    del CALLS[:]
    es = C.REGISTRY["media_control"].execute({"action": "pause"})
    call = [c for c in CALLS if c[2:3] == ["call"] and "Pause" in c]
    check("«pause» goes to the browser that plays", es.ok and call and
          call[0][3] == "org.mpris.MediaPlayer2.firefox.instance_1_7", str(call))

    # a mood with no song in the Music folder: the remembered service
    reset([page("https://www.deezer.com/it/search/jazz", [item([1], "Play jazz")])])
    MS.remember("deezer")
    with mock.patch.object(C, "folder_of", lambda place: os.path.join(TMP, "Music-none")):
        es = M.play_music({"mood": "jazz"})
    check("no Music folder: the remembered service", es.ok and LAUNCHED and
          LAUNCHED[0][-1] == "https://www.deezer.com/search/jazz", str((LAUNCHED, es.message)))

# ================================================================ the stops
with Many(desktop()):
    reset([page("https://consent.youtube.com/m?continue=x", [item([1], "Accept all"), item([2], "Reject all")])])
    es = MS.play("youtube_music", "Queen")
    check("cookie page: nothing pressed, it says so", not es.ok and not pressed() and "cookies" in es.message,
          es.message)

    reset([page(YT, RESULTS), page(YT, RESULTS + [item([9], "Reject all")])])
    es = MS.play("youtube_music", "Bohemian Rhapsody")
    check("a cookie banner that comes late: nothing pressed", not es.ok and not pressed() and
          "cookies" in es.message, es.message)

    reset([page("https://login.tidal.com/authorize?x", [item([1], "Email", "entry")])])
    es = MS.play("tidal", "Queen")
    check("sign-in page: nothing pressed, it says so", not es.ok and not pressed() and
          es.message == "To listen on TIDAL, sign in to your account first, then ask me again.", es.message)

    signin_dialog = page("https://open.spotify.com/search/Queen",
                         [item([5], "Play Queen"), item([8], "Log in"), item([9], "Sign up free")])
    reset([page("https://open.spotify.com/search/Queen", [item([5], "Play Queen")])], after=signin_dialog,
          plays=False)
    es = MS.play("spotify", "Queen")
    check("Spotify web: Play asks to log in, it says so", not es.ok and len(pressed()) == 1 and
          es.message.endswith("To listen on Spotify, sign in to your account first, then ask me again."), es.message)
    check("Spotify not installed: the web player, said", es.message.startswith("Spotify isn't installed") and
          LAUNCHED[0][-1] == "https://open.spotify.com/search/Queen", es.message)

    header = [item([1], "Sign In", y=20), item([5], "Play Queen")]
    reset([page("https://music.amazon.com/search/Queen", header)], plays=False,
          after=page("https://music.amazon.com/search/Queen", header + [item([7], "Sign In")]))
    es = MS.play("amazon_music", "Queen")
    check("Amazon: a sign-in dialog over a page that already had «Sign In»", not es.ok and len(pressed()) == 1 and
          "sign in" in es.message, es.message)

    reset([page("https://music.apple.com/us/search?term=Queen", [item([1], "Play Queen")])])
    real_press = fake_ui

    def short_track(command, window, **arguments):
        r = real_press(command, window, **arguments)
        if command == "press":
            BUS["org.mpris.MediaPlayer2.firefox.instance_1_7"]["Metadata"]["mpris:length"] = {
                "type": "x", "data": 30000000}
        return r
    with mock.patch.object(MS, "_ui", short_track):
        es = MS.play("apple_music", "Queen")
    check("a 30-second preview is said as one", es.ok and "preview" in es.message, es.message)

    reset([page("https://evil.example/", RESULTS)])
    es = MS.play("youtube_music", "Bohemian Rhapsody")
    check("another site: nothing pressed", not es.ok and not pressed() and "didn't press" in es.message, es.message)

    reset([page("https://music.apple.com/us/search?term=Queen", [item([1], "Play Queen")])], plays=False)
    es = MS.play("apple_music", "Queen")
    check("pressed, nothing plays: said honestly", not es.ok and len(pressed()) == 1 and
          "nothing is playing" in es.message, es.message)

    reset([page("https://music.youtube.com/search?q=Queen", [])])
    es = MS.play("youtube_music", "Queen")
    check("no Play button: the results are open, the user presses Play", not es.ok and
          es.message == "I opened the results on YouTube Music: press Play.", es.message)

    reset([page("https://music.youtube.com/search?q=Queen", [item([1], "Play Queen")])])
    es = MS.play("youtube_music", "Queen", search=True)
    check("«search ... on»: only the results", es.ok and not pressed() and UI == [], es.message)

# Esc during the wait: nothing pressed
a, b = socket.socketpair()
b.sendall(b"activewindow>>x\ncustom>>zeta-drive esc\n")
with Many(desktop() + [mock.patch.object(IO, "_hypr", lambda msg, timeout=3.0: "ok"),
                       mock.patch.object(IO, "_events_socket", lambda: a)]):
    reset([page(YT, RESULTS)])
    es = MS.play("youtube_music", "Bohemian Rhapsody")
    check("Esc: stopped, nothing pressed", not es.ok and not pressed() and es.message.startswith("Stopped"),
          es.message)
b.close()

# ================================================================ ARM and the Spotify app
with Many(desktop(spotify="/usr/bin/spotify", machine="aarch64")):
    reset([page("https://open.spotify.com/search/Queen", [item([5], "Play Queen")])])
    es = MS.play("spotify", "Queen")
    check("ARM: Spotify in the browser, said", es.ok and es.message.startswith("Spotify has no app for this "
          "processor") and LAUNCHED[0] == ["firefox-esr", "--new-tab", "https://open.spotify.com/search/Queen"],
          str((es.message, LAUNCHED)))

WINDOWS[:] = [SPOTIFY_WINDOW]
with Many(desktop(spotify="/usr/bin/spotify")):
    reset([])
    es = MS.play("spotify", "Bohemian Rhapsody")
    check("Spotify app, not running: started on its search", LAUNCHED == [
        ["/usr/bin/spotify", "--uri=spotify:search:Bohemian%20Rhapsody"]], str(LAUNCHED))
    check("Spotify app with nothing to read: the user presses Play", not es.ok and not pressed() and
          es.message == "I opened the results on Spotify: press Play.", es.message)

    reset([])
    BUS["org.mpris.MediaPlayer2.spotify"] = {"PlaybackStatus": "Paused", "Metadata": {}}
    es = MS.play("spotify", "Queen")
    opened = [c for c in CALLS if "OpenUri" in c]
    check("Spotify app running: its search through MPRIS", opened and opened[0][-1] == "spotify:search:Queen" and
          not LAUNCHED, str((opened, LAUNCHED)))
WINDOWS[:] = [FIREFOX_WINDOW]

# ================================================================ «pause» with several players
MPV = {"pause": False}


def fake_mpv(command, timeout=1.5):
    if command[:2] == ["set_property", "pause"]:
        MPV["pause"] = command[2]
    return {"error": "success", "data": MPV.get(command[1]) if len(command) > 1 else None}


with Many(desktop()), mock.patch.object(M, "_mpv_alive", lambda: True), \
        mock.patch.object(M, "_mpv_get", lambda prop: MPV.get(prop)), mock.patch.object(M, "mpv_command", fake_mpv):
    reset([])
    BUS["org.mpris.MediaPlayer2.firefox.instance_1_7"] = {"PlaybackStatus": "Paused", "Metadata": {}}
    es = C.REGISTRY["media_control"].execute({"action": "pause"})
    check("«pause»: ZETA's mpv, even with a paused browser tab open", es.ok and MPV["pause"] is True and
          es.message == "Paused: mpv.", es.message)
    es = C.REGISTRY["media_control"].execute({"action": "play"})
    check("«resume»: the browser tab that was paused first", es.ok and "firefox" in es.message, es.message)
    MPV["pause"] = False
    BUS["org.mpris.MediaPlayer2.firefox.instance_1_7"]["PlaybackStatus"] = "Playing"
    BUS["org.mpris.MediaPlayer2.vlc"] = {"PlaybackStatus": "Playing", "Metadata": {}}
    del CALLS[:]
    es = C.REGISTRY["media_control"].execute({"action": "pause"})
    paused_names = sorted(c[3] for c in CALLS if c[2:3] == ["call"] and c[-1] == "Pause")
    check("«pause»: every player that plays is silenced", es.ok and MPV["pause"] is True and paused_names == [
        "org.mpris.MediaPlayer2.firefox.instance_1_7", "org.mpris.MediaPlayer2.vlc"] and
        es.message == "Paused: mpv, firefox, vlc.", str((paused_names, es.message)))

with Many(desktop()):
    reset([])
    BUS["org.mpris.MediaPlayer2.firefox.instance_1_7"] = {"PlaybackStatus": "Paused", "Metadata": {}}
    with mock.patch.object(C, "folder_of", lambda place: os.path.join(TMP, "Music-none")), \
            mock.patch.object(M, "_mpv_alive", lambda: False):
        es = M.play_music({"source": "local"})
    check("«the music of my folder» never resumes a browser tab", not es.ok and not [
        c for c in CALLS if c[2:3] == ["call"] and c[-1] == "Play"], es.message)

# ================================================================ local music unchanged
streamed = []
with mock.patch.object(MS, "play", lambda *a, **k: streamed.append(a) or C.Outcome(True, "streamed")), \
        mock.patch.object(C, "folder_of", lambda place: os.path.join(TMP, "Music-none")), \
        mock.patch.object(C, "_players", lambda: []), mock.patch.object(M, "_mpv_alive", lambda: False):
    es = M.play_music({"source": "local"})
    check("«the music of my folder»: never a streaming service", not streamed and not es.ok and
          es.message == "I can't find your Music folder.", es.message)
    MUSIC = os.path.join(TMP, "Music")
    os.makedirs(os.path.join(MUSIC, "Jazz"))
    open(os.path.join(MUSIC, "Jazz", "So What.mp3"), "w").close()
    launched = []
    with mock.patch.object(C, "folder_of", lambda place: MUSIC), \
            mock.patch.object(S, "launch", lambda cmd, **k: launched.append(cmd)), \
            mock.patch.object(M, "_mpv_alive", lambda: bool(launched)), \
            mock.patch.object(M, "mpv_command", lambda *a, **k: None):
        es = M.play_music({"mood": "jazz"})
        check("a mood that matches the Music folder: ZETA's own player", es.ok and not streamed and
              launched and launched[0][0] == "mpv", str((es.message, launched)))
        launched.clear()
        es = M.play_music({"query": "So What"})
        check("a song in the Music folder: ZETA's own player", es.ok and not streamed and launched, es.message)
        es = M.play_music({"query": "Queen"})
        check("an artist not in the Music folder: the preferred service", es.ok and streamed and
              streamed[-1][1] == "Queen", str(streamed))

print("OK music streaming: %d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
