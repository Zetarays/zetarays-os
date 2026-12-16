# SPDX-License-Identifier: GPL-3.0-or-later
"""Direct requests to Hyprland's command socket, without a hyprctl process.

    reply = request("j/clients")      # the text Hyprland answers, or None
    data = request_json("clients")    # parsed JSON, or NO_SOCKET / None

Why: the bar asks Hyprland for its state many times a minute (workspace
numbers, minimized windows). Every `hyprctl` is a new process (exec, dynamic
linking, then the very same socket request); talking to the socket directly
costs a connect and a read. zeta-switcher, agent/state.py and the dock dots
already do this; this module is the shared copy for the rest.

Only the instance named by HYPRLAND_INSTANCE_SIGNATURE is used (what every
program started inside the session has). Without it, or when the socket
cannot be reached, the callers fall back to hyprctl, which has its own rules
for finding an instance: the behaviour outside a session stays the same.
"""
import json
import os
import socket

# request_json(): the socket could not be used at all (fall back to hyprctl).
# Distinct from None, which means Hyprland answered something that is not JSON.
NO_SOCKET = object()


def socket_path():
    """Path of this session's command socket, or None (not in a session)."""
    sig = os.environ.get("HYPRLAND_INSTANCE_SIGNATURE")
    if not sig or "/" in sig:
        return None
    runtime = os.environ.get("XDG_RUNTIME_DIR") or "/run/user/%d" % os.getuid()
    return os.path.join(runtime, "hypr", sig, ".socket.sock")


def _exchange(msg, timeout):
    """(connected, reply text or None)."""
    path = socket_path()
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


def request(msg, timeout=5.0):
    """Send one request ("j/clients", "dispatch ...") and return the whole
    reply as text; None when there is no socket or it fails."""
    return _exchange(msg, timeout)[1]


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
