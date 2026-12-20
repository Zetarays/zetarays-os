# SPDX-License-Identifier: GPL-3.0-or-later
"""Music on streaming services (6.0), for play_music (cap_media.py).

«play Bohemian Rhapsody on Spotify», «play Queen on YouTube Music»:

  Spotify app    when it is installed (the .deb in /usr/bin, the flatpak
                 com.spotify.Client or the snap): its search opens with the
                 spotify:search: address (MPRIS OpenUri when it is already
                 running, else the app started with --uri). The app (a
                 Chromium shell) may show nothing on the accessibility bus,
                 so the first result is pressed only when its Play button
                 can be read there; otherwise the reply says the results
                 are open and the user presses Play. There is no Spotify app for ARM
                 (arm64): there the web player is used.
  web services   Firefox opens the service's own search page (SERVICES).
                 Then, for at most WAIT seconds, the page is read on the
                 accessibility bus (system/ui.py "items") and the first
                 result's Play button is pressed by its name (system/ui.py
                 "press": no pointer, no typing). Only on the service's own
                 hosts, never on a sign-in, cookie or payment page (the reply
                 tells the user to do that part), never in a password field.
                 Esc, or a key or click of the user's own, ends the wait and
                 nothing is pressed. It counts as started only when an MPRIS
                 player (Firefox, Spotify) says Playing afterwards.

This is a part of the music request the user made, not "ZETA uses the
computer": no model, no session loop, nothing left running. Nothing is
downloaded, installed or signed in to. The last service used is kept in
~/.config/zeta/music.json; without one, the Spotify app when installed,
else YouTube Music. Words and button names: i18n-data/media.json.
"""
from __future__ import annotations

import json
import os
import platform
import re
import select
import shutil
import time
from urllib.parse import quote, urlsplit

from i18n import tr
from i18n_data import load

from . import capabilities as C
from . import state as S
from .capabilities import Outcome

_W = load("media")

# key: (name shown, search address with %s, home page, hosts where Play may be pressed)
_AMAZON_TLDS = ("com", "co.uk", "de", "fr", "it", "es", "ca", "com.au", "com.br", "com.mx", "co.jp", "in")
SERVICES = {
    "spotify": ("Spotify", "https://open.spotify.com/search/%s", "https://open.spotify.com/",
                ("open.spotify.com",)),
    "youtube_music": ("YouTube Music", "https://music.youtube.com/search?q=%s", "https://music.youtube.com/",
                      ("music.youtube.com",)),
    "apple_music": ("Apple Music", "https://music.apple.com/search?term=%s", "https://music.apple.com/",
                    ("music.apple.com",)),
    "amazon_music": ("Amazon Music", "https://music.amazon.com/search/%s", "https://music.amazon.com/",
                     tuple("music.amazon." + t for t in _AMAZON_TLDS)),
    "deezer": ("Deezer", "https://www.deezer.com/search/%s", "https://www.deezer.com/",
               ("www.deezer.com", "deezer.com")),
    # listen.tidal.com now sends its visitors on to tidal.com (seen 19 Dec 2026)
    "tidal": ("TIDAL", "https://tidal.com/search?q=%s", "https://tidal.com/",
              ("tidal.com", "listen.tidal.com")),
}
DEFAULT_WEB = "youtube_music"
PREFS = os.path.join(S.HOME, ".config", "zeta", "music.json")
WAIT = 10.0                      # seconds for the results to appear, at most
VERIFY = 6.0                     # seconds for the player to say Playing after the press
STEP = 0.5
PREVIEW = 95                     # seconds: a track this short, on a service that needs an account, is a
                                 # sample (Apple Music's previews report 90 s over MPRIS, seen 19 Dec 2026)
STEADY = 0.8                     # seconds between the two readings that must agree before the press
NO_BUS = 4.0                     # seconds an open window may stay off the accessibility bus
BOTTOM_BAR = 0.85                # a bare "Play" this low in the page is the site's own player bar

# Pages where nothing is pressed: the user's own step (sign in, cookies, payment).
COOKIE_HOSTS = ("consent.youtube.com", "consent.google.com")
SIGNIN_HOSTS = ("accounts.google.com", "accounts.youtube.com", "accounts.spotify.com", "idmsa.apple.com",
                "appleid.apple.com", "authorize.music.apple.com", "login.tidal.com", "account.tidal.com",
                "account.deezer.com", "connect.deezer.com")
