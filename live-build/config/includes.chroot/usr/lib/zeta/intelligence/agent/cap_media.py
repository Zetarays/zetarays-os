# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA capabilities: music and media like a companion.

  now_playing             «what song is this?»: title and artist from the
                          player (MPRIS Metadata), or from ZETA's own mpv
  play_music(mood?, query?, service?, search?, source?)
                          «play some music», «play relaxing music»: the
                          user's Music folder (XDG_MUSIC_DIR) in mpv,
                          shuffled; a mood word is matched only against
                          folder and file names (never the audio). Without
                          a mood, a paused player is resumed first.
                          (6.0) «play Bohemian Rhapsody on Spotify»: a
                          named streaming service (music_streaming.py);
                          «play something by Queen» or a mood with no
                          matching song: the Music folder first, then the
                          service the user named the last time (music.json),
                          when looking online is on. Never a service the
                          user did not choose: without one, the reply says
                          how to name it. source "local": the Music folder
                          only.
  media_volume(change?, level?)
                          «turn down just the music»: the volume of the
                          player alone (MPRIS Volume), not the system's;
                          Undo puts it back

understand() also takes the bare «pause» and «resume» (the forms with an
object are in understanding.json): they go to media_control
(capabilities.py), which this module extends so that it also reaches the
mpv started here when no MPRIS player is open (Debian's mpv has no MPRIS
without the mpv-mpris plugin). ZETA's mpv listens on a socket in the
user's runtime folder; nothing polls it, and it exits at the end of the
playlist. Words: i18n-data/media.json.
"""
from __future__ import annotations

import json
import os
import random
import re
import socket

from i18n import ntr, tr
from i18n_data import load

from system import protected as _prot
from .. import sources
from . import capabilities as C
from . import music_streaming as streaming
from . import state as S
from .capabilities import REGISTRY, Outcome, capabilities

_W = load("media")
_PAUSE = re.compile(_W["pause"])
_STOP_MUSIC = re.compile(_W["stop_music"])
_STOP_BARE = re.compile(_W["stop_bare"])
_RESUME = re.compile(_W["resume"])
_NOW = re.compile(_W["now_playing"])
_PLAY = [re.compile(p) for p in _W["play_music"]]
_NOT_MOOD = re.compile(_W["not_mood"])
_VOLUME = re.compile(_W["music_volume"])
_MY_MUSIC = set(_W["my_music"])
MOODS = _W["moods"]

PROTECTED_LIST = _prot.LIST             # tests point it at a temporary list
AUDIO = (".mp3", ".flac", ".ogg", ".oga", ".opus", ".m4a", ".aac", ".wav", ".wma", ".ape", ".mka",
         ".aif", ".aiff", ".alac", ".mpc", ".wv")
MAX_SONGS = 5000                 # a playlist longer than this is cut (shuffled first)
MAX_DEPTH = 8
STEP = 15                        # percentage points of «turn down just the music»
PLAYER = "mpv"
_MPRIS_PATH = "/org/mpris/MediaPlayer2"
_MPRIS_PLAYER = "org.mpris.MediaPlayer2.Player"


# ================================================================ by voice
def _mood(text: str | None) -> str:
    m = " ".join((text or "").split()).strip(" '")
    return "" if not m or m in _MY_MUSIC else m


def understand(t: str):
    """(capability, arguments) for these sentences; None otherwise. `t` as
    understanding.py gives it (lowercase, no accents)."""
    t = " ".join((t or "").replace("’", "'").split()).strip(" .,:;!?")
    if not t:
        return None
    if _PAUSE.fullmatch(t) or _STOP_MUSIC.fullmatch(t) or (_STOP_BARE.fullmatch(t) and _playing()):
        return "media_control", {"action": "pause"}
    if _RESUME.fullmatch(t):
        return "media_control", {"action": "play"}
    if _NOW.fullmatch(t):
        return "now_playing", {}
    m = _VOLUME.fullmatch(t)
    if m:
        g = {k: v for k, v in m.groupdict().items() if v}
        level = g.get("level") or g.get("level2")
        if level:
            return "media_volume", {"level": min(100, int(level))}
        down = any(k.startswith("down") for k in g)
        return "media_volume", {"change": -STEP if down else STEP}
    got = streaming.understand(t)
    if got:
        return got
    for rx in _PLAY:
        m = rx.fullmatch(t)
        if m:
            mood = _mood(m.groupdict().get("mood"))
            if mood and _NOT_MOOD.search(mood):
                return None              # «put the music louder» is the volume
            rest, local = streaming.local_source(mood)
            if local:                    # «the music in my folder»
                rest = _mood(rest)
                return "play_music", ({"mood": rest, "source": "local"} if rest else {"source": "local"})
            return "play_music", ({"mood": mood} if mood else {})
    return None


# ================================================================ ZETA's own mpv
def socket_path() -> str:
    """Where ZETA's mpv listens (the user's runtime folder, else ~/.cache)."""
    base = os.environ.get("XDG_RUNTIME_DIR") or os.path.join(S.HOME, ".cache")
    return os.path.join(base, "zeta", "music.sock")


def mpv_command(command: list, timeout: float = 1.5):
    """Send one command to ZETA's mpv: its answer (a dict), or None when it
    is not running."""
    path = socket_path()
    if not os.path.exists(path):
        return None
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(timeout)
            s.connect(path)
            s.sendall((json.dumps({"command": command, "request_id": 7}) + "\n").encode())
            buf = b""
            while True:
                chunk = s.recv(65536)
                if not chunk:
                    break
                buf += chunk
                for line in buf.split(b"\n"):
                    try:
                        msg = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(msg, dict) and msg.get("request_id") == 7:
                        return msg
                if len(buf) > 1 << 20:
                    break
    except OSError:
        return None
    return None


def _mpv_get(prop: str):
    r = mpv_command(["get_property", prop])
    return r.get("data") if isinstance(r, dict) and r.get("error") == "success" else None


def _mpv_alive() -> bool:
    return isinstance(mpv_command(["get_property", "pid"]), dict)


def _playing() -> bool:
    """Some player is playing now: ZETA's mpv, or an MPRIS player."""
    return _mpv_get("pause") is False or any(s == "Playing" for _n, s in C._players())


