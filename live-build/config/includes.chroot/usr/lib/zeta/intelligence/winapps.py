# SPDX-License-Identifier: GPL-3.0-or-later
"""Windows programs (5.0): Wine from Debian, installed only when asked, and
one Wine prefix per program.

What happens with a .exe or .msi (double click, or «install this Windows
program» / «open this .exe»):

  1. inspect() reads the file header: a Windows program (PE: i386, amd64 or
     arm64), a Windows Installer package (.msi: its platform is guessed from
     the "Template" of its summary), an old DOS program, or something else.
  2. plan() says what this computer needs to run it, from facts checked on
     the Debian 13 (trixie) package pages in December 2026:
       - wine 10.0 (Architecture: all) depends on wine64 | wine32;
       - wine64 exists for amd64 and arm64; on amd64 its libwine has only
         x86_64-unix and x86_64-windows: it runs 64-bit programs only;
       - wine32 exists for i386 and armhf only: 32-bit programs (and most
         installers are 32-bit) need wine32:i386, so the system must accept
         i386 packages (dpkg --add-architecture i386);
       - on arm64 libwine has only aarch64-unix and aarch64-windows and no
         x86 emulator: only Windows programs built for ARM64 run;
       - wine-mono and wine-gecko are not in trixie at all.
     The sizes come from apt itself (simulation plus apt-cache show, no
     network, no password); the 32-bit part cannot be measured before i386
     is accepted, so its known minimum is told instead.
  3. With Wine: the program gets its own prefix under
     ~/.local/share/zeta/wine/<name> (a sanitized name), created without
     Wine's offer to download Mono and Gecko from the internet, and the
     installer runs there. The menu entries Wine writes go into the prefix
     too (XDG_DATA_HOME is redirected to <prefix>/xdg), and sync_entries()
     turns them into ZETA menu entries (zeta-wine-<name>-<entry>.desktop in
     ~/.local/share/applications, key X-ZETA-Wine) that start the program
     through /usr/libexec/zeta-wine run. A program that needs no installing
     gets one entry for its own file.
  4. Removal: removal_plan() lists the prefix, its size, the menu entries and
     the Desktop links that start it; remove() stops its Wine processes,
     deletes the generated entries and moves the prefix to the Trash.

Nothing here runs in the background: Wine runs only while a Windows program
does. Language data: i18n-data/winapps.json.
"""
from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import struct
import subprocess
import time
import unicodedata

from i18n import ntr, tr
from i18n_data import load

_W = load("winapps")

HOME = os.path.expanduser("~")
ROOT = os.path.join(HOME, ".local", "share", "zeta", "wine")
USER_APPS = os.path.join(HOME, ".local", "share", "applications")
HELPER = "/usr/libexec/zeta-wine"
ENTRY_PREFIX = "zeta-wine-"
META = "zeta.json"
XDG = "xdg"                     # the prefix's own XDG_DATA_HOME (Wine's menu entries, icons)
LOG = "zeta-install.log"
LOG_LIMIT = 256 * 1024
HEADER_BYTES = 4096
MSI_SCAN_BYTES = 8 * 1024 * 1024

# the types a double click on a Windows program can have (shared-mime-info
# renamed them over the years: every name is listed, the .desktop handler and
# /etc/xdg/mimeapps.list must name all of them)
MIME_TYPES = (
    "application/x-ms-dos-executable",
    "application/x-msdownload",
    "application/x-dosexec",
    "application/vnd.microsoft.portable-executable",
    "application/x-ms-ne-executable",
    "application/x-msi",
    "application/x-ms-installer",
)
HANDLER = "zeta-run-windows.desktop"

# PE "Machine" field -> Debian architecture
MACHINES = {0x014C: "i386", 0x8664: "amd64", 0xAA64: "arm64", 0x01C4: "armhf", 0xA64E: "arm64"}
# MSI summary "Template" platform -> Debian architecture
MSI_PLATFORMS = {b"Intel": "i386", b"x64": "amd64", b"AMD64": "amd64", b"Arm64": "arm64",
                 b"Arm": "armhf", b"Intel64": "ia64"}
_MSI_TEMPLATE = re.compile(rb"(?<![A-Za-z0-9])(Intel64|Intel|x64|AMD64|Arm64|Arm);[0-9][0-9,]{0,40}\x00")
OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"

# Debian packages (trixie)
WINE = "wine"
WINE64 = "wine64"
WINE32_I386 = "wine32:i386"
# the 32-bit part cannot be sized by apt before i386 is accepted: what
# packages.debian.org gives for libwine:i386 and wine32:i386 10.0~repack-6
# (the i386 libraries they need come on top)
I386_AT_LEAST = (101_967_000, 623_970_000)      # (download, installed) bytes

_NAME = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,46}[a-z0-9])?$")
_ENTRY_ID = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,46}[a-z0-9])?$")


# ================================================================ small helpers
def _run(argv, timeout=60, env=None):
    """(code, stdout, stderr), never an exception; argv lists only."""
    try:
        r = subprocess.run(argv, capture_output=True, text=True, timeout=timeout,
                           env=env or dict(os.environ, LC_ALL="C.UTF-8", LANG="C.UTF-8"))
        return r.returncode, r.stdout, r.stderr
    except (OSError, subprocess.SubprocessError) as e:
        return 127, "", str(e)


def _ascii_words(text):
    t = unicodedata.normalize("NFKD", text or "")
    t = "".join(c for c in t if not unicodedata.combining(c)).lower()
    return [w for w in re.split(r"[^a-z0-9]+", t) if w]


