#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""The installer's bootloader-config step (usr/local/libexec/zeta-bootloader-config)
on a BIOS computer: the medium has no package pool, so "apt-get install
grub-pc" can only fail; with grub-pc-bin and grub2-common already in the image
the step must not ask for it (VM-B, 19 Dec: every legacy BIOS installation
stopped at "Package 'grub-pc' has no installation candidate").

The script runs for real under bash, with stand-ins for mount, chroot,
dpkg-query, apt-get, update-grub and sed on PATH, and its EFI test pointed at a
folder of the test (absent: BIOS, present: UEFI).

    python3 tools/tests/test_bootloader_config.py      (SCRIPT=... for another copy)
"""
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
CHROOT = os.path.realpath(os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot"))
SCRIPT = os.environ.get("SCRIPT") or os.path.join(CHROOT, "usr/local/libexec/zeta-bootloader-config")

passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
        print("ok   " + name)
    else:
        failed += 1
        print("FAIL " + name + ("  " + str(detail) if detail else ""))


STUBS = {
    # the target system is found from the proc mount of Calamares
    "mount": 'echo "proc on $FAKE_TARGET/proc type proc (rw)"\n',
    # chroot DIR CMD...: run CMD (by its name: /usr/sbin/update-grub too) with the stand-ins below
    "chroot": 'shift; c=$(basename "$1"); shift; exec "$c" "$@"\n',
    "dpkg-query": 'pkg="${@: -1}"\ncase " $FAKE_INSTALLED " in *" $pkg "*) printf "install ok installed";; *) exit 1;; esac\n',
    "dpkg": 'echo amd64\n',
    "apt-get": 'echo "apt-get $*" >> "$FAKE_LOG"\n'
               'case "$*" in *" install "*) for p in $FAKE_ON_MEDIUM; do case "$*" in *" $p"*) exit 0;; esac; done\n'
               '  echo "E: Package has no installation candidate" >&2; exit 100;; esac\nexit 0\n',
    "update-grub": 'echo "update-grub" >> "$FAKE_LOG"\n',
    # sed -i on the target's /etc/default/grub is skipped (BSD and GNU differ); the rest is sed
    "sed": '[ "$1" = -i ] && exit 0\nexec /usr/bin/sed "$@"\n',
}


def run(script, installed, on_medium="", efi=False):
    with tempfile.TemporaryDirectory() as t:
        bindir = os.path.join(t, "bin")
        os.makedirs(bindir)
        for name, body in STUBS.items():
            p = os.path.join(bindir, name)
            with open(p, "w") as f:
                f.write("#!/bin/bash\n" + body)
            os.chmod(p, 0o755)
        target = os.path.join(t, "calamares-root-x")
        os.makedirs(os.path.join(target, "etc/default"))
        os.makedirs(os.path.join(target, "etc/apt/sources.list.d"))
        open(os.path.join(target, "etc/default/grub"), "w").close()
        efidir = os.path.join(t, "efivars")
        if efi:
            os.makedirs(efidir)
        text = open(script, encoding="utf-8").read().replace("/sys/firmware/efi/efivars", efidir)
        copy = os.path.join(t, "helper")
        with open(copy, "w") as f:
            f.write(text)
        log = os.path.join(t, "log")
        env = dict(os.environ, PATH=bindir + ":/usr/bin:/bin", FAKE_TARGET=target, FAKE_LOG=log,
                   FAKE_INSTALLED=" ".join(installed), FAKE_ON_MEDIUM=on_medium)
        r = subprocess.run(["bash", copy], env=env, capture_output=True, text=True, timeout=60)
        calls = open(log).read() if os.path.exists(log) else ""
        return r.returncode, r.stdout + r.stderr, calls


# 1. the image as built: BIOS, grub-pc-bin and grub2-common in it, no pool on the medium
rc, out, calls = run(SCRIPT, ["grub-pc-bin", "grub2-common", "grub-efi-amd64"])
check("BIOS with grub-pc-bin in the image: the step succeeds", rc == 0, out)
check("BIOS with grub-pc-bin in the image: no apt-get install grub-pc", "install" not in calls, calls)
check("BIOS: the boot menu is still written (update-grub)", "update-grub" in calls, calls)

# 2. an image without the BIOS modules: it must still ask for grub-pc, and fail when it can't
rc, out, calls = run(SCRIPT, ["grub-efi-amd64", "grub2-common"])
check("BIOS without grub-pc-bin: grub-pc is asked for", "install grub-pc" in calls, calls)
check("BIOS without grub-pc-bin and no package: the step fails", rc != 0, out)

# 3. ... and succeeds when the medium has it
rc, out, calls = run(SCRIPT, ["grub-efi-amd64", "grub2-common"], on_medium="grub-pc")
check("BIOS without grub-pc-bin, grub-pc on the medium: the step succeeds", rc == 0, out)

# 4. UEFI unchanged: grub-efi-amd64 already installed, nothing to install
rc, out, calls = run(SCRIPT, ["grub-pc-bin", "grub2-common", "grub-efi-amd64"], efi=True)
check("UEFI with grub-efi-amd64 in the image: the step succeeds", rc == 0, out)
check("UEFI: no apt-get install", "install" not in calls, calls)

print("\n%d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