# ================================================================ MPRIS
def _bus(name: str, prop: str):
    rc, out, _e = S.run(["busctl", "--user", "--json=short", "get-property", name, _MPRIS_PATH,
                         _MPRIS_PLAYER, prop], timeout=3)
    try:
        return json.loads(out).get("data") if rc == 0 and out else None
    except (ValueError, AttributeError):
        return None


def _app(name: str) -> str:
    return name[len(C._MPRIS):].split(".")[0]


def track_of(meta) -> tuple[str, str]:
    """(title, artist) from MPRIS Metadata (busctl's JSON) or mpv's metadata."""
    if not isinstance(meta, dict):
        return "", ""

    def value(*keys):
        for k in keys:
            for key in (k, k.upper(), k.capitalize()):
                v = meta.get(key)
                if isinstance(v, dict) and "data" in v:
                    v = v["data"]
                if isinstance(v, list):
                    v = ", ".join(str(x) for x in v if x)
                if isinstance(v, str) and v.strip():
                    return v.strip()
        return ""
    return value("xesam:title", "title"), value("xesam:artist", "artist", "album_artist", "xesam:albumArtist")


def _say_track(title: str, artist: str, app: str, paused: bool) -> str:
    if title and artist:
        said = tr("“{title}” by {artist} ({app}).").format(title=title, artist=artist, app=app)
    elif title:
        said = tr("“{title}” ({app}).").format(title=title, app=app)
    else:
        return tr("{app} is playing, but it doesn't say the title.").format(app=app) if not paused else \
            tr("{app} is paused, and it doesn't say the title.").format(app=app)
    return tr("Paused: {track}").format(track=said) if paused else said