def size_text(n):
    from .repair import size_text as st
    return st(n)


# ================================================================ the file
def inspect(path):
    """{"kind": "exe" | "msi" | "dos" | "", "machine": "i386" | "amd64" |
    "arm64" | ... | ""}: what the file is by its content, not its name."""
    out = {"kind": "", "machine": ""}
    try:
        with open(path, "rb") as f:
            head = f.read(HEADER_BYTES)
            if head.startswith(OLE_MAGIC):
                out["kind"] = "msi"
                f.seek(0)
                data = f.read(MSI_SCAN_BYTES)
                m = _MSI_TEMPLATE.search(data)
                if m:
                    out["machine"] = MSI_PLATFORMS.get(m.group(1), "")
                return out
            if not head.startswith(b"MZ") or len(head) < 0x40:
                return out
            (pe,) = struct.unpack_from("<I", head, 0x3C)
            if pe + 6 > len(head):
                f.seek(pe)
                tail = f.read(6)
            else:
                tail = head[pe:pe + 6]
    except (OSError, struct.error):
        return out
    if len(tail) == 6 and tail[:4] == b"PE\x00\x00":
        out["kind"] = "exe"
        out["machine"] = MACHINES.get(struct.unpack("<H", tail[4:6])[0], "")
    else:
        out["kind"] = "dos"
    return out


def looks_like_installer(path, info=None):
    """An MSI, or a file whose name says setup/install: it puts the program
    somewhere and ends; otherwise it is the program itself."""
    if (info or {}).get("kind") == "msi" or str(path).lower().endswith(".msi"):
        return True
    words = set(_ascii_words(os.path.splitext(os.path.basename(path))[0]))
    return bool(words & set(_W["installer_words"]))


def latest_windows_file(folders, since=0.0):
    """The newest .exe or .msi directly inside the given folders (Downloads,
    Desktop), modified after `since`; "" when there is none."""
    best, best_t = "", since
    for d in folders:
        try:
            with os.scandir(d) as it:
                for e in it:
                    if not e.name.lower().endswith((".exe", ".msi")):
                        continue
                    try:
                        if not e.is_file(follow_symlinks=False):
                            continue
                        t = e.stat(follow_symlinks=False).st_mtime
                    except OSError:
                        continue
                    if t > best_t:
                        best, best_t = e.path, t
        except OSError:
            continue
    return best


# ================================================================ names and prefixes
def _name_words(text):
    noise = set(_W["name_noise"])
    words = [w for w in _ascii_words(text)
             if w not in noise and not re.fullmatch(r"v?\d+[a-z]?|\d+(?:bit)?", w)]
    return "-".join(words)[:48].strip("-")


def program_name(filename, home=None):
    """The name of the program's space, from its file name: ASCII letters,
    digits and dashes only, without versions and installer words
    («Firefox Setup 120.0.exe» -> «firefox», «../../etc/x.exe» -> «x»). A
    bare «setup.exe» takes the name of its folder (a CD, an unpacked zip);
    in Downloads, on the Desktop or in the home folder a short code of its
    path instead, so two different «setup.exe» never share a space."""
    path = str(filename or "").replace("\\", "/")
    base = re.sub(r"\.(?:exe|msi)$", "", os.path.basename(path), flags=re.I)
    name = _name_words(base)
    if valid_name(name):
        return name
    home = home or HOME
    parent = os.path.dirname(os.path.abspath(path)) if path else ""
    common = {os.path.normpath(home), os.path.normpath(desktop_dir(home)),
              os.path.normpath(user_dir("DOWNLOAD", home))}
    if parent and os.path.normpath(parent) not in common:
        name = _name_words(os.path.basename(parent))
        if valid_name(name):
            return name
    import hashlib
    return "program-" + hashlib.sha1(os.path.abspath(path).encode("utf-8", "replace")).hexdigest()[:6]


def entry_id(text):
    """An entry's id inside its program: like program_name, versions kept."""
    name = "-".join(_ascii_words(text))[:48].strip("-")
    return name if _ENTRY_ID.fullmatch(name or "") else "program"


def valid_name(name):
    return bool(name) and bool(_NAME.fullmatch(name)) and "--" not in name


def prefix_path(name, root=None):
    """The prefix of a program; ValueError for a name that is not one of ours
    (no "..", no slash, no link leading elsewhere)."""
    root = root or ROOT
    if not valid_name(name):
        raise ValueError("invalid Windows program name: %r" % (name,))
    p = os.path.join(root, name)
    if os.path.islink(p):
        raise ValueError("the prefix is a link: %s" % p)
    real_root = os.path.realpath(root)
    if os.path.dirname(os.path.realpath(p)) != real_root:
        raise ValueError("the prefix is outside %s" % root)
    return p


