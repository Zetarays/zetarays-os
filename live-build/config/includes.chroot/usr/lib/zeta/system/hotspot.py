# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS — share this computer's internet over Wi-Fi (hotspot).

NetworkManager does the work: a Wi-Fi profile in access point mode with
"ipv4.method shared" (DHCP, DNS and address translation for the devices
that join). The profile is ours ("zeta-hotspot"), never started by itself
(autoconnect no) and WPA2 only (RSN + CCMP), on 2.4 GHz, which every phone
and every regulatory region accepts.

The password is random (secrets module), 12 letters and digits without the
ones that look alike, in groups of four to read it aloud. It never appears
in a command line: the profile is created without it and `nmcli --ask
connection up` reads it from standard input, the same way Settings connects
to a Wi-Fi network (network._activate_connection). NetworkManager keeps it
in the system profile (root-only file); Settings reads it back with
`nmcli -s` to show it and to draw the QR code. A new password replaces the
profile.

Before starting, the reasons it cannot work are told in plain words:
  no Wi-Fi card; a card that cannot be an access point (`iw list`,
  "Supported interface modes" without "AP"); the internet arriving through
  that same Wi-Fi card (NetworkManager cannot be connected to a network and
  be an access point on one card); no connection to share.
The firewall lets the devices on the hotspot ask for an address and names
and go out to the internet, never to the local network or to anything else
of this computer: /etc/NetworkManager/dispatcher.d/91-zeta-hotspot
puts the hotspot interface in the "hotspot_ifaces" set of /etc/nftables.conf
while the hotspot is on.