@capabilities("now_playing", "Says which song or video is playing (title and artist).", {}, risk="read")
def now_playing(args):
    players = C._players()
    ordered = [p for p in players if p[1] == "Playing"] + [p for p in players if p[1] == "Paused"]
    for name, state in ordered:
        title, artist = track_of(_bus(name, "Metadata"))
        return Outcome(True, _say_track(title, artist, _app(name), state != "Playing"),
                       {"title": title, "artist": artist})
    if _mpv_alive():
        title, artist = track_of(_mpv_get("metadata"))
        title = title or str(_mpv_get("media-title") or "")
        return Outcome(True, _say_track(title, artist, PLAYER, bool(_mpv_get("pause"))),
                       {"title": title, "artist": artist})
    return Outcome(True, tr("Nothing is playing right now."))


# ================================================================ play my music
def _protected_roots() -> list[str]:
    return _prot.roots(PROTECTED_LIST)


def music_files(folder: str, roots=None, limit: int = 20000) -> list[str]:
    """The audio files under `folder` (hidden folders and protected paths
    skipped, at most MAX_DEPTH levels)."""
    roots = _protected_roots() if roots is None else roots
    out = []
    base = folder.rstrip(os.sep)
    for dirpath, dirs, files in os.walk(base):
        depth = dirpath[len(base):].count(os.sep)
        dirs[:] = sorted(d for d in dirs if not d.startswith(".") and
                         not _prot.inside(os.path.join(dirpath, d), roots)) if depth < MAX_DEPTH else []
        for f in sorted(files):
            if f.lower().endswith(AUDIO) and not f.startswith("."):
                out.append(os.path.join(dirpath, f))
                if len(out) >= limit:
                    return out
    return out


def _fold(text: str) -> str:
    return S.norm(text).replace("_", " ").replace("-", " ")


def matching(files: list[str], folder: str, mood: str) -> list[str]:
    """The files whose folder names or file name (relative to the Music
    folder) contain one of the name fragments of the mood."""
    words = MOODS.get(mood) or MOODS.get(S.norm(mood)) or [mood]
    keys = [_fold(w) for w in words if w.strip()]
    out = []
    for f in files:
        rel = _fold(os.path.relpath(f, folder))
        if any(k in rel for k in keys):
            out.append(f)
    return out


def _playlist_path() -> str:
    return os.path.join(os.path.dirname(socket_path()), "music.m3u")


def _write_playlist(files: list[str]) -> str:
    path = _playlist_path()
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write("#EXTM3U\n" + "".join(p + "\n" for p in files))
    return path


def player_command(playlist: str) -> list[str]:
    """mpv with no window, shuffled, stopping at the end of the playlist."""
    return [PLAYER, "--no-video", "--force-window=no", "--no-terminal", "--shuffle",
            "--no-resume-playback", "--title=ZETA", "--input-ipc-server=" + socket_path(),
            "--playlist=" + playlist]


def _elsewhere(local: bool, query: str, why: str = "") -> Outcome | None:
    """No song of the Music folder fits: the service the user named the last
    time, when looking online is on. None when the user asked for the Music
    folder itself, chose no service yet, or turned looking online off: the
    caller then says what is missing (with _online_hint)."""
    service = None if local else streaming.chosen()
    if not service or not sources.online():
        return None
    r = streaming.play(service, query)
    return Outcome(r.ok, (why + " " if why else "") + r.message, r.data)


def _online_hint(local: bool, text: str) -> str:
    """`text`, and how to listen online, unless the user asked for the Music
    folder itself."""
    if local:
        return text
    return text + " " + tr("To listen online, name the service: “play lofi on YouTube Music”.")


@capabilities("play_music", "Plays music. With a service (Spotify, YouTube Music, Apple Music, Amazon Music, "
                            "Deezer, TIDAL) named by the user: opens it on the query and starts the first "
                            "result. Otherwise the user's own Music folder shuffled, optionally only the songs "
                            "whose folder or file name matches a mood, genre or artist; when none matches, the "
                            "service the user named before, if any. Without anything, resumes a paused player.",
              {"mood": "a mood or genre word, as the user said it (optional)",
               "query": "a song, artist, album or genre to play (optional)",
               "service": "spotify, youtube_music, apple_music, amazon_music, deezer or tidal: only when the "
                          "user names it (optional)",
               "search": "true to only show the results, without pressing Play (optional)",
               "source": "local: only the Music folder, never a streaming service (optional)"})