def read_meta(name, root=None):
    try:
        with open(os.path.join(prefix_path(name, root), META), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def write_meta(name, meta, root=None):
    p = prefix_path(name, root)
    os.makedirs(p, mode=0o700, exist_ok=True)
    tmp = os.path.join(p, META + ".tmp")
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            # ASCII escapes: a file name that is not UTF-8 (an old zip) is
            # kept as it is and read back the same
            json.dump(meta, f, ensure_ascii=True, indent=1)
        os.replace(tmp, os.path.join(p, META))
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def new_meta(name, installer, info):
    return {"version": 1, "name": name, "label": name, "installer": os.path.abspath(installer),
            "kind": info.get("kind", ""), "machine": info.get("machine", ""),
            "created": int(time.time()), "entries": []}


def list_programs(root=None):
    """The Windows programs set up by ZETA: their meta data, by label."""
    root = root or ROOT
    out = []
    try:
        names = sorted(os.listdir(root))
    except OSError:
        return out
    for n in names:
        if not valid_name(n):
            continue
        try:
            prefix_path(n, root)
        except ValueError:
            continue
        m = read_meta(n, root)
        if m:
            m["name"] = n
            out.append(m)
    out.sort(key=lambda m: str(m.get("label") or m["name"]).casefold())
    return out


def find_program(words, root=None):
    """The program whose name, label or entry names match `words`; None."""
    w = "-".join(_ascii_words(words))
    if not w:
        return None
    for m in list_programs(root):
        names = {m["name"], "-".join(_ascii_words(m.get("label", "")))}
        names |= {"-".join(_ascii_words(e.get("name", ""))) for e in m.get("entries", [])}
        names |= {e.get("id", "") for e in m.get("entries", [])}
        if w in names:
            return m
    return None


# ================================================================ this computer
def system_arch(run=_run):
    rc, out, _e = run(["dpkg", "--print-architecture"], timeout=5)
    a = out.strip() if rc == 0 else ""
    if a:
        return a
    import platform
    return {"x86_64": "amd64", "aarch64": "arm64", "i686": "i386"}.get(platform.machine(), platform.machine())


def foreign_archs(run=_run):
    rc, out, _e = run(["dpkg", "--print-foreign-architectures"], timeout=5)
    return out.split() if rc == 0 else []


def installed(package, run=_run):
    rc, out, _e = run(["dpkg-query", "-W", "-f=${Status}", "--", package], timeout=5)
    return rc == 0 and "install ok installed" in out


def wine_command():
    """The Wine launcher (Debian ships /usr/bin/wine-stable, with wine as an
    alternative); "" when Wine is not installed."""
    for n in ("wine", "wine-stable"):
        p = shutil.which(n)
        if p:
            return p
    return ""


def wineserver_command():
    for n in ("wineserver", "wineserver-stable"):
        p = shutil.which(n)
        if p:
            return p
    return ""


def state(run=_run):
    """What this computer has: {"arch", "foreign", "wine", "wine32"}."""
    arch = system_arch(run)
    return {"arch": arch, "foreign": foreign_archs(run), "wine": bool(wine_command()),
            "wine32": arch == "amd64" and installed(WINE32_I386, run)}


# ================================================================ what is needed
def plan(info, st):
    """What running this file needs here.

    {"action": "run" | "install" | "unsupported", "packages": [...],
     "add_i386": bool, "reason": "arm" | "arch" | "dos" | "not_windows" | "",
     "bits": "32" | "64" | "arm64" | ""}"""
    out = {"action": "unsupported", "packages": [], "add_i386": False, "reason": "", "bits": ""}
    kind, machine, arch = info.get("kind"), info.get("machine") or "", st.get("arch")
    if kind == "dos":
        out["reason"] = "dos"
        return out
    if kind not in ("exe", "msi"):
        out["reason"] = "not_windows"
        return out
    if arch == "arm64":
        if machine != "arm64":
            # an MSI without a readable platform is almost always for x86
            out["reason"] = "arm"
            return out
        out["bits"] = "arm64"
        if st.get("wine"):
            out["action"] = "run"
        else:
            out.update(action="install", packages=[WINE])
        return out
    if arch != "amd64":
        out["reason"] = "arch"
        return out
    if machine in ("arm64", "armhf", "ia64"):
        out["reason"] = "arch"
        return out
    if machine == "amd64":
        out["bits"] = "64"
        if st.get("wine"):
            out["action"] = "run"
        else:
            out.update(action="install", packages=[WINE, WINE64])
        return out
    # i386, or an installer whose platform is not written: the 32-bit part
    out["bits"] = "32"
    if st.get("wine") and st.get("wine32"):
        out["action"] = "run"
        return out
    pk = [WINE32_I386] if st.get("wine") else [WINE, WINE64, WINE32_I386]
    out.update(action="install", packages=pk, add_i386="i386" not in (st.get("foreign") or []))
    return out


def wine_plan(st, bits=""):
    """Installing Wine without a file in mind («install wine»): on amd64
    with the 32-bit part (most programs and installers are 32-bit) unless
    only 64-bit was asked; on arm64 Wine for ARM programs."""
    if st.get("arch") == "arm64":
        return plan({"kind": "exe", "machine": "arm64"}, st)
    if st.get("arch") != "amd64":
        return plan({"kind": "exe", "machine": "armhf"}, st)
    return plan({"kind": "exe", "machine": "amd64" if bits == "64" else "i386"}, st)


# ================================================================ sizes, from apt
_INST = re.compile(r"^Inst (\S+) (?:\[[^\]]*\] )?\((\S+) .*?\[([a-z0-9-]+)\]\)", re.M)


def parse_simulation(text):
    """[(name, version, arch)] of the packages apt-get -s would install."""
    out = []
    for name, version, arch in _INST.findall(text or ""):
        name = name.split(":")[0]
        out.append((name, version, arch))
    return out


def parse_show(text):
    """{(name, arch, version): (download bytes, installed bytes)} from
    apt-cache show."""
    out = {}
    for block in re.split(r"\n\s*\n", text or ""):
        f = {}
        for line in block.splitlines():
            if line and not line[0].isspace() and ":" in line:
                k, _s, v = line.partition(":")
                f[k.strip()] = v.strip()
        if "Package" in f and "Version" in f:
            try:
                size = int(f.get("Size", "0"))
                inst = int(f.get("Installed-Size", "0")) * 1024
            except ValueError:
                continue
            out[(f["Package"], f.get("Architecture", ""), f["Version"])] = (size, inst)
    return out


def sizes(packages, run=_run):
    """{"download", "installed", "count", "known"} of installing `packages`
    (with what apt would bring along), measured by apt without a password
    and without the network. known=False when apt could not tell."""
    out = {"download": 0, "installed": 0, "count": 0, "known": False}
    if not packages:
        out["known"] = True
        return out
    rc, sim, _e = run(["apt-get", "-s", "-q", "install", "--"] + list(packages), timeout=120)
    if rc != 0:
        return out
    items = parse_simulation(sim)
    if not items:
        out["known"] = True
        return out
    rc, show, _e = run(["apt-cache", "show", "--no-all-versions", "--"] +
                       ["%s:%s=%s" % (n, a, v) if a != "all" else "%s=%s" % (n, v) for n, v, a in items],
                       timeout=60)
    found = parse_show(show) if rc == 0 else {}
    for n, v, a in items:
        d, i = found.get((n, a, v), (0, 0))
        out["download"] += d
        out["installed"] += i
    out["count"] = len(items)
    out["known"] = all((n, a, v) in found for n, v, a in items)
    return out


def plan_sizes(p, run=_run):
    """The sizes of a plan; with i386 still to accept, the 64-bit part as
    apt measures it plus the known minimum of the 32-bit part."""
    if p.get("action") != "install":
        return {"download": 0, "installed": 0, "count": 0, "known": True, "at_least": False}
    measurable = [x for x in p["packages"] if not (p.get("add_i386") and x.endswith(":i386"))]
    s = sizes(measurable, run)
    s["at_least"] = False
    if p.get("add_i386"):
        s["download"] += I386_AT_LEAST[0]
        s["installed"] += I386_AT_LEAST[1]
        s["at_least"] = True
    return s


# ================================================================ what is said
def refusal_text(p):
    r = p.get("reason")
    if r == "arm":
        return tr("This Windows program is made for Intel and AMD processors. This computer has an ARM "
                  "processor: Wine from the system runs only Windows programs made for ARM, so this one "
                  "won't start here. Look for a version for Linux or for ARM.")
    if r == "dos":
        return tr("This is an old DOS program: Wine doesn't run it. The DOSBox program can (package "
                  "dosbox).")
    if r == "not_windows":
        return tr("This file isn't a Windows program.")
    return tr("This Windows program is made for a kind of processor this computer doesn't have, so it "
              "won't start here.")


def offer_text(p, s):
    """One or two sentences: why Wine is needed, what gets installed, the
    size; the 32-bit part explained when it is needed."""
    if p.get("action") != "install":
        return ""
    if not s.get("known"):
        size = tr("apt couldn't tell the size: update the package list first")
    elif s.get("at_least"):
        size = tr("at least {download} to download, {installed} on disk").format(
            download=size_text(s["download"]), installed=size_text(s["installed"]))
    else:
        size = tr("{download} to download, {installed} on disk").format(
            download=size_text(s["download"]), installed=size_text(s["installed"]))
    if WINE in p["packages"]:
        text = tr("Windows programs need Wine, which isn't installed. I can install it from the system's "
                  "software sources ({size}); it asks for your password.").format(size=size)
    else:
        text = tr("This program needs the 32-bit part of Wine, which isn't installed. I can install it "
                  "from the system's software sources ({size}); it asks for your password.").format(size=size)
    if p.get("add_i386"):
        text += " " + tr("It's a 32-bit program, like most Windows installers: for that, the system will "
                         "also accept 32-bit packages (i386), and updates will download one more package "
                         "list.")
    return text


# ================================================================ installing Wine
def install_wine_argv(p, then_open=""):
    """The command that installs the plan's packages in a terminal, as
    capabilities._apt_in_terminal does (the user sees apt, pkexec asks for
    the password), then tells how it went and, when a file was waiting,
    opens it again. Package names are constants; the file is an argument."""
    pk = [x for x in p.get("packages", []) if x in (WINE, WINE64, WINE32_I386)]
    if not pk:
        return []
    if p.get("add_i386"):
        # one password for the three steps: the command is a constant
        root = ["pkexec", "sh", "-c", "dpkg --add-architecture i386 && apt-get update && "
                "apt-get install -y -- " + " ".join(pk)]
    else:
        root = ["pkexec", "apt-get", "install", "-y", "--"] + pk
    title = tr("ZETA: installing Wine")
    script = r'''
title=$1; press=$2; ok_t=$3; ok_c=$4; no_t=$5; no_c=$6; check=$7; file=$8; shift 8
foot -e sh -c 'printf "\033[1;34m%s\033[0m\n\n" "$1"; shift; "$@"; printf "\n%s" "$0"; read _' "$press" "$title" "$@"
if dpkg-query -W -f='${Status}' "$check" 2>/dev/null | grep -q "install ok installed"; then
    notify-send -a ZETA -i zeta-ai "$ok_t" "$ok_c"
    [ -n "$file" ] && [ -f "$file" ] && exec /usr/libexec/zeta-wine open "$file"
else
    notify-send -a ZETA -i dialog-warning "$no_t" "$no_c"
fi
'''
    check = WINE32_I386 if WINE32_I386 in pk else (WINE64 if WINE64 in pk else WINE)
    if p.get("bits") == "arm64":
        check = WINE64 if WINE64 in pk else WINE
    return ["sh", "-c", script, "_", title, tr("Press Enter to close."),
            tr("Wine is installed"), tr("Windows programs can run now."),
            tr("Wine was not installed"), tr("The installation failed or was canceled."),
            check, then_open or ""] + root


# ================================================================ Wine's menu entries
def desktop_unescape(value):
    """A .desktop string value: \\s \\n \\t \\r \\\\ (the spec's escapes)."""
    out, i = [], 0
    while i < len(value):
        c = value[i]
        if c == "\\" and i + 1 < len(value):
            n = value[i + 1]
            out.append({"s": " ", "n": "\n", "t": "\t", "r": "\r", "\\": "\\"}.get(n, "\\" + n))
            i += 2
            continue
        out.append(c)
        i += 1
    return "".join(out)


def parse_desktop(text):
    """The keys of the [Desktop Entry] group (raw values)."""
    keys, inside = {}, False
    for line in (text or "").splitlines():
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        if s.startswith("["):
            inside = s == "[Desktop Entry]"
            continue
        if inside and "=" in s:
            k, _s, v = s.partition("=")
            keys.setdefault(k.strip(), v.strip())
    return keys


def exec_args(exec_value, prefix):
    """The Windows part of Wine's Exec line («env WINEPREFIX="…" wine
    C:\\…\\Foo.lnk» -> ["C:\\…\\Foo.lnk"]); None when the line does not start
    a program of this prefix."""
    try:
        argv = shlex.split(desktop_unescape(exec_value))
    except ValueError:
        return None
    i, own = 0, False
    if argv and os.path.basename(argv[0]) == "env":
        i = 1
        while i < len(argv) and re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", argv[i]):
            k, _s, v = argv[i].partition("=")
            if k == "WINEPREFIX":
                own = os.path.normpath(v) == os.path.normpath(prefix)
            i += 1
    if not own or i >= len(argv) or not os.path.basename(argv[i]).startswith("wine"):
        return None
    rest = [a for a in argv[i + 1:] if a]
    rest = [re.sub(r"%[fFuUdDnNickvm]", "", a) for a in rest]
    rest = [a for a in rest if a]
    return rest or None


def _skip(name):
    n = " ".join(_ascii_words(name))
    return any(" ".join(_ascii_words(w)) in n for w in _W["skip_entries"])


def find_icon(prefix, icon):
    """Wine's icon for an entry: the largest PNG of that name in the
    prefix's own icon folders; "" when there is none."""
    if not icon:
        return ""
    if os.path.isabs(icon):
        real = os.path.realpath(icon)
        return icon if real.startswith(os.path.realpath(prefix) + os.sep) and os.path.isfile(icon) else ""
    base = os.path.join(prefix, XDG, "icons", "hicolor")
    best, best_size = "", -1
    try:
        folders = os.listdir(base)
    except OSError:
        return ""
    for d in folders:
        m = re.fullmatch(r"(\d+)x\d+", d)
        if not m:
            continue
        for ext in (".png", ".xpm"):
            p = os.path.join(base, d, "apps", icon + ext)
            if os.path.isfile(p) and int(m.group(1)) > best_size:
                best, best_size = p, int(m.group(1))
    return best


def wine_entries(prefix):
    """The program entries Wine wrote into the prefix (Start Menu
    shortcuts), without uninstallers, readmes and web links:
    [{"id", "name", "args", "path", "icon", "wm_class"}]."""
    found, seen = [], set()
    base = os.path.join(prefix, XDG, "applications", "wine")
    for dirpath, dirs, files in os.walk(base):
        dirs.sort()
        for n in sorted(files):
            if not n.endswith(".desktop"):
                continue
            try:
                with open(os.path.join(dirpath, n), encoding="utf-8", errors="replace") as f:
                    k = parse_desktop(f.read(65536))
            except OSError:
                continue
            name = desktop_unescape(k.get("Name", "")).strip()
            if not name or k.get("NoDisplay", "").lower() == "true" or _skip(name):
                continue
            args = exec_args(k.get("Exec", ""), prefix)
            if not args:
                continue
            eid = entry_id(name)
            j = 2
            while eid in seen:
                eid = "%s-%d" % (entry_id(name)[:44], j)
                j += 1
            seen.add(eid)
            path = desktop_unescape(k.get("Path", ""))
            found.append({"id": eid, "name": name, "args": args,
                          "path": path if path.startswith(prefix + os.sep) else "",
                          "icon": find_icon(prefix, desktop_unescape(k.get("Icon", ""))),
                          "wm_class": desktop_unescape(k.get("StartupWMClass", ""))})
    return found


def file_entry(path, label=""):
    """The entry of a program that needs no installing: its own file."""
    stem = os.path.splitext(os.path.basename(path))[0]
    return {"id": entry_id(label or stem), "name": label or stem, "args": [], "file": os.path.abspath(path),
            "path": os.path.dirname(os.path.abspath(path)), "icon": "",
            "wm_class": os.path.basename(path).lower()}


def printable(text: str) -> str:
    """A name read from the disk as UTF-8 text a file can hold: the bytes
    of an old, non-UTF-8 name become «�»."""
    try:
        return text.encode("utf-8", "surrogateescape").decode("utf-8", "replace")
    except UnicodeEncodeError:
        return text.encode("utf-8", "replace").decode("utf-8")


def _desktop_value(text):
    text = re.sub(r"[\x00-\x1f\x7f]", " ", printable(str(text or "")))
    return text.replace("\\", "\\\\").strip()


def entry_path(name, eid, apps_dir=None):
    return os.path.join(apps_dir or USER_APPS, "%s%s-%s.desktop" % (ENTRY_PREFIX, name, eid))


def desktop_entry_text(name, entry):
    """The ZETA menu entry of one Windows program entry. The Exec line holds
    only the two checked names: the helper finds the rest in the prefix."""
    if not valid_name(name) or not _ENTRY_ID.fullmatch(entry.get("id", "")):
        raise ValueError("invalid entry")
    lines = ["[Desktop Entry]", "Type=Application",
             "Name=" + _desktop_value(entry.get("name") or name),
             "Comment=" + _desktop_value(tr("Windows program")),
             "Exec=%s run %s %s" % (HELPER, name, entry["id"]),
             "Icon=" + _desktop_value(entry.get("icon") or "application-x-ms-dos-executable"),
             "Terminal=false", "Categories=Utility;", "Keywords=windows;wine;exe;",
             "StartupNotify=true"]
    if entry.get("wm_class"):
        lines.append("StartupWMClass=" + _desktop_value(entry["wm_class"]))
    lines += ["X-ZETA-Wine=" + name, "X-ZETA-Wine-Entry=" + entry["id"]]
    return "\n".join(lines) + "\n"


def our_entries(name, apps_dir=None):
    """The ZETA menu entries of a program (by their X-ZETA-Wine key)."""
    d = apps_dir or USER_APPS
    out = []
    try:
        files = sorted(os.listdir(d))
    except OSError:
        return out
    for n in files:
        if not (n.startswith(ENTRY_PREFIX) and n.endswith(".desktop")):
            continue
        p = os.path.join(d, n)
        try:
            with open(p, encoding="utf-8", errors="replace") as f:
                k = parse_desktop(f.read(16384))
        except OSError:
            continue
        if k.get("X-ZETA-Wine") == name:
            out.append(p)
    return out


def _label(name, entries):
    """The program's name for people: its only entry, else the entry named
    like the program, else the first one."""
    if len(entries) == 1:
        return entries[0]["name"]
    for e in entries:
        if name in e["id"] or e["id"] in name:
            return e["name"]
    return entries[0]["name"]


def sync_entries(name, apps_dir=None, root=None, portable_file=""):
    """Wine's entries of the prefix -> ZETA menu entries. Kept: the entry of
    a program file that needs no installing. Returns the names of the
    entries that are new."""
    apps_dir = apps_dir or USER_APPS
    p = prefix_path(name, root)
    meta = read_meta(name, root) or new_meta(name, portable_file or "", {})
    old = {e.get("id") for e in meta.get("entries", [])}
    entries = wine_entries(p)
    kept = [e for e in meta.get("entries", []) if e.get("file") and os.path.isfile(e["file"])]
    if portable_file and not entries and not kept:
        kept = [file_entry(portable_file)]
    ids = {e["id"] for e in entries}
    entries += [e for e in kept if e["id"] not in ids]
    if entries and meta.get("label", name) == name:
        meta["label"] = _label(name, entries)
    meta["entries"] = entries
    write_meta(name, meta, root)
    os.makedirs(apps_dir, exist_ok=True)
    wanted = set()
    for e in entries:
        dest = entry_path(name, e["id"], apps_dir)
        wanted.add(dest)
        text = desktop_entry_text(name, e)
        try:
            with open(dest, encoding="utf-8") as f:
                if f.read() == text:
                    continue
        except OSError:
            pass
        tmp = dest + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, dest)
    for q in our_entries(name, apps_dir):
        if q not in wanted:
            try:
                os.unlink(q)
            except OSError:
                pass
    return [e["name"] for e in entries if e["id"] not in old]


