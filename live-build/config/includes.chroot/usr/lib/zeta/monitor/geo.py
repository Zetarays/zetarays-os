# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS Monitor — IP geolocation (external requests, off until the user turns it on).

Uses ipwho.is over HTTPS: it receives this computer's public address and
the public addresses of its connections. Off by default; the choice is
kept in ~/.config/zeta/monitor.json. Results are cached (memory + ~/.cache/zeta/geo.json,
readable by the user only: it holds places) so requests are not repeated.
Private/local addresses never leave the machine. The requests carry the
project's User-Agent, a time limit and a size limit.
"""
import ipaddress
import json
import os
import threading
import time
import urllib.request

CACHE = os.path.expanduser("~/.cache/zeta/geo.json")
SETTINGS = os.path.expanduser("~/.config/zeta/monitor.json")
TTL = 7 * 24 * 3600
MAX_BYTES = 256 * 1024         # an answer is about 1 KB
_lock = threading.Lock()
_mem = None


def enabled():
    """The user's choice (False until they turn it on)."""
    try:
        with open(SETTINGS, encoding="utf-8") as f:
            return json.load(f).get("geolocation") is True
    except (OSError, ValueError, AttributeError):
        return False


def set_enabled(on):
    try:
        with open(SETTINGS, encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            data = {}
    except (OSError, ValueError):
        data = {}
    data["geolocation"] = bool(on)
    try:
        os.makedirs(os.path.dirname(SETTINGS), exist_ok=True)
        from system import atomic_file
        with atomic_file(SETTINGS) as f:
            json.dump(data, f)
    except OSError:
        pass


def _load():
    global _mem
    if _mem is None:
        try:
            with open(CACHE) as f:
                _mem = json.load(f)
        except (OSError, ValueError):
            _mem = {}
    return _mem


def _save():
    try:
        os.makedirs(os.path.dirname(CACHE), exist_ok=True)
        from system import atomic_file
        with atomic_file(CACHE, 0o600) as f:
            json.dump(_mem, f)
    except OSError:
        pass


def is_public(ip):
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return not (a.is_private or a.is_loopback or a.is_link_local or a.is_multicast
                or a.is_reserved or a.is_unspecified)


def _query(ip=""):
    from intelligence.websearch import _user_agent
    req = urllib.request.Request("https://ipwho.is/%s" % ip, headers={"User-Agent": _user_agent()})
    with urllib.request.urlopen(req, timeout=6) as resp:
        body = resp.read(MAX_BYTES + 1)
    if len(body) > MAX_BYTES:
        return None
    d = json.loads(body.decode("utf-8"))
    if not d.get("success", True):
        return None
    conn = d.get("connection") or {}
    return {"ip": d.get("ip"), "city": d.get("city") or "", "region": d.get("region") or "",
            "country": d.get("country") or "", "iso": d.get("country_code") or "",
            "lat": d.get("latitude"), "lon": d.get("longitude"),
            "isp": conn.get("isp") or conn.get("org") or "", "asn": conn.get("asn") or "",
            "t": time.time()}


def me():
    """Location of the public IP (None if offline or disabled upstream)."""
    try:
        return _query("")
    except Exception:  # noqa: BLE001 - offline or the service refused: no location
        return None


def lookup(ip):
    """Location of a public IP, from the cache when possible."""
    if not is_public(ip):
        return None
    with _lock:
        c = _load().get(ip)
        if c and time.time() - c.get("t", 0) < TTL:
            return c
    try:
        r = _query(ip)
    except Exception:  # noqa: BLE001 - offline or the service refused: no location
        return None
    if r:
        with _lock:
            _load()[ip] = r
            _save()
    return r


def cached(ip):
    with _lock:
        return _load().get(ip)