def play_music(args):
    mood = _mood(str(args.get("mood") or ""))
    query = streaming.clean_query(args.get("query"))
    local = str(args.get("source") or "").strip().lower() == "local"
    service = None if local else streaming.service_key(args.get("service"))
    if service:
        search = args.get("search") in (True, "true", "True", "1", 1, "yes")
        return streaming.play(service, query or (streaming.stream_query(mood) if mood else ""), search)
    if query and not mood:
        mood = query                     # «play something by Queen»: names in the Music folder first
    wanted = streaming.stream_query(mood) if mood and mood != query else (query or mood)
    if not mood:
        # «play the music of my folder» never resumes a browser tab
        paused = [] if local else [n for n, s in C._players() if s == "Paused"]
        if paused:
            return REGISTRY["media_control"].execute({"action": "play"})
        if _mpv_alive() and _mpv_get("pause"):
            mpv_command(["set_property", "pause", False])
            return Outcome(True, tr("Playing again: {app}.").format(app=PLAYER))
    folder = C.folder_of("music")
    if not folder or not os.path.isdir(folder):
        return _elsewhere(local, wanted) or Outcome(False, _online_hint(local, tr("I can't find your Music folder.")))
    if _prot.inside(folder, _protected_roots()):
        return Outcome(False, tr("Your Music folder is in a protected place: I don't look inside it."))
    files = music_files(folder)
    if not files:
        return _elsewhere(local, wanted, tr("There are no songs in your Music folder.")) or Outcome(
            False, _online_hint(local, tr("There are no songs in your Music folder ({folder}).").format(
                folder=C._short(folder))))
    if mood:
        files = matching(files, folder, mood)
        if not files:
            return _elsewhere(local, wanted, tr("Nothing in your Music folder matches “{mood}”.").format(
                mood=mood)) or Outcome(False, _online_hint(local, tr(
                    "No folder or song name in your Music folder matches “{mood}”. "
                    "Say “play some music” to hear everything.").format(mood=mood)))
    random.shuffle(files)
    files = files[:MAX_SONGS]
    if _mpv_alive():
        mpv_command(["quit"])            # one ZETA player at a time
    try:
        playlist = _write_playlist(files)
        S.launch(player_command(playlist))
    except OSError as e:
        return Outcome(False, tr("I couldn't start the music: {error}").format(error=e))
    if not S.wait(_mpv_alive, 5):
        return Outcome(False, tr("I asked mpv to play your music, but it didn't start."))
    if mood:
        said = ntr("I'm playing {n} song that matches “{mood}”, shuffled.",
                   "I'm playing {n} songs that match “{mood}”, shuffled.", len(files))
    else:
        said = ntr("I'm playing {n} song from your Music folder, shuffled.",
                   "I'm playing {n} songs from your Music folder, shuffled.", len(files))
    return Outcome(True, said.format(n=len(files), mood=mood) + " " +
                   tr("Say “pause” to stop it."), {"songs": len(files)})


# ================================================================ the music's own volume
def _target():
    """(kind, name, volume 0-100) of the player to change: the MPRIS player
    that is playing (else paused), else ZETA's mpv; (None, "", None)."""
    players = C._players()
    for name, _state in [p for p in players if p[1] == "Playing"] + [p for p in players if p[1] == "Paused"]:
        v = _bus(name, "Volume")
        if isinstance(v, (int, float)):
            return "mpris", name, round(float(v) * 100)
    if _mpv_alive():
        v = _mpv_get("volume")
        if isinstance(v, (int, float)):
            return "mpv", PLAYER, round(float(v))
    return None, "", None


def _set(kind: str, name: str, level: int) -> bool:
    if kind == "mpris":
        rc, _o, _e = S.run(["busctl", "--user", "set-property", name, _MPRIS_PATH, _MPRIS_PLAYER,
                            "Volume", "d", "%.2f" % (level / 100.0)], timeout=3)
        return rc == 0
    r = mpv_command(["set_property", "volume", level])
    return isinstance(r, dict) and r.get("error") == "success"