# ================================================================ running
def wine_env(name, base=None, creating=False, root=None):
    """The environment of a program of this prefix: its own prefix, its own
    XDG_DATA_HOME (Wine's menu entries and file types stay inside it), no
    Wine debug noise; while the prefix is created, Wine does not offer to
    download Mono and Gecko from the internet."""
    p = prefix_path(name, root)
    env = dict(base if base is not None else os.environ)
    env["WINEPREFIX"] = p
    env["XDG_DATA_HOME"] = os.path.join(p, XDG)
    env["WINEDEBUG"] = "-all"
    if creating:
        env["WINEDLLOVERRIDES"] = "mscoree,mshtml="
    else:
        env.pop("WINEDLLOVERRIDES", None)
    return env


def installer_argv(path, info, wine=None):
    wine = wine or wine_command() or "wine"
    if info.get("kind") == "msi":
        return [wine, "msiexec", "/i", os.path.abspath(path)]
    return [wine, os.path.abspath(path)]


def run_argv(name, eid, root=None, wine=None):
    """(argv, cwd) that start an entry of a program; ValueError when it does
    not exist (any more)."""
    if not _ENTRY_ID.fullmatch(eid or ""):
        raise ValueError("invalid entry")
    p = prefix_path(name, root)
    meta = read_meta(name, root)
    for e in meta.get("entries", []):
        if e.get("id") != eid:
            continue
        wine = wine or wine_command() or "wine"
        if e.get("file"):
            if not os.path.isfile(e["file"]):
                raise ValueError("missing file")
            argv = [wine, e["file"]]
        else:
            args = [str(a) for a in e.get("args") or []]
            if not args:
                raise ValueError("no command")
            argv = [wine] + args
        cwd = e.get("path") or ""
        if not cwd or not os.path.isdir(cwd):
            cwd = os.path.join(p, "drive_c") if os.path.isdir(os.path.join(p, "drive_c")) else p
        return argv, cwd
    raise ValueError("no such entry")


