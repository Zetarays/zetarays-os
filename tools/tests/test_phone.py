#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for the phone link (5.0): intelligence/phone.py, agent/cap_phone.py,
ui/phone_page.py (its texts, without GTK), /usr/libexec/zeta-phone-firewall
and the phone_lan part of /etc/nftables.conf.

KDE Connect is not needed: phone.run is replaced by a fake that answers
like kdeconnect-cli and busctl (samples in tools/tests/data/phone.json,
written from their source) and records every command. Nothing of the
user's is touched: HOME and XDG_RUNTIME_DIR are temporary folders. What
needs a real phone, the firewall and a desktop is in the task report
(.cache/v50/reports/phone.md).

    python3 tools/tests/test_phone.py
"""
import importlib.machinery
import importlib.util
import json
import os
import re
import shutil
import sys
import tempfile
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..", "..")
CHROOT = os.path.join(ROOT, "live-build", "config", "includes.chroot")
sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))
os.environ.setdefault("ZETA_I18N_DATA", os.path.join(CHROOT, "usr", "share", "zeta", "i18n-data"))
TMP = os.path.realpath(tempfile.mkdtemp(prefix="zeta-phone-test-"))
os.environ["HOME"] = TMP
os.environ["XDG_DATA_HOME"] = os.path.join(TMP, ".local", "share")
RUNTIME = os.path.join(TMP, "run")
os.makedirs(RUNTIME, mode=0o700)
os.environ["XDG_RUNTIME_DIR"] = RUNTIME
os.environ.pop("XDG_CONFIG_HOME", None)
for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES"):
    os.environ.pop(name, None)
os.environ["LANG"] = "C"

from intelligence import guest, phone as P  # noqa: E402
from intelligence.agent import agent, capabilities as C, cap_phone as CP  # noqa: E402
from intelligence.agent.understanding import understanding  # noqa: E402
from ui import phone_page as PG  # noqa: E402

DATA = json.load(open(os.path.join(HERE, "data", "phone.json"), encoding="utf-8"))
HELPER = os.path.join(CHROOT, "usr", "libexec", "zeta-phone-firewall")
loader = importlib.machinery.SourceFileLoader("zeta_phone_firewall", HELPER)
spec = importlib.util.spec_from_loader("zeta_phone_firewall", loader)
FW = importlib.util.module_from_spec(spec)
loader.exec_module(FW)

passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
    else:
        failed += 1
        print("FAIL", name, detail)


# ================================================================ a fake KDE Connect
class Fake:
    """Answers like kdeconnect-cli and busctl; records the commands."""

    def __init__(self, devices=DATA["devices"], notes=DATA["notifications"], props=DATA["properties"],
                 battery=DATA["battery"], fail=()):
        self.calls = []
        self.devices, self.notes, self.props, self.battery, self.fail = devices, notes, props, battery, fail

    def __call__(self, argv, timeout=15):
        self.calls.append(list(argv))
        assert isinstance(argv, list) and all(isinstance(a, str) for a in argv), argv
        if argv[0] in self.fail:
            return 1, "", "error"
        if argv[:2] == [P.CLI, "--list-devices"]:
            return 0, self.devices, DATA["devices_stderr"]
        if argv[0] == P.CLI and "--list-notifications" in argv:
            return 0, self.notes, ""
        if argv[0] == P.CLI:
            return 0, "", ""
        if argv[0] == "busctl" and "GetAll" in argv:
            return 0, (self.battery if argv[-1] == P.BATTERY_IFACE else self.props), ""
        if argv[0] == "busctl":
            return 0, "", ""
        return 127, "", ""


def which(found=True):
    return lambda name: ("/usr/bin/" + name) if found and name == P.CLI else None


def set_config(**kw):
    cfg = P.load_config()
    cfg.update(kw)
    P.save_config(cfg)


def reset():
    shutil.rmtree(os.path.join(TMP, ".config"), ignore_errors=True)
    guest.stop()
    CP._CHOSEN.clear()


# ================================================================ parsers
devs = P.parse_devices(DATA["devices"])
check("devices: four", len(devs) == 4, devs)
check("device 1", (devs[0].name, devs[0].id, devs[0].paired, devs[0].reachable)
      == ("Pixel 8", "7a3f0c91_5b2e_4d0a_9c11_2f6e8b7d4a10", True, True))
check("device 2 paired only", devs[1].name == "Tablet di Marta" and devs[1].paired and not devs[1].reachable)
check("device 3 name with a colon", devs[2].name == "Laptop: Work" and devs[2].reachable and not devs[2].paired)
check("device 4 no status", devs[3].name == "Old phone" and not devs[3].paired and not devs[3].reachable)
check("devices: count line on stderr ignored", P.parse_devices(DATA["devices_stderr"]) == [])
check("devices: empty", P.parse_devices("") == [] and P.parse_devices(None) == [])
check("devices: duplicates once", len(P.parse_devices(DATA["devices"] * 2)) == 4)
check("devices: a bad id is not a device", P.parse_devices("- X: ../etc (paired)\n") == [])

notes = P.parse_notifications(DATA["notifications"])
check("notifications", notes == [("WhatsApp", "Marta"), ("Gmail", "Your order has shipped"),
                                 ("Calendar", "Dentist: 15:30"), ("Signal", "")], notes)
check("notifications: other lines ignored", P.parse_notifications("No devices found\n") == [])

props = P.parse_properties(DATA["properties"])
check("properties", props.get("type") == "phone" and props.get("isPaired") is True
      and props.get("verificationKey") == "8F3A 21C7" and "kdeconnect_share" in props.get("supportedPlugins"))
bat = P.parse_properties(DATA["battery"])
check("battery properties", bat == {"charge": 76, "isCharging": True}, bat)
check("properties: garbage", P.parse_properties("not json") == {} and P.parse_properties("") == {})

size = P.parse_print_uris(DATA["print_uris"])
check("install size", size == {"packages": 3, "download": 1183296 + 3936704 + 1000000, "installed": "31.4 MB"}, size)
check("install size: nothing", P.parse_print_uris("") == {"packages": 0, "download": 0, "installed": ""})
check("size text", (P.size_text(6120000), P.size_text(1_500_000_000), P.size_text(800)) == ("6 MB", "1.5 GB", "1 kB"))
argv = P.install_size_argv()
check("install size: no recommends, no lock, package last", "--no-install-recommends" in argv
      and "--print-uris" in argv and argv[-2:] == ["--", "kdeconnect"] and argv[0] == "apt-get")

# ================================================================ commands
ID = "7a3f0c91_5b2e_4d0a_9c11_2f6e8b7d4a10"
check("ring argv", P.cli_ring(ID) == ["kdeconnect-cli", "--device", ID, "--ring"])
check("share argv absolute", P.cli_share(ID, "-rf.txt") == ["kdeconnect-cli", "--device", ID, "--share",
                                                            os.path.abspath("-rf.txt")])
check("notifications argv", P.cli_notifications(ID)[-1] == "--list-notifications")
check("busctl path", P.busctl_properties(ID)[5] == "/modules/kdeconnect/devices/" + ID)
check("battery path", P.busctl_battery(ID)[5].endswith("/battery") and P.busctl_battery(ID)[-1] == P.BATTERY_IFACE)
check("plugin call", P.busctl_device_call(ID, "setPluginEnabled", "kdeconnect_mousepad", False)[-3:]
      == ["sb", "kdeconnect_mousepad", "false"])
for bad in ("../x", "-x", "", "a/b", "a b", "x" * 81):
    for fn in (P.cli_ring, P.busctl_properties, lambda i: P.busctl_device_call(i, "acceptPairing")):
        try:
            fn(bad)
            check("bad id refused %r" % bad, False)
        except ValueError:
            check("bad id refused", True)
for bad_call in (lambda: P.busctl_device_call(ID, "unpair"),
                 lambda: P.busctl_device_call(ID, "setPluginEnabled", "evil; rm", True)):
    try:
        bad_call()
        check("method/plugin refused", False)
    except ValueError:
        check("method/plugin refused", True)
env = P._env()
check("C locale, no LANGUAGE", env["LC_ALL"] == "C.UTF-8" and "LANGUAGE" not in env)

# ================================================================ settings file
reset()
check("defaults off", P.load_config() == {"enabled": False, "notifications": False, "configured": []})
os.makedirs(os.path.dirname(P.config_path()), exist_ok=True)
open(P.config_path(), "w").write("{broken")
check("broken file: defaults", P.load_config()["enabled"] is False)
open(P.config_path(), "w").write('{"enabled": "yes", "other": 1}')
cfg = P.load_config()
check("only true is on; unknown keys kept", cfg["enabled"] is False and cfg["other"] == 1 and cfg["configured"] == [])
check("saved private", P.save_config(cfg) and (os.stat(P.config_path()).st_mode & 0o777) == 0o600)

# ================================================================ off means off
reset()
fake = Fake()
with mock.patch.object(P, "run", fake), mock.patch.object(shutil, "which", which(True)):
    check("off: no devices", P.devices() == [])
    st = PG.gather()
    check("off: page gathers without KDE Connect", st["enabled"] is False and st["devices"] == [])
    for cap in ("phone_ring", "phone_battery", "phone_notifications", "phone_status", "phone_send_file"):
        out = agent.execute(cap, {}, confirm=lambda r: True)
        check("off: %s refused" % cap, not out.ok and "Settings › Phone" in out.message, out.message)
    check("off: nothing ran", fake.calls == [], fake.calls)
with mock.patch.object(P, "run", fake), mock.patch.object(shutil, "which", which(False)):
    set_config(enabled=True)
    out = agent.execute("phone_ring", {})
    check("not installed: refused", not out.ok and "KDE Connect" in out.message, out.message)
    check("not installed: enabled() false", P.enabled() is False)
    check("not installed: nothing ran", fake.calls == [])

# ================================================================ guest mode
reset()
set_config(enabled=True, notifications=True)
fake = Fake()
guest.start()
asked = []
with mock.patch.object(P, "run", fake), mock.patch.object(shutil, "which", which(True)):
    for cap in ("phone_ring", "phone_battery", "phone_notifications", "phone_status", "phone_send_file"):
        out = agent.execute(cap, {}, confirm=lambda r: asked.append(r) or True)
        check("guest: %s refused" % cap, not out.ok and "guest mode" in out.message, out.message)
check("guest: no confirmation asked, nothing ran", asked == [] and fake.calls == [])
guest.stop()

# ================================================================ with a phone
reset()
set_config(enabled=True)
fake = Fake()
with mock.patch.object(P, "run", fake), mock.patch.object(shutil, "which", which(True)):
    found = P.devices()
    pixel = found[0]
    check("details: kind, plugins, battery", pixel.kind == "phone" and pixel.battery == 76 and pixel.charging is True
          and "kdeconnect_share" in pixel.plugins)
    check("details: not asked for unknown devices",
          not any(c[0] == "busctl" and c[5].endswith("0f0f0f0f0f0f0f0f") for c in fake.calls if len(c) > 5))
    sets = [c for c in fake.calls if "setPluginEnabled" in c]
    off = sorted(c[-2] for c in sets if c[-1] == "false")
    on = sorted(c[-2] for c in sets if c[-1] == "true")
    check("first pairing: extra plugins off", off == ["kdeconnect_clipboard", "kdeconnect_mousepad",
                                                      "kdeconnect_notifications", "kdeconnect_runcommand",
                                                      "kdeconnect_sms"], off)
    check("first pairing: kept plugins untouched", on == [], on)
    check("first pairing remembered", P.load_config()["configured"] == [pixel.id])
    fake.calls.clear()
    P.devices()
    sets = [c for c in fake.calls if "setPluginEnabled" in c]
    check("second time: only the notifications plugin", [c[-2:] for c in sets] == [["kdeconnect_notifications", "false"]], sets)

    out = agent.execute("phone_ring", {})
    check("ring", out.ok and "Pixel 8" in out.message, out.message)
    check("ring argv", fake.calls[-1] == ["kdeconnect-cli", "--device", pixel.id, "--ring"], fake.calls[-1])
    out = agent.execute("phone_battery", {})
    check("battery", out.ok and "76%" in out.message and "charging" in out.message, out.message)
    out = agent.execute("phone_status", {})
    check("status", out.ok and "Pixel 8 is connected" in out.message, out.message)

    out = agent.execute("phone_notifications", {})
    check("notifications off: refused", not out.ok and "Settings › Phone" in out.message, out.message)
    check("notifications off: not read", not any("--list-notifications" in c for c in fake.calls))
    fake.calls.clear()
    check("notifications switch on", P.set_notifications(True))
    check("switch on: plugin on for paired devices",
          ["setPluginEnabled", "sb", "kdeconnect_notifications", "true"] == fake.calls[-1][-4:], fake.calls[-1:])
    out = agent.execute("phone_notifications", {})
    check("notifications read", out.ok and "WhatsApp: Marta" in out.message and "4 notifications" in out.message,
          out.message)
    log = open(agent.LOG, encoding="utf-8").read().splitlines()[-1]
    check("log keeps only how many", "Marta" not in log and "4 phone notifications" in log, log)

    many = "\n".join("- App%d: title %d" % (i, i) for i in range(8))
    check("at most five read", CP.notifications_text(pixel, P.parse_notifications(many)).count("\n") == 6)

# --- not ready
reset()
set_config(enabled=True)
for listing, want in (("", "No phone is paired"),
                      ("- Pixel 8: %s (paired)\n" % ID, "is not connected now"),
                      ("- Pixel 8: %s (reachable)\n" % ID, "No phone is paired")):
    with mock.patch.object(P, "run", Fake(devices=listing)), mock.patch.object(shutil, "which", which(True)):
        out = agent.execute("phone_ring", {})
        check("refused: %s" % want, not out.ok and want in out.message, out.message)
two = "- Pixel 8: %s (paired and reachable)\n- Pixel 7: abcdef0123456789 (paired and reachable)\n" % ID
with mock.patch.object(P, "run", Fake(devices=two)), mock.patch.object(shutil, "which", which(True)):
    out = agent.execute("phone_ring", {})
    check("two phones: asks", not out.ok and "More than one" in out.message and "Pixel 7" in out.message, out.message)
pc = json.loads(DATA["properties"])
pc["data"][0]["type"]["data"] = "desktop"
with mock.patch.object(P, "run", Fake(devices=two, props=json.dumps(pc))), mock.patch.object(shutil, "which", which(True)):
    check("two desktops: asks too", "More than one" in agent.execute("phone_ring", {}).message)
d1, d2 = P.Device("a", "Phone", True, True, kind="phone"), P.Device("b", "Desk", True, True, kind="desktop")
check("a phone and a computer: the phone", P.pick_device([d2, d1])[0] is d1)
check("one computer only: it", P.pick_device([d2])[0] is d2)
with mock.patch.object(P, "run", Fake(fail=(P.CLI,))), mock.patch.object(shutil, "which", which(True)):
    out = agent.execute("phone_battery", {})
    check("kdeconnect-cli fails: no phone", not out.ok, out.message)

# ================================================================ sending a file
reset()
set_config(enabled=True)
docs = os.path.join(TMP, "Documents")
os.makedirs(docs, exist_ok=True)
shopping = os.path.join(docs, "Shopping List.pdf")
open(shopping, "w").write("x")
other = os.path.join(TMP, "other.txt")
open(other, "w").write("y")
check("sendable", P.sendable(shopping) == "")
os.makedirs(os.path.join(TMP, ".ssh"), exist_ok=True)
key = os.path.join(TMP, ".ssh", "id_ed25519")
open(key, "w").write("k")
check("hidden folder refused", "private" in P.sendable(key))
for name in ("vault.kdbx", "id_rsa", "secret.key"):
    p = os.path.join(TMP, name)
    open(p, "w").write("k")
    check("private file refused: " + name, "private" in P.sendable(p))
outside = tempfile.NamedTemporaryFile(delete=False, dir="/tmp" if os.path.isdir("/tmp") else None)
check("outside home refused", "home folder" in P.sendable(outside.name))
os.unlink(outside.name)
check("missing refused", "can't find" in P.sendable(os.path.join(TMP, "nope.pdf")))
listing = os.path.join(TMP, "protected-paths")
open(listing, "w").write("# test\n%s\n" % docs)
check("protected listing", P._protected(shopping, listing) and not P._protected(other, listing))
with mock.patch.object(P, "_protected", lambda path: True):
    check("protected refused", "protected" in P.sendable(shopping))

check("path_of file uri", P.path_of("file://" + shopping.replace(" ", "%20")) == shopping)
check("path_of plain", P.path_of(" '%s' " % shopping) == shopping)
check("path_of tilde", P.path_of("~/other.txt", home=TMP) == other)
check("path_of: text is not a path", P.path_of("hello world") == "" and P.path_of("/no/such/file") == "")
check("path_of: remote uri", P.path_of("file://server/x") == "")
check("uri list", P.uri_list("# comment\r\nfile://%s\r\n" % other) == [other])

none = lambda: ""  # noqa: E731
check("pick: said", P.file_to_send("~/other.txt", primary=none, clipboard_files=lambda: [], recent=[]) == (other, "said"))
check("pick: selection", P.file_to_send("", primary=lambda: shopping, clipboard_files=lambda: [other], recent=[other])
      == (shopping, "selection"))
check("pick: one copied", P.file_to_send("", primary=lambda: "some words", clipboard_files=lambda: [other], recent=[shopping])
      == (other, "copied"))
check("pick: two copied are ambiguous", P.file_to_send("", primary=none, clipboard_files=lambda: [other, shopping],
                                                       recent=[shopping]) == (shopping, "recent"))
check("pick: nothing", P.file_to_send("", primary=none, clipboard_files=lambda: [], recent=[]) == ("", ""))

asked = []
fake = Fake()
with mock.patch.object(P, "run", fake), mock.patch.object(shutil, "which", which(True)), \
        mock.patch.object(P, "file_to_send", lambda explicit="", **k: (shopping, "selection")):
    out = agent.execute("phone_send_file", {}, confirm=lambda r: asked.append(r.preview) or False)
    check("send: asks first, naming file and phone", asked == ["Send “Shopping List.pdf” to Pixel 8"], asked)
    check("send: refused when not confirmed", not out.ok and not any("--share" in c for c in fake.calls))
    out = agent.execute("phone_send_file", {}, confirm=lambda r: True)
    check("send: done", out.ok and "Shopping List.pdf" in out.message, out.message)
    check("send argv", fake.calls[-1] == ["kdeconnect-cli", "--device", ID, "--share", shopping], fake.calls[-1])
    line = open(agent.LOG, encoding="utf-8").read().splitlines()[-1]
    check("send: log line written (arguments are plain JSON)", '"phone_send_file"' in line, line)
with mock.patch.object(P, "run", fake), mock.patch.object(shutil, "which", which(True)), \
        mock.patch.object(P, "file_to_send", lambda explicit="", **k: ("", "")):
    out = agent.execute("phone_send_file", {}, confirm=lambda r: True)
    check("send: which file?", not out.ok and "Which file" in out.message, out.message)
with mock.patch.object(P, "run", fake), mock.patch.object(shutil, "which", which(True)), \
        mock.patch.object(P, "file_to_send", lambda explicit="", **k: (key, "said")):
    out = agent.execute("phone_send_file", {"item": key}, confirm=lambda r: True)
    check("send: private file refused before asking", not out.ok and "private" in out.message, out.message)

# ================================================================ on and off
reset()
opened = []
with mock.patch.object(P, "run", Fake()), mock.patch.object(shutil, "which", which(True)):
    ok, text = P.turn_on(firewall_fn=lambda a: (opened.append(a) or False, "no password"))
    check("on: password refused, stays off", not ok and not P.load_config()["enabled"]
          and not os.path.exists(P.autostart_path()) and text == "no password")
    ok, text = P.turn_on(firewall_fn=lambda a: (opened.append(a) or True, ""))
    check("on", ok and P.load_config()["enabled"] and opened == ["open", "open"])
    entry = open(P.autostart_path(), encoding="utf-8").read()
    check("login entry", "Exec=kdeconnectd\n" in entry and "TryExec=kdeconnectd\n" in entry)
    with mock.patch.object(P, "ports_open", lambda *a: True), mock.patch.object(P, "stop_daemon", lambda: True):
        ok, text = P.turn_off(firewall_fn=lambda a: (opened.append(a) or True, ""))
    check("off", ok and not P.load_config()["enabled"] and not os.path.exists(P.autostart_path())
          and opened[-1] == "close", text)
    with mock.patch.object(P, "ports_open", lambda *a: True), mock.patch.object(P, "stop_daemon", lambda: True):
        ok, text = P.turn_off(firewall_fn=lambda a: (False, "no password"))
    check("off but ports still open: said", not ok and "still open" in text and not P.load_config()["enabled"])
with mock.patch.object(shutil, "which", which(False)):
    check("on: not installed", P.turn_on(firewall_fn=lambda a: (True, ""))[0] is False)

set_config(configured=["abc", "def"])
P.forget_device("abc")
check("unpaired phone forgotten", P.load_config()["configured"] == ["def"])

proc = os.path.join(TMP, "proc")
for pid, comm in (("101", "kdeconnectd"), ("102", "bash"), ("103", "kdeconnectd-x"), ("self", "kdeconnectd")):
    os.makedirs(os.path.join(proc, pid), exist_ok=True)
    open(os.path.join(proc, pid, "comm"), "w").write(comm + "\n")
check("daemon by /proc, exact name", P.daemon_pids(proc) == [101])
check("plugin changes", P.plugin_changes(P.Device("a", "b", True, True, plugins=("kdeconnect_sms", "kdeconnect_share")),
                                         True, True) == [("kdeconnect_sms", False), ("kdeconnect_notifications", True)])

# ================================================================ the firewall
rule = FW.rule_text()
check("rule file adds the range to phone_lan", "add element inet zeta phone_lan { 1714-1764 }\n" in rule)
check("rule file: nothing else", [l for l in rule.splitlines() if not l.startswith("#")]
      == ["add element inet zeta phone_lan { 1714-1764 }"])
check("nft add/delete", FW.nft_add() == ["nft", "add", "element", "inet", "zeta", "phone_lan", "{ 1714-1764 }"]
      and FW.nft_delete()[1] == "delete" and FW.nft_delete()[2:] == FW.nft_add()[2:])
ua, ud = FW.ufw_commands("allow"), FW.ufw_commands("delete")
check("ufw: one rule per network and protocol", len(ua) == 12 and len(ud) == 12)
check("ufw: only local networks", all(c[3] in FW.LOCAL_NETS for c in ua) and all(c[4] in FW.LOCAL_NETS for c in ud))
check("ufw: the range", all("1714:1764" in c for c in ua + ud))
check("live set check", FW.live_open("elements = { 1714-1764 }") and not FW.live_open("elements = { 22 }"))
# a firewall configuration the owner replaced: never leave a rule file behind
real_conf = open(os.path.join(CHROOT, "etc", "nftables.conf"), encoding="utf-8").read()
check("conf_has_set: the shipped configuration has the set", FW.conf_has_set(real_conf))
check("conf_has_set: an owner's configuration without it", not FW.conf_has_set(
    "table inet filter {\n  chain input { type filter hook input priority 0; }\n}\n"))
check("conf_has_set: a set of the same name in a comment does not count",
      not FW.conf_has_set("table inet zeta {\n  # set phone_lan { }\n}\n"))
_saved = (FW.RULE_FILE, FW.CONF, FW._run)
_tmp_fw = tempfile.mkdtemp()
try:
    FW.RULE_FILE = os.path.join(_tmp_fw, "nftables.d", "zeta-phone.nft")
    FW.CONF = os.path.join(_tmp_fw, "nftables.conf")
    with open(FW.CONF, "w") as f:
        f.write("table inet filter {\n}\n")
    FW._run = lambda argv, timeout=30, stdin=None: (0, "")
    r = FW.do_open()
    check("open: refused when the configuration has no set, no rule file left",
          not r["ok"] and "phone_lan" in r["error"] and not os.path.exists(FW.RULE_FILE), r)
    with open(FW.CONF, "w") as f:
        f.write(real_conf)
    calls = []
    def fake(argv, timeout=30, stdin=None):
        calls.append(argv)
        if argv[:1] == ["systemctl"]:
            return 0, ""
        if argv[:3] == ["nft", "list", "table"]:
            return 1, ""            # no table inet zeta at all
        if argv[:3] == ["nft", "list", "set"]:
            return 1, ""            # the set is not loaded yet
        if argv[:2] == ["nft", "-c"]:
            return 1, ""            # the check fails
        return 0, ""
    FW._run = fake
    r = FW.do_open()
    check("open: a failed reload removes the rule file again",
          not r["ok"] and not os.path.exists(FW.RULE_FILE), r)

    # after an upgrade, before the restart: table inet zeta is loaded, from
    # the older configuration without the phone_lan set
    def older_firewall(local_nets=True):
        state = {"set": False, "open": False}
        log = []
        def fake(argv, timeout=30, stdin=None):
            log.append((argv, stdin))
            if argv[:1] == ["systemctl"]:
                return 0, ""
            if argv[:3] == ["nft", "list", "table"]:
                return 0, "table inet zeta {\n}\n"
            if argv[:3] == ["nft", "list", "set"]:
                if argv[-1] == "phone_lan":
                    return (0, "elements = { 1714-1764 }" if state["open"] else "") if state["set"] else (1, "")
                return (0, "") if local_nets else (1, "")
            if argv == ["nft", "-f", "-"]:
                state["set"] = state["open"] = True
                return 0, ""
            return 0, ""
        return fake, log
    fake, log = older_firewall()
    FW._run = fake
    r = FW.do_open()
    argvs = [a for a, _i in log]
    check("open after an upgrade: only its own set and rules added", r["ok"] and r["open"]
          and ["nft", "-f", "-"] in argvs and ["nft", "-c", "-f", "-"] in argvs, r)
    check("open after an upgrade: the whole firewall is never reloaded",
          not any(a[:2] == ["nft", "-f"] and a[2:] != ["-"] for a in argvs)
          and not any(FW.CONF in a for a in argvs), argvs)
    sent = [i for a, i in log if a == ["nft", "-f", "-"]][0]
    check("open after an upgrade: no flush, no delete, only add", "flush" not in sent and "delete" not in sent
          and all(l.startswith("add ") for l in sent.splitlines()), sent)
    check("open after an upgrade: the rules are the configuration's own",
          all(("ip saddr @local_nets4 meta l4proto { tcp, udp } th dport @phone_lan accept" in sent,
               "ip6 saddr @local_nets6 meta l4proto { tcp, udp } th dport @phone_lan accept" in sent,
               "add element inet zeta phone_lan { 1714-1764 }" in sent)), sent)
    for l in sent.splitlines():
        if l.startswith("add rule inet zeta input "):
            body = l[len("add rule inet zeta input "):]
            check("open after an upgrade: same rule as nftables.conf", body in real_conf, body)
    fake, log = older_firewall(local_nets=False)
    FW._run = fake
    r = FW.do_open()
    check("open after an upgrade without local_nets: refused, rule file removed, restart asked",
          not r["ok"] and not os.path.exists(FW.RULE_FILE) and "restart" in r["error"]
          and not any(a[:2] == ["nft", "-f"] for a, _i in log), r)
finally:
    FW.RULE_FILE, FW.CONF, FW._run = _saved
    shutil.rmtree(_tmp_fw, ignore_errors=True)
check("helper paths agree", FW.RULE_FILE == P.FIREWALL_FILE and (FW.FIRST, FW.LAST) == (P.FIRST_PORT, P.LAST_PORT))
with mock.patch("builtins.print") as pr:
    check("helper: usage", FW.main(["--lang=it", "nonsense"]) == 2)
    with mock.patch.object(os, "geteuid", lambda: 1000):
        check("helper: refuses without root", FW.main(["--lang=it", "open"]) == 1
              and "administrator" in pr.call_args[0][0])
check("helper executable", os.access(HELPER, os.X_OK))

conf = open(os.path.join(CHROOT, "etc", "nftables.conf"), encoding="utf-8").read()
m = re.search(r"set phone_lan \{(.*?)\}", conf, re.S)
check("nftables: set phone_lan, interval, empty", m and "type inet_service" in m.group(1)
      and "flags interval" in m.group(1) and "elements" not in m.group(1))
uses = [l.strip() for l in conf.splitlines() if "@phone_lan" in l and not l.strip().startswith("#")]
check("nftables: two rules use it", len(uses) == 2, uses)
check("nftables: only from the local networks", all(l.startswith(("ip saddr @local_nets4 ", "ip6 saddr @local_nets6 "))
                                                     and l.endswith('"') and " accept " in l for l in uses), uses)
check("nftables: no port of the range open otherwise", not re.search(r"dport\s+(?:\{[^}]*)?17(?:1[4-9]|[2-5]\d|6[0-4])\b", conf))
check("nftables: policy still drop", conf.count("policy drop;") == 2)
tail = conf.rstrip().split('include "/etc/nftables.d/*.nft"', 1)[-1]
check("nftables: after the include only the scan log (it must follow the owner's rules)",
      'include "/etc/nftables.d/*.nft"' in conf
      and all(l.startswith("add rule inet zeta input ") and "zeta-fw scan" in l
              for l in tail.splitlines() if l.strip() and not l.strip().startswith("#")))

policy = open(os.path.join(CHROOT, "usr", "share", "polkit-1", "actions", "org.zetarays.phone.policy"), encoding="utf-8").read()
check("polkit: exec path", "/usr/libexec/zeta-phone-firewall</annotate>" in policy and "auth_admin_keep" in policy)

# ================================================================ phrases
for sentence, cap, path in DATA["phrases"]:
    got = understanding(sentence)
    want = [(cap, {"item": path} if path else {})]
    check("phrase: " + sentence, got == want, got)
for sentence in DATA["none"]:
    got = understanding(sentence) or []
    check("not the phone: " + sentence, not any(n.startswith("phone_") for n, _a in got), got)
for sentence in DATA["settings"]:
    got = understanding(sentence)
    check("settings page: " + sentence, got and got[0][0] == "open_settings", got)
for word in DATA["page_words"]:
    check("settings page word: " + word, C.PAGES.get(word) == "phone")
for cap in ("phone_send_file", "phone_ring", "phone_battery", "phone_notifications", "phone_status"):
    check("registered: " + cap, cap in C.REGISTRY)
check("risks", C.REGISTRY["phone_send_file"].risk == "confirm" and C.REGISTRY["phone_battery"].risk == "read"
      and C.REGISTRY["phone_notifications"].risk == "read")

# ================================================================ the page texts
check("intro names the apps", "KDE Connect" in PG.intro_text() and "App Store" in PG.intro_text()
      and "F-Droid" in PG.intro_text())
check("install: checking", "Checking" in PG.install_subtitle(None))
big = PG.install_subtitle({"packages": 120, "download": 180_000_000, "installed": "650 MB"})
check("install: large said", "180 MB" in big and "120 packages" in big and "650 MB on disk" in big and "large" in big, big)
small = PG.install_subtitle({"packages": 3, "download": 6_000_000, "installed": ""})
check("install: small", "6 MB" in small and "large" not in small, small)
check("install: unknown", "not known" in PG.install_subtitle({"error": "x", "packages": 0, "download": 0}))
check("switch texts", "1714-1764" in PG.switch_subtitle(True) and "closed" in PG.switch_subtitle(False))
dv = P.Device("a", "Pixel", requested=True, key="8F3A 21C7", reachable=True)
check("pair request shows the key", "8F3A 21C7" in PG.device_subtitle(dv) and PG.device_actions(dv) == ["accept", "reject"])
dv = P.Device("a", "Pixel", True, True, battery=40, charging=False)
check("paired connected", PG.device_subtitle(dv) == "Paired, connected · battery 40%" and PG.device_actions(dv) == ["ring", "unpair"])
check("paired away", PG.device_actions(P.Device("a", "P", True, False)) == ["unpair"])
check("nearby", PG.device_actions(P.Device("a", "P", False, True)) == ["pair"]
      and PG.device_subtitle(P.Device("a", "P", False, True)) == "Nearby, not paired")
check("firewall matches", PG.firewall_text(True, True)[1] is False and PG.firewall_text(False, False)[1] is False)
check("firewall mismatch", PG.firewall_text(True, False)[1] and PG.firewall_text(False, True)[1])

settings = open(os.path.join(CHROOT, "usr", "local", "bin", "zeta-settings"), encoding="utf-8").read()
check("Settings: page registered", '"phone": ("ui.phone_page", "PhonePage")' in settings
      and '"phone": tr("Phone")' in settings and '"bluetooth", "phone",' in settings)
check("Settings: icon", os.path.isfile(os.path.join(CHROOT, "usr", "share", "icons", "zeta", "scalable", "apps",
                                                    "zeta-phone.svg")))

# ================================================================ no Italian, no shell strings in the code
for rel in ("usr/lib/zeta/intelligence/phone.py", "usr/lib/zeta/intelligence/agent/cap_phone.py",
            "usr/lib/zeta/ui/phone_page.py", "usr/libexec/zeta-phone-firewall"):
    src = open(os.path.join(CHROOT, rel), encoding="utf-8").read()
    check("no shell=True: " + rel, "shell=True" not in src)
    check("no Italian words: " + rel, not re.search(DATA["italian_words"], src))

shutil.rmtree(TMP, ignore_errors=True)
print("test_phone: %d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
