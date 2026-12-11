#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for Windows programs (usr/lib/zeta/intelligence/winapps.py,
agent/cap_winapps.py, usr/libexec/zeta-wine, zeta-run-windows.desktop):

  - what a file is by its content (PE i386/amd64/arm64, DOS, MSI and the
    platform of its Template, not Windows at all), installers vs programs;
  - the name of a program's space: sanitized, no path tricks, two bare
    «setup.exe» never share one; prefix paths refused when not ours;
  - what each computer needs (amd64 with and without i386 and wine32,
    arm64), the sizes read from apt's simulation and apt-cache show
    (captured samples in data/winapps/), the sentences told;
  - the terminal command that installs Wine: argument lists, constant
    commands, the file passed as an argument;
  - Wine's menu entries turned into ZETA entries (Exec, icon, uninstallers
    and other prefixes left out), sync and portable programs, how an entry
    is started, the Desktop tidied after an installer;
  - the removal plan and the removal (fake Trash), protected paths;
  - the .desktop handler and /etc/xdg/mimeapps.list name the same types;
  - the phrases (Italian and English) and the capabilities with a fake
    system: confirmation texts, what is launched, guest mode.

No Wine, no apt, no GTK, no network: everything is faked.

    python3 tools/tests/test_winapps.py
"""
import json
import os
import struct
import sys
import tempfile
import time

ROOT = os.path.realpath(tempfile.mkdtemp(prefix="zeta-winapps-test-"))
HOME = os.path.join(ROOT, "home", "u")
os.makedirs(HOME)
os.environ["HOME"] = HOME
os.environ["XDG_CONFIG_HOME"] = os.path.join(HOME, ".config")
os.environ["XDG_DATA_HOME"] = os.path.join(HOME, ".local", "share")
os.environ["XDG_CACHE_HOME"] = os.path.join(HOME, ".cache")
for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES"):
    os.environ.pop(name, None)
os.environ["LANG"] = "C"

HERE = os.path.dirname(os.path.abspath(__file__))
CHROOT = os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot")
sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))
os.environ.setdefault("ZETA_I18N_DATA", os.path.join(CHROOT, "usr", "share", "zeta", "i18n-data"))
DATA = os.path.join(HERE, "data", "winapps")

from intelligence import winapps as W  # noqa: E402
from intelligence import repair as R  # noqa: E402
from intelligence.agent import agent, cap_winapps, capabilities as C  # noqa: E402
from intelligence.agent.understanding import understanding  # noqa: E402

passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
    else:
        failed += 1
        print("FAIL", name, detail)


def sample(name):
    with open(os.path.join(DATA, name), encoding="utf-8") as f:
        return f.read()


def write(path, data, mode="w"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, mode) as f:
        f.write(data)
    return path


def pe(machine, pe_offset=0x80):
    head = bytearray(b"MZ" + b"\0" * (pe_offset - 2))
    struct.pack_into("<I", head, 0x3C, pe_offset)
    return bytes(head) + b"PE\0\0" + struct.pack("<H", machine) + b"\0" * 64


FILES = os.path.join(ROOT, "files")
os.makedirs(FILES)

# ------------------------------------------------------------------ what the file is
f32 = write(os.path.join(FILES, "app32.exe"), pe(0x014C), "wb")
f64 = write(os.path.join(FILES, "app64.exe"), pe(0x8664), "wb")
farm = write(os.path.join(FILES, "apparm.exe"), pe(0xAA64), "wb")
ffar = write(os.path.join(FILES, "far.exe"), pe(0x8664, pe_offset=6000) + b"x", "wb")
fdos = write(os.path.join(FILES, "game.exe"), b"MZ" + b"\0" * 200, "wb")
fmsi = write(os.path.join(FILES, "tool.msi"), W.OLE_MAGIC + b"\0" * 900 + b"x64;1033\0" + b"\0" * 50, "wb")
fmsi32 = write(os.path.join(FILES, "old.msi"), W.OLE_MAGIC + b"\0" * 900 + b"Intel;1033,1040\0", "wb")
fmsi0 = write(os.path.join(FILES, "plain.msi"), W.OLE_MAGIC + b"\0" * 900, "wb")
ftxt = write(os.path.join(FILES, "readme.exe"), "not a program\n")
felf = write(os.path.join(FILES, "linux.exe"), b"\x7fELF" + b"\0" * 100, "wb")

check("pe i386", W.inspect(f32) == {"kind": "exe", "machine": "i386"}, W.inspect(f32))
check("pe amd64", W.inspect(f64) == {"kind": "exe", "machine": "amd64"})
check("pe arm64", W.inspect(farm) == {"kind": "exe", "machine": "arm64"})
check("pe header after 4 KB", W.inspect(ffar) == {"kind": "exe", "machine": "amd64"}, W.inspect(ffar))
check("dos program", W.inspect(fdos)["kind"] == "dos")
check("msi x64", W.inspect(fmsi) == {"kind": "msi", "machine": "amd64"})
check("msi intel", W.inspect(fmsi32) == {"kind": "msi", "machine": "i386"})
check("msi without template", W.inspect(fmsi0) == {"kind": "msi", "machine": ""})
check("text named .exe", W.inspect(ftxt)["kind"] == "")
check("elf named .exe", W.inspect(felf)["kind"] == "")
check("missing file", W.inspect(os.path.join(FILES, "nope.exe"))["kind"] == "")

check("installer by name", W.looks_like_installer("/x/Firefox Setup 120.exe"))
check("installer msi", W.looks_like_installer("/x/tool.msi", {"kind": "msi"}))
check("program by name", not W.looks_like_installer("/x/putty.exe"))

# ------------------------------------------------------------------ names and prefixes
names = {
    "Firefox Setup 120.0.exe": "firefox",
    "npp.8.6.4.Installer.x64.exe": "npp",
    "7z2301-x64.exe": "7z2301",
    "../../etc/passwd.exe": "passwd",
    "C:\\Users\\x\\Downloads\\VLC-3.0.20-win64.exe": "vlc",
    "Zoë_Games v2 (Setup).EXE": "zoe-games",
    "putty.exe": "putty",
    "%s.exe" % ("a" * 80): "a" * 48,
}
for raw, want in names.items():
    got = W.program_name(raw)
    check("name %s" % raw, got == want, got)
    check("name valid %s" % raw, W.valid_name(got))
dl = os.path.join(HOME, "Downloads")
cd = os.path.join(ROOT, "media", "GAME_CD")
check("bare setup takes its folder", W.program_name(os.path.join(cd, "setup.exe")) == "game-cd",
      W.program_name(os.path.join(cd, "setup.exe")))
a1, a2 = W.program_name(os.path.join(dl, "setup.exe")), W.program_name(os.path.join(HOME, "setup.exe"))
check("bare setup in Downloads: a code", a1.startswith("program-") and W.valid_name(a1), a1)
check("two bare setups differ", a1 != a2)
check("same file, same name", a1 == W.program_name(os.path.join(dl, "setup.exe")))
for bad in ("", "..", ".", "a/b", "-x", "x-", "A", "a--b", "a b", "../x", "x" * 49, "zeta\nx"):
    check("invalid name %r" % bad, not W.valid_name(bad))
    try:
        W.prefix_path(bad)
        check("prefix refused %r" % bad, False)
    except ValueError:
        check("prefix refused %r" % bad, True)
check("prefix path", W.prefix_path("firefox") == os.path.join(HOME, ".local", "share", "zeta", "wine", "firefox"))
os.makedirs(W.ROOT, exist_ok=True)
os.symlink("/tmp", os.path.join(W.ROOT, "linked"))
try:
    W.prefix_path("linked")
    check("prefix link refused", False)
except ValueError:
    check("prefix link refused", True)
check("entry id", W.entry_id("Notepad++ 8.6") == "notepad-8-6")
check("entry id empty", W.entry_id("+++") == "program")

# ------------------------------------------------------------------ what is needed
AMD = {"arch": "amd64", "foreign": [], "wine": False, "wine32": False}
p = W.plan(W.inspect(f32), AMD)
check("amd64 32-bit, nothing", p["action"] == "install" and p["packages"] == ["wine", "wine64", "wine32:i386"]
      and p["add_i386"] and p["bits"] == "32", p)
p = W.plan(W.inspect(f32), dict(AMD, foreign=["i386"]))
check("amd64 32-bit, i386 accepted", p["action"] == "install" and not p["add_i386"])
p = W.plan(W.inspect(f64), AMD)
check("amd64 64-bit", p["action"] == "install" and p["packages"] == ["wine", "wine64"] and not p["add_i386"], p)
p = W.plan(W.inspect(f32), dict(AMD, wine=True))
check("amd64 wine but no 32-bit part", p["packages"] == ["wine32:i386"] and p["add_i386"], p)
check("amd64 all there", W.plan(W.inspect(f32), dict(AMD, wine=True, wine32=True, foreign=["i386"]))["action"] == "run")
check("amd64 64-bit with wine", W.plan(W.inspect(f64), dict(AMD, wine=True))["action"] == "run")
check("amd64 msi without platform is 32-bit", W.plan(W.inspect(fmsi0), AMD)["bits"] == "32")
check("amd64 arm program", W.plan(W.inspect(farm), AMD) ["reason"] == "arch")
ARM = {"arch": "arm64", "foreign": [], "wine": False, "wine32": False}
p = W.plan(W.inspect(f32), ARM)
check("arm64 x86 program refused", p["action"] == "unsupported" and p["reason"] == "arm", p)
check("arm64 x64 program refused", W.plan(W.inspect(f64), ARM)["reason"] == "arm")
check("arm64 msi refused", W.plan(W.inspect(fmsi0), ARM)["reason"] == "arm")
p = W.plan(W.inspect(farm), ARM)
check("arm64 arm program", p["action"] == "install" and p["packages"] == ["wine"] and p["bits"] == "arm64", p)
check("arm64 arm program with wine", W.plan(W.inspect(farm), dict(ARM, wine=True))["action"] == "run")
check("dos refused", W.plan(W.inspect(fdos), AMD)["reason"] == "dos")
check("not windows", W.plan(W.inspect(ftxt), AMD)["reason"] == "not_windows")
check("i386 system", W.plan(W.inspect(f32), dict(AMD, arch="i386"))["reason"] == "arch")
check("wine plan amd64", W.wine_plan(AMD)["packages"] == ["wine", "wine64", "wine32:i386"])
check("wine plan 64 only", W.wine_plan(AMD, "64")["packages"] == ["wine", "wine64"])
check("wine plan arm64", W.wine_plan(ARM)["packages"] == ["wine"])
for p in (W.plan(W.inspect(f32), ARM), W.plan(W.inspect(fdos), AMD), W.plan(W.inspect(ftxt), AMD),
          W.plan(W.inspect(farm), AMD)):
    t = W.refusal_text(p)
    check("refusal told %s" % p["reason"], len(t) > 20 and "—" not in t, t)
check("arm refusal says ARM", "ARM" in W.refusal_text(W.plan(W.inspect(f32), ARM)))

# ------------------------------------------------------------------ sizes from apt
items = W.parse_simulation(sample("apt-simulate.txt"))
check("simulation parsed", items[:2] == [("libz-mingw-w64", "1.3.1+dfsg-1", "all"),
                                         ("libwine", "10.0~repack-6", "amd64")] and len(items) == 6, items)
check("simulation upgrade line", ("libgnutls30t64", "3.8.9-3", "amd64") in items)
shown = W.parse_show(sample("apt-show.txt"))
check("show parsed", shown[("libwine", "amd64", "10.0~repack-6")] == (111365018, 742841 * 1024))
calls = []


def fake_apt(argv, timeout=60, env=None):
    calls.append(list(argv))
    if argv[:2] == ["apt-get", "-s"]:
        return 0, sample("apt-simulate.txt"), ""
    if argv[:2] == ["apt-cache", "show"]:
        return 0, sample("apt-show.txt"), ""
    return 1, "", "unknown"


s = W.sizes(["wine", "wine64"], run=fake_apt)
want_d = 75104 + 111365018 + 197200 + 272792 + 71270 + 1450000
want_i = (220 + 742841 + 2180 + 739 + 134 + 3200) * 1024
check("sizes summed", s["download"] == want_d and s["installed"] == want_i and s["known"] and s["count"] == 6, s)
check("apt-get argv", calls[0] == ["apt-get", "-s", "-q", "install", "--", "wine", "wine64"], calls[0])
check("apt-cache argv", "libwine:amd64=10.0~repack-6" in calls[1] and "wine=10.0~repack-6" in calls[1], calls[1])
s = W.sizes(["wine"], run=lambda argv, timeout=60, env=None: (0, sample("apt-simulate.txt"), "")
            if argv[0] == "apt-get" else (0, "Package: wine\nVersion: 10.0~repack-6\nArchitecture: all\n"
                                              "Size: 1\nInstalled-Size: 1\n", ""))
check("partial sizes not known", not s["known"])
s = W.sizes(["wine"], run=lambda argv, timeout=60, env=None: (100, "", "E: Unable to locate package"))
check("apt failure not known", not s["known"])
calls.clear()
p = W.plan(W.inspect(f32), AMD)
s = W.plan_sizes(p, run=fake_apt)
check("i386 part not measured", calls[0][5:] == ["wine", "wine64"], calls[0])
check("i386 part at least", s["at_least"] and s["download"] == want_d + W.I386_AT_LEAST[0], s)
t = W.offer_text(p, s)
check("offer: Wine, size, password, 32-bit", "Wine" in t and "at least" in t and "password" in t and "i386" in t, t)
p64 = W.plan(W.inspect(f64), AMD)
t = W.offer_text(p64, W.plan_sizes(p64, run=fake_apt))
check("offer 64: size, no 32-bit", "MB to download" in t and "i386" not in t and "at least" not in t, t)
t = W.offer_text(W.plan(W.inspect(f32), dict(AMD, wine=True)), {"known": False})
check("offer 32-bit part, size unknown", "32-bit part" in t and "update the package list" in t, t)
check("no em dash in offers", "—" not in t)

# ------------------------------------------------------------------ the terminal command
argv = W.install_wine_argv(W.plan(W.inspect(f32), AMD), then_open="/home/u/Downloads/a b; rm -rf ~.exe")
check("install argv list", argv[:2] == ["sh", "-c"] and argv[3] == "_", argv[:4])
check("file is an argument", "/home/u/Downloads/a b; rm -rf ~.exe" in argv[4:] and
      "rm -rf" not in argv[2], argv)
check("i386 in one pkexec", argv[-3:-1] == ["sh", "-c"] and argv[-4] == "pkexec" and
      argv[-1] == "dpkg --add-architecture i386 && apt-get update && apt-get install -y -- wine wine64 wine32:i386",
      argv[-4:])
check("checks wine32", "wine32:i386" in argv[4:12])
argv = W.install_wine_argv(W.plan(W.inspect(f64), AMD))
check("64 plain apt", argv[-6:] == ["pkexec", "apt-get", "install", "-y", "--", "wine"] or
      argv[-7:] == ["pkexec", "apt-get", "install", "-y", "--", "wine", "wine64"], argv[-7:])
argv = W.install_wine_argv(W.plan(W.inspect(farm), ARM))
check("arm64 apt wine", argv[-6:] == ["pkexec", "apt-get", "install", "-y", "--", "wine"], argv[-6:])
check("no command without packages", W.install_wine_argv({"packages": ["evil; rm"]}) == [])
check("title without em dash", all("—" not in a for a in argv))

# ------------------------------------------------------------------ Wine's entries
name = "notepad"
prefix = W.prefix_path(name)
apps = os.path.join(HOME, ".local", "share", "applications")
wine_apps = os.path.join(prefix, W.XDG, "applications", "wine", "Programs")
write(os.path.join(wine_apps, "Notepad++.desktop"), sample("wine-entry.desktop").replace("@PREFIX@", prefix))
write(os.path.join(wine_apps, "Notepad++", "Uninstall.desktop"),
      sample("wine-uninstall.desktop").replace("@PREFIX@", prefix))
write(os.path.join(wine_apps, "Paint.desktop"), sample("wine-other-prefix.desktop"))
for size in ("32x32", "256x256", "48x48"):
    write(os.path.join(prefix, W.XDG, "icons", "hicolor", size, "apps", "FDC3_notepad++.0.png"), b"PNG", "wb")
os.makedirs(os.path.join(prefix, "dosdevices", "c:", "Program Files", "Notepad++"))

k = W.parse_desktop(sample("wine-entry.desktop").replace("@PREFIX@", prefix))
args = W.exec_args(k["Exec"], prefix)
check("exec args", args == ["C:\\ProgramData\\Microsoft\\Windows\\Start Menu\\Programs\\Notepad++.lnk"], args)
check("exec of another prefix", W.exec_args(W.parse_desktop(sample("wine-other-prefix.desktop"))["Exec"], prefix) is None)
check("exec without env", W.exec_args("wine C:\\\\x.exe", prefix) is None)
check("exec not wine", W.exec_args('env WINEPREFIX="%s" sh -c x' % prefix, prefix) is None)
check("exec bad quotes", W.exec_args('env WINEPREFIX="%s wine' % prefix, prefix) is None)
check("unescape", W.desktop_unescape("a\\sb\\\\c") == "a b\\c")

entries = W.wine_entries(prefix)
check("one entry", len(entries) == 1 and entries[0]["name"] == "Notepad++", entries)
e = entries[0]
check("entry icon largest", e["icon"].endswith(os.path.join("256x256", "apps", "FDC3_notepad++.0.png")), e["icon"])
check("entry path inside", e["path"] == os.path.join(prefix, "dosdevices", "c:", "Program Files", "Notepad++"))
check("entry class", e["wm_class"] == "notepad++.exe")
check("entry id", e["id"] == "notepad")

text = W.desktop_entry_text(name, dict(e, name="Bad\nExec=rm -rf ~"))
lines = text.splitlines()
check("entry exec", "Exec=/usr/libexec/zeta-wine run notepad notepad" in lines, text)
check("entry key", "X-ZETA-Wine=notepad" in lines and "X-ZETA-Wine-Entry=notepad" in lines)
check("no line injection", sum(1 for ln in lines if ln.startswith("Exec=")) == 1 and "Name=Bad Exec=rm -rf ~" in lines,
      text)
try:
    W.desktop_entry_text("../x", e)
    check("entry bad name refused", False)
except ValueError:
    check("entry bad name refused", True)
try:
    W.desktop_entry_text(name, dict(e, id="a b"))
    check("entry bad id refused", False)
except ValueError:
    check("entry bad id refused", True)

new = W.sync_entries(name, apps)
mine = W.entry_path(name, "notepad", apps)
check("sync new", new == ["Notepad++"] and os.path.isfile(mine), new)
check("sync meta", W.read_meta(name)["label"] == "Notepad++" and len(W.read_meta(name)["entries"]) == 1)
check("sync again: nothing new", W.sync_entries(name, apps) == [])
check("our entries", W.our_entries(name, apps) == [mine])
write(os.path.join(apps, "zeta-wine-other-x.desktop"), "[Desktop Entry]\nX-ZETA-Wine=other\n")
os.unlink(os.path.join(wine_apps, "Notepad++.desktop"))
W.sync_entries(name, apps)
check("entry gone with Wine's", not os.path.exists(mine))
check("other program's entry kept", os.path.exists(os.path.join(apps, "zeta-wine-other-x.desktop")))
write(os.path.join(wine_apps, "Notepad++.desktop"), sample("wine-entry.desktop").replace("@PREFIX@", prefix))
W.sync_entries(name, apps)

argv, cwd = W.run_argv(name, "notepad", wine="/usr/bin/wine")
check("run argv", argv == ["/usr/bin/wine", args[0]] and cwd == e["path"], (argv, cwd))
for bad in (("notepad", "nope"), ("notepad", "../x"), ("../x", "notepad")):
    try:
        W.run_argv(*bad, wine="/usr/bin/wine")
        check("run refused %s" % (bad,), False)
    except ValueError:
        check("run refused %s" % (bad,), True)
env = W.wine_env(name, base={"PATH": "/usr/bin", "WINEDLLOVERRIDES": "x"})
check("env prefix", env["WINEPREFIX"] == prefix and env["XDG_DATA_HOME"] == os.path.join(prefix, "xdg")
      and "WINEDLLOVERRIDES" not in env and env["PATH"] == "/usr/bin")
check("env creating: no Mono/Gecko download", W.wine_env(name, base={}, creating=True)["WINEDLLOVERRIDES"]
      == "mscoree,mshtml=")
check("installer argv exe", W.installer_argv(f32, {"kind": "exe"}, "/usr/bin/wine") == ["/usr/bin/wine", f32])
check("installer argv msi", W.installer_argv(fmsi, {"kind": "msi"}, "/usr/bin/wine") ==
      ["/usr/bin/wine", "msiexec", "/i", fmsi])

# a program that needs no installing
put = write(os.path.join(dl, "putty.exe"), pe(0x8664), "wb")
pname = W.program_name(put)
os.makedirs(W.prefix_path(pname))
W.write_meta(pname, W.new_meta(pname, put, W.inspect(put)))
check("portable entry", W.sync_entries(pname, apps, portable_file=put) == ["putty"])
argv, cwd = W.run_argv(pname, "putty", wine="/usr/bin/wine")
check("portable run", argv == ["/usr/bin/wine", put] and cwd == dl, (argv, cwd))
check("list programs", [m["name"] for m in W.list_programs()] == ["notepad", "putty"],
      [m["name"] for m in W.list_programs()])
check("find by label", W.find_program("notepad++")["name"] == "notepad")
check("find nothing", W.find_program("photoshop") is None)

# newest .exe for «this .exe»
old = write(os.path.join(dl, "old.exe"), b"MZ", "wb")
os.utime(old, (time.time() - 30 * 86400,) * 2)
os.utime(put, (time.time() - 60,) * 2)
check("latest exe", W.latest_windows_file([dl], since=time.time() - 7 * 86400) == put)
check("latest exe none", W.latest_windows_file([dl], since=time.time() + 10) == "")

# ------------------------------------------------------------------ the Desktop after an installer
desk = os.path.join(HOME, "Desktop")
os.makedirs(desk)
write(os.path.join(desk, "mine.desktop"), "[Desktop Entry]\nExec=firefox\n")
before = set(os.listdir(desk))
write(os.path.join(desk, "Notepad++.desktop"), sample("wine-entry.desktop").replace("@PREFIX@", prefix))
write(os.path.join(desk, "Notepad++.lnk"), b"L\0\0\0", "wb")
check("wine links found", W.wine_desktop_links(prefix, desk) == [os.path.join(desk, "Notepad++.desktop")])
got = W.tidy_desktop(prefix, before, desk)
check("tidy names", got == ["Notepad++"], got)
check("tidy removed wine link", sorted(os.listdir(desk)) == ["mine.desktop"], os.listdir(desk))
check("lnk kept in prefix", os.path.isfile(os.path.join(prefix, "desktop-links", "Notepad++.lnk")))

# ------------------------------------------------------------------ removal
write(os.path.join(desk, "Notepad++.desktop"), sample("wine-entry.desktop").replace("@PREFIX@", prefix))
rp = W.removal_plan(name, desktop=desk, apps_dir=apps)
check("plan prefix", rp["prefix"] == prefix and rp["label"] == "Notepad++" and rp["bytes"] > 0, rp)
check("plan entries", rp["entries"] == [W.entry_path(name, "notepad", apps)])
check("plan links", rp["links"] == [os.path.join(desk, "Notepad++.desktop")])
check("plan not protected", not rp["protected"])
t = W.removal_text(rp)
check("removal text", "Trash" in t and "~/.local/share/zeta/wine/notepad" in t and "Desktop" in t, t)
check("removal text no em dash", "—" not in t)
trashed, stopped = [], []


def fake_trash(path):
    trashed.append(path)
    import shutil
    if os.path.isdir(path) and not os.path.islink(path):
        shutil.rmtree(path)
    else:
        os.unlink(path)
    return True, ""


# a link inside the prefix that leads out: removal must never follow it
outside = write(os.path.join(ROOT, "outside", "keep.txt"), "keep")
os.symlink(os.path.dirname(outside), os.path.join(prefix, "dosdevices", "z:"))
ok, msg = W.remove(name, apps_dir=apps, desktop=desk, trash=fake_trash, stop=lambda n, r=None: stopped.append(n))
check("removed", ok and not os.path.exists(prefix), msg)
check("stopped first", stopped == ["notepad"])
check("entries deleted", not os.path.exists(W.entry_path(name, "notepad", apps)))
check("desktop link trashed", os.path.join(desk, "Notepad++.desktop") in trashed)
check("outside untouched", os.path.isfile(outside))
check("other program kept", os.path.isdir(W.prefix_path(pname)))
ok, msg = W.remove("photoshop", apps_dir=apps, trash=fake_trash, stop=lambda *a: None)
check("remove missing", ok and "isn't installed" in msg, msg)
ok, msg = W.remove("../etc", trash=fake_trash, stop=lambda *a: None)
check("remove bad name", not ok)
plist = write(os.path.join(ROOT, "protected-paths"), W.ROOT + "\n")
R.PROTECTED_LIST = plist
ok, msg = W.remove(pname, apps_dir=apps, trash=fake_trash, stop=lambda *a: None)
check("protected refused", not ok and os.path.isdir(W.prefix_path(pname)), msg)
R.PROTECTED_LIST = "/nonexistent/protected-paths"
ok, msg = W.remove(pname, apps_dir=apps, trash=lambda p: (False, "no Trash"), stop=lambda *a: None)
check("trash failure told", not ok and "no Trash" in msg, msg)

# ------------------------------------------------------------------ an install, with a fake Wine
# fake «wine» and «wineserver»: the installer writes a Start Menu entry and a
# Desktop link the way Wine does, into $XDG_DATA_HOME and the Desktop
BIN = os.path.join(ROOT, "bin")
write(os.path.join(BIN, "wine"), """#!/bin/sh
echo "$WINEPREFIX|$XDG_DATA_HOME|$WINEDLLOVERRIDES|$*" >> "%s/wine-calls"
[ "$1" = wineboot ] && mkdir -p "$WINEPREFIX/drive_c" && exit 0
d="$XDG_DATA_HOME/applications/wine/Programs/Fake App"
mkdir -p "$d"
printf '[Desktop Entry]\\nName=Fake App\\nExec=env WINEPREFIX="%%s" wine C:\\\\\\\\ProgramData\\\\\\\\Fake\\\\ App.lnk\\nType=Application\\nStartupWMClass=fake.exe\\n' "$WINEPREFIX" > "$d/Fake App.desktop"
printf '[Desktop Entry]\\nName=Fake App\\nExec=env WINEPREFIX="%%s" wine C:\\\\\\\\users\\\\\\\\Public\\\\\\\\Desktop\\\\\\\\Fake\\\\ App.lnk\\nType=Application\\n' "$WINEPREFIX" > "%s/Fake App.desktop"
printf 'L' > "%s/Fake App.lnk"
""" % (ROOT, desk, desk))
write(os.path.join(BIN, "wineserver"), "#!/bin/sh\necho \"server $*\" >> \"%s/wine-calls\"\n" % ROOT)
for n in ("wine", "wineserver"):
    os.chmod(os.path.join(BIN, n), 0o755)
os.environ["PATH"] = BIN + os.pathsep + os.environ.get("PATH", "")
real_state = W.state
W.state = lambda run=None: {"arch": "amd64", "foreign": ["i386"], "wine": True, "wine32": True}
inst = write(os.path.join(dl, "FakeApp-Setup-1.2.exe"), pe(0x014C), "wb")
told = []
ok, msg, new = W.install(inst, notify=lambda *a: told.append(a), apps_dir=apps)
calls = open(os.path.join(ROOT, "wine-calls")).read().splitlines()
fp = W.prefix_path("fakeapp")
check("install ok", ok and new == ["Fake App"], (ok, msg, new))
check("prefix created first, no Mono/Gecko offer", calls[0] == "%s|%s|mscoree,mshtml=|wineboot -u" % (fp, os.path.join(fp, "xdg")),
      calls[:1])
check("installer in its prefix", calls[1] == "%s|%s||%s" % (fp, os.path.join(fp, "xdg"), inst), calls[1:2])
check("waited for every process", calls[2] == "server -w", calls[2:3])
check("told the first time", told and "FakeApp-Setup-1.2.exe" in told[0][0])
check("menu entry made", os.path.isfile(W.entry_path("fakeapp", "fake-app", apps)))
check("Wine's Desktop link gone", not os.path.exists(os.path.join(desk, "Fake App.desktop")) and
      not os.path.exists(os.path.join(desk, "Fake App.lnk")), os.listdir(desk))
check("desktop shortcut wanted", W.read_meta("fakeapp").get("desktop") == ["Fake App"])
check("prefix private", oct(os.stat(fp).st_mode & 0o777) == "0o700")
os.unlink(os.path.join(ROOT, "wine-calls"))
ok, msg, new = W.install(inst, notify=lambda *a: told.append(a), apps_dir=apps)
calls = open(os.path.join(ROOT, "wine-calls")).read().splitlines()
check("second run: same prefix, no wineboot", ok and not any("wineboot" in c for c in calls) and new == [], calls)
W.state = lambda run=None: {"arch": "arm64", "foreign": [], "wine": True, "wine32": False}
ok, msg, new = W.install(inst, apps_dir=apps)
check("arm64 install refused", not ok and "ARM" in msg)
W.state = real_state
ok, msg = W.remove("fakeapp", apps_dir=apps, desktop=desk, trash=fake_trash, stop=lambda *a: None)
check("fake app removed", ok and not os.path.exists(fp) and not os.path.exists(W.entry_path("fakeapp", "fake-app", apps)))

# ------------------------------------------------------------------ mime handling
handler = os.path.join(CHROOT, "usr", "share", "applications", W.HANDLER)
k = W.parse_desktop(open(handler, encoding="utf-8").read())
check("handler types", set(t for t in k["MimeType"].split(";") if t) == set(W.MIME_TYPES), k["MimeType"])
check("handler exec", k["Exec"] == "/usr/libexec/zeta-wine open %f")
check("handler hidden", k.get("NoDisplay") == "true")
defaults = {}
for line in open(os.path.join(CHROOT, "etc", "xdg", "mimeapps.list"), encoding="utf-8"):
    line = line.strip()
    if "=" in line and not line.startswith("#"):
        t, _s, v = line.partition("=")
        defaults.setdefault(t, []).append(v)
for t in W.MIME_TYPES:
    check("mimeapps %s" % t, defaults.get(t) == [W.HANDLER], defaults.get(t))
helper = os.path.join(CHROOT, "usr", "libexec", "zeta-wine")
check("helper executable", os.access(helper, os.X_OK))
src = open(helper, encoding="utf-8").read()
check("helper spdx", src.splitlines()[1].startswith("# SPDX-License-Identifier"))

# ------------------------------------------------------------------ phrases
PHRASES = json.load(open(os.path.join(DATA, "phrases.json"), encoding="utf-8"))
for text, cap, want_args in PHRASES["phrases"]:
    got = understanding(text)
    check("phrase %s" % text, got == [(cap, want_args)], got)
for text in PHRASES["not_ours"]:
    got = understanding(text) or []
    check("not ours: %s" % text, not any(n in C.REGISTRY and n in (
        "run_windows_program", "install_wine", "list_windows_programs", "remove_windows_program",
        "windows_help") for n, _a in got), got)
words = json.load(open(os.path.join(CHROOT, "usr", "share", "zeta", "i18n-data", "agent.json")))["words"]
for n in ("run_windows_program", "install_wine", "list_windows_programs", "remove_windows_program",
          "windows_help"):
    check("registered %s" % n, n in C.REGISTRY and n in words)
for cap, text, want in PHRASES["model_words"]:
    check("model words %s" % text, agent._plausible(cap, text) == want)

# ------------------------------------------------------------------ the capabilities, faked
launched = []
cap_winapps.S.launch = lambda argv, **kw: launched.append(list(argv))
real_state, real_sizes = W.state, W.plan_sizes
W.plan_sizes = lambda p, run=None: {"download": 300_000_000, "installed": 900_000_000, "known": True,
                                    "at_least": bool(p.get("add_i386")), "count": 40}
W.state = lambda run=None: dict(AMD)
asked = []


def confirm(r):
    asked.append(r.preview)
    return True


fw = write(os.path.join(dl, "Tool Setup 2.exe"), pe(0x014C), "wb")
out = agent.execute("run_windows_program", {"file": fw}, confirm=confirm)
check("run asks with the offer", asked and "Wine" in asked[-1] and "300 MB" in asked[-1] and "opens again" in asked[-1],
      asked)
check("run launches the terminal", out.ok and launched[-1][:2] == ["sh", "-c"] and fw in launched[-1], launched[-1:])
W.state = lambda run=None: dict(AMD, wine=True, wine32=True, foreign=["i386"])
out = agent.execute("run_windows_program", {"file": fw}, confirm=confirm)
check("run asks where", "~/.local/share/zeta/wine/tool" in asked[-1] and "trust" in asked[-1], asked[-1])
check("run launches the helper", out.ok and launched[-1] == ["/usr/libexec/zeta-wine", "install", fw], launched[-1])
os.utime(fw, (time.time(),) * 2)
real_folder_of = C.folder_of
C.folder_of = lambda place: {"downloads": dl, "desktop": desk}.get(place)
args = {}
check("this .exe = newest", cap_winapps._check_run(args) is None and args["_path"] == fw, args.get("_path"))
C.folder_of = real_folder_of
n = len(launched)
out = agent.execute("run_windows_program", {"file": fw}, confirm=lambda r: False)
check("canceled: nothing launched", not out.ok and len(launched) == n)
W.state = lambda run=None: dict(ARM)
out = agent.execute("run_windows_program", {"file": fw}, confirm=confirm)
check("arm refused before asking", not out.ok and "ARM" in out.message and len(launched) == n, out.message)
out = agent.execute("run_windows_program", {"file": os.path.join(dl, "nope.exe")}, confirm=confirm)
check("missing file", not out.ok and len(launched) == n, out.message)
W.state = lambda run=None: dict(AMD, wine=True, wine32=True)
out = agent.execute("install_wine", {}, confirm=confirm)
check("wine already there", out.ok and "already" in out.message and len(launched) == n)
W.state = lambda run=None: dict(AMD)
out = agent.execute("install_wine", {}, confirm=confirm)
check("install wine asks size", "at least" in asked[-1] and "i386" in asked[-1], asked[-1])
check("install wine launched", out.ok and launched[-1][-1].endswith("wine32:i386"), launched[-1][-1:])
out = agent.execute("list_windows_programs", {})
check("list", out.ok and "putty" in out.message, out.message)
from intelligence import guest  # noqa: E402
real_guest = guest.active
guest.active = lambda: True
out = agent.execute("remove_windows_program", {"program": "putty"}, confirm=confirm)
check("guest refused", not out.ok and os.path.isdir(W.prefix_path(pname)), out.message)
guest.active = real_guest
W.gio_trash = fake_trash
W.stop_wine = lambda n, r=None: None
asked.clear()
out = agent.execute("remove_windows_program", {"program": "photoshop"}, confirm=confirm)
check("remove unknown", not out.ok and "putty" in out.message and not asked, out.message)
out = agent.execute("remove_windows_program", {"program": "putty"}, confirm=confirm)
check("remove asks", asked and "Trash" in asked[-1], asked)
check("removed by voice", out.ok and not os.path.exists(W.prefix_path(pname)), out.message)
out = agent.execute("list_windows_programs", {})
check("list empty", out.ok and "no Windows programs" in out.message, out.message)
out = agent.execute("windows_help", {"topic": "steam"})
check("steam told", out.ok and "steam-installer" in out.message and "contrib" in out.message, out.message)
W.state = lambda run=None: dict(ARM)
out = agent.execute("windows_help", {"topic": "steam"})
check("steam on arm", out.ok and "ARM" in out.message, out.message)
check("steam with contrib", "already on" in W.steam_text(AMD, [("debian.sources",
      "deb http://deb.debian.org/debian trixie main contrib non-free")]))
check("steam without contrib", "off on this computer" in W.steam_text(AMD, [("debian.sources",
      "deb http://deb.debian.org/debian trixie main")]))
W.state, W.plan_sizes = real_state, real_sizes

# an installer whose name is not UTF-8 (an old zip; review minor 11)
odd = os.path.join(ROOT, "dl", os.fsdecode(b"Caf\xe9 Manager Setup.exe"))
meta = W.new_meta("odd-installer", odd, {"kind": "inno"})
try:
    W.write_meta("odd-installer", meta)
    fine = True
except Exception as e:  # noqa: BLE001
    fine = e
check("meta with a non-UTF-8 installer name written", fine is True, fine)
check("meta read back the same", W.read_meta("odd-installer").get("installer") == odd)
check("no temporary file left", not os.path.exists(os.path.join(W.prefix_path("odd-installer"), W.META + ".tmp")))
fe = W.file_entry(odd)
text = W.desktop_entry_text("odd-installer", fe)
check("desktop entry of a non-UTF-8 name is valid UTF-8", text.encode("utf-8") and "Name=Caf\ufffd Manager Setup"
      in text, text)

print("test_winapps: %d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