# ================================================================ the Desktop
def user_dir(key, home=None):
    """An xdg user-dirs folder (DESKTOP, DOWNLOAD...), read from
    user-dirs.dirs; the English default when it is not written there."""
    home = home or HOME
    cfg = os.environ.get("XDG_CONFIG_HOME") or os.path.join(home, ".config")
    try:
        with open(os.path.join(cfg, "user-dirs.dirs"), encoding="utf-8") as f:
            for line in f:
                m = re.match(r'^\s*XDG_%s_DIR="(.*)"\s*$' % key, line)
                if m:
                    return m.group(1).replace("$HOME", home)
    except OSError:
        pass
    return os.path.join(home, {"DESKTOP": "Desktop", "DOWNLOAD": "Downloads"}.get(key, key.title()))


def desktop_dir(home=None):
    """The Desktop folder, as the Windows programs see it: Wine links the
    Windows desktop to it."""
    return user_dir("DESKTOP", home)


def wine_desktop_links(prefix, folder=None):
    """.desktop files on the Desktop that start a program of this prefix
    (Wine writes one for every shortcut an installer puts on the Windows
    desktop)."""
    folder = folder or desktop_dir()
    out = []
    try:
        names = sorted(os.listdir(folder))
    except OSError:
        return out
    for n in names:
        if not n.endswith(".desktop"):
            continue
        p = os.path.join(folder, n)
        if os.path.islink(p) or not os.path.isfile(p):
            continue
        try:
            with open(p, encoding="utf-8", errors="replace") as f:
                k = parse_desktop(f.read(65536))
        except OSError:
            continue
        if exec_args(k.get("Exec", ""), prefix):
            out.append(p)
    return out