SIGNIN_HOST_START = ("accounts.", "account.", "login.", "signin.", "auth.", "id.")
SIGNIN_PATH = re.compile(r"(?i)/(?:ap/signin|ap/register|login|log-in|signin|sign-in|signup|sign-up|register|"
                         r"authorize|oauth)\b")
PAYMENT_PATH = re.compile(r"(?i)/(?:checkout|payment|payments|subscribe|subscription|purchase|premium|upgrade|"
                          r"offers?|pricing|plans|gp/buy)\b")
SIGNIN_FRAGMENT = re.compile(r"(?i)^/?(?:login|log-in|signin|sign-in|signup|sign-up)\b")
LOADING = ("about:blank", "about:newtab", "about:home")

SPOTIFY_FLATPAK = ("/var/lib/flatpak/app/com.spotify.Client",
                   os.path.join(S.HOME, ".local", "share", "flatpak", "app", "com.spotify.Client"))
SPOTIFY_SNAP = "/snap/bin/spotify"
SPOTIFY_MPRIS = "org.mpris.MediaPlayer2.spotify"
FIREFOX = ("firefox-esr", "firefox")
BROWSER_CLASSES = ("firefox-esr", "firefox", "org.mozilla.firefox")
SPOTIFY_CLASSES = ("spotify", "com.spotify.client")


# ================================================================ words
def _service_rx():
    names = sorted(_W["services"], key=len, reverse=True)
    return "(?P<service>" + "|".join(re.escape(n) for n in names) + ")"


def _compile(patterns):
    return [re.compile(p.replace("{service}", _service_rx())) for p in patterns]


_STREAM = _compile(_W["stream"])
_SEARCH = _compile(_W["stream_search"])
_BY = [re.compile(p) for p in _W["by_artist"]]
_GENRE = [re.compile(p) for p in _W["genre"]]
_FILLERS = re.compile(_W["query_fillers"])
_NO_QUERY = re.compile(_W["no_query"])
_LOCAL_SOURCE = re.compile(_W["local_source"])
_BARE_SERVICES = frozenset(_W["bare_services"])
_MUSIC_CUE = re.compile(_W["music_cue"])
_SKIP_SONG = re.compile(_W["skip_song"])
_NOT_PLAY = re.compile(_W["not_play"])
_COOKIE = re.compile(_W["cookie_buttons"])
_SIGNIN = re.compile(_W["signin_buttons"])


def service_key(text) -> str | None:
    """The service key for a name as said or as a key («YouTube Music»,
    «youtube_music»); None for anything else."""
    t = " ".join(str(text or "").replace("_", " ").split()).strip().lower()
    if not t:
        return None
    if t.replace(" ", "_") in SERVICES:
        return t.replace(" ", "_")
    return _W["services"].get(t)


def name_of(service: str) -> str:
    return SERVICES[service][0]


def clean_query(text) -> str:
    """The query without the leading filler words («a bit of jazz» -> «jazz»);
    "" when it only means «anything»."""
    q = " ".join(str(text or "").split()).strip(" .,:;!?«»\"“”")
    m = _FILLERS.match(q.lower())
    if m:
        q = q[m.end():].strip(" .,:;!?«»\"“”")
    return "" if not q or _NO_QUERY.fullmatch(q.lower()) else q


def local_source(text: str) -> tuple[str, bool]:
    """(the text without the words that mean the Music folder itself, True
    when it had them): "Vasco from my folder" -> ("Vasco", True). A name
    that only contains «mia», "my" or "local" (Mia Martini, My Chemical
    Romance, The Local Natives) is kept whole: (name, False)."""
    m = _LOCAL_SOURCE.search(text or "")
    if not m:
        return text, False
    return " ".join((text[:m.start()] + " " + text[m.end():]).split()).strip(" ,"), True


def music_request(service: str, t: str) -> bool:
    """True when a sentence naming the site `service` (as said) asks for
    music: amazon or youtube alone, with a music word in the sentence. A web
    search (cap_system.py) leaves these to play_music."""
    return service in _BARE_SERVICES and bool(_MUSIC_CUE.search(t))


def _music_service(m, t: str) -> bool:
    """The service named is a music one: «amazon» and «youtube» alone are
    also a shop and a video site, so only with a music word in the sentence
    ("find headphones on amazon", "play the cat video on youtube" are not
    music)."""
    return m.group("service") not in _BARE_SERVICES or bool(_MUSIC_CUE.search(t))


