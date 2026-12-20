#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Builds the ZETA RAYS Debian packages (no dpkg needed: plain Python).

    tools/make-zeta-debs.py [--version 6.0] [--out out/debs-VERSION] [--release-only]
                            [--desktop-dep] [--arch amd64|arm64 ...] [--built out]

  zeta-rays-release_V_all.deb    the package source of the ZETA RAYS updates:
                                 the ZETA RAYS source (active only while
                                 https://zetarays.org/apt/ answers) and the
                                 public signing key. Installed in the image
                                 (hook 9993) and by the upgrade file.
                                 With --desktop-dep (the repository's copy)
                                 it also depends on zeta-rays-desktop and is
                                 version V~update: a different package needs
                                 a different version, and this one sorts
                                 below V, so a computer with the image's V
                                 never swaps it for the repository's.
  zeta-rays-desktop_V_ARCH.deb   the ZETA RAYS files, the same ones the image
                                 gets from includes.chroot, and the programs
                                 its build compiles (the title bars plugin and
                                 ZETA's pointer helper, from --built: build.sh
                                 leaves them in out/). It brings the computers
                                 of the releases in make_bundle.RELEASED_CONFIGS
                                 (6.0: 5.0 and 5.1) to this release through
                                 Settings > Software Update, the way the
                                 upgrade file does (docs/UPDATES.md, B).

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
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
UPGRADE = os.path.join(HERE, "upgrade")
sys.path.insert(0, UPGRADE)
import make_bundle as MB  # noqa: E402
import zeta_files as zf  # noqa: E402

APT = os.path.join(HERE, "apt")
KEYRING = os.path.join(APT, "zeta-rays-archive-keyring.gpg")
SOURCES = os.path.join(APT, "zeta-rays.sources")
KNOWN_ETC = os.path.join(APT, "known-etc.json")
ARCHES = ("amd64", "arm64")
DESKTOP_DIR = "/usr/share/zeta-rays-desktop"
# the upgrade engine of the .run file and its entry point for this package
ENGINE = ("zeta_upgrade.py", "deb_apply.py")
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


def build(out_dir, package, version, description, files, conffiles=(), scripts=None, depends="",
          arch="all", protected=False):
    """files: {"/abs/path": ("file", mode, bytes) | ("link", target)}.
    protected: "Protected: yes" (dpkg, apt): never removed as a side effect
    (autoremove), only when asked for by name and confirmed."""
    entries = {"." + p: e for p, e in files.items()}
    doc = "./usr/share/doc/%s/copyright" % package
    entries.setdefault(doc, ("file", 0o644, COPYRIGHT.encode()))
    size_kb = sum(len(e[2]) for e in entries.values() if e[0] == "file") // 1024 + 1
    control = ["Package: " + package, "Version: " + version, "Architecture: " + arch,
               "Maintainer: " + MAINTAINER, "Installed-Size: %d" % size_kb,
               "Section: admin", "Priority: optional", "Homepage: https://zetarays.org/"]
    if protected:
        control.append("Protected: yes")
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
    path = os.path.join(out_dir, "%s_%s_%s.deb" % (package, version, arch))
    with open(path, "wb") as f:
        f.write(deb)
    print("%s (%d files, %.1f KB)" % (path, len(entries), len(deb) / 1024.0))
    return path


RELEASE_WITH_DESKTOP = "~update"


def release_version(version, desktop_dep):
    """The version of zeta-rays-release: V for the image and the upgrade
    file, V~update for the repository's copy with the dependency."""
    return version + RELEASE_WITH_DESKTOP if desktop_dep else version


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
    return build(out_dir, "zeta-rays-release", release_version(version, desktop_dep),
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


PREINST = r'''#!/bin/sh
# ZETA RAYS: refuses the releases this package does not upgrade (they use the
# upgrade file; apt normally never gets here on them: the Hyprland this
# package needs keeps it back), then a restore point of the system before
# anything changes.
set -e
if [ "$1" = install ] || [ "$1" = upgrade ]; then
    sys=$(. "$DPKG_ROOT/etc/os-release" 2>/dev/null; echo "${VERSION_ID:-}")
    case " @ACCEPTS@ " in
        *" $sys "*) ;;
        *)
            if ! dpkg --compare-versions "$sys" ge @LOWEST@ 2>/dev/null; then
                echo "ZETA RAYS @TO@ comes through Software Update to ZETA RAYS @LOWEST@ and later only." >&2
                echo "This computer has ${sys:-another system}: use zetarays-@TO@-upgrade-@ARCH@.run instead." >&2
                exit 1
            fi ;;
    esac
    # the rules of the APT hook, which usually made it a moment ago: then
    # this one skips; it never stops the update
    if [ -z "$DPKG_ROOT" ] && [ -x /usr/libexec/zeta-restore-point ]; then
        /usr/libexec/zeta-restore-point apt </dev/null || true
    fi
fi
exit 0
'''

POSTINST = r'''#!/bin/sh
# ZETA RAYS: the files dpkg does not own (/etc judged by this computer's own
# release, still in os-release until the end), files only an earlier release
# shipped, what the image build does for what changed, the system version
# (only upwards): deb_apply.py, with the engine of the upgrade file.
set -e
if [ "$1" = configure ]; then
    python3 -I -B "$DPKG_ROOT@DIR@/deb_apply.py" configure --root "${DPKG_ROOT:-/}"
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


def maintainer_scripts(to, accepts, arch):
    """preinst and postinst of the desktop package."""
    pre = (PREINST.replace("@ACCEPTS@", " ".join(accepts)).replace("@LOWEST@", accepts[0])
           .replace("@TO@", to).replace("@ARCH@", arch))
    return {"preinst": pre, "postinst": POSTINST.replace("@DIR@", DESKTOP_DIR)}


def owned_by_package(rel):
    """True for a file dpkg owns: ZETA's own, outside /etc. Every /etc file
    (and the few files a Debian package may also ship) is copied by
    postinst instead, never a dpkg conffile: the first time this package
    arrives on an installed system those files are already there (put by
    the image), and dpkg would stop to ask about every one the owner changed
    (protected folders, firewall, SSH...)."""
    return not rel.startswith("etc/") and (zf.is_zeta_named(rel) or rel.startswith("usr/local/"))


def hyprland_needed(releases):
    """The patched Hyprland the title bars plugin of this package is built
    for: the one every accepted release installed, with hook 0350 unchanged
    since. A computer with another one (4.5: +zeta2) cannot install the
    package, so apt keeps it back there, and the upgrade file is the way."""
    versions = {MB.HYPRLAND_RELEASED.get(v) for v, _c in releases}
    if len(versions) != 1 or None in versions or \
            not MB.same_hook(releases[-1][1], "0350-zeta-hyprland-patched.hook.chroot"):
        MB.die("the accepted releases %s do not all have this release's Hyprland: Software Update "
               "cannot bring it (make_bundle.HYPRLAND_RELEASED, hook 0350)" % ", ".join(v for v, _c in releases))
    return versions.pop()


def desktop_depends(arch, releases):
    """python3 (postinst), the patched Hyprland, and every package of this
    release's lists for ARCH that the lists of an accepted release lacked
    (6.0: cryptsetup, python3-sympy...; their own dependencies come along)."""
    tree = zf.packages(os.path.join(MB.CONFIG, "package-lists"), arch)
    new = set()
    for _v, config in releases:
        new |= tree - zf.packages(os.path.join(config, "package-lists"), arch)
    return ["python3", "hyprland (>= %s)" % hyprland_needed(releases)] + sorted(new - {"python3", "hyprland"})


def desktop_plan(to, arch, built):
    """(files of the package, manifest of deb_apply.py, Depends), from
    make_bundle.compute against every release in RELEASED_CONFIGS older than
    TO: the oldest is FROM, the others later releases. built: {"hyprbars":
    path, "pointer": path}, the programs of the new image for ARCH."""
    releases = MB.released_configs("0", to)
    if not releases:
        MB.die("no released configuration older than %s (make_bundle.RELEASED_CONFIGS)" % to)
    extra = {MB.HYPRBARS_SO: MB.built_entry(built["hyprbars"], arch, 0o644, "library"),
             MB.POINTER_BIN: MB.built_entry(built["pointer"], arch, 0o755, "program")}
    # sha256 of /etc files as the released images installed them, measured on
    # untouched installed systems (tools/apt/known-etc.json): never the owner's
    known_etc = json.load(open(KNOWN_ETC, encoding="utf-8")) if os.path.exists(KNOWN_ETC) else None
    (from_, old_config), later = releases[0], releases[1:]
    plan = MB.compute(MB.CONFIG, old_config, arch, to, from_, extra, MB.earlier_builds(), later, known_etc)
    touching = sorted(p for p in list(plan["files"]) + list(plan["remove"]) if MB.under_protected(p))
    if touching:
        MB.die("the package would write under a protected folder: %s" % ", ".join(touching[:5]))
    accepts, shas = plan["accepts"], plan["shas"]
    files, managed, owned = {}, {}, []
    for path, e in sorted(plan["new"].items()):
        if e["policy"] == "conffile" and all(shas[v].get(path) == e["sha256"] for v in accepts):
            # the same on every computer this package upgrades: left alone
            # (some are completed by the image build, the ufw rules for one:
            # writing the source copy back would undo that)
            continue
        if owned_by_package(path[1:]):
            files[path] = ("link", e["target"]) if e["type"] == "link" else ("file", e["mode"], e["data"])
            owned.append(path)
        else:
            managed[path] = e
    manifest = {
        "format": 1, "from": from_, "to": to, "arch": arch, "accepts": accepts,
        "files": {p: plan["files"][p] for p in managed}, "remove": plan["remove"],
        "packages": {"retired": plan["packages"]["retired"]}, "units": plan["units"],
        # what dpkg itself replaces, per release: the steps that depend on it
        # (icon and font caches, languages, boot screen) run only when needed
        "owned_changed": {v: [p for p in owned if shas[v].get(p) != plan["new"][p]["sha256"]] for v in accepts},
    }
    with tempfile.TemporaryDirectory() as tmp:
        MB.write_files_tar(os.path.join(tmp, "files.tar.gz"), managed)
        files[DESKTOP_DIR + "/files.tar.gz"] = ("file", 0o644, open(os.path.join(tmp, "files.tar.gz"), "rb").read())
    files[DESKTOP_DIR + "/manifest.json"] = (
        "file", 0o644, json.dumps(manifest, indent=1, sort_keys=True, ensure_ascii=False).encode())
    for name in ENGINE:
        files[DESKTOP_DIR + "/" + name] = ("file", 0o644, open(os.path.join(UPGRADE, name), "rb").read())
    return files, manifest, desktop_depends(arch, releases)


def desktop_package(out_dir, version, arch, built):
    to = _os_version(version)
    files, manifest, depends = desktop_plan(to, arch, built)
    print("zeta-rays-desktop %s: upgrades %s; %d files for postinst, %d removed where present; Depends: %s" % (
        arch, ", ".join(manifest["accepts"]), len(manifest["files"]), len(manifest["remove"]), ", ".join(depends)))
    return build(out_dir, "zeta-rays-desktop", version,
                 ("ZETA RAYS OS desktop, assistant and system tools",
                  "The ZETA RAYS components: desktop session, Settings, ZETA (the local\n"
                  "assistant), security center, themes, icons and default settings."),
                 files, scripts=maintainer_scripts(to, manifest["accepts"], arch),
                 depends=", ".join(depends), arch=arch,
                 # it owns every ZETA RAYS file: brought in as a dependency it is
                 # "automatic", and removing zeta-rays-release would otherwise let
                 # autoremove delete the whole desktop
                 protected=True)


def debs_dir(version):
    """Where the packages of a version are built, delivered from and read
    by make-apt-repo.py: one folder name everywhere."""
    return os.path.join(ROOT, "out", "debs-" + version)


def built_programs(built_dir, arches):
    """{arch: {"hyprbars": path, "pointer": path}}: what build.sh leaves in
    out/ for each architecture. A missing one stops everything."""
    out, missing = {}, []
    for arch in arches:
        out[arch] = {"hyprbars": os.path.join(built_dir, "hyprbars-%s.so" % arch),
                     "pointer": os.path.join(built_dir, "zeta-pointer-%s" % arch)}
        missing += [p for p in out[arch].values() if not os.path.isfile(p) or not os.path.getsize(p)]
    if missing:
        MB.die("built by the %s image build and missing: %s (build.sh %s)" % (
            "/".join(arches), ", ".join(missing), " / ".join(arches)))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--version", default="")
    ap.add_argument("--out", default="", help="default: out/debs-VERSION (what make-apt-repo.py reads)")
    ap.add_argument("--release-only", action="store_true")
    ap.add_argument("--desktop-dep", action="store_true",
                    help="zeta-rays-release depends on zeta-rays-desktop of the same version")
    ap.add_argument("--arch", action="append", choices=ARCHES,
                    help="the desktop package for this architecture only (default: both)")
    ap.add_argument("--built", default=os.path.join(ROOT, "out"),
                    help="where the image builds left hyprbars-ARCH.so and zeta-pointer-ARCH")
    a = ap.parse_args()
    version = a.version or open(os.path.join(ROOT, "VERSION")).read().strip()
    a.out = a.out or debs_dir(version)
    if not os.path.exists(KEYRING):
        print("make-zeta-debs: the repository key does not exist yet: run tools/apt/gen-repo-key.py", file=sys.stderr)
        return 1
    built = {} if a.release_only else built_programs(a.built, a.arch or ARCHES)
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
        for arch in sorted(built):
            desktop_package(a.out, version, arch, built[arch])
    return 0


if __name__ == "__main__":
    sys.exit(main())