def tidy_desktop(prefix, before, folder=None):
    """After an installer: Wine's own Desktop links of this prefix and the
    Windows .lnk files new since `before` (names) leave the Desktop (the
    .lnk files are kept inside the prefix). Returns the names of the
    programs that had a Desktop link: ZETA puts its own shortcut there."""
    folder = folder or desktop_dir()
    names = []
    for p in wine_desktop_links(prefix, folder):
        if os.path.basename(p) in before:
            continue
        try:
            with open(p, encoding="utf-8", errors="replace") as f:
                names.append(desktop_unescape(parse_desktop(f.read(65536)).get("Name", "")))
            os.unlink(p)
        except OSError:
            continue
    keep = os.path.join(prefix, "desktop-links")
    try:
        current = os.listdir(folder)
    except OSError:
        current = []
    for n in current:
        if n in before or not n.lower().endswith(".lnk"):
            continue
        src = os.path.join(folder, n)
        if os.path.islink(src) or not os.path.isfile(src):
            continue
        try:
            os.makedirs(keep, exist_ok=True)
            os.replace(src, os.path.join(keep, n))
        except OSError:
            pass
    return [n for n in names if n]


# ================================================================ removal
def removal_plan(name, root=None, apps_dir=None, desktop=None):
    """What removing a Windows program touches: {"name", "label", "prefix",
    "bytes", "entries", "links", "protected"}."""
    from .repair import protected_paths, touches_protected, tree_size
    p = prefix_path(name, root)
    meta = read_meta(name, root)
    size, _n = tree_size(p, limit=2_000_000) if os.path.isdir(p) else (0, 0)
    return {"name": name, "label": meta.get("label") or name, "prefix": p, "bytes": size,
            "entries": our_entries(name, apps_dir),
            "links": wine_desktop_links(p, desktop) if os.path.isdir(p) else [],
            "protected": touches_protected(p, protected_paths())}