def understand(t: str):
    """(capability, arguments) for a request naming a service, or playing
    something by someone; None otherwise. `t` as cap_media.understand
    gives it."""
    for rx in _SEARCH:
        m = rx.fullmatch(t)
        if m and _music_service(m, t):
            return "play_music", {"service": _W["services"][m.group("service")],
                                  "query": clean_query(m.group("query")), "search": True}
    for rx in _STREAM:
        m = rx.fullmatch(t)
        if m and _music_service(m, t):
            said = (m.groupdict().get("query") or "").lower()
            if _SKIP_SONG.fullmatch(said):   # «play the next song on Spotify»
                back = any(w in said.split() for w in _W["skip_back"])
                return "media_control", {"action": "previous" if back else "next"}
            q = clean_query(m.groupdict().get("query"))
            args = {"service": _W["services"][m.group("service")]}
            if q:
                args["query"] = q
            return "play_music", args
    for rx in _BY:
        m = rx.fullmatch(t)
        if m:
            q, local = local_source(clean_query(m.group("query")))
            q = clean_query(q)
            args = {"query": q} if q else {}
            if local:
                args["source"] = "local"
            return "play_music", args
    for rx in _GENRE:
        m = rx.fullmatch(t)
        if m:
            return "play_music", {"mood": m.group("mood")}
    return None


def stream_query(mood: str) -> str:
    """What is searched on a service for a mood word («relaxing» -> «relaxing
    music»); a genre or a name as it is."""
    return _W["stream_queries"].get(mood) or _W["stream_queries"].get(S.norm(mood)) or mood


# ================================================================ preference
def chosen() -> str | None:
    """The service the user named the last time (music.json, written only
    after a service the user named or one saved this way); None before."""
    try:
        with open(PREFS, encoding="utf-8") as f:
            key = json.load(f).get("service")
        return key if key in SERVICES else None
    except (OSError, ValueError, AttributeError):
        return None


def preferred() -> str:
    """The last service used; else the Spotify app when installed, else
    YouTube Music."""
    return chosen() or ("spotify" if spotify_app() else DEFAULT_WEB)


def remember(service: str) -> None:
    if service not in SERVICES:
        return
    try:
        os.makedirs(os.path.dirname(PREFS), mode=0o700, exist_ok=True)
        from system import atomic_write
        atomic_write(PREFS, json.dumps({"service": service}) + "\n", perms=0o600)
    except (OSError, ImportError):
        pass


# ================================================================ addresses
def search_url(service: str, query: str) -> str:
    _name, url, home, _hosts = SERVICES[service]
    q = " ".join(str(query or "").split())
    return url % quote(q, safe="") if q else home


def arm() -> bool:
    return platform.machine().lower() in ("aarch64", "arm64", "armv7l", "armv8l")


def spotify_app() -> list[str] | None:
    """The command that starts the Spotify app, None when it is not
    installed (or on ARM, where it does not exist)."""
    if arm():
        return None
    path = shutil.which("spotify")
    if path and not path.startswith("/snap/"):
        return [path]
    if any(os.path.isdir(d) for d in SPOTIFY_FLATPAK) and shutil.which("flatpak"):
        return ["flatpak", "run", "com.spotify.Client"]
    if os.path.exists(SPOTIFY_SNAP):
        return [SPOTIFY_SNAP]
    return None


def host_ok(service: str, url: str) -> bool:
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    return parts.scheme == "https" and (parts.hostname or "").lower() in SERVICES[service][3]


def page_kind(service: str, url: str) -> str:
    """What the page at `url` is: "service", "loading", "offline",
    "cookies", "signin", "payment" or "elsewhere"."""
    u = str(url or "")
    if not u or u in LOADING:
        return "loading"
    if u.startswith("about:neterror") or u.startswith("about:certerror"):
        return "offline"
    try:
        parts = urlsplit(u)
    except ValueError:
        return "elsewhere"
    host = (parts.hostname or "").lower()
    if host in COOKIE_HOSTS:
        return "cookies"
    if host in SIGNIN_HOSTS or host.startswith(SIGNIN_HOST_START) or (
            re.fullmatch(r"www\.amazon\.[a-z.]+", host) and SIGNIN_PATH.search(parts.path)):
        return "signin"
    if not host_ok(service, u):
        return "elsewhere"
    if SIGNIN_PATH.search(parts.path) or SIGNIN_FRAGMENT.match(parts.fragment):
        return "signin"
    if PAYMENT_PATH.search(parts.path):
        return "payment"
    return "service"


