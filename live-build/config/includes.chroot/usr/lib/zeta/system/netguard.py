# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA as the network administrator (5.0): what is on the network, what is
open, who talks to the internet, what ZETA WATCH saw, and blocking an address.

Read-only parts run as the user, with the tools already in the image:
  devices()        the devices on the local network: the neighbour table
                   (ip -j neigh), optionally refreshed with a ping sweep of
                   the local subnet (nmap -sn, local networks only), names
                   from mDNS/DNS (getent hosts) when they answer quickly;
  listening()      the services listening, and whether the firewall lets
                   other computers reach them (ss -tulnH, nftables.conf rules);
  connections()    the programs talking to the internet now (ss -tnpH);
  events(hours)    what ZETA WATCH recorded (/var/log/zeta-watch/events.jsonl,
                   readable by administrators);
  scan(address)    the open ports of ONE device of the local network or of
                   this computer (nmap -F, the 100 most common ports). Any
                   other address is refused: scanning computers that are not
                   yours can be against the law.
Changes go through zeta-watch as root (pkexec, an administrator's password):
  block(address, minutes) / unblock(address|"all").
Never blocked: this computer, the router (default gateway), addresses that are
not literal IPs. A local-network address can be blocked only when the user
says so explicitly (the capability asks for confirmation and warns).

Nothing here runs by itself and nothing stays running.
"""
from __future__ import annotations

import ipaddress
import json
import os
import re
import shutil
import subprocess
import time

EVENTS = "/var/log/zeta-watch/events.jsonl"
WATCH = "/usr/libexec/zeta-watch"

# services ZETA RAYS opens itself (nftables.conf): port -> (label, reach)
KNOWN_OPEN = {5353: ("mDNS", "lan"), 53317: ("ZETA Share", "lan")}
PORT_NAMES = {20: "FTP", 21: "FTP", 22: "SSH", 23: "Telnet", 25: "SMTP", 53: "DNS", 67: "DHCP",
              80: "HTTP", 110: "POP3", 139: "NetBIOS", 143: "IMAP", 443: "HTTPS", 445: "SMB",
              465: "SMTPS", 587: "SMTP", 631: "CUPS", 853: "DNS-over-TLS", 993: "IMAPS",
              995: "POP3S", 1714: "KDE Connect", 1883: "MQTT", 3000: "dev", 3306: "MySQL",
              3389: "RDP", 5000: "UPnP", 5353: "mDNS", 5432: "PostgreSQL", 5900: "VNC",
              8000: "HTTP", 8080: "HTTP", 8096: "Jellyfin", 8443: "HTTPS", 8888: "HTTP",
              9100: "printer", 11434: "Ollama", 32400: "Plex", 53317: "ZETA Share"}


def _run(cmd, timeout=10):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def port_name(port: int) -> str:
    return PORT_NAMES.get(int(port), "")


# ------------------------------------------------------------------ addresses

# The local network, the same list as the firewall's local_nets4/6
# (etc/nftables.conf) plus loopback: Python's is_private also counts
# documentation, benchmarking and Teredo addresses, which are not at home.
LOCAL_NETS = [ipaddress.ip_network(n) for n in (
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16", "127.0.0.0/8",
    "fe80::/10", "fc00::/7", "::1/128")]


def _in_local(ip) -> bool:
    return any(ip.version == n.version and ip in n for n in LOCAL_NETS)


def is_local(addr: str) -> bool:
    """An address of the home network (LOCAL_NETS)."""
    try:
        ip = ipaddress.ip_address(addr.split("%")[0])
    except ValueError:
        return False
    if ip.version == 6 and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return _in_local(ip)


def own_addresses() -> set:
    out = _run(["ip", "-j", "addr"])
    addrs = set()
    try:
        for link in json.loads(out or "[]"):
            for a in link.get("addr_info", []):
                addrs.add(a.get("local", ""))
    except ValueError:
        pass
    return {a for a in addrs if a}


def gateways() -> set:
    gw = set()
    for fam in ("-4", "-6"):
        try:
            for r in json.loads(_run(["ip", "-j", fam, "route", "show", "default"]) or "[]"):
                if r.get("gateway"):
                    gw.add(r["gateway"])
        except ValueError:
            pass
    return gw


def local_subnets() -> list:
    """The IPv4 subnets this computer is on (no VPN overlay, at most /22)."""
    nets = []
    try:
        for link in json.loads(_run(["ip", "-j", "-4", "addr"]) or "[]"):
            if link.get("ifname") == "lo" or "LOOPBACK" in link.get("flags", []):
                continue
            for a in link.get("addr_info", []):
                try:
                    n = ipaddress.ip_network("%s/%s" % (a["local"], a["prefixlen"]), strict=False)
                except (KeyError, ValueError):
                    continue
                if n.version == 4 and n.is_private and n.prefixlen >= 22 and \
                        not n.subnet_of(ipaddress.ip_network("100.64.0.0/10")):
                    nets.append(str(n))
    except ValueError:
        pass
    return nets


def check_blockable(addr: str):
    """(ip_string, None) or (None, reason_code): never this computer, the
    router, loopback, multicast or something that is not an IP."""
    try:
        ip = ipaddress.ip_address((addr or "").strip())
    except ValueError:
        return None, "not_an_address"
    if ip.version == 6 and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    s = str(ip)
    if ip.is_loopback or ip.is_unspecified or ip.is_multicast or ip.is_reserved:
        return None, "special"
    if s in own_addresses():
        return None, "this_computer"
    if s in gateways():
        return None, "router"
    return s, None


def scannable(addr: str):
    """(ip, None) for this computer or one device of the local network;
    (None, reason) otherwise. Names are resolved first."""
    a = (addr or "").strip()
    from i18n_data import load     # lazy: the root helpers import this module too
    if a == "localhost" or re.fullmatch(load("netguard")["this_computer"], a.lower()):
        return "127.0.0.1", None
    try:
        ip = ipaddress.ip_address(a)
    except ValueError:
        # a name: every address it has must be local (a name with one local
        # and one internet address would otherwise pass the check), and the
        # IPv4 one is preferred, as nmap uses it
        found = []
        for line in _run(["getent", "ahosts", a], timeout=4).splitlines():
            try:
                found.append(ipaddress.ip_address(line.split()[0]))
            except (ValueError, IndexError):
                continue
        if not found:
            return None, "unknown_name"
        for one in found:
            if not (one.is_loopback or str(one) in own_addresses()
                    or (_in_local(one) and not one.is_multicast and not one.is_unspecified)):
                return None, "not_local"
        ip = next((x for x in found if x.version == 4), found[0])
    if ip.is_loopback or str(ip) in own_addresses():
        return str(ip), None
    if not _in_local(ip) or ip.is_multicast or ip.is_unspecified:
        return None, "not_local"
    return str(ip), None


# ------------------------------------------------------------------ devices

def parse_neigh(text: str) -> list:
    """Entries of «ip -j neigh» that are real devices (an address with a
    hardware address, not FAILED/INCOMPLETE)."""
    out = []
    try:
        rows = json.loads(text or "[]")
    except ValueError:
        return out
    for r in rows:
        st = r.get("state", [])
        st = st if isinstance(st, list) else [st]
        if not r.get("lladdr") or any(s in ("FAILED", "INCOMPLETE") for s in st):
            continue
        dst = r.get("dst", "")
        if dst.startswith("fe80:") or ":" in dst and not is_local(dst):
            continue
        out.append({"address": dst, "mac": r["lladdr"].lower(), "interface": r.get("dev", ""),
                    "fresh": any(s in ("REACHABLE", "DELAY", "PROBE") for s in st)})
    return out


def _name_of(addr: str) -> str:
    out = _run(["getent", "hosts", addr], timeout=2).split()
    return out[1] if len(out) > 1 else ""


def devices(refresh: bool = False) -> list:
    """[{address, mac, name, kind}] for the local network, router first."""
    if refresh and shutil.which("nmap"):
        for net in local_subnets()[:2]:
            _run(["nmap", "-sn", "-n", "-T4", "--max-retries", "1", net], timeout=40)
    found = {d["address"]: d for d in parse_neigh(_run(["ip", "-j", "neigh"]))
             if ":" not in d["address"]}
    gw, me = gateways(), own_addresses()
    result = []
    for addr, d in found.items():
        d["name"] = _name_of(addr)
        d["kind"] = "router" if addr in gw else "device"
        result.append(d)
    # this computer once, with the address the router knows it by (the one on
    # the subnet of the default gateway), the others after it
    mine = [a for a in sorted(me) if "." in a and not a.startswith("127.") and is_local(a)]
    if mine:
        gw4 = [ipaddress.ip_address(g) for g in gw if "." in g]
        def on_gw_net(a):
            return any(ipaddress.ip_network(n).network_address <= ipaddress.ip_address(a) <= ipaddress.ip_network(n).broadcast_address
                       and any(g in ipaddress.ip_network(n) for g in gw4) for n in local_subnets())
        mine.sort(key=lambda a: not on_gw_net(a))
        result.append({"address": mine[0], "others": mine[1:], "mac": "", "name": os.uname().nodename,
                       "kind": "this", "fresh": True})
    order = {"router": 0, "this": 1, "device": 2}
    result.sort(key=lambda d: (order[d["kind"]], tuple(int(x) for x in d["address"].split("."))))
    return result


# ------------------------------------------------------------------ listening

def ssh_mode() -> str:
    """off | lan | remote, from zeta-ssh's saved choice."""
    cfg = {}
    for line in _run(["zeta-ssh", "config"], timeout=8).splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            cfg[k.strip()] = v.strip().strip('"')
    if cfg.get("SSH_ENABLED") != "true":
        return "off"
    return "remote" if cfg.get("SSH_REMOTE_ACCESS") == "true" else "lan"


def firewall_active() -> bool:
    return _run(["systemctl", "is-active", "nftables.service"]).strip() == "active"


def parse_listening(text: str) -> list:
    """«ss -tulnpH» -> [{proto, port, scope, program}] once per (proto, port);
    scope: "local" (this computer only) or "network"."""
    try:
        with open("/proc/sys/net/ipv4/ip_local_port_range") as f:
            ephemeral = int(f.read().split()[0])
    except (OSError, ValueError, IndexError):
        ephemeral = 32768
    seen = {}
    for line in text.splitlines():
        f = line.split()
        if len(f) < 5:
            continue
        proto, local = f[0], f[4]
        host, _, port = local.rpartition(":")
        if not port.isdigit():
            continue
        host = host.strip("[]").split("%")[0]
        if proto == "udp" and int(port) >= ephemeral:
            continue
        m = re.search(r'users:\(\("([^"]+)"', line)
        scope = "local" if host.startswith("127.") or host == "::1" else "network"
        key = (proto, int(port))
        prev = seen.get(key)
        if prev is None or (prev["scope"] == "local" and scope == "network"):
            seen[key] = {"proto": proto, "port": int(port), "scope": scope,
                         "program": m.group(1) if m else (prev or {}).get("program", "")}
    return sorted(seen.values(), key=lambda s: (s["scope"] != "network", s["port"]))


OWNER_RULES = "/etc/nftables.d"


def owner_rules() -> bool:
    """True when the owner added firewall rules of their own (any .nft file
    in /etc/nftables.d but ZETA's SSH one): they may open more ports."""
    try:
        return any(f.endswith(".nft") and f != "zeta-ssh.nft" for f in os.listdir(OWNER_RULES))
    except OSError:
        return False


def reach(service: dict, fw_on: bool, ssh: str, owner: bool = False) -> str:
    """Who can reach a listening service: "this" (only this computer),
    "lan", "internet", "blocked" (listening, but the firewall refuses it) or
    "owner" (it depends on the owner's own rules in /etc/nftables.d)."""
    if service["scope"] == "local":
        return "this"
    if not fw_on:
        return "internet"
    port = service["port"]
    if port == 22 and service["proto"] == "tcp":
        return {"off": "blocked", "lan": "lan", "remote": "internet"}[ssh]
    if port in KNOWN_OPEN or 1714 <= port <= 1764:
        return "lan"
    if service["proto"] == "udp" and port in (68, 546):
        return "lan"
    return "owner" if owner else "blocked"


def listening() -> list:
    fw, ssh, owner = firewall_active(), ssh_mode(), owner_rules()
    out = parse_listening(_run(["ss", "-tulnpH"]))
    for s in out:
        s["reach"] = reach(s, fw, ssh, owner)
        s["name"] = port_name(s["port"])
    return out


# ------------------------------------------------------------------ connections

def parse_connections(text: str) -> list:
    """«ss -tnpH state established» -> [{program, address, port}] towards
    other computers (loopback left out)."""
    out = []
    for line in text.splitlines():
        f = line.split()
        if len(f) < 4:
            continue
        # with a state filter ss leaves the State column out
        peer = f[3] if f[0].isdigit() else (f[4] if len(f) > 4 else "")
        host, _, port = peer.rpartition(":")
        host = host.strip("[]").split("%")[0]
        if not port.isdigit() or host.startswith("127.") or host in ("::1", ""):
            continue
        if host.startswith("::ffff:"):
            host = host[7:]
        m = re.search(r'users:\(\("([^"]+)"', line)
        out.append({"program": m.group(1) if m else "", "address": host, "port": int(port)})
    return out


def connections() -> list:
    """Grouped by program: [{program, count, internet, local, sample}]."""
    groups = {}
    for c in parse_connections(_run(["ss", "-tnpH", "state", "established"])):
        g = groups.setdefault(c["program"] or "?", {"program": c["program"] or "?", "count": 0,
                                                     "internet": 0, "local": 0, "sample": []})
        g["count"] += 1
        g["local" if is_local(c["address"]) else "internet"] += 1
        if len(g["sample"]) < 3:
            g["sample"].append("%s:%d" % (c["address"], c["port"]))
    return sorted(groups.values(), key=lambda g: -g["count"])


# ------------------------------------------------------------------ ZETA WATCH

def events(hours: float = 24, minimum: str = "notice") -> list | None:
    """The events of the last hours, newest first; None when the log cannot
    be read (not an administrator, ZETA WATCH never ran)."""
    rank = {"info": 0, "notice": 1, "warning": 2, "critical": 3}
    since = time.time() - hours * 3600
    try:
        with open(EVENTS, encoding="utf-8", errors="replace") as f:
            lines = f.readlines()[-3000:]
    except OSError:
        return None
    out = []
    for line in lines:
        try:
            e = json.loads(line)
        except ValueError:
            continue
        ts = e.get("ts") or e.get("time") or 0
        if isinstance(ts, str):
            try:
                ts = time.mktime(time.strptime(ts[:19], "%Y-%m-%dT%H:%M:%S"))
            except ValueError:
                ts = 0
        if ts < since or rank.get(e.get("severity"), 0) < rank[minimum]:
            continue
        out.append(e)
    return list(reversed(out))


def watch_active() -> bool:
    return _run(["systemctl", "is-active", "zeta-watch.service"]).strip() == "active"


# ------------------------------------------------------------------ changes (root)

def block(addr: str, minutes: int | None) -> tuple[bool, str]:
    args = ["pkexec", WATCH, "block", addr] + ([str(int(minutes))] if minutes else [])
    try:
        p = subprocess.run(args, capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.SubprocessError) as e:
        return False, str(e)
    if p.returncode in (126, 127):
        return False, "cancelled"
    return p.returncode == 0, (p.stderr or p.stdout).strip()


def unblock(addr: str) -> tuple[bool, str]:
    try:
        p = subprocess.run(["pkexec", WATCH, "unblock", addr], capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.SubprocessError) as e:
        return False, str(e)
    if p.returncode in (126, 127):
        return False, "cancelled"
    return p.returncode == 0, (p.stderr or p.stdout).strip()


# ------------------------------------------------------------------ scan

def parse_nmap(text: str) -> dict:
    """«nmap -F -oG -» -> {up, ports: [{port, proto, service}]}."""
    res = {"up": False, "ports": []}
    for line in text.splitlines():
        if "Status: Up" in line:
            res["up"] = True
        m = re.search(r"Ports: (.*?)(?:\tIgnored|$)", line)
        if m:
            res["up"] = True
            for item in m.group(1).split(","):
                parts = item.strip().split("/")
                if len(parts) >= 5 and parts[1] == "open":
                    res["ports"].append({"port": int(parts[0]), "proto": parts[2],
                                         "service": parts[4] or port_name(int(parts[0]))})
    return res


def scan(ip: str) -> dict | None:
    if not shutil.which("nmap"):
        return None
    return parse_nmap(_run(["nmap", "-F", "-T4", "-Pn", "-n", "--host-timeout", "40s", "-oG", "-", ip],
                           timeout=60))