def removal_text(rp):
    short = rp["prefix"].replace(HOME, "~", 1)
    text = tr("“{name}” and everything it keeps in {path} ({size}) go to the Trash, with its "
              "settings and saved games inside Wine; its menu entries are removed.").format(
        name=rp["label"], path=short, size=size_text(rp["bytes"]))
    if rp["links"]:
        text += " " + ntr("Its shortcut on the Desktop goes to the Trash too.",
                          "Its {n} shortcuts on the Desktop go to the Trash too.",
                          len(rp["links"])).format(n=len(rp["links"]))
    text += " " + tr("Files you saved in your own folders stay where they are.")
    return text


def gio_trash(path):
    rc, _o, e = _run(["gio", "trash", "--", path], timeout=120)
    return rc == 0 and not os.path.lexists(path), e.strip()


def stop_wine(name, root=None):
    """Ends the Wine processes of this prefix only."""
    server = wineserver_command()
    if not server:
        return
    try:
        subprocess.run([server, "-k"], env=wine_env(name, root=root), timeout=20,
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError, ValueError):
        pass


def remove(name, root=None, apps_dir=None, desktop=None, trash=None, stop=None):
    """Removes a Windows program: its processes end, its menu entries are
    deleted (ZETA wrote them), its Desktop links and its prefix go to the
    Trash. (ok, message); verified: the prefix is no longer there."""
    trash = trash or gio_trash
    stop = stop or stop_wine
    try:
        rp = removal_plan(name, root, apps_dir, desktop)
    except ValueError:
        return False, tr("“{name}” isn't one of the Windows programs set up here.").format(name=name)
    if rp["protected"]:
        return False, tr("{path} is a protected folder: I won't touch it.").format(path=rp["prefix"])
    if not os.path.isdir(rp["prefix"]):
        for q in rp["entries"]:
            try:
                os.unlink(q)
            except OSError:
                pass
        return True, tr("“{name}” isn't installed any more.").format(name=rp["label"])
    stop(name, root)
    for q in rp["entries"]:
        try:
            os.unlink(q)
        except OSError:
            pass
    for q in rp["links"]:
        trash(q)
    ok, err = trash(rp["prefix"])
    if not ok or os.path.lexists(rp["prefix"]):
        return False, tr("I couldn't move {path} to the Trash: {error}").format(
            path=rp["prefix"].replace(HOME, "~", 1), error=err or tr("error"))
    return True, tr("“{name}” has been removed: its folder is in the Trash ({size}).").format(
        name=rp["label"], size=size_text(rp["bytes"]))


