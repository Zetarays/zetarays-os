#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for ZETA as the network administrator (5.0): system/netguard.py,
agent/cap_netguard.py, the port-scan lines of security/watch_rules.py and
their texts, zeta-watch's block command and the nftables scan rule.

No network, nmap, pkexec or nftables is needed: command output comes from
samples in the real formats, every command is answered by a fake.

    python3 tools/tests/test_netguard.py
"""
import json
import os
import re
import sys
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..", "..")
CHROOT = os.path.join(ROOT, "live-build", "config", "includes.chroot")
sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))
os.environ.setdefault("ZETA_I18N_DATA", os.path.join(CHROOT, "usr", "share", "zeta", "i18n-data"))
for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES"):
    os.environ.pop(name, None)
os.environ["LANG"] = "C"
# what the person says in this test is data: tools/tests/data/netguard.json
with open(os.path.join(HERE, "data", "netguard.json"), encoding="utf-8") as f:
    DATA = json.load(f)

from system import netguard as N  # noqa: E402
from intelligence.agent import understanding as U  # noqa: E402
from intelligence.agent import cap_netguard as CN  # noqa: E402
from intelligence.agent import capabilities as C  # noqa: E402
from security import watch_rules as W, watch_text as WT  # noqa: E402

FAILS = []


def check(cond, what):
    print(("ok   " if cond else "FAIL ") + what)
    if not cond:
        FAILS.append(what)


ADDR_JSON = json.dumps([
    {"ifname": "lo", "flags": ["LOOPBACK", "UP"], "addr_info": [{"local": "127.0.0.1", "prefixlen": 8}]},
    {"ifname": "wlan0", "flags": ["UP"], "addr_info": [{"local": "192.168.1.50", "prefixlen": 24},
                                                      {"local": "fe80::1234", "prefixlen": 64}]}])
ROUTE4 = json.dumps([{"dst": "default", "gateway": "192.168.1.1", "dev": "wlan0"}])
NEIGH = json.dumps([
    {"dst": "192.168.1.1", "dev": "wlan0", "lladdr": "AA:BB:CC:00:00:01", "state": ["REACHABLE"]},
    {"dst": "192.168.1.20", "dev": "wlan0", "lladdr": "aa:bb:cc:00:00:20", "state": ["STALE"]},
    {"dst": "192.168.1.99", "dev": "wlan0", "state": ["FAILED"]},
    {"dst": "fe80::9", "dev": "wlan0", "lladdr": "aa:bb:cc:00:00:09", "state": ["STALE"]}])
SS_LISTEN = "\n".join([
    'tcp   LISTEN 0 128 0.0.0.0:22 0.0.0.0:* users:(("sshd",pid=1,fd=3))',
    'tcp   LISTEN 0 128 [::]:22 [::]:* users:(("sshd",pid=1,fd=4))',
    'tcp   LISTEN 0 4096 127.0.0.1:11434 0.0.0.0:* users:(("ollama",pid=2,fd=3))',
    'tcp   LISTEN 0 4096 0.0.0.0:8080 0.0.0.0:* users:(("python3",pid=3,fd=3))',
    'udp   UNCONN 0 0 0.0.0.0:5353 0.0.0.0:* users:(("avahi-daemon",pid=4,fd=12))',
    'udp   UNCONN 0 0 0.0.0.0:41234 0.0.0.0:*'])
SS_EST = "\n".join([
    '0 0 192.168.1.50:51234 140.82.112.4:443 users:(("firefox-esr",pid=9,fd=50))',
    '0 0 192.168.1.50:51235 140.82.112.5:443 users:(("firefox-esr",pid=9,fd=51))',
    '0 0 192.168.1.50:40000 192.168.1.20:445 users:(("gvfsd-smb",pid=8,fd=9))',
    '0 0 127.0.0.1:5000 127.0.0.1:44444 users:(("x",pid=7,fd=1))',
    '0 0 [::ffff:192.168.1.50]:3 [::ffff:93.184.216.34]:80 users:(("curl",pid=6,fd=3))'])
NMAP = ("# Nmap 7.95 scan\nHost: 192.168.1.20 ()\tStatus: Up\n"
        "Host: 192.168.1.20 ()\tPorts: 22/open/tcp//ssh///, 80/open/tcp//http///, 443/closed/tcp//https///"
        "\tIgnored State: filtered (97)\n")


def fake_run(cmd, timeout=10):
    c = " ".join(cmd)
    if c == "ip -j addr" or c == "ip -j -4 addr":
        return ADDR_JSON
    if c.startswith("ip -j -4 route"):
        return ROUTE4
    if c.startswith("ip -j -6 route"):
        return "[]"
    if c == "ip -j neigh":
        return NEIGH
    if c.startswith("getent hosts 192.168.1.20"):
        return "192.168.1.20 nas.local\n"
    if c.startswith("getent hosts nas.local"):
        return "192.168.1.20 nas.local\n"
    if c.startswith("getent hosts example.com"):
        return "93.184.216.34 example.com\n"
    if c.startswith("getent ahosts nas.local"):
        return "192.168.1.20    STREAM nas.local\n192.168.1.20    DGRAM\n"
    if c.startswith("getent ahosts example.com"):
        return "93.184.216.34   STREAM example.com\n"
    if c.startswith("getent ahosts mixed.example"):
        return "fd00::1         STREAM mixed.example\n8.8.8.8         STREAM\n"
    if c.startswith("getent"):
        return ""
    if c == "ss -tulnpH":
        return SS_LISTEN
    if c.startswith("ss -tnpH"):
        return SS_EST
    if c.startswith("systemctl is-active nftables"):
        return "active\n"
    if c.startswith("systemctl is-active zeta-watch"):
        return "active\n"
    if c.startswith("zeta-ssh config"):
        return "SSH_ENABLED=true\nSSH_REMOTE_ACCESS=false\n"
    if c.startswith("nmap -F"):
        return NMAP
    return ""


with mock.patch.object(N, "_run", side_effect=fake_run):
    # ---------------------------------------------------------------- addresses
    check(N.own_addresses() >= {"192.168.1.50", "127.0.0.1"}, "own addresses read from ip -j addr")
    check(N.gateways() == {"192.168.1.1"}, "the default gateway is the router")
    check(N.local_subnets() == ["192.168.1.0/24"], "local subnet, loopback left out")
    check(N.check_blockable("203.0.113.7") == ("203.0.113.7", None), "an internet address can be blocked")
    check(N.check_blockable("192.168.1.50")[1] == "this_computer", "this computer is never blocked")
    check(N.check_blockable("192.168.1.1")[1] == "router", "the router is never blocked")
    check(N.check_blockable("127.0.0.1")[1] == "special", "loopback is never blocked")
    check(N.check_blockable(DATA["not_an_address"])[1] == "not_an_address", "a word is not an address")
    check(N.scannable("192.168.1.20") == ("192.168.1.20", None), "a LAN device can be scanned")
    check(N.scannable("8.8.8.8")[1] == "not_local", "an internet address is never scanned")
    check(N.scannable("example.com")[1] == "not_local", "a name resolving outside is never scanned")
    check(N.scannable("nas.local") == ("192.168.1.20", None), "a .local name is resolved and scanned")
    check(N.scannable("this computer") == ("127.0.0.1", None), "this computer can be scanned")

    # ---------------------------------------------------------------- devices
    devs = N.devices()
    check([d["kind"] for d in devs] == ["router", "this", "device"], "router first, then this computer, then devices")
    check(devs[2]["name"] == "nas.local" and devs[2]["mac"] == "aa:bb:cc:00:00:20", "device name from getent")
    check(all(d["address"] != "192.168.1.99" for d in devs), "FAILED neighbours are not devices")

    # ---------------------------------------------------------------- listening
    svc = {(s["proto"], s["port"]): s for s in N.listening()}
    check(svc[("tcp", 22)]["reach"] == "lan", "SSH limited to the LAN is reachable from the LAN only")
    check(svc[("tcp", 11434)]["reach"] == "this", "Ollama on loopback is this computer only")
    check(svc[("tcp", 8080)]["reach"] == "blocked", "an unknown port behind the firewall is blocked")
    check(svc[("udp", 5353)]["reach"] == "lan", "mDNS reaches the LAN")
    check(("udp", 41234) not in svc, "ephemeral UDP ports are left out")
    check(svc[("tcp", 22)]["program"] == "sshd", "the program is read from ss")

    # ---------------------------------------------------------------- connections
    groups = {g["program"]: g for g in N.connections()}
    check(groups["firefox-esr"]["internet"] == 2, "firefox has two internet connections")
    check(groups["gvfsd-smb"]["local"] == 1, "the SMB share is on the local network")
    check(groups["curl"]["internet"] == 1, "IPv4-mapped addresses are read")
    check("x" not in groups, "loopback connections are left out")

    # ---------------------------------------------------------------- scan
    with mock.patch.object(N.shutil, "which", return_value="/usr/bin/nmap"):
        res = N.scan("192.168.1.20")
    check(res["up"] and [p["port"] for p in res["ports"]] == [22, 80], "nmap greppable output: open ports only")

    # ---------------------------------------------------------------- capabilities
    with mock.patch.object(N.shutil, "which", return_value="/usr/bin/nmap"):
        out = C.REGISTRY["scan_device"].execute({"address": "8.8.8.8"})
        check(not out.ok and "law" in out.message, "scanning outside the LAN is refused with the reason")
        out = C.REGISTRY["scan_device"].execute({"address": "192.168.1.20"})
        check(out.ok and "22 (ssh)" in out.message, "a LAN scan lists the open ports")
    out = C.REGISTRY["block_address"].check({"address": "192.168.1.1"})
    check(out is not None and "router" in out.message, "blocking the router is refused before the confirmation")
    a = {"address": "192.168.1.20", "minutes": 30}
    check(CN._check_block(a) is None and "own network" in CN._block_preview(a),
          "blocking a LAN device warns in the confirmation")
    check(C.REGISTRY["block_address"].risk == "confirm", "blocking always asks for confirmation")
    with mock.patch.object(N.subprocess, "run") as run:
        run.return_value = mock.Mock(returncode=0, stdout="", stderr="")
        out = C.REGISTRY["block_address"].execute({"address": "203.0.113.7", "minutes": 60})
        check(out.ok and run.call_args[0][0] == ["pkexec", N.WATCH, "block", "203.0.113.7", "60"],
              "block goes through pkexec zeta-watch block ADDRESS MINUTES")
        u = out.data.get("undo") or {}
        check(u.get("capability") == "unblock_address" and u.get("arguments") == {"address": "203.0.113.7"}
              and C.REGISTRY["unblock_address"].risk != "confirm", "Undo of a block unblocks it")
        run.return_value = mock.Mock(returncode=126, stdout="", stderr="")
        out = C.REGISTRY["unblock_address"].execute({"address": "203.0.113.7"})
        check(not out.ok and "password" in out.message, "a cancelled password prompt is said plainly")
    out = C.REGISTRY["open_ports"].execute({})
    check(out.ok and "TCP 22 (SSH)" in out.message, "open ports names the services")
    # the updates check reads this computer's apt state: up to date here, so
    # the verdict does not depend on the machine the test runs on
    from security import audit as _A
    _fresh = _A.Check("updates", "Updates", _A.ACTIVE, "up to date")
    with mock.patch.object(N, "events", return_value=[]), \
            mock.patch.object(_A, "check_updates", return_value=_fresh):
        out = C.REGISTRY["security_check"].execute({})
    check(out.ok and out.data.get("mood") == "happy", "all good: a happy verdict")

# -------------------------------------------------------------------- words
for s, want in DATA["cases"]:
    want = tuple(want)
    got = U.understanding(s)
    check(got == [want], "understood: %s -> %s" % (s, got))
check(U.understanding(DATA["other_command"])[0][0] == "open_application", "other commands are untouched")

# -------------------------------------------------------------------- watch rules
line = ("zeta-fw scan: IN=wlan0 OUT= MAC=aa SRC=198.51.100.9 DST=192.168.1.50 LEN=44 TOS=0x00 "
        "PREC=0x00 TTL=50 ID=1 PROTO=TCP SPT=40000 DPT=3389 WINDOW=1024 RES=0x00 SYN URGP=0")
evs = W.from_journal({"MESSAGE": line, "_TRANSPORT": "kernel", "SYSLOG_IDENTIFIER": "kernel"})
check(len(evs) == 1 and evs[0]["code"] == "port_scan" and evs[0]["params"]["address"] == "198.51.100.9"
      and evs[0]["params"]["port"] == 3389 and not evs[0]["params"]["local"], "the kernel scan line becomes an event")
for code, params in (("port_scan", {"address": "1.2.3.4", "local": False}),
                     ("address_blocked_scan", {"address": "1.2.3.4", "minutes": 60}),
                     ("address_blocked_manual", {"address": "1.2.3.4", "minutes": 0}),
                     ("address_blocked_manual", {"address": "1.2.3.4", "minutes": 30})):
    t = WT.describe({"code": code, "params": params, "count": 1})
    check(t and all(t) and "1.2.3.4" in t[1], "text for %s %s" % (code, params))

# -------------------------------------------------------------------- files
nft = open(os.path.join(CHROOT, "etc", "nftables.conf"), encoding="utf-8").read()
check(re.search(r"set probe4 \{[^}]*flags dynamic[^}]*timeout 1m", nft) is not None, "nftables: probe4 set")
check(nft.count('log prefix "zeta-fw scan: "') == 4, "nftables: the scan log rules (IPv4 and IPv6, home and internet)")
check(all(l.startswith("add rule inet zeta input ") for l in nft.splitlines()
          if "zeta-fw scan" in l and not l.lstrip().startswith("#"))
      and nft.index('add rule inet zeta input') > nft.index('include "/etc/nftables.d/*.nft"'),
      "nftables: the scan rules are in the input chain, after the owner's rules")
watch = open(os.path.join(CHROOT, "usr", "libexec", "zeta-watch"), encoding="utf-8").read()
check('cmd == "block"' in watch and "def block(target" in watch, "zeta-watch has the block command")
check('blocker.scanned(e["params"]["address"])' in watch, "zeta-watch blocks scanning addresses")

print()
# audit of 10 Dec: a name with one local and one internet address is refused
check(N.scannable("mixed.example")[0] is None, "a name with a local and an internet address is never scanned")
# second audit of 10 Dec: unblocking everything is always confirmed; a guest
# sees nothing of the owner's network
check(C.REGISTRY["unblock_all"].risk == "confirm", "unblock everything: always confirmed")
from intelligence.agent import cap_netguard as CN  # noqa: E402
called = []
with mock.patch.object(CN.N, "unblock", lambda t: called.append(t) or (True, "")):
    out = CN.unblock_address({"address": "all"})
check(not out.ok and called == [], "unblock_address never unblocks everything (only unblock_all, confirmed)")
from intelligence.agent import cap_privacy as CP  # noqa: E402
check({"scan_device", "network_devices", "internet_connections", "open_ports", "unblock_all"} <= set(CP.GUARDED_NAMES),
      "guest mode: the owner's devices and connections are closed")
print("%d failed" % len(FAILS) if FAILS else "all passed")
sys.exit(1 if FAILS else 0)