# ================================================================ the page
def _norm(name) -> str:
    from system import ui
    return ui.norm(name)


def _starts(name: str, words) -> str | None:
    for w in words:
        if name == w or name.startswith(w + " "):
            return w
    return None


def _inside(item: dict, doc_path) -> bool:
    p = item.get("path") or []
    return doc_path is not None and list(p[:len(doc_path)]) == list(doc_path)


def read_page(service: str, page: dict, query: str):
    """(verdict, item) from system/ui.py "items" of the browser window:
    "play" with the button to press, or "loading", "offline", "cookies",
    "signin", "payment", "elsewhere", "none" (no Play button yet)."""
    if not page.get("ok"):
        return "loading", None
    kind = page_kind(service, page.get("url") or "")
    if kind != "service":
        return kind, None
    doc = page.get("doc_path")
    items = [i for i in page.get("items") or [] if _inside(i, doc)]
    if any("password" in str(i.get("state") or "").split() or i.get("role") == "password text" for i in items):
        return "signin", None
    for i in items:
        if "button" in str(i.get("role") or "") and _COOKIE.fullmatch(_norm(i.get("name"))):
            return "cookies", None
    best = play_button(items, query, (page.get("frame") or [0, 0, 0, 0])[3])
    return ("play", best) if best else ("none", None)


def play_button(items: list, query: str, height: int = 0):
    """The first result's Play button: one that names the query first, then
    a bare Play (not the site's player bar at the bottom), then any Play
    button, then Shuffle; buttons before links, then in reading order."""
    plays, shuffles = _W["play_buttons"], _W["shuffle_buttons"]
    words = [w for w in _norm(query).split() if len(w) >= 3]
    tiers = {}
    for i in items:
        role = str(i.get("role") or "")
        if not any(r in role for r in ("button", "link")) or "disabled" in str(i.get("state") or "").split():
            continue
        n = _norm(i.get("name"))
        w = _starts(n, plays)
        if w:
            rest = n[len(w):].strip()
            if _NOT_PLAY.match(rest):
                continue
            if rest and words and any(x in rest.split() for x in words):
                tier = 0
            elif not rest:
                box = i.get("box") or [0, 0, 0, 0]
                if height and box[1] > height * BOTTOM_BAR:
                    continue
                tier = 1
            else:
                tier = 2
        elif _starts(n, shuffles):
            tier = 3
        else:
            continue
        # a link with the same name usually opens the item's page instead of playing it
        tiers.setdefault((tier, "button" not in role), i)
    return tiers[min(tiers)] if tiers else None


def signin_asked(before: dict, after: dict) -> bool:
    """After the press: a sign-in page, a password field, or sign-in buttons
    that were not there before (a «log in to listen» dialog)."""
    if not after.get("ok"):
        return False
    parts = urlsplit(str(after.get("url") or ""))
    if (parts.hostname or "").lower() in SIGNIN_HOSTS or SIGNIN_PATH.search(parts.path) or \
            SIGNIN_FRAGMENT.match(parts.fragment):
        return True
    def signin_buttons(page):
        return sum(1 for i in page.get("items") or [] if _SIGNIN.fullmatch(_norm(i.get("name"))))
    if any("password" in str(i.get("state") or "").split() for i in after.get("items") or []):
        return True
    # one more «Sign in» than before: the site's header had one, its dialog adds another
    return signin_buttons(after) > signin_buttons(before)


# ================================================================ the players
def _status(part: str) -> dict:
    """{bus name: (status, title)} of the MPRIS players whose name has `part`."""
    from . import cap_media
    out = {}
    for name, state in C._players():
        if part in name.lower():
            out[name] = (state, cap_media.track_of(cap_media._bus(name, "Metadata"))[0])
    return out


def started(part: str, before: dict) -> bool:
    """A player of `part` is Playing now, and it was not, or plays another title."""
    for name, (state, title) in _status(part).items():
        if state != "Playing":
            continue
        was = before.get(name)
        if was is None or was[0] != "Playing" or (title and title != was[1]):
            return True
    return False