The QR code is the standard Wi-Fi text (WIFI:T:WPA;S:name;P:password;;),
drawn by qrencode, which reads the text from standard input.
"""
import re
import secrets
import socket
import subprocess

from . import run, tool
from . import network

CON = "zeta-hotspot"
NMCLI = network.NMCLI
ALPHABET = "abcdefghijkmnpqrstuvwxyz23456789"   # no l, o, 0, 1: easy to read and type
SSID_MAX = 32                                   # bytes (IEEE 802.11)
PSK_KEY = "802-11-wireless-security.psk"


# ================================================================ pure parts
def new_password(groups=3, size=4, rng=None):
    """A random WPA2 password: "k7mp-2xqd-9shf" (60 bits from a 32-symbol alphabet)."""
    rng = rng or secrets.SystemRandom()
    return "-".join("".join(rng.choice(ALPHABET) for _ in range(size)) for _ in range(groups))


def valid_password(pw):
    """WPA2 passphrase: 8 to 63 printable ASCII characters."""
    return isinstance(pw, str) and 8 <= len(pw) <= 63 and all(32 <= ord(c) < 127 for c in pw)


def ssid_for(hostname):
    """The hotspot name: "ZETA-<computer name>", at most 32 bytes."""
    name = re.sub(r"[^A-Za-z0-9-]", "", (hostname or "").split(".")[0]) or "hotspot"
    ssid = "ZETA-" + name
    return ssid.encode("utf-8")[:SSID_MAX].decode("utf-8", "ignore")


def qr_escape(text):
    """Escape the characters that are special in the Wi-Fi QR text."""
    return re.sub(r'([\\;,:"])', r"\\\1", text or "")


def qr_text(ssid, password):
    """The standard Wi-Fi QR text that phone cameras understand."""
    return "WIFI:T:WPA;S:%s;P:%s;;" % (qr_escape(ssid), qr_escape(password))


def qrencode_argv(size=8, margin=2):
    """qrencode reading the text from standard input (not from the command
    line: the password would show in the process list), PNG on stdout."""
    return ["qrencode", "-t", "PNG", "-s", str(size), "-m", str(margin), "-l", "M", "-o", "-"]


def parse_iw_list(text):
    """`iw list` -> {"phy0": {"IBSS", "managed", "AP", ...}}: the
    "Supported interface modes" of each card."""
    out, phy, in_modes, indent = {}, None, False, 0
    for line in (text or "").splitlines():
        m = re.match(r"^Wiphy (\S+)", line)
        if m:
            phy, in_modes = m.group(1), False
            out.setdefault(phy, set())
            continue
        if phy is None:
            continue
        stripped = line.strip()
        lead = len(line) - len(line.lstrip())
        if stripped.startswith("Supported interface modes:"):
            in_modes, indent = True, lead
            continue
        if in_modes:
            if stripped.startswith("* ") and lead > indent:
                out[phy].add(stripped[2:].strip())
                continue
            in_modes = False
    return out


def parse_iw_dev(text):
    """`iw dev` -> {"wlan0": "phy0"}."""
    out, phy = {}, None
    for line in (text or "").splitlines():
        s = line.strip()
        m = re.match(r"^phy#(\d+)$", s)
        if m:
            phy = "phy" + m.group(1)
            continue
        m = re.match(r"^Interface (\S+)$", s)
        if m and phy:
            out[m.group(1)] = phy
    return out


def parse_devices(text):
    """`nmcli -t -f DEVICE,TYPE,STATE,CONNECTION device` -> [{device, type, state, connection}]."""
    rows = []
    for line in (text or "").splitlines():
        if not line.strip():
            continue
        p = network._split(line)
        p += [""] * (4 - len(p))
        rows.append({"device": p[0], "type": p[1], "state": p[2], "connection": p[3]})
    return rows


UPLINK_TYPES = ("ethernet", "wifi", "gsm", "cdma", "bt", "modem", "wwan", "infiniband", "vlan", "bond", "team")


def check(iw_list, iw_dev, devices):
    """(interface, None) when a hotspot can start, else (None, reason):
    "no_wifi", "no_ap", "same_card", "offline"."""
    wifi = [d for d in devices if d["type"] == "wifi"]
    if not wifi:
        return None, "no_wifi"
    modes = parse_iw_list(iw_list)
    phys = parse_iw_dev(iw_dev)
    capable = [d["device"] for d in wifi if "AP" in modes.get(phys.get(d["device"], ""), set())]
    if not capable:
        return None, "no_ap"
    # the internet must come from another device than the card that will be the access point
    for iface in capable:
        others = [d for d in devices if d["device"] != iface and d["state"] == "connected"
                  and d["type"] in UPLINK_TYPES and d["connection"] != CON]
        if others:
            return iface, None
    used = any(d["device"] in capable and d["state"] == "connected" and d["connection"] != CON
               for d in wifi)
    return None, "same_card" if used else "offline"


def add_argv(iface, ssid):
    """Create the hotspot profile (without the password: see module doc)."""
    return NMCLI + ["connection", "add", "type", "wifi", "ifname", iface, "con-name", CON,
                    "autoconnect", "no", "ssid", ssid,
                    "802-11-wireless.mode", "ap", "802-11-wireless.band", "bg",
                    "ipv4.method", "shared", "ipv6.method", "ignore",
                    "wifi-sec.key-mgmt", "wpa-psk", "wifi-sec.proto", "rsn",
                    "wifi-sec.pairwise", "ccmp", "wifi-sec.group", "ccmp",
                    "wifi-sec.psk-flags", "0"]


def modify_argv(iface, ssid):
    """Point the saved profile at this card and name (the card may have changed)."""
    return NMCLI + ["connection", "modify", CON, "connection.interface-name", iface,
                    "802-11-wireless.ssid", ssid]


def up_args():
    """nmcli arguments (after `nmcli --wait N`) for network._activate_connection:
    --ask reads the password from standard input when the profile has none."""
    return ["--ask", "connection", "up", "id", CON]


def down_argv():
    return NMCLI + ["connection", "down", "id", CON]


def delete_argv():
    return NMCLI + ["connection", "delete", "id", CON]


def exists_argv():
    return NMCLI + ["-t", "-f", "NAME", "connection", "show"]


def active_argv():
    return NMCLI + ["-t", "-f", "NAME,DEVICE", "connection", "show", "--active"]


def secret_argv():
    return NMCLI + ["-s", "-g", "802-11-wireless.ssid," + PSK_KEY, "connection", "show", "id", CON]


def parse_secret(text):
    """(ssid, password) from `nmcli -s -g ssid,psk` (one value per line)."""
    lines = [network._split(l)[0] if l else "" for l in (text or "").splitlines()]
    lines += ["", ""]
    return lines[0], lines[1]


def parse_active(text):
    """The interface of the hotspot when it is on, else ""."""
    for line in (text or "").splitlines():
        p = network._split(line)
        if p and p[0] == CON:
            return p[1] if len(p) > 1 else ""
    return ""


def reason_text(reason):
    from i18n import tr
    return {
        "no_wifi": tr("This computer has no Wi-Fi card, so it cannot create a hotspot."),
        "no_ap": tr("This Wi-Fi card cannot create a hotspot: it does not support access point mode. "
                    "A USB Wi-Fi adapter that supports it would work."),
        "same_card": tr("The internet arrives through this Wi-Fi card, and one card cannot receive and "
                        "share Wi-Fi at the same time. Connect a network cable (or a phone by USB) and "
                        "try again."),
        "offline": tr("There is no internet connection to share: connect to a network first."),
        "failed": tr("NetworkManager could not start the hotspot."),
        "wifi_off": tr("Wi-Fi is off: turn it on to share the connection."),
    }.get(reason, tr("The hotspot cannot start."))


# ================================================================ the system
def _run(argv, timeout=10):
    return run(argv, timeout=timeout) or ""


def status():
    """{"on": bool, "device": str, "ssid": str, "password": str}."""
    dev = parse_active(_run(active_argv()))
    info = {"on": bool(dev), "device": dev, "ssid": "", "password": ""}
    if dev:
        info["ssid"], info["password"] = parse_secret(_run(secret_argv()))
    return info


def can_start():
    """(interface, None) or (None, reason) — see check()."""
    if not network.wifi_enabled() and network.has_wifi():
        return None, "wifi_off"
    return check(_run([tool("iw"), "list"]), _run([tool("iw"), "dev"]),
                 parse_devices(_run(NMCLI + ["-t", "-f", "DEVICE,TYPE,STATE,CONNECTION", "device"])))


def profile_exists():
    return CON in {network._split(l)[0] for l in _run(exists_argv()).splitlines() if l}


def start(renew=False):
    """Start the hotspot (new password when there is no profile yet or with
    renew). Returns (ok, reason, status)."""
    iface, why = can_start()
    if why:
        return False, why, None
    ssid = ssid_for(socket.gethostname())
    password = None
    exists = profile_exists()
    # a saved profile without a valid password (its first start failed before
    # NetworkManager stored it): every start would send an empty password, and
    # "New password" shows only while the hotspot is on, so make a new one.
    # Only when nmcli did read the profile (its name is there): a failed read
    # must not change a password the devices already know.
    if exists and not renew:
        saved_ssid, saved_pw = parse_secret(_run(secret_argv()))
        if saved_ssid and not valid_password(saved_pw):
            renew = True
    if renew or not exists:
        _run(delete_argv())
        if run(add_argv(iface, ssid), timeout=15, check=True) is None:
            return False, "failed", None
        password = new_password()
    else:
        _run(modify_argv(iface, ssid))
    rc, _out, _why = network._activate_connection(up_args(), password or "", limit=30)
    if rc != 0:
        if password:
            # a new profile that never started: no half-made profile left
            _run(delete_argv())
        return False, "failed", None
    return True, None, status()


def stop():
    _run(down_argv(), timeout=15)
    return not status()["on"]


def qr_png(ssid, password):
    """The QR code as PNG bytes, or None (qrencode missing)."""
    try:
        r = subprocess.run(qrencode_argv(), input=qr_text(ssid, password).encode("utf-8"),
                           capture_output=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout if r.returncode == 0 and r.stdout.startswith(b"\x89PNG") else None

