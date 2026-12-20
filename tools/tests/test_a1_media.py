#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for music and media (agent/cap_media.py, 5.1): «what song is
this?» from MPRIS Metadata, «play relaxing music» from the Music folder
(the mood only matched on folder and file names, protected paths never
walked), «turn down just the music» (the player's own volume, with Undo),
and «pause» reaching ZETA's own mpv when no MPRIS player is open.

No D-Bus, no mpv: busctl goes through a fake state.run, and mpv's JSON IPC
is a small fake server on a Unix socket in a temporary runtime folder.

    python3 tools/tests/test_a1_media.py
"""
import json
import os
import socket
import sys
import tempfile
import threading
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
CHROOT = os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot")
sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))
os.environ.setdefault("ZETA_I18N_DATA", os.path.join(CHROOT, "usr", "share", "zeta", "i18n-data"))
TMP = os.path.realpath(tempfile.mkdtemp(prefix="zeta-a1-media-test-"))
RUNTIME = os.path.realpath(tempfile.mkdtemp(prefix="za1m", dir="/tmp"))   # a short path for the socket
os.environ["HOME"] = TMP
os.environ["XDG_RUNTIME_DIR"] = RUNTIME
for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LC_TIME"):
    os.environ.pop(name, None)
os.environ["LANG"] = "C"

from intelligence.agent import capabilities as C  # noqa: E402
from intelligence.agent import cap_media as M  # noqa: E402
from intelligence.agent import cap_undo  # noqa: E402
from intelligence.agent import state as S  # noqa: E402

passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
    else:
        failed += 1
        print("FAIL", name, detail)


# ================================================================ metadata
meta = {"mpris:trackid": {"type": "o", "data": "/x"}, "xesam:title": {"type": "s", "data": "Blue in Green"},
        "xesam:artist": {"type": "as", "data": ["Miles Davis", "Bill Evans"]}}
check("track from MPRIS", M.track_of(meta) == ("Blue in Green", "Miles Davis, Bill Evans"), str(M.track_of(meta)))
check("track from mpv tags", M.track_of({"TITLE": "So What", "ARTIST": "Miles Davis"}) == ("So What", "Miles Davis"))
check("no metadata", M.track_of(None) == ("", ""))

# ================================================================ a fake session bus
BUS = {"org.mpris.MediaPlayer2.vlc": {"PlaybackStatus": "Playing", "Metadata": meta, "Volume": 0.8}}
CALLS = []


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
            t = {"PlaybackStatus": "s", "Metadata": "a{sv}", "Volume": "d"}[prop]
            return 0, json.dumps({"type": t, "data": v}), ""
        if "set-property" in cmd:
            name, value = cmd[3], float(cmd[-1])
            BUS[name]["Volume"] = value
            return 0, "", ""
        if cmd[2] == "call":
            return 0, "", ""
    return 0, "", ""


with mock.patch.object(S, "run", fake_run):
    es = M.now_playing({})
    check("now playing", es.ok and es.message == "“Blue in Green” by Miles Davis, Bill Evans (vlc).", es.message)
    BUS["org.mpris.MediaPlayer2.vlc"]["PlaybackStatus"] = "Paused"
    es = M.now_playing({})
    check("now playing, paused", es.message.startswith("Paused: “Blue in Green”"), es.message)
    BUS["org.mpris.MediaPlayer2.vlc"]["PlaybackStatus"] = "Playing"

    # the music's own volume, and its Undo
    es = M.media_volume({"change": -15})
    check("music volume down", es.ok and abs(BUS["org.mpris.MediaPlayer2.vlc"]["Volume"] - 0.65) < 0.001, es.message)
    check("system volume untouched", not any(c[0] in ("wpctl", "pactl") for c in CALLS))
    u = es.data.get("undo") or {}
    check("music volume undo", u.get("capability") == "media_volume" and u["arguments"] == {"level": 80} and
          u.get("check") == "music_volume", str(u))
    check("undo check registered", cap_undo._CHECKS.get("music_volume") is M.check_music_volume)
    check("undo check: still as left", M.check_music_volume(u["left"]) is None)
    BUS["org.mpris.MediaPlayer2.vlc"]["Volume"] = 0.3
    check("undo check: changed again", M.check_music_volume(u["left"]) is not None)
    es = M.media_volume({"level": 30})
    check("music volume already there", es.ok and "already" in es.message, es.message)
    es = M.media_volume({"level": 150})
    check("music volume capped at 100", es.ok and BUS["org.mpris.MediaPlayer2.vlc"]["Volume"] == 1.0, es.message)

# ================================================================ the Music folder
MUSIC = os.path.join(TMP, "Music")
for rel in ("Relax/Morning.mp3", "Relax/cover.jpg", "Rock/Loud.flac", "chill-vibes.ogg", ".hidden/x.mp3",
            "NAS/Album/song.mp3", "Jazz Night/Take Five.m4a"):
    p = os.path.join(MUSIC, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    open(p, "w").close()
files = M.music_files(MUSIC, roots=[os.path.join(MUSIC, "NAS")])
names = sorted(os.path.relpath(f, MUSIC) for f in files)
check("songs found, hidden and protected skipped, not images",
      names == ["Jazz Night/Take Five.m4a", "Relax/Morning.mp3", "Rock/Loud.flac", "chill-vibes.ogg"], str(names))
rel = sorted(os.path.relpath(f, MUSIC) for f in M.matching(files, MUSIC, "rilassante"))
check("relaxing: by folder or file name", rel == ["Relax/Morning.mp3", "chill-vibes.ogg"], str(rel))
rel = [os.path.relpath(f, MUSIC) for f in M.matching(files, MUSIC, "jazz")]
check("a genre word not in the table is matched as it is", rel == ["Jazz Night/Take Five.m4a"], str(rel))
check("nothing matches", M.matching(files, MUSIC, "metal") == [])

# ================================================================ a fake mpv
STATE = {"pause": False, "volume": 100, "media-title": "Take Five", "metadata": {"title": "Take Five",
                                                                             "artist": "Dave Brubeck"},
         "pid": 4242}
SEEN = []


def serve(server):
    while True:
        try:
            conn, _a = server.accept()
        except OSError:
            return
        with conn:
            data = b""
            while not data.endswith(b"\n"):
                chunk = conn.recv(4096)
                if not chunk:
                    break
                data += chunk
            if not data:
                continue
            msg = json.loads(data)
            cmd = msg["command"]
            SEEN.append(cmd)
            reply = {"request_id": msg.get("request_id"), "error": "success"}
            if cmd[0] == "get_property":
                reply["data"] = STATE.get(cmd[1])
            elif cmd[0] == "set_property":
                STATE[cmd[1]] = cmd[2]
            conn.sendall(b'{"event":"noise"}\n' + json.dumps(reply).encode() + b"\n")


check("socket in the runtime folder", M.socket_path() == os.path.join(RUNTIME, "zeta", "music.sock"))
check("no mpv: no answer", M.mpv_command(["get_property", "pid"]) is None)
os.makedirs(os.path.dirname(M.socket_path()), exist_ok=True)
server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
server.bind(M.socket_path())
server.listen(4)
threading.Thread(target=serve, args=(server,), daemon=True).start()

NO_BUS = {}


def no_players_run(cmd, timeout=10, input_=None, c_locale=False):
    if "ListNames" in cmd:
        return 0, json.dumps({"type": "as", "data": [["org.freedesktop.DBus"]]}), ""
    return 1, "", "no"


with mock.patch.object(S, "run", no_players_run):
    check("mpv is alive", M._mpv_alive())
    es = M.now_playing({})
    check("now playing from ZETA's mpv", es.message == "“Take Five” by Dave Brubeck (mpv).", es.message)
    es = C.REGISTRY["media_control"].execute({"action": "pause"})
    check("«pause» reaches ZETA's mpv", es.ok and STATE["pause"] is True and es.message == "Paused: mpv.", es.message)
    es = C.REGISTRY["media_control"].execute({"action": "play"})
    check("«resume» reaches ZETA's mpv", es.ok and STATE["pause"] is False, es.message)
    es = M.media_volume({"change": -15})
    check("music volume of ZETA's mpv", es.ok and STATE["volume"] == 85, es.message)

    # play my music: mpv shuffled, from a playlist file in the runtime folder
    launched = []
    with mock.patch.object(C, "folder_of", lambda place: MUSIC if place == "music" else None), \
            mock.patch.object(S, "launch", lambda cmd, **k: launched.append(cmd)), \
            mock.patch.object(M, "_protected_roots", lambda: [os.path.join(MUSIC, "NAS")]):
        STATE["pause"] = False
        es = M.play_music({"mood": "rilassante"})
        check("relaxing music plays", es.ok and "2 songs" in es.message, es.message)
        check("the old ZETA player was asked to quit first", ["quit"] in SEEN)
        cmd = launched[-1] if launched else []
        check("mpv shuffled, no video, with its socket", cmd[:1] == ["mpv"] and "--shuffle" in cmd and
              "--no-video" in cmd and "--input-ipc-server=" + M.socket_path() in cmd, str(cmd))
        playlist = [x for x in cmd if x.startswith("--playlist=")][0][len("--playlist="):]
        with open(playlist, encoding="utf-8") as f:
            lines = [x for x in f.read().splitlines() if x and not x.startswith("#")]
        check("playlist: only the matching songs", sorted(os.path.basename(x) for x in lines) ==
              ["Morning.mp3", "chill-vibes.ogg"], str(lines))
        check("playlist private", oct(os.stat(playlist).st_mode & 0o777) == "0o600")
        es = M.play_music({"mood": "metal", "source": "local"})
        check("no match, Music folder only: nothing plays, it says why",
              not es.ok and "metal" in es.message and "Say" in es.message, es.message)
        # 6.0: without «only my folder», the service the user named before
        # (tools/tests/test_music_streaming.py tests the service itself);
        # never one the user did not choose (tools/tests/test_fixg_fixes.py)
        streamed = []
        with mock.patch.object(M.streaming, "play",
                               lambda service, query="", search=False: streamed.append((service, query)) or
                               C.Outcome(True, "streamed")):
            with mock.patch.object(M.streaming, "chosen", lambda: None):
                es = M.play_music({"mood": "metal"})
            check("no match, no service chosen yet: nothing online, it says how to name one",
                  not streamed and not es.ok and "metal" in es.message and "YouTube Music" in es.message,
                  str((streamed, es.message)))
            with mock.patch.object(M.streaming, "chosen", lambda: "deezer"):
                es = M.play_music({"mood": "metal"})
        check("no match: the service the user named before", streamed == [("deezer", "metal")] and
              es.message == "Nothing in your Music folder matches “metal”. streamed", str((streamed, es.message)))
        STATE["pause"] = True
        es = M.play_music({})
        check("no mood and ZETA's mpv paused: resumed", es.ok and STATE["pause"] is False, es.message)

# a protected Music folder is never walked
with mock.patch.object(C, "folder_of", lambda place: MUSIC), \
        mock.patch.object(M, "_protected_roots", lambda: [MUSIC]), \
        mock.patch.object(M, "_mpv_alive", lambda: False), \
        mock.patch.object(C, "_players", lambda: []):
    es = M.play_music({})
    check("protected Music folder refused", not es.ok and "protected" in es.message, es.message)

server.close()
print("OK a1 media: %d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
