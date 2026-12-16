#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Builds the ZETA RAYS Debian packages (no dpkg needed: plain Python).

    tools/make-zeta-debs.py [--version 3.0] [--out out/debs] [--release-only]

  zeta-rays-release_V_all.deb   the package source of the ZETA RAYS updates:
                                the ZETA RAYS source (active only while
                                https://zetarays.org/apt/ answers) and the
                                public signing key. Installed in the image
                                (hook 9993) and by the 2.5 -> 3.0 upgrade.
  zeta-rays-desktop_V_all.deb   the ZETA RAYS files, the same ones the image
                                gets from includes.chroot (tools/upgrade/zeta_files.py
                                decides which). Published in the repository;
                                the 3.0 image does NOT install it yet (see
                                docs/UPDATES.md).

The version comes from the VERSION file. The public key must exist
(tools/apt/gen-repo-key.py); without it nothing is built.
"""
import argparse
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import tarfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(HERE, "upgrade"))
import zeta_files as zf  # noqa: E402

APT = os.path.join(HERE, "apt")
KEYRING = os.path.join(APT, "zeta-rays-archive-keyring.gpg")
SOURCES = os.path.join(APT, "zeta-rays.sources")
KNOWN_ETC = os.path.join(APT, "known-etc.json")
# the configuration of the last release, as published (read-only reference)
RELEASE_INCLUDES = os.path.join(ROOT, ".cache", "published-5.0-config", "includes.chroot")
INCLUDES = os.path.join(ROOT, "live-build", "config", "includes.chroot")
OLD_INCLUDES = os.path.join(ROOT, ".cache", "src-2.5-release-config", "includes.chroot")
MAINTAINER = "ZETA RAYS OS <info@zetarays.org>"
COPYRIGHT = """Format: https://www.debian.org/doc/packaging-manuals/copyright-format/1.0/
Upstream-Name: ZETA RAYS OS
Source: https://zetarays.org/

Files: *
Copyright: ZETA RAYS OS
License: GPL-3.0-or-later
 On Debian systems, the complete text of the GNU General Public License
 version 3 can be found in /usr/share/common-licenses/GPL-3.
"""


def _ti(name, kind=tarfile.REGTYPE, mode=0o644, size=0, target=""):
    ti = tarfile.TarInfo(name)
    ti.type = kind
    ti.mode = mode
    ti.size = size
    ti.linkname = target
    ti.uid = ti.gid = 0
    ti.uname = ti.gname = "root"
    ti.mtime = int(time.time())
    return ti


def tar_xz(entries):
    """entries: {"./path": ("file", mode, bytes) | ("link", target)} -> .tar.xz
    with every parent directory listed first (dpkg needs them)."""
    dirs = set()
    for name in entries:
        parts = name.split("/")[1:-1]
        for i in range(len(parts)):
            dirs.add("./" + "/".join(parts[:i + 1]) + "/")
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:xz", format=tarfile.GNU_FORMAT) as tar:
        tar.addfile(_ti("./", tarfile.DIRTYPE, 0o755))
        for d in sorted(dirs):
            tar.addfile(_ti(d, tarfile.DIRTYPE, 0o755))
        for name in sorted(entries):
            e = entries[name]
            if e[0] == "link":
                tar.addfile(_ti(name, tarfile.SYMTYPE, 0o777, target=e[1]))
            else:
                tar.addfile(_ti(name, mode=e[1], size=len(e[2])), io.BytesIO(e[2]))
    return buf.getvalue()


def ar(members):
    out = [b"!<arch>\n"]
    now = int(time.time())
    for name, data in members:
        out.append(("%-16s%-12d%-6d%-6d%-8s%-10d`\n" % (name, now, 0, 0, "100644", len(data))).encode())
        out.append(data + (b"\n" if len(data) % 2 else b""))
    return b"".join(out)


def build(out_dir, package, version, description, files, conffiles=(), scripts=None, depends=""):
    """files: {"/abs/path": ("file", mode, bytes) | ("link", target)}"""
    entries = {"." + p: e for p, e in files.items()}
    doc = "./usr/share/doc/%s/copyright" % package
    entries.setdefault(doc, ("file", 0o644, COPYRIGHT.encode()))
    size_kb = sum(len(e[2]) for e in entries.values() if e[0] == "file") // 1024 + 1
    control = ["Package: " + package, "Version: " + version, "Architecture: all",
               "Maintainer: " + MAINTAINER, "Installed-Size: %d" % size_kb,
               "Section: admin", "Priority: optional", "Homepage: https://zetarays.org/"]
    if depends:
        control.append("Depends: " + depends)
    summary, long = description
    control.append("Description: " + summary)
    control += [" " + (l if l else ".") for l in long.strip().split("\n")]
    md5 = "".join("%s  %s\n" % (hashlib.md5(e[2]).hexdigest(), n[2:])
                  for n, e in sorted(entries.items()) if e[0] == "file")
    cfiles = {"./control": ("file", 0o644, ("\n".join(control) + "\n").encode()),
              "./md5sums": ("file", 0o644, md5.encode())}
    if conffiles:
        cfiles["./conffiles"] = ("file", 0o644, "".join(c + "\n" for c in sorted(conffiles)).encode())
    for name, text in (scripts or {}).items():
        cfiles["./" + name] = ("file", 0o755, text.encode())
    deb = ar([("debian-binary", b"2.0\n"), ("control.tar.xz", tar_xz(cfiles)), ("data.tar.xz", tar_xz(entries))])
    path = os.path.join(out_dir, "%s_%s_all.deb" % (package, version))
    with open(path, "wb") as f:
        f.write(deb)
    print("%s (%d files, %.1f KB)" % (path, len(entries), len(deb) / 1024.0))
    return path


def release_package(out_dir, version, desktop_dep=False):
    sources = open(SOURCES, "rb").read()
    keyring = open(KEYRING, "rb").read()
    check = open(os.path.join(APT, "zeta-rays-source-check"), "rb").read()
    files = {
        # The source itself is NOT shipped in /etc/apt/sources.list.d: the
        # check script copies this pristine file there only while the
        # repository answers (a missing repository would make every
        # "apt update" fail), and removes it otherwise.
        "/usr/share/zeta-rays-release/zeta-rays.sources": ("file", 0o644, sources),
        "/usr/share/zeta-rays-release/check-source": ("file", 0o755, check),
        "/etc/apt/apt.conf.d/50zeta-rays-source": ("file", 0o644, RELEASE_APT_CONF.encode()),
        "/usr/share/keyrings/zeta-rays-archive-keyring.gpg": ("file", 0o644, keyring),
    }
    return build(out_dir, "zeta-rays-release", version,
                 ("ZETA RAYS OS updates: package source and signing key",
                  "The package source of the ZETA RAYS components (https://zetarays.org/apt/)\n"
                  "and the public key their updates are signed with. Software Update\n"
                  "shows ZETA RAYS updates next to the Debian ones."),
                 files, conffiles=["/etc/apt/apt.conf.d/50zeta-rays-source"],
                 scripts={"postinst": RELEASE_POSTINST, "postrm": RELEASE_POSTRM},
                 # From 5.1 on: Software Update shows updates only for
                 # installed packages, and the images install only this one.
                 # Depending on the desktop package pulls it in, and from then
                 # on the ZETA RAYS files update like any other package.
                 depends=("zeta-rays-desktop (>= %s)" % version) if desktop_dep else "")


RELEASE_APT_CONF = """// ZETA RAYS: the ZETA RAYS package source is active only while its
// repository answers (see /usr/share/zeta-rays-release/check-source).
APT::Update::Pre-Invoke { "[ ! -x /usr/share/zeta-rays-release/check-source ] || /usr/share/zeta-rays-release/check-source || true"; };
"""

RELEASE_POSTINST = """#!/bin/sh
set -e
if [ "$1" = configure ]; then
    # a copy left by an earlier version that shipped the source directly
    /usr/share/zeta-rays-release/check-source || true
fi
exit 0
"""

RELEASE_POSTRM = """#!/bin/sh
set -e
if [ "$1" = remove ] || [ "$1" = purge ]; then
    rm -f /etc/apt/sources.list.d/zeta-rays.sources
fi
exit 0
"""


POSTINST = r'''#!/bin/sh
# ZETA RAYS: files that Debian packages may also ship are copied by this
# script instead of being owned by the package; then the caches the build
# hooks prepare. Settings files changed on this computer are kept: the new
# version goes next to them as FILE.dpkg-dist.
set -e
D=/usr/share/zeta-rays-desktop
if [ "$1" = configure ]; then
    while IFS='	' read -r path policy known; do
        src="$D/files$path"
        [ -e "$src" ] || [ -L "$src" ] || continue
        if [ "$policy" = conffile ] && { [ -e "$path" ] || [ -L "$path" ]; }; then
            cur=$(sha256sum < "$path" 2>/dev/null | cut -c1-64)
            new=$(sha256sum < "$src" | cut -c1-64)
            [ "$cur" = "$new" ] && continue
            case ",$known," in
                *",$cur,"*) ;;
                *) cp -a "$src" "$path.dpkg-dist"; continue ;;
            esac
        fi
        mkdir -p "$(dirname "$path")"
        rm -f "$path.zeta-new"
        cp -a "$src" "$path.zeta-new"
        mv -f "$path.zeta-new" "$path"
    done < "$D/managed.list"
    glib-compile-schemas /usr/share/glib-2.0/schemas || true
    for t in /usr/share/icons/zeta /usr/share/icons/hicolor; do
        [ -f "$t/index.theme" ] && gtk-update-icon-cache -q -f "$t" || true
    done
    update-desktop-database -q /usr/share/applications || true
    python3 -m compileall -q -j0 /usr/lib/zeta >/dev/null 2>&1 || true
    if [ -d /run/systemd/system ]; then
        systemctl daemon-reload || true
        # 5.1: the folder where users ask for an alarm wake-up, and the
        # root unit that reads it (enabled by the shipped wants links; on an
        # updated system it must also be started now, not at the next boot)
        if [ -f /etc/tmpfiles.d/zeta-alarm-wake.conf ]; then
            systemd-tmpfiles --create /etc/tmpfiles.d/zeta-alarm-wake.conf || true
            systemctl start zeta-alarm-wake.path || true
        fi
    fi
    # The system takes the version of this package (a 5.0 computer becomes
    # 5.1), only upwards: what the image build wrote (os-release, the login
    # banners, /usr/share/zeta/version), as tools/upgrade did for .run files
    new=@OS_VERSION@
    old=$(. /etc/os-release 2>/dev/null; echo "${VERSION_ID:-}")
    if [ -n "$old" ] && dpkg --compare-versions "$new" gt "$old"; then
        for f in /usr/lib/os-release /etc/os-release; do
            [ -f "$f" ] && [ ! -L "$f" ] || continue
            sed -i -e "s/^PRETTY_NAME=.*/PRETTY_NAME=\"ZETA RAYS OS $new\"/" \
                   -e "s/^VERSION_ID=.*/VERSION_ID=\"$new\"/" \
                   -e "s/^VERSION=.*/VERSION=\"$new\"/" "$f"
        done
        for f in /etc/issue /etc/issue.net /etc/motd; do
            [ -f "$f" ] && [ ! -L "$f" ] || continue
            sed -i "s/ZETA RAYS OS $old/ZETA RAYS OS $new/" "$f"
        done
        if [ -f /usr/share/zeta/version ] && [ ! -L /usr/share/zeta/version ]; then
            echo "$new" > /usr/share/zeta/version
        fi
    fi
    # new or changed udev rules apply without a restart
    if command -v udevadm >/dev/null 2>&1; then udevadm control --reload || true; fi
fi
exit 0
'''


def _os_version(version):
    """The system version a desktop package brings: "5.1" for 5.1 (and for
    a 5.1-2 rebuild of it). Only digits and dots reach the shell."""
    v = version.split("-")[0]
    if not re.fullmatch(r"[0-9]+(\.[0-9]+)+", v):
        raise SystemExit("make-zeta-debs: bad version %r" % version)
    return v


def _unchanged_since_release(path, sha, known_etc):
    """True when this /etc file is the same as in the last release (its
    source, or the copy its image installed): the update leaves it alone."""
    rel_copy = RELEASE_INCLUDES + path
    if os.path.isfile(rel_copy) and hashlib.sha256(open(rel_copy, "rb").read()).hexdigest() == sha:
        return True
    return sha in known_etc.get(path, [])


def desktop_package(out_dir, version):
    new = zf.collect(INCLUDES, version)
    old = zf.collect(OLD_INCLUDES, "2.5") if os.path.isdir(OLD_INCLUDES) else {}
    # sha256 of every /etc file as the released images installed it
    # (tools/apt/known-etc.json, measured on untouched installed systems):
    # such a copy was never changed by the owner and is replaced
    known_etc = {}
    if os.path.exists(KNOWN_ETC):
        known_etc = json.load(open(KNOWN_ETC, encoding="utf-8"))
    files, conffiles, managed = {}, [], []
    for path, e in sorted(new.items()):
        rel = path[1:]
        item = ("link", e["target"]) if e["type"] == "link" else ("file", e["mode"], e["data"])
        # Everything under /etc is copied by postinst, never owned as a dpkg
        # conffile: the first time this package arrives on an installed
        # system those files are already there (put by the image), and dpkg
        # would stop to ask about every one the owner changed (protected
        # folders, firewall, SSH...). postinst replaces a file only when it
        # is still exactly as a release shipped it; otherwise the new
        # version goes next to it as FILE.dpkg-dist.
        own = not rel.startswith("etc/") and (zf.is_zeta_named(rel) or rel.startswith("usr/local/"))
        if rel.startswith("etc/") and e["type"] == "link":
            rel_copy = RELEASE_INCLUDES + path
            if os.path.islink(rel_copy) and os.readlink(rel_copy) == e["target"]:
                continue
        if rel.startswith("etc/") and e["type"] == "file" and _unchanged_since_release(path, e["sha256"], known_etc):
            # not touched at all: some /etc files are completed by the image
            # build (the firewall rules of ufw, for one) and differ from the
            # source; writing the source copy back would undo that
            continue
        if own:
            files[path] = item
        else:
            files["/usr/share/zeta-rays-desktop/files" + path] = item
            known = [old[path]["sha256"]] if path in old else []
            known += [h for h in known_etc.get(path, []) if h not in known]
            if e["policy"] == "skel":
                kind = "replace"           # the template for new users
            elif rel.startswith("etc/"):
                kind = "conffile"
            else:
                kind = "replace"
            managed.append("%s\t%s\t%s" % (path, kind, ",".join(known)))
    files["/usr/share/zeta-rays-desktop/managed.list"] = ("file", 0o644, ("\n".join(managed) + "\n").encode())
    return build(out_dir, "zeta-rays-desktop", version,
                 ("ZETA RAYS OS desktop, assistant and system tools",
                  "The ZETA RAYS components: desktop session, Settings, ZETA (the local\n"
                  "assistant), security center, themes, icons and default settings."),
                 files, conffiles=conffiles, scripts={"postinst": POSTINST.replace("@OS_VERSION@", _os_version(version))})


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--version", default="")
    ap.add_argument("--out", default=os.path.join(ROOT, "out", "debs"))
    ap.add_argument("--release-only", action="store_true")
    ap.add_argument("--desktop-dep", action="store_true",
                    help="zeta-rays-release depends on zeta-rays-desktop of the same version")
    a = ap.parse_args()
    version = a.version or open(os.path.join(ROOT, "VERSION")).read().strip()
    if not os.path.exists(KEYRING):
        print("make-zeta-debs: the repository key does not exist yet: run tools/apt/gen-repo-key.py", file=sys.stderr)
        return 1
    os.makedirs(a.out, exist_ok=True)
    release_package(a.out, version, a.desktop_dep)
    if not a.release_only:
        # the translations the package carries are compiled now from po/,
        # as build.sh does for the image: never a stale .mo
        i18n = os.path.join(ROOT, "tools", "i18n.py")
        if subprocess.run([sys.executable, i18n, "check"], capture_output=True).returncode != 0:
            print("make-zeta-debs: translations incomplete (tools/i18n.py check)", file=sys.stderr)
            return 1
        if subprocess.run([sys.executable, i18n, "compile"], capture_output=True).returncode != 0:
            print("make-zeta-debs: tools/i18n.py compile failed", file=sys.stderr)
            return 1
        desktop_package(a.out, version)
    return 0


if __name__ == "__main__":
    sys.exit(main())
