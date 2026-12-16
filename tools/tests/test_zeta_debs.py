#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""tools/make-zeta-debs.py: the update packages of an installed release.

- the desktop package owns no dpkg conffile (no question on first install);
- /etc files unchanged since the release (the ufw rules the image build
  completes) are not shipped, so the update never writes them back;
- with --desktop-dep the release package depends on the desktop package.
"""
import io
import lzma
import os
import subprocess
import sys
import tarfile
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
TOOL = os.path.join(ROOT, "tools", "make-zeta-debs.py")
failed = 0


def check(name, cond, detail=""):
    global failed
    print(("ok   " if cond else "FAIL ") + name + ("" if cond else ": " + str(detail)))
    if not cond:
        failed += 1


def ar_members(path):
    data = open(path, "rb").read()
    assert data[:8] == b"!<arch>\n"
    pos, out = 8, {}
    while pos < len(data):
        head = data[pos:pos + 60]
        name = head[:16].decode().strip().rstrip("/")
        size = int(head[48:58].decode().strip())
        out[name] = data[pos + 60:pos + 60 + size]
        pos += 60 + size + (size % 2)
    return out


def tar_names(blob):
    with tarfile.open(fileobj=io.BytesIO(lzma.decompress(blob))) as t:
        return {m.name: (t.extractfile(m).read() if m.isfile() else None) for m in t.getmembers()}


if not os.path.exists(os.path.join(ROOT, "tools", "apt", "zeta-rays-archive-keyring.gpg")):
    print("skip: no repository key in this checkout")
    sys.exit(0)

with tempfile.TemporaryDirectory() as out:
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    r = subprocess.run([sys.executable, TOOL, "--version", "9.9.9", "--desktop-dep", "--out", out],
                       capture_output=True, text=True, env=env)
    check("builds", r.returncode == 0, r.stderr[-400:])
    desk = ar_members(os.path.join(out, "zeta-rays-desktop_9.9.9_all.deb"))
    ctl = tar_names(desk["control.tar.xz"])
    data = tar_names(desk["data.tar.xz"])
    check("desktop: no dpkg conffiles", "./conffiles" not in ctl, sorted(ctl))
    owned_etc = [n for n in data if n.startswith("./etc/")]
    check("desktop: owns nothing under /etc", not owned_etc, owned_etc[:5])
    shipped = [n for n in data if "/etc/ufw/" in n]
    check("desktop: ufw rules completed by the image are not shipped", not shipped, shipped)
    managed = (data.get("./usr/share/zeta-rays-desktop/managed.list") or b"").decode()
    check("desktop: ufw rules not in the managed list", "/etc/ufw/user.rules" not in managed)
    post = (ctl.get("./postinst") or b"").decode()
    check("desktop: postinst reloads udev", "udevadm control --reload" in post)
    check("desktop: the system takes the package version", "new=9.9.9\n" in post and "@OS_VERSION@" not in post)
    check("desktop: version raised only upwards", 'dpkg --compare-versions "$new" gt "$old"' in post)
    rel = ar_members(os.path.join(out, "zeta-rays-release_9.9.9_all.deb"))
    control = tar_names(rel["control.tar.xz"])["./control"].decode()
    check("release depends on the desktop package",
          "Depends: zeta-rays-desktop (>= 9.9.9)" in control, control)

    r = subprocess.run([sys.executable, TOOL, "--version", "9.9.8", "--release-only", "--out", out],
                       capture_output=True, text=True, env=env)
    rel = ar_members(os.path.join(out, "zeta-rays-release_9.9.8_all.deb"))
    control = tar_names(rel["control.tar.xz"])["./control"].decode()
    check("without --desktop-dep: no dependency", "Depends:" not in control, control)

print("\nall passed" if not failed else "\n%d FAILED" % failed)
sys.exit(1 if failed else 0)
