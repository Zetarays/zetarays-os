#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for the count of services reachable from other computers, shown by
Security («N services listening on the network», security/audit.py) and by
the Monitor overview («Listening services: N», monitor/collectors.py):
IPv4 and IPv6 sockets of one service count once, loopback never counts,
UDP sockets on ephemeral ports (mDNS and DNS queries going out) are not
services. On 9 Dec a fresh 5.0 with SSH on showed 6 for avahi and sshd.

    python3 tools/tests/test_exposed_services.py
"""
import importlib.util
import os
import sys
import types

HERE = os.path.dirname(os.path.abspath(__file__))
LIB = os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot", "usr", "lib", "zeta")
sys.path.insert(0, LIB)

PASS = FAIL = 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
    else:
        FAIL += 1
        print("FAIL", name, detail)


def load(name, rel):
    spec = importlib.util.spec_from_file_location(name, os.path.join(LIB, rel))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


# the same sockets as «ss -tulnH» prints them (the 9 Dec VM, plus loopback
# services, a media server on all addresses and printing on loopback only)
SS = """udp   UNCONN 0      0            0.0.0.0:5353      0.0.0.0:*
udp   UNCONN 0      0            0.0.0.0:60036     0.0.0.0:*
udp   UNCONN 0      0               [::]:5353         [::]:*
udp   UNCONN 0      0               [::]:59101        [::]:*
udp   UNCONN 0      0      127.0.0.53%lo:53        0.0.0.0:*
tcp   LISTEN 0      128          0.0.0.0:22        0.0.0.0:*
tcp   LISTEN 0      128             [::]:22           [::]:*
tcp   LISTEN 0      128        127.0.0.1:8080      0.0.0.0:*
tcp   LISTEN 0      128            [::1]:631          [::]:*
tcp   LISTEN 0      128                *:8096            *:*"""
WANT = {("tcp", 22), ("tcp", 8096), ("udp", 5353)}

audit = load("audit", os.path.join("security", "audit.py"))
got = audit.exposed_ports(SS)
check("audit: one per service, no loopback, no ephemeral UDP", got == WANT, sorted(got))
check("audit: nothing listening", audit.exposed_ports("") == set())
check("audit: SSH only (IPv4 + IPv6) is one",
      audit.exposed_ports("tcp LISTEN 0 128 0.0.0.0:22 0.0.0.0:*\n"
                          "tcp LISTEN 0 128 [::]:22 [::]:*") == {("tcp", 22)})

# collectors imports the monitor's helpers: only exposed_services is used here
sys.modules.setdefault("gi", types.ModuleType("gi"))
try:
    col = load("collectors", os.path.join("monitor", "collectors.py"))
except Exception as e:  # noqa: BLE001
    col = None
    check("collectors loads", False, repr(e))
if col is not None:
    rows = []
    for line in SS.splitlines():
        f = line.split()
        h, p = col._split_addr(f[4])
        rows.append({"proto": f[0].upper(), "state": f[1], "lhost": h, "lport": p})
    rows.append({"proto": "TCP", "state": "ESTAB", "lhost": "10.0.2.15", "lport": "22"})
    got = col.exposed_services(rows)
    want = {(p.upper(), n) for p, n in WANT}
    check("monitor: same count as Security", got == want, sorted(got))
    check("monitor: no sockets (helper missing)", col.exposed_services(None) == set())

print("%d passed, %d failed" % (PASS, FAIL))
sys.exit(1 if FAIL else 0)
