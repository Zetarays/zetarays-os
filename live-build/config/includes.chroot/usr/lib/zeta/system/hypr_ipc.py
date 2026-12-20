# SPDX-License-Identifier: GPL-3.0-or-later
"""Direct requests to Hyprland's command socket, without a hyprctl process.

    reply = request("j/clients")      # the text Hyprland answers, or None
    data = request_json("clients")    # parsed JSON, or NO_SOCKET / None
    data = query_json("monitors")     # parsed JSON or None, hyprctl when no socket

Why: the bar asks Hyprland for its state many times a minute (workspace
numbers, minimized windows). Every `hyprctl` is a new process (exec, dynamic
linking, then the very same socket request); talking to the socket directly
costs a connect and a read. zeta-switcher, agent/state.py and the dock dots
already do this; this module is the shared copy for the rest.

Only the instance named by HYPRLAND_INSTANCE_SIGNATURE is used (what every
program started inside the session has). Without it, or when the socket
cannot be reached, the callers fall back to hyprctl, which has its own rules
for finding an instance: the behaviour outside a session stays the same.
any_instance=True (ZETA and the window switcher, which may be started from
outside the session): without a usable signature, the newest instance in
$XDG_RUNTIME_DIR/hypr is used, and there is no hyprctl fallback.
"""
import json
import os
import socket
import subprocess

# request_json(): the socket could not be used at all (fall back to hyprctl).
# Distinct from None, which means Hyprland answered something that is not JSON.
NO_SOCKET = object()


def _runtime():
    return os.environ.get("XDG_RUNTIME_DIR") or "/run/user/%d" % os.getuid()


def signature(any_instance=False):
    """The instance signature: this session's; with any_instance, also the
    newest instance when the session's is missing or gone. None: no
    Hyprland to talk to."""
    sig = os.environ.get("HYPRLAND_INSTANCE_SIGNATURE")
    if sig and "/" in sig:
        sig = None
    if not any_instance or (sig and os.path.exists(os.path.join(_runtime(), "hypr", sig))):
        return sig or None
    folder = os.path.join(_runtime(), "hypr")
    try:
        return sorted(os.listdir(folder), key=lambda d: os.path.getmtime(os.path.join(folder, d)))[-1]
    except (OSError, IndexError):
        return None


def socket_path(any_instance=False):
    """Path of the command socket, or None (not in a session)."""
    sig = signature(any_instance)
    return os.path.join(_runtime(), "hypr", sig, ".socket.sock") if sig else None


def events_path(any_instance=False):
    """Path of the event socket (one "EVENT>>DATA" line per event), or None."""
    sig = signature(any_instance)
    return os.path.join(_runtime(), "hypr", sig, ".socket2.sock") if sig else None


def _exchange(msg, timeout, any_instance=False):
    """(connected, reply text or None)."""
    path = socket_path(any_instance)
    if path is None:
        return False, None
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        try:
            s.connect(path)
        except OSError:
            return False, None
        try:
            s.sendall(msg.encode("utf-8"))
            pieces = []
            while True:
                b = s.recv(65536)
                if not b:
                    break
                pieces.append(b)
        except OSError:
            # connected but no full answer (a busy Hyprland timing out):
            # asking hyprctl too would only double the wait
            return True, None
        return True, b"".join(pieces).decode("utf-8", "replace")
    finally:
        s.close()


def request(msg, timeout=5.0, any_instance=False):
    """Send one request ("j/clients", "dispatch ...") and return the whole
    reply as text; None when there is no socket or it fails."""
    return _exchange(msg, timeout, any_instance)[1]


def request_json_any(command, timeout=5.0):
    """request_json() for any_instance callers: the parsed reply, None when
    there is no Hyprland or the reply is not JSON."""
    reply = request("j/" + command, timeout, any_instance=True)
    try:
        return json.loads(reply) if reply else None
    except ValueError:
        return None


def request_json(command, timeout=5.0):
    """`hyprctl -j COMMAND` through the socket: the parsed reply; None when
    Hyprland did not answer in time or the reply is not JSON; NO_SOCKET when
    the socket could not be reached at all (the caller falls back to
    hyprctl)."""
    connected, reply = _exchange("j/" + command, timeout)
    if not connected:
        return NO_SOCKET
    try:
        return json.loads(reply) if reply is not None else None
    except ValueError:
        return None


def query_json(command, timeout=5.0):
    """`hyprctl -j COMMAND`: through the socket, else through hyprctl
    (outside the session). The parsed reply; None on any failure."""
    data = request_json(command, timeout)
    if data is not NO_SOCKET:
        return data
    try:
        r = subprocess.run(["hyprctl", "-j"] + command.split(), capture_output=True, text=True,
                           timeout=timeout)
        return json.loads(r.stdout) if r.returncode == 0 else None
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
