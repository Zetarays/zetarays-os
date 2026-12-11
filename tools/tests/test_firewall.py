#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for the order of the rules in /etc/nftables.conf (5.0 review, C1).

The hotspot (NetworkManager shared mode) gives its devices addresses in
10.42.0.0/24, which is inside local_nets4. They are guests, not the local
network: they may only get an address (DHCP) and names (DNS) from this
computer and go out to the internet. So:
  - in the input chain the hotspot rules come before every LAN ONLY rule
    and end with a drop for the hotspot interfaces;
  - in the forward chain the local networks are dropped for them before
    the accept that lets them out to the internet.
The computer's own access to the local network (NAS, printers) is not
limited: every hotspot rule matches on the hotspot interface only.

The syntax itself is checked by `nft -c -f` (CI, step "Firewall"); here
the text is parsed, so the test runs anywhere.

    python3 tools/tests/test_firewall.py
"""
import ipaddress
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
CHROOT = os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot")
CONF = open(os.path.join(CHROOT, "etc", "nftables.conf"), encoding="utf-8").read()

passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
        print("OK   " + name)
    else:
        failed += 1
        print("FAIL " + name + (" " + repr(detail) if detail else ""))


def chain(name):
    """The rules of a chain of table inet zeta, in order (no comments, no
    blank lines, no hook line)."""
    m = re.search(r"\n    chain %s \{\n(.*?)\n    \}" % name, CONF, re.S)
    if not m:
        return []
    out = []
    for line in m.group(1).splitlines():
        line = line.strip()
        if not line or line.startswith("#") or line.startswith("type filter hook"):
            continue
        out.append(re.sub(r'\s+comment ".*"$', "", line))
    return out


def first(rules, pred):
    for i, r in enumerate(rules):
        if pred(r):
            return i
    return -1


def set_elements(name):
    m = re.search(r"set %s \{[^}]*?elements = \{([^}]*)\}" % name, CONF)
    return [x.strip() for x in m.group(1).split(",")] if m else []


HOT = "iifname @hotspot_ifaces"

# ================================================================ the premise
nets4 = [ipaddress.ip_network(n) for n in set_elements("local_nets4")]
check("premise: the hotspot's addresses are inside local_nets4",
      any(ipaddress.ip_network("10.42.0.0/24").subnet_of(n) for n in nets4), nets4)

# ================================================================ input
inp = chain("input")
check("input: rules found", len(inp) > 10, inp)
check("input: policy drop", "policy drop;" in CONF[CONF.index("chain input"):CONF.index("chain forward")])
drop = first(inp, lambda r: r == HOT + " drop")
check("input: a drop for the hotspot interfaces", drop >= 0, inp)
dhcp = first(inp, lambda r: r.startswith(HOT) and "udp dport { 53, 67 } accept" in r)
dns = first(inp, lambda r: r.startswith(HOT) and "tcp dport 53 accept" in r)
check("input: DHCP and DNS for the hotspot before its drop", 0 <= dhcp < drop and 0 <= dns < drop, (dhcp, dns, drop))
lan_only = [i for i, r in enumerate(inp) if re.search(r"@local_nets[46]|@lan_access|@phone_lan|dport 5353", r)]
check("input: LAN ONLY rules exist", len(lan_only) >= 8, lan_only)
check("input: the hotspot rules precede every LAN ONLY rule", drop >= 0 and all(i > drop for i in lan_only),
      (drop, lan_only))
remote = [i for i, r in enumerate(inp) if "@remote_access" in r]
check("input: and the REMOTE ENABLED rules", remote and all(i > drop for i in remote), (drop, remote))
# before the hotspot drop only BASE rules, which open no service port
BASE = {
    "ct state established,related accept", "ct state invalid drop", 'iif "lo" accept',
    "ip saddr @watch_block4 ct state new drop", "ip6 saddr @watch_block6 ct state new drop",
    "meta l4proto icmp accept", "meta l4proto ipv6-icmp accept",
    "udp dport 68 accept", "udp dport 546 accept",
}
before = [r for r in inp[:drop] if not r.startswith(HOT)]
check("input: before the hotspot drop only BASE rules", drop >= 0 and set(before) <= BASE, set(before) - BASE)
hot_rules = [r for r in inp if r.startswith(HOT)]
check("input: the hotspot opens only DHCP and DNS", hot_rules == [
    HOT + " udp dport { 53, 67 } accept", HOT + " tcp dport 53 accept", HOT + " drop"], hot_rules)
check("input: nothing open to the hotspot by address", not any("10.42." in r for r in inp))

# ================================================================ forward
fwd = chain("forward")
check("forward: policy drop", "policy drop;" in CONF[CONF.index("chain forward"):CONF.index("chain output")])
acc = first(fwd, lambda r: r == HOT + " accept")
d4 = first(fwd, lambda r: r == HOT + " ip daddr @local_nets4 drop")
d6 = first(fwd, lambda r: r == HOT + " ip6 daddr @local_nets6 drop")
cg = first(fwd, lambda r: r == HOT + " ip daddr 100.64.0.0/10 drop")
check("forward: hotspot devices go out to the internet", acc >= 0, fwd)
check("forward: local IPv4 networks dropped for them first", 0 <= d4 < acc, (d4, acc))
check("forward: local IPv6 networks dropped for them first", 0 <= d6 < acc, (d6, acc))
check("forward: shared-address networks (VPN overlay) dropped for them first", 0 <= cg < acc, (cg, acc))
check("forward: no other accept before those drops", not any(r.endswith("accept") for r in fwd[:max(d4, d6, cg)]),
      fwd)
check("forward: answers only for established connections",
      "oifname @hotspot_ifaces ct state established,related accept" in fwd)
check("forward: nothing else is forwarded", all("@hotspot_ifaces" in r for r in fwd), fwd)
check("forward: the computer's own traffic is not limited (no oifname/daddr rule without the hotspot)",
      not any(re.search(r"daddr @local_nets", r) and not r.startswith(HOT) for r in fwd + inp))

# ================================================================ the rest stays
check("sets: phone_lan and hotspot_ifaces still there", "set phone_lan {" in CONF and "set hotspot_ifaces {" in CONF)
INC = 'include "/etc/nftables.d/*.nft"'
AFTER = CONF[CONF.index(INC) + len(INC):] if INC in CONF else ""
check("the owner's rules are still included, after the table (so after the hotspot drop)",
      INC in CONF and CONF.index(INC) > CONF.index("chain forward"))
check("after the owner's rules: only the port-scan log rules (they never count the ports the owner opened)",
      [l for l in AFTER.splitlines() if l.strip() and not l.lstrip().startswith("#")] ==
      [l for l in AFTER.splitlines() if l.startswith("add rule inet zeta input ") and "zeta-fw scan" in l
       and " accept" not in l and " drop" not in l]
      and len([l for l in AFTER.splitlines() if "zeta-fw scan" in l]) == 4, AFTER)
SCANS = [l for l in AFTER.splitlines() if "zeta-fw scan" in l]
check("the home network and the internet have their own log budget (a device at home never hides a scan)",
      sum("!= @local_nets" in l for l in SCANS) == 2 and sum(" saddr @local_nets" in l for l in SCANS) == 2)
check("SSH is never opened by the configuration itself", not re.search(r"dport 22\b[^\n]*accept", CONF))
check("flush ruleset only at the top", CONF.count("flush ruleset") == 1
      and CONF.index("flush ruleset") < CONF.index("table inet zeta"))

print("test_firewall: %d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
