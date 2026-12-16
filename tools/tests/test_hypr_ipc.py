#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Direct requests to Hyprland's command socket (usr/lib/zeta/system/hypr_ipc.py)
and the bar helpers that use them instead of a hyprctl process:
system/windows.py (_hyprctl reads, "zeta-windows count") and
"zeta-workspaces status N".

A fake Hyprland socket answers in a thread; no Hyprland, no hyprctl.

    python3 tools/tests/test_hypr_ipc.py
"""
import importlib.machinery
import importlib.util
import json
import os
import socket
import sys
import tempfile
import threading
import time
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
CHROOT = os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot")
sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))
TMP = tempfile.mkdtemp(prefix="zh-")          # short: AF_UNIX paths are limited
os.environ["XDG_RUNTIME_DIR"] = TMP
os.environ["HOME"] = TMP
os.environ.pop("HYPRLAND_INSTANCE_SIGNATURE", None)
for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES"):
    os.environ.pop(name, None)
os.environ["LANG"] = "C"

from system import hypr_ipc  # noqa: E402
from system import windows  # noqa: E402

failed = 0


def check(name, cond, detail=""):
    global failed
    print(("ok    " if cond else "FAIL  ") + name + ("" if cond else "  " + repr(detail)))
    if not cond:
        failed += 1


CLIENTS = [{"address": "0xa1", "class": "foot", "workspace": {"id": 1, "name": "1"}},
           {"address": "0xb2", "class": "thunar", "workspace": {"id": -98, "name": "special:zetamin"}}]
REPLIES = {
    "j/clients": json.dumps(CLIENTS),
    "j/workspaces": json.dumps([{"id": 1, "windows": 1}, {"id": 2, "windows": 0}, {"id": 3, "windows": 4}]),
    "j/activeworkspace": json.dumps({"id": 2, "name": "2"}),
    "j/monitors all": json.dumps([{"id": 0, "name": "eDP-1"}]),
}
SEEN = []


class FakeHyprland:
    """One request per connection, like Hyprland: read, answer, close."""

    def __init__(self, sig, silent=False):
        d = os.path.join(TMP, "hypr", sig)
        os.makedirs(d, exist_ok=True)
        self.path = os.path.join(d, ".socket.sock")
        self.silent = silent
        self.server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.server.bind(self.path)
        self.server.listen(8)
        self.stop = False
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def _serve(self):
        self.server.settimeout(0.2)
        while not self.stop:
            try:
                conn, _ = self.server.accept()
            except OSError:
                continue
            with conn:
                msg = conn.recv(4096).decode()
                SEEN.append(msg)
                if self.silent:
                    time.sleep(0.6)         # longer than the caller's timeout
                    continue
                conn.sendall(REPLIES.get(msg, "unknown request").encode())

    def close(self):
        self.stop = True
        self.thread.join()
        self.server.close()
        os.remove(self.path)


def no_subprocess(*a, **k):
    raise AssertionError("hyprctl was started: %r" % (a,))


# ---------------------------------------------------------------- no session
check("no HYPRLAND_INSTANCE_SIGNATURE: no socket path", hypr_ipc.socket_path() is None)
check("no session: request_json says NO_SOCKET (hyprctl fallback)",
      hypr_ipc.request_json("clients") is hypr_ipc.NO_SOCKET)
os.environ["HYPRLAND_INSTANCE_SIGNATURE"] = "../evil"
check("a signature with a slash is refused", hypr_ipc.socket_path() is None)
os.environ["HYPRLAND_INSTANCE_SIGNATURE"] = "gone"
check("signature of a Hyprland that is gone: NO_SOCKET",
      hypr_ipc.request_json("clients") is hypr_ipc.NO_SOCKET)

calls = []


class Done:
    returncode = 0
    stdout = json.dumps([{"address": "0xc3"}])


def fake_run(argv, **kw):
    calls.append(argv)
    return Done()


with mock.patch.object(windows.subprocess, "run", fake_run):
    got = windows._hyprctl(["clients"], as_json=True)
check("windows: without a socket hyprctl -j is still used",
      calls == [["hyprctl", "-j", "clients"]] and got == [{"address": "0xc3"}], (calls, got))

# ---------------------------------------------------------------- a session
os.environ["HYPRLAND_INSTANCE_SIGNATURE"] = "zsig"
hl = FakeHyprland("zsig")
try:
    check("request: the raw reply", hypr_ipc.request("j/activeworkspace") == REPLIES["j/activeworkspace"])
    check("request_json: parsed", hypr_ipc.request_json("clients") == CLIENTS)
    check("request_json: arguments joined like hyprctl does",
          hypr_ipc.request_json("monitors all") == [{"id": 0, "name": "eDP-1"}] and SEEN[-1] == "j/monitors all")
    check("request_json: a reply that is not JSON is None", hypr_ipc.request_json("nonsense") is None)

    with mock.patch.object(windows.subprocess, "run", no_subprocess):
        check("windows._hyprctl reads through the socket", windows.clients() == CLIENTS)
        check("windows.active: no hyprctl", windows._hyprctl(["activeworkspace"], as_json=True)["id"] == 2)
    # writes (dispatch) are left to hyprctl as before
    calls.clear()
    with mock.patch.object(windows.subprocess, "run", fake_run):
        windows._hyprctl(["dispatch", "hl.dsp.focus({ workspace = 2 })"])
    check("windows: dispatch still goes through hyprctl", calls and calls[0][:2] == ["hyprctl", "dispatch"], calls)

    # "zeta-workspaces status N"
    loader = importlib.machinery.SourceFileLoader(
        "zeta_workspaces_ipc", os.path.join(CHROOT, "usr", "local", "bin", "zeta-workspaces"))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    WS = importlib.util.module_from_spec(spec)
    loader.exec_module(WS)
    with mock.patch.object(WS.subprocess, "run", no_subprocess):
        states = [WS.state(n)["class"] for n in (1, 2, 3)]
    check("zeta-workspaces status: occupied, active, occupied, no hyprctl",
          states == ["occupied", "active", "occupied"], states)
    check("zeta-workspaces status: text and tooltip", WS.state(1)["text"] == "1" and WS.state(1)["tooltip"])
finally:
    hl.close()

# without the socket the script still asks hyprctl
os.environ["HYPRLAND_INSTANCE_SIGNATURE"] = "zsig"


class WsDone:
    returncode = 0

    def __init__(self, argv):
        self.stdout = {"workspaces": json.dumps([{"id": 3, "windows": 2}]),
                       "activeworkspace": json.dumps({"id": 1})}[argv[-1]]


with mock.patch.object(WS.subprocess, "run", lambda argv, **kw: WsDone(argv)):
    states = [WS.state(n)["class"] for n in (1, 2, 3)]
check("zeta-workspaces status: hyprctl fallback gives the same answer",
      states == ["active", "empty", "occupied"], states)
with mock.patch.object(WS.subprocess, "run", lambda argv, **kw: type("R", (), {"returncode": 1, "stdout": ""})()):
    check("zeta-workspaces status: Hyprland silent: every number empty",
          [WS.state(n)["class"] for n in (1, 2, 3)] == ["empty"] * 3)

# a Hyprland that accepts but does not answer: None (busy), never a second
# wait through hyprctl
hl = FakeHyprland("zsig", silent=True)
try:
    t0 = time.monotonic()
    got = hypr_ipc.request_json("clients", timeout=0.3)
    check("busy Hyprland: None, not NO_SOCKET", got is None, got)
    check("busy Hyprland: within the timeout", time.monotonic() - t0 < 2)
finally:
    hl.close()

print("%d failed" % failed)
sys.exit(1 if failed else 0)