def preview(part: str) -> bool:
    """The player of `part` that plays says its track lasts at most
    PREVIEW seconds: a site's sample for visitors without an account."""
    from . import cap_media
    for name, state in C._players():
        if part in name.lower() and state == "Playing":
            meta = cap_media._bus(name, "Metadata")
            length = meta.get("mpris:length") if isinstance(meta, dict) else None
            if isinstance(length, dict):
                length = length.get("data")
            if isinstance(length, (int, float)) and 0 < length <= PREVIEW * 1_000_000:
                return True
    return False


# ================================================================ Esc
class Stop:
    """Esc, or a key or a click of the user's own, while ZETA waits for the
    page: the same non-consuming Hyprland binds as "ZETA uses the computer"
    (system/computer_io.py), on only during the wait. Nothing polls when
    it is not in use."""

    def __init__(self):
        self.sock = None
        self.on = False
        self.pending = b""
        self.stopped = False

    def __enter__(self):
        from system import computer_io as io
        reply = io._hypr("eval " + io.WATCH_ON)
        self.on = reply is not None and reply.strip().startswith("ok")
        self.sock = io._events_socket() if self.on else None
        return self

    def __exit__(self, *_exc):
        from system import computer_io as io
        if self.sock is not None:
            try:
                self.sock.close()
            except OSError:
                pass
        if self.on:
            io._hypr("eval " + io.WATCH_OFF)
        return False

    def check(self) -> bool:
        """True once the user pressed Esc, a key or clicked."""
        from system import computer_io as io
        if self.stopped or self.sock is None:
            return self.stopped
        try:
            while select.select([self.sock], [], [], 0)[0]:
                chunk = self.sock.recv(65536)
                if not chunk:
                    self.sock.close()
                    self.sock = None
                    break
                self.pending += chunk
                *lines, self.pending = self.pending.split(b"\n")
                if any(io.parse_event(x.decode("utf-8", "replace")) for x in lines):
                    self.stopped = True
                    break
        except (OSError, ValueError):
            pass
        return self.stopped


# ================================================================ the windows
def _window(classes) -> dict | None:
    found = [w for w in S.windows() if isinstance(w, dict) and
             str(w.get("class") or w.get("initialClass") or "").lower() in classes]
    found.sort(key=lambda w: w.get("focusHistoryID", 1 << 30) if w.get("focusHistoryID", -1) >= 0 else 1 << 30)
    return found[0] if found else None


def _ui(command: str, window: dict, **arguments) -> dict:
    from system import ui
    return ui.call(command, window, **arguments)


def _read(window: dict | None, classes) -> dict:
    """The page in the window: the whole web page in a browser, the
    controls on screen in an app."""
    if not window:
        return {"ok": False}
    return _ui("items" if classes == SPOTIFY_CLASSES else "page", window)


def _sleep(seconds: float):
    time.sleep(seconds)


def press_first(service: str, query: str, classes, player: str) -> str:
    """Wait (at most WAIT seconds) for the results in the window of
    `classes`, press the first Play and check that `player` plays.
    "playing", "preview" (a short sample plays), "pressed" (nothing
    plays after it), "signin", "cookies", "payment", "offline",
    "elsewhere", "stopped", "none" (no Play button could be read). A Play
    button is pressed only when two readings STEADY seconds apart both
    show it and no cookie banner: banners come late."""
    before_players = _status(player)
    deadline = time.monotonic() + WAIT
    verdict, last, seen = "none", {}, None
    with Stop() as stop:
        while True:
            if stop.check():
                return "stopped"
            w = _window(classes)
            page = _read(w, classes)
            if service == "spotify" and classes == SPOTIFY_CLASSES and page.get("ok"):
                # the app is not a web page: its own window is the "page"
                page = dict(page, url=SERVICES["spotify"][2], doc_path=[])
            verdict, item = read_page(service, page, query)
            if page.get("ok"):
                last = page
            if verdict in ("cookies", "signin", "payment", "offline"):
                return verdict
            if verdict == "play":
                if seen is not None and seen.get("name") == item.get("name"):
                    break
                seen = item
                _sleep(STEADY)
                continue
            seen = None
            if time.monotonic() >= deadline:
                return "elsewhere" if verdict == "elsewhere" else "none"
            if w and page.get("error") in ("no-app", "unavailable") and \
                    time.monotonic() >= deadline - WAIT + NO_BUS:
                return "none"            # the app shows nothing on the accessibility bus
            _sleep(STEP)
        if stop.check():
            return "stopped"
        r = _ui("press", w, path=item["path"], name=item.get("name") or "")
        if not r.get("ok"):
            return "none"
        if S.wait(lambda: started(player, before_players), VERIFY):
            return "preview" if service != "youtube_music" and preview(player) else "playing"
        after = _read(w, classes)
        return "signin" if signin_asked(last, after) else "pressed"


