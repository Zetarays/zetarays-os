# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA as the network administrator, by voice (5.0).

  security_check()            «am I safe?», «check the security»: firewall,
                              SSH, ZETA WATCH, updates, services reachable from
                              outside, what happened in the last 24 hours;
                              one verdict and what to do, in plain words
  network_devices(refresh)    «who is on my network?»: router, this computer
                              and every device seen, with its name when it
                              has one (a fresh sweep of the local network
                              when asked: «scan the network»)
  open_ports()                «which ports are open?»: each listening service
                              and who can reach it (this computer, the local
                              network, the internet, nobody: firewall)
  internet_connections()      «who is connected to the internet?»: the
                              programs with connections open now
  security_events(hours)      «have there been attacks?»: what ZETA WATCH saw
  block_address(address, minutes)   confirm: blocks an address in the
                              firewall (administrator password); never this
                              computer or the router; a local-network
                              device gets a warning in the confirmation
  unblock_address(address)    «unblock 203.0.113.7», «unblock everything»
  scan_device(address)        «scan 192.168.1.20», «which ports does the
                              router have open?»: nmap on ONE device of the
                              local network or this computer, never outside

The automatic defense needs no voice: the firewall logs port scans and
ZETA WATCH blocks the address for a while (usr/libexec/zeta-watch).