def _volume_now(kind: str, name: str):
    if kind == "mpris":
        v = _bus(name, "Volume")
        return round(float(v) * 100) if isinstance(v, (int, float)) else None
    v = _mpv_get("volume")
    return round(float(v)) if isinstance(v, (int, float)) else None


def check_music_volume(left) -> str | None:
    """cap_undo's check "music_volume": None while the player still has the
    volume the change left."""
    kind, name, now = _target()
    if kind is None:
        return tr("the music player is closed")
    if left and abs((now or 0) - int(left.get("volume", -100))) > 2:
        return tr("the music volume was changed again after that")
    return None


@capabilities("media_volume", "Changes the volume of the music or video player only (not the system "
                              "volume): up or down by a step, or to a level.",
              {"change": "+15 louder, -15 quieter (optional)", "level": "0-100 (optional)"})
def media_volume(args):
    kind, name, before = _target()
    if kind is None:
        return Outcome(False, tr("No music or video is playing."))
    app = _app(name) if kind == "mpris" else PLAYER
    try:
        level = int(args["level"]) if args.get("level") not in (None, "") else \
            before + int(args.get("change") or -STEP)
    except (TypeError, ValueError):
        return Outcome(False, tr("Tell me a level from 0 to 100."))
    level = max(0, min(100, level))
    if level == before:
        return Outcome(True, tr("The volume of {app} is already {level}%.").format(app=app, level=level))
    if not _set(kind, name, level):
        return Outcome(False, tr("{app} didn't let me change its volume.").format(app=app))
    now = _volume_now(kind, name)
    if now is None or abs(now - level) > 2:
        return Outcome(False, tr("{app} didn't let me change its volume.").format(app=app))
    return Outcome(True, tr("Volume of {app}: {level}% (it was {before}%). The system volume stays as it is.").format(
        app=app, level=now, before=before),
        {"undo": {"capability": "media_volume", "arguments": {"level": before}, "check": "music_volume",
                  "left": {"volume": now}, "label": tr("Music volume back to {level}%").format(level=before)}})


# ================================================================ pause and play for ZETA's mpv
def _extend_media_control() -> None:
    """media_control (capabilities.py) knows only MPRIS players: when none
    is open, it now also pauses and resumes the mpv started by play_music."""
    cap = REGISTRY.get("media_control")
    if cap is None or getattr(cap.execute, "zeta_mpv", False):
        return
    inner = cap.execute

    def execute(args):
        action = str(args.get("action") or "play_pause").strip().lower()
        if action not in ("play_pause", "play", "pause") or not _mpv_alive():
            return inner(args)
        players = C._players()
        states = {state for _name, state in players}
        paused = bool(_mpv_get("pause"))
        # (6.0) an open browser tab is an MPRIS player too: ZETA's mpv is
        # still the one to pause when it plays, and to resume when it is
        # the only one paused
        if action == "pause":
            if paused:
                return inner(args) if players else Outcome(True, tr("Nothing is playing."))
            want = True
        elif action == "play":
            if not paused or "Paused" in states:
                return inner(args) if players else Outcome(True, tr("Playing again: {app}.").format(app=PLAYER))
            want = False
        else:
            if paused and players:
                return inner(args)
            want = not paused
        r = mpv_command(["set_property", "pause", want])
        if not isinstance(r, dict) or r.get("error") != "success":
            return Outcome(False, tr("The player didn't accept the command: {error}").format(error=PLAYER))
        said = (tr("Paused: {app}.") if want else tr("Playing again: {app}.")).format(app=PLAYER)
        if action == "pause" and "Playing" in states:
            if inner(args).ok:           # the others that play are paused too
                apps = [PLAYER] + [_app(n) for n, state in players if state == "Playing"]
                said = tr("Paused: {app}.").format(app=", ".join(dict.fromkeys(apps)))
        return Outcome(True, said)

    execute.zeta_mpv = True
    execute.__wrapped__ = inner
    cap.execute = execute


_extend_media_control()


def _register_check() -> None:
    from . import cap_undo
    cap_undo._CHECKS["music_volume"] = check_music_volume


_register_check()