# ================================================================ open and play
def _open_web(url: str) -> bool:
    browser = next((b for b in FIREFOX if shutil.which(b)), None)
    if browser is None:
        return C.open_url({"url": url}).ok
    try:
        S.launch([browser, "--new-tab", url])
    except OSError:
        return False
    if not S.desktop_active():
        return True
    return S.wait(lambda: _window(BROWSER_CLASSES) is not None, 20)


def _open_spotify_app(cmd: list[str], query: str) -> bool:
    uri = "spotify:search:" + quote(query, safe="") if query else ""
    running = any(n == SPOTIFY_MPRIS or n.startswith(SPOTIFY_MPRIS + ".") for n, _s in C._players())
    if running and uri:
        rc, _o, _e = S.run(["busctl", "--user", "call", SPOTIFY_MPRIS, "/org/mpris/MediaPlayer2",
                            "org.mpris.MediaPlayer2.Player", "OpenUri", "s", uri], timeout=5)
        if rc == 0:
            return True
    try:
        S.launch(cmd + (["--uri=" + uri] if uri else []))
    except OSError:
        return False
    if not S.desktop_active():
        return True
    return S.wait(lambda: _window(SPOTIFY_CLASSES) is not None, 20)


def _reply(code: str, name: str, query: str) -> str:
    said = query or name
    return {
        "playing": tr("I'm playing {query} on {service}.").format(query=said, service=name),
        "signin": tr("To listen on {service}, sign in to your account first, then ask me again.").format(service=name),
        "cookies": tr("{service} asks you to choose about cookies: answer it, then ask me again.").format(service=name),
        "payment": tr("{service} is asking for a subscription: I don't go any further there.").format(service=name),
        "offline": tr("{service} didn't load: check the internet connection.").format(service=name),
        "elsewhere": tr("The page that opened isn't {service}'s, so I didn't press anything.").format(service=name),
        "preview": tr("{service} plays only a short preview without an account: sign in to hear whole songs.").format(
            service=name),
        "pressed": tr("I pressed Play on {service}, but nothing is playing yet: have a look at the page.").format(
            service=name),
        "stopped": tr("Stopped: I didn't press anything. The results of {service} are open.").format(service=name),
    }.get(code) or tr("I opened the results on {service}: press Play.").format(service=name)


def play(service: str, query: str = "", search: bool = False) -> Outcome:
    """Open `service` on `query` (its home page without one) and, unless
    `search`, start the first result. See the top of this file."""
    if service not in SERVICES:
        service = preferred()
    query = " ".join(str(query or "").split())
    name = name_of(service)
    note = ""
    if service == "spotify":
        cmd = spotify_app()
        if cmd:
            if not _open_spotify_app(cmd, query):
                return Outcome(False, tr("I couldn't open Spotify."))
            remember(service)
            if not query:
                return Outcome(True, tr("I opened Spotify: choose what to play."), {"service": service})
            if search or not S.desktop_active():
                return Outcome(True, tr("I opened the results on {service}.").format(service=name),
                               {"service": service, "query": query})
            code = press_first(service, query, SPOTIFY_CLASSES, "spotify")
            return Outcome(code in ("playing", "preview"), _reply(code, name, query),
                           {"service": service, "query": query, "result": code})
        note = (tr("Spotify has no app for this processor (ARM): I'm using it in the browser.") if arm() else
                tr("Spotify isn't installed: I'm opening it in the browser.")) + " "
    if not _open_web(search_url(service, query)):
        return Outcome(False, tr("The browser didn't open."))
    remember(service)
    if not query:
        return Outcome(True, note + tr("I opened {service}: choose what to play.").format(service=name),
                       {"service": service})
    if search or not S.desktop_active():
        return Outcome(True, note + tr("I opened the results on {service}.").format(service=name),
                       {"service": service, "query": query})
    code = press_first(service, query, BROWSER_CLASSES, "firefox")
    return Outcome(code in ("playing", "preview"), note + _reply(code, name, query),
                   {"service": service, "query": query, "result": code})