Words: i18n-data/netguard.json, read by understand(); understanding.py
consults it right after the devices rule. The model sees the descriptions.
"""
from __future__ import annotations

import re

from i18n import ntr, tr
from i18n_data import load

from system import netguard as N
from .. import guest
from .capabilities import Outcome, capabilities

_W = load("netguard")
_RULES = [(re.compile(_W[key]), name) for key, name in (
    ("unblock", "unblock_address"), ("block", "block_address"), ("scan", "scan_device"),
    ("devices", "network_devices"), ("ports", "open_ports"), ("connections", "internet_connections"),
    ("events", "security_events"), ("check", "security_check"))]
_ADDR = re.compile(r"\b((?:\d{1,3}\.){3}\d{1,3}|[0-9a-f]{0,4}(?::[0-9a-f]{0,4}){2,7})\b")
_MIN = re.compile(_W["minutes"])
MAX_BLOCK_MINUTES = 7 * 24 * 60          # as zeta-watch: a timed block lasts at most a week
_HOURS = re.compile(_W["hours"])


# ================================================================ by voice
def understand(t: str):
    t = " ".join((t or "").replace("’", "'").split()).strip(" .,:;!?")
    if not t:
        return None
    for rx, name in _RULES:
        m = rx.fullmatch(t)
        if not m:
            continue
        args = {}
        a = _ADDR.search(t)
        if name in ("block_address", "unblock_address", "scan_device"):
            if a:
                args["address"] = a.group(1)
            elif name == "unblock_address" and re.search(_W["everything"], t):
                return "unblock_all", {}          # everything at once: always confirmed
            elif name == "scan_device":
                gd = m.groupdict()
                g = gd.get("target") or gd.get("target2") or gd.get("target3")
                args["address"] = "router" if g and re.search(_W["router"], g) else (
                    "this" if g and re.search(_W["this_computer"], g) else (g or "").strip())
            if name == "block_address":
                mm = _MIN.search(t)
                if mm:
                    n = int(mm.group("n"))
                    args["minutes"] = n * 60 if mm.group("unit") and re.match(_W["hour_unit"], mm.group("unit")) else n
                elif re.search(_W["half_hour"], t):
                    args["minutes"] = 30
                elif re.search(_W["one_hour"], t):
                    args["minutes"] = 60
        if name == "network_devices" and re.search(_W["refresh"], t):
            args["refresh"] = True
        if name == "security_events":
            h = _HOURS.search(t)
            if h:
                args["hours"] = int(h.group("n")) * (24 if re.match(_W["day_unit"], h.group("unit")) else 1)
        return name, args
    return None


# ================================================================ helpers
def _reach_text(r):
    return {"this": tr("only this computer"), "lan": tr("the local network"),
            "internet": tr("the internet too"), "blocked": tr("nobody (the firewall refuses it)"),
            "owner": tr("as your own firewall rules say")}[r]


def _device_line(d):
    who = {"router": tr("router"), "this": tr("this computer")}.get(d["kind"], d.get("name") or tr("device"))
    if d["kind"] == "device" and not d.get("name"):
        who = tr("unnamed device")
    line = "%s — %s" % (d["address"], who)
    if d.get("others"):
        line += " (%s)" % ", ".join(d["others"])
    return line


def _event_line(e):
    from security import watch_text
    title, text, _adv = watch_text.describe(e)
    when = (e.get("time") or "")[11:16]
    return "%s %s: %s" % (when, title, text)


# ================================================================ capabilities
@capabilities("security_check", "Checks the security of this computer and the network (firewall, SSH, "
              "updates, exposed services, recent attacks) and says what to do.", {}, risk="read")
def security_check(_args):
    from security import audit as A
    problems, good = [], []
    fw = N.firewall_active()
    (good if fw else problems).append(tr("the firewall is on") if fw else tr("the firewall is OFF"))
    ssh = N.ssh_mode()
    if ssh == "remote":
        problems.append(tr("SSH is open to the internet"))
    else:
        good.append(tr("SSH is off") if ssh == "off" else tr("SSH is reachable from the local network only"))
    watch = N.watch_active()
    (good if watch else problems).append(tr("ZETA WATCH is watching") if watch else tr("ZETA WATCH is not running"))
    try:
        upd = A.check_updates()
        if upd.state == A.WARNING:
            problems.append(upd.detail)
    except Exception:  # noqa: BLE001 - a check that fails is left out, never invented
        pass
    services = N.listening()
    exposed = [s for s in services if s["reach"] == "internet"]
    owned = [s for s in services if s["reach"] == "owner"]
    if owned:
        # never «all good» about ports the owner's own rules may open
        problems.append(tr("Your own firewall rules (/etc/nftables.d) decide who reaches: {list}").format(
            list=", ".join(s["name"] or str(s["port"]) for s in owned[:4])))
    if exposed:
        problems.append(ntr("{n} service reachable from the internet ({list})",
                            "{n} services reachable from the internet ({list})", len(exposed)).format(
            n=len(exposed), list=", ".join(s["name"] or str(s["port"]) for s in exposed[:4])))
    ev = N.events(24, "warning")
    attacks = [e for e in (ev or []) if e.get("code") in ("ssh_failed", "port_scan", "address_blocked",
                                                         "address_blocked_scan")]
    if attacks:
        problems.append(ntr("{n} attempt to get in during the last 24 hours (all refused)",
                            "{n} attempts to get in during the last 24 hours (all refused)",
                            len(attacks)).format(n=len(attacks)))
    if not problems:
        msg = tr("All good: {list}. Nothing suspicious in the last 24 hours.").format(list=", ".join(good))
        return Outcome(True, msg, {"mood": "happy", "form": "shield", "log": "security check: ok"})
    msg = tr("I found something to look at: {problems}.").format(problems="; ".join(problems))
    if good:
        msg += " " + tr("Fine: {list}.").format(list=", ".join(good))
    if not fw:
        msg += " " + tr("Say “turn on the firewall” or open Settings › Firewall & SSH.")
    return Outcome(True, msg, {"mood": "worried", "form": "firewall",
                               "log": "security check: %d to look at" % len(problems)})


@capabilities("network_devices", "Lists the devices on the local network (router, phones, PCs, TVs), "
              "optionally after a fresh sweep.", {"refresh": "true to sweep the network again first"},
              risk="read")
def network_devices(args):
    devs = N.devices(refresh=bool(args.get("refresh")))
    others = [d for d in devs if d["kind"] == "device"]
    if not devs:
        return Outcome(True, tr("I see no local network: this computer is not connected."))
    lines = [_device_line(d) for d in devs]
    head = ntr("On your network I see {n} other device:", "On your network I see {n} other devices:",
               len(others)).format(n=len(others))
    tail = "" if args.get("refresh") else "\n" + tr("Say “scan the network” for a fresh look.")
    return Outcome(True, head + "\n" + "\n".join(lines) + tail, {"form": "network", "log": "network devices"})


@capabilities("open_ports", "Lists the services listening on this computer and who can reach each one "
              "(this computer, the local network, the internet, nobody).", {}, risk="read")
def open_ports(_args):
    svc = N.listening()
    if not svc:
        return Outcome(True, tr("Nothing is listening: no service can be reached on this computer."))
    lines = ["%s %d%s — %s%s" % (s["proto"].upper(), s["port"], " (%s)" % s["name"] if s["name"] else "",
                                 _reach_text(s["reach"]), " · %s" % s["program"] if s["program"] else "")
             for s in svc]
    outside = sum(1 for s in svc if s["reach"] in ("lan", "internet"))
    head = ntr("{n} service can be reached from other computers:", "{n} services can be reached from other computers:",
               outside).format(n=outside) if outside else tr("No service can be reached from other computers.")
    return Outcome(True, head + "\n" + "\n".join(lines), {"form": "firewall", "log": "open ports"})


@capabilities("internet_connections", "Says which programs are connected to the internet or the local "
              "network right now.", {}, risk="read")
def internet_connections(_args):
    groups = N.connections()
    if not groups:
        return Outcome(True, tr("No program is connected to other computers right now."))
    lines = []
    for g in groups[:10]:
        if g["program"] == "?":
            g["program"] = tr("a system service")
        where = []
        if g["internet"]:
            where.append(ntr("{n} to the internet", "{n} to the internet", g["internet"]).format(n=g["internet"]))
        if g["local"]:
            where.append(ntr("{n} on the local network", "{n} on the local network", g["local"]).format(n=g["local"]))
        lines.append("%s: %s" % (g["program"], ", ".join(where)))
    return Outcome(True, tr("Connections open now:") + "\n" + "\n".join(lines),
                   {"form": "network", "log": "internet connections"})


@capabilities("security_events", "Says what ZETA WATCH saw (failed logins, port scans, blocked "
              "addresses) in the last hours.", {"hours": "how many hours back (default 24)"}, risk="read")
def security_events(args):
    hours = max(1, min(24 * 30, int(args.get("hours") or 24)))
    ev = N.events(hours, "notice")
    if ev is None:
        return Outcome(True, tr("I can't read ZETA WATCH's history: only administrators can, in "
                                "Settings › ZETA WATCH."))
    if not ev:
        return Outcome(True, ntr("Nothing suspicious in the last hour.", "Nothing suspicious in the last {n} hours.",
                                 hours).format(n=hours), {"mood": "happy", "form": "shield"})
    lines = [_event_line(e) for e in ev[:8]]
    more = len(ev) - len(lines)
    msg = tr("{period}: {count}.").format(
        period=ntr("In the last hour", "In the last {n} hours", hours).format(n=hours),
        count=ntr("{n} event", "{n} events", len(ev)).format(n=len(ev)))
    msg += "\n" + "\n".join(lines)
    if more > 0:
        msg += "\n" + tr("…and {n} more in Settings › ZETA WATCH.").format(n=more)
    return Outcome(True, msg, {"mood": "worried", "form": "attack", "log": "security events"})


def _check_block(args):
    addr, why = N.check_blockable(args.get("address", ""))
    if why:
        return Outcome(False, {"not_an_address": tr("Tell me the address to block, like 203.0.113.7."),
                               "special": tr("That is a special address: it can't be blocked."),
                               "this_computer": tr("That is this computer: blocking it would cut it off from itself."),
                               "router": tr("That is your router: blocking it would cut you off from the internet.")}[why])
    if guest.active():
        return Outcome(False, guest.refusal())
    if args.get("minutes") not in (None, ""):
        try:
            minutes = int(str(args["minutes"]).split()[0])
        except (ValueError, IndexError):
            minutes = 0
        if not 1 <= minutes <= MAX_BLOCK_MINUTES:
            return Outcome(False, tr("I can block an address from 1 minute to 7 days, or until you unblock it."))
        args["minutes"] = minutes
    args["_ip"] = addr
    return None


def _check_unblock(args):
    if guest.active():
        return Outcome(False, guest.refusal())
    return None


def _block_preview(a):
    ip = a.get("_ip") or a.get("address", "")
    how = ntr("for {n} minute", "for {n} minutes", int(a["minutes"])).format(n=a["minutes"]) \
        if a.get("minutes") else tr("until you unblock it or restart")
    text = tr("Block {address} in the firewall, {how_long}").format(address=ip, how_long=how)
    if N.is_local(ip):
        text += ". " + tr("It is a device of your own network: it will no longer reach this computer.")
    return text


@capabilities("block_address", "Blocks an IP address in the firewall (it can no longer connect to this "
              "computer), for some minutes or until unblocked.",
              {"address": "the IP address", "minutes": "how long (optional)"}, ["address"],
              risk="confirm", check=_check_block, preview=_block_preview)
def block_address(args):
    err = _check_block(args)
    if err:
        return err
    ip = args["_ip"]
    minutes = int(args["minutes"]) if args.get("minutes") else None
    ok, detail = N.block(ip, minutes)
    if not ok:
        if detail == "cancelled":
            return Outcome(False, tr("Nothing blocked: the administrator password was not given."))
        return Outcome(False, tr("I couldn't block it: {error}").format(error=detail or tr("error")))
    # Undo lets it back in (unblock_address needs no confirmation)
    undo = {"capability": "unblock_address", "arguments": {"address": ip},
            "label": tr("Unblock {address}").format(address=ip)}
    return Outcome(True, tr("Done: {address} is blocked. Say “unblock {address}” to let it back in.").format(
        address=ip), {"form": "shield", "log": "blocked %s" % ip, "undo": undo})


@capabilities("unblock_address", "Unblocks one IP address blocked in the firewall.",
              {"address": "the IP address"}, ["address"], check=_check_unblock)
def unblock_address(args):
    target = (args.get("address") or "").strip()
    try:                                  # «all» is unblock_all, always confirmed
        import ipaddress
        target = str(ipaddress.ip_address(target))
    except ValueError:
        return Outcome(False, tr("Tell me the address to unblock, like 203.0.113.7, or say “unblock everything”."))
    ok, detail = N.unblock(target)
    if not ok:
        if detail == "cancelled":
            return Outcome(False, tr("Nothing changed: the administrator password was not given."))
        return Outcome(False, tr("I couldn't unblock it: {error}").format(error=detail or tr("error")))
    return Outcome(True, tr("{address} can connect again.").format(address=target), {"log": "unblocked %s" % target})


@capabilities("unblock_all", "Unblocks every address blocked in the firewall (always confirmed).",
              {}, risk="confirm", check=_check_unblock,
              preview=lambda a: tr("Unblock every blocked address"))
def unblock_all(args):
    ok, detail = N.unblock("all")
    if not ok:
        if detail == "cancelled":
            return Outcome(False, tr("Nothing changed: the administrator password was not given."))
        return Outcome(False, tr("I couldn't unblock it: {error}").format(error=detail or tr("error")))
    return Outcome(True, tr("Every blocked address is free again."), {"log": "unblocked all"})


@capabilities("scan_device", "Checks which ports are open on ONE device of the local network or on this "
              "computer (never on computers outside the local network).",
              {"address": "IP address or name of the device, router, or this"}, ["address"], risk="read")
def scan_device(args):
    target = (args.get("address") or "").strip()
    if target == "router":
        gw = sorted(N.gateways())
        target = next((g for g in gw if "." in g), gw[0] if gw else "")
    elif target == "this":
        target = "127.0.0.1"
    ip, why = N.scannable(target)
    if why == "not_local":
        return Outcome(False, tr("I only check devices of your own network: scanning computers that are not "
                                 "yours can be against the law."))
    if why:
        return Outcome(False, tr("I don't find a device called “{name}” on your network.").format(name=target))
    res = N.scan(ip)
    if res is None:
        return Outcome(False, tr("The scanning tool (nmap) is not installed."))
    if not res["up"]:
        return Outcome(True, tr("{address} does not answer: it is off or it refuses everything.").format(address=ip))
    if not res["ports"]:
        return Outcome(True, tr("{address} has none of the 100 most common ports open.").format(address=ip),
                       {"mood": "happy", "form": "shield"})
    ports = ", ".join("%d%s" % (p["port"], " (%s)" % p["service"] if p["service"] else "") for p in res["ports"])
    return Outcome(True, ntr("{address} has {n} port open: {list}.", "{address} has {n} ports open: {list}.",
                             len(res["ports"])).format(address=ip, n=len(res["ports"]), list=ports),
                   {"form": "radar", "log": "scan %s" % ip})
