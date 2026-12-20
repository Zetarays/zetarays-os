# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS Security — collects the security status of the system.

Reads the real state (firewall, updates, encryption, secure boot...) and
classifies it honestly. It never declares "secure" up front:

  ACTIVE           the protection is active
  CONFIGURED       present and configured
  NOT CONFIGURED   available but not active
  ATTENTION        needs action

No external dependencies: only system commands and files in /proc, /sys.
"""
from __future__ import annotations

import os
import shutil
import json
import sys
from dataclasses import dataclass

# Run as a script too (python3 -I audit.py prints the summary).
sys.path.insert(0, "/usr/lib/zeta")
from i18n import ntr, tr  # noqa: E402
from security import encryption  # noqa: E402

# states: stable keys; the text to display is state_label()
ACTIVE = "active"
CONFIGURED = "configured"
NOT_CONFIGURED = "not-configured"
WARNING = "warning"


def state_label(state: str) -> str:
    return {ACTIVE: tr("ACTIVE"), CONFIGURED: tr("CONFIGURED"),
            NOT_CONFIGURED: tr("NOT CONFIGURED"), WARNING: tr("ATTENTION")}.get(state, state)


@dataclass
class Check:
    key: str
    label: str
    state: str
    detail: str = ""


def _run(cmd: list[str], timeout: float = 6.0) -> str:
    # the output is parsed: always in the C locale, whatever the user's language
    from system import run
    return run(cmd, timeout, c_locale=True).strip()


def _service_active(name: str) -> bool:
    return _run(["systemctl", "is-active", name]) == "active"


def check_firewall() -> Check:
    if _service_active("nftables"):
        # The rules can only be read with privileges: the Monitor helper is
        # used (password-less read access for administrators).
        raw = _run(["sudo", "-n", "/usr/libexec/zeta-monitor-helper", "firewall"], timeout=8)
        try:
            items = json.loads(raw).get("ruleset", {}).get("nftables", [])
        except (ValueError, AttributeError):
            return Check("firewall", tr("Firewall"), ACTIVE, tr("nftables active"))
        rules = sum(1 for i in items if "rule" in i)
        blocks = any(i["chain"].get("hook") == "input" and i["chain"].get("policy") == "drop"
                     for i in items if "chain" in i)
        parts = [tr("nftables active"), ntr("{n} rule", "{n} rules", rules).format(n=rules)]
        if blocks:
            parts.append(tr("unsolicited incoming traffic blocked"))
        return Check("firewall", tr("Firewall"), ACTIVE, " · ".join(parts))
    if shutil.which("nft") or os.path.exists("/usr/sbin/nft"):     # /usr/sbin: not in a user's PATH
        return Check("firewall", tr("Firewall"), NOT_CONFIGURED,
                     tr("nftables installed but not active"))
    return Check("firewall", tr("Firewall"), NOT_CONFIGURED, tr("no active firewall"))


def check_encryption() -> Check:
    """ACTIVE only when the system itself is encrypted: an external drive
    unlocked by hand is counted, but does not make the system disk safe."""
    lay = encryption.layout(encryption.lsblk())
    n = len(lay["volumes"])
    if lay["encrypted"]:
        return Check("encryption", tr("Disk encryption"), ACTIVE,
                     tr("system disk encrypted (LUKS{version})").format(version=lay["version"]))
    if n:
        return Check("encryption", tr("Disk encryption"), CONFIGURED,
                     ntr("system disk not encrypted; {n} other encrypted volume open",
                         "system disk not encrypted; {n} other encrypted volumes open", n).format(n=n))
    return Check("encryption", tr("Disk encryption"), NOT_CONFIGURED,
                 tr("the system disk is not encrypted (it is chosen when installing)"))


def check_secure_boot() -> Check:
    data = _run(["sh", "-c",
                 "od -An -t u1 /sys/firmware/efi/efivars/SecureBoot-* 2>/dev/null | awk '{print $NF}'"])
    if not os.path.exists("/sys/firmware/efi"):
        return Check("secureboot", tr("Secure boot"), NOT_CONFIGURED, tr("not a UEFI system"))
    if data.strip() == "1":
        return Check("secureboot", tr("Secure boot"), ACTIVE, tr("Secure Boot on"))
    return Check("secureboot", tr("Secure boot"), NOT_CONFIGURED, tr("Secure Boot off"))


def check_updates() -> Check:
    out = _run(["sh", "-c",
                "apt-get -s upgrade 2>/dev/null | grep -c '^Inst'"])
    n = int(out) if out.isdigit() else -1
    if n == 0:
        return Check("updates", tr("Updates"), ACTIVE, tr("system up to date"))
    if n > 0:
        return Check("updates", tr("Updates"), WARNING,
                     ntr("{n} update available", "{n} updates available", n).format(n=n))
    return Check("updates", tr("Updates"), NOT_CONFIGURED, tr("status unknown"))


def check_apparmor() -> Check:
    if _run(["sh", "-c", "aa-status --enabled 2>/dev/null; echo $?"]).endswith("0"):
        n = _run(["sh", "-c", "aa-status 2>/dev/null | grep -oE '[0-9]+ profiles' | head -1"]).split()
        detail = (ntr("{n} profile", "{n} profiles", int(n[0])).format(n=int(n[0]))
                  if n and n[0].isdigit() else tr("AppArmor active"))
        return Check("apparmor", tr("App isolation"), ACTIVE, detail)
    return Check("apparmor", tr("App isolation"), NOT_CONFIGURED, tr("AppArmor not active"))


def check_audit() -> Check:
    if _service_active("auditd"):
        return Check("audit", tr("Audit log"), ACTIVE, tr("auditd running"))
    return Check("audit", tr("Audit log"), NOT_CONFIGURED, tr("auditd not active"))


def exposed_ports(ss_out: str) -> set:
    """Services reachable from other computers in «ss -tulnH» output: not on
    loopback, once per protocol and port (IPv4 and IPv6 are one service),
    without UDP sockets on ephemeral ports (queries going out, like mDNS)."""
    try:
        with open("/proc/sys/net/ipv4/ip_local_port_range") as f:
            first = int(f.read().split()[0])
    except (OSError, ValueError, IndexError):
        first = 32768
    seen = set()
    for line in ss_out.splitlines():
        f = line.split()
        if len(f) < 5:
            continue
        proto, local = f[0], f[4]
        host, _, port = local.rpartition(":")
        host = host.strip("[]").split("%")[0]
        if host.startswith("127.") or host == "::1" or not port.isdigit():
            continue
        if proto == "udp" and int(port) >= first:
            continue
        seen.add((proto, int(port)))
    return seen


def check_network() -> Check:
    n = len(exposed_ports(_run(["ss", "-tulnH"])))
    if n == 0:
        return Check("network", tr("Network"), ACTIVE, tr("no services exposed to the outside"))
    return Check("network", tr("Network"), CONFIGURED,
                 ntr("{n} service listening on the network", "{n} services listening on the network",
                     n).format(n=n))


ALL_CHECKS = [check_firewall, check_encryption, check_secure_boot, check_updates,
              check_apparmor, check_audit, check_network]


def collect() -> list[Check]:
    return [fn() for fn in ALL_CHECKS]


def summary() -> str:
    lines = [tr("SECURITY STATUS"), "─" * 40]
    for c in collect():
        lines.append("%-24s %s" % (c.label, state_label(c.state)))
    return "\n".join(lines)


if __name__ == "__main__":
    print(summary())