# ================================================================ the install run
def _log(prefix, text):
    p = os.path.join(prefix, LOG)
    try:
        if os.path.exists(p) and os.path.getsize(p) > LOG_LIMIT:
            os.replace(p, p + ".1")
        with open(p, "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + text.rstrip() + "\n")
    except OSError:
        pass


def install(path, notify=None, root=None, apps_dir=None):
    """Runs a Windows file in its own prefix and makes the menu entries.
    Blocks until the installer and every process it started have ended.
    Returns (ok, message, names of the new entries)."""
    notify = notify or (lambda *_a: None)
    path = os.path.abspath(path)
    info = inspect(path)
    p = plan(info, state())
    if p["action"] == "unsupported":
        return False, refusal_text(p), []
    if p["action"] != "run":
        return False, tr("Wine isn't ready for this program yet."), []
    wine = wine_command()
    name = program_name(path)
    prefix = prefix_path(name, root)
    fresh = not os.path.isdir(os.path.join(prefix, "drive_c"))
    os.makedirs(os.path.join(prefix, XDG), mode=0o700, exist_ok=True)
    os.chmod(prefix, 0o700)
    meta = read_meta(name, root) or new_meta(name, path, info)
    meta["installer"] = path
    write_meta(name, meta, root)
    if fresh:
        notify(tr("Preparing a space for “{name}”").format(name=os.path.basename(path)),
               tr("The first time it takes up to a minute."))
        rc = _wait([wine, "wineboot", "-u"], wine_env(name, creating=True, root=root), prefix)
        _log(prefix, "wineboot -u: %s" % rc)
    before = set()
    try:
        before = set(os.listdir(desktop_dir()))
    except OSError:
        pass
    rc = _wait(installer_argv(path, info, wine), wine_env(name, root=root), os.path.dirname(path))
    _log(prefix, "%s: %s" % (os.path.basename(path), rc))
    server = wineserver_command()
    if server:
        _wait([server, "-w"], wine_env(name, root=root), prefix)
    portable = "" if looks_like_installer(path, info) else path
    new = sync_entries(name, apps_dir, root, portable_file=portable)
    on_desktop = tidy_desktop(prefix, before)
    meta = read_meta(name, root)
    meta["desktop"] = sorted(set(meta.get("desktop", [])) | set(on_desktop))
    write_meta(name, meta, root)
    if new:
        return True, ntr("“{names}” is in the app menu.", "These are in the app menu: {names}.",
                         len(new)).format(names=", ".join(new)), new
    if meta.get("entries"):
        return True, tr("“{name}” is ready in the app menu.").format(name=meta.get("label") or name), []
    return False, tr("The program ended without adding anything to the menu. If it didn't install, "
                     "you can remove its space: “remove the Windows program {name}”.").format(name=name), []


def _wait(argv, env, cwd):
    try:
        with open(os.devnull, "wb") as null:
            return subprocess.run(argv, env=env, cwd=cwd if os.path.isdir(cwd) else HOME,
                                  stdin=subprocess.DEVNULL, stdout=null, stderr=null).returncode
    except (OSError, subprocess.SubprocessError) as e:
        return str(e)


# ================================================================ steam and games
def steam_text(st, sources=None):
    """How to get Steam (Debian contrib, amd64 only, needs i386): told, not
    done; no software source is turned on by ZETA."""
    if shutil.which("steam"):
        return tr("Steam is already installed: open it from the app menu. For Windows games, turn on "
                  "Steam Play in Steam's Settings › Compatibility.")
    if st.get("arch") != "amd64":
        return tr("Steam exists only for Intel and AMD computers: on this computer (ARM) it can't be "
                  "installed.")
    contrib = any(" contrib" in line or line.endswith("contrib") for _f, line in (sources or []))
    where = tr("It's in the “contrib” section of the software sources, which is already on.") if contrib else \
        tr("It's in the “contrib” section of the software sources, which is off on this computer: "
           "ZETA doesn't turn sources on by itself.")
    return " ".join([
        tr("Steam is the way to play most Windows games: it runs them with Proton."),
        where,
        tr("It needs the 32-bit part of the system. In a terminal: “sudo dpkg --add-architecture i386”, "
           "“sudo apt update”, “sudo apt install steam-installer steam-devices”. Then open Steam and turn "
           "on Steam Play in Settings › Compatibility."),
        # steam-devices is not in the image (5.0, system/game_mode.py): it comes with Steam
        tr("steam-devices lets Steam Input use controllers and create virtual ones: it also lets any "
           "program of yours type as if it were a keyboard. Xbox, PlayStation and Switch controllers "
           "work without it.")])


def programs_help(st):
    """«how do I use Windows programs?»: the answer for this computer."""
    first = tr("Double-click the program's .exe or .msi file, or tell me “install this Windows program”: "
               "each program gets its own space, its menu entries, and can be removed in one go.")
    if st.get("arch") == "arm64":
        return first + " " + tr("On this computer (ARM) only Windows programs made for ARM run.")
    if not st.get("wine"):
        return first + " " + tr("The first time, I install Wine from the system's software sources, "
                                "showing the size first.")
    return first
