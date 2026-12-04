#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for the data protection of tools/upgrade/zeta_upgrade.py: the
paths it must never write, the /etc/fstab checks (a data disk connected but
not mounted, the same folder listed twice) and the data disks it records.

    python3 tools/tests/test_upgrade_guard.py
"""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "upgrade"))
import zeta_upgrade as U  # noqa: E402

passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
    else:
        failed += 1
        print("FAIL", name, detail)


def write(root, path, text):
    full = os.path.join(root, path.lstrip("/"))
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with open(full, "w", encoding="utf-8") as f:
        f.write(text)


def system(fstab, mounts="", disks=()):
    """A test root with this fstab, these mounted folders and these disks."""
    root = tempfile.mkdtemp(prefix="zeta-guard-")
    write(root, "/etc/fstab", fstab)
    write(root, "/proc/self/mounts", "".join("/dev/x %s ext4 rw 0 0\n" % m for m in mounts.split()))
    for d in disks:
        write(root, "/dev/disk/" + d, "")
    U.C.root, U.C.test, U.C.m = root, True, {}
    return root


U.say = lambda text="", detail="": None

# never written, whatever the manifest says
for p in ("/home/u/x", "/srv/nas/films/film.mkv", "/home/srv/nas/films", "/mnt/d", "/media/u/usb",
          "/etc/fstab", "/etc/crypttab", "/var/lib/jellyfin/data/library.db", "/etc/jellyfin/system.xml",
          "/var/lib/plexmediaserver/Library", "/etc/systemd/system/jellyfin.service.d/override.conf",
          "/etc/systemd/system/srv-nas-films.mount", "/etc/samba/smb.conf", "/etc/exports"):
    check("protected " + p, U.under_protected(p))
for p in ("/usr/lib/zeta/x.py", "/etc/nftables.conf", "/etc/systemd/system/zeta-health.service",
          "/var/lib/zeta/x", "/etc/zeta/upgrade-keep"):
    check("not protected " + p, not U.under_protected(p))

UUID = "0f3e2d1c-5b4a-4c3d-9e8f-7a6b5c4d3e2f"
BASE = ("UUID=3d03 / ext4 defaults 0 1\nUUID=CB1E /boot/efi vfat defaults 0 2\n"
        "UUID=2da0 none swap sw 0 0\ntmpfs /tmp tmpfs defaults 0 0\n")

# the real case of 1 December 2026: a template line left before the real one
system(BASE + "UUID=YOUR-UUID /srv/nas/films ext4 defaults,nofail 0 2\n"
       "UUID=%s /srv/nas/films ext4 defaults,nofail 0 2\n" % UUID,
       mounts="/", disks=["by-uuid/" + UUID])
probs = U.fstab_problems()
check("duplicate line found", any("twice" in p for p in probs), probs)
check("connected but not mounted found", any("not mounted" in p for p in probs), probs)

# fixed fstab, disk mounted: no problem, and it is recorded
system(BASE + "UUID=%s /srv/nas/films ext4 defaults,nofail 0 2\n" % UUID,
       mounts="/ /srv/nas/films", disks=["by-uuid/" + UUID])
check("healthy fstab", U.fstab_problems() == [], U.fstab_problems())
check("data disk recorded", U.auto_protected_paths([]) == ["/srv/nas/films"], U.auto_protected_paths([]))
check("listed by hand: not twice", U.auto_protected_paths(["/srv/nas/films"]) == [])

# disk unplugged (NAS off): only a note
system(BASE + "UUID=%s /srv/nas/films ext4 defaults,nofail 0 2\n" % UUID, mounts="/")
check("unplugged disk is not a problem", U.fstab_problems() == [], U.fstab_problems())

# network share not mounted, noauto disk, system mount points: never a problem
system(BASE + "nas:/films /mnt/films nfs defaults,_netdev 0 0\n"
       "UUID=aaaa /data ext4 noauto 0 2\nUUID=bbbb /home ext4 defaults 0 2\n",
       mounts="/", disks=["by-uuid/aaaa", "by-uuid/bbbb"])
check("network and noauto ignored", U.fstab_problems() == [], U.fstab_problems())
check("/home is not a data disk", "/home" not in [e[1] for e in U.data_mounts()])

# escaped spaces and labels
system(BASE + "LABEL=My\\040Films /srv/my\\040films ext4 defaults 0 2\n",
       mounts="/ /srv/my\\040films", disks=["by-label/My\\x20Films"])
check("escaped mount point", U.auto_protected_paths([]) == ["/srv/my films"], U.auto_protected_paths([]))
check("label with a space present", U.source_present("LABEL=My Films") is True)

# a light record does not read the files, and stops past the limit
root = system(BASE)
top = os.path.join(root, "data")
for i in range(5):
    write(root, "/data/f%d.mkv" % i, "x" * 10)
items = U.inventory(top, fingerprint=False)
check("light inventory", len(items) == 5 and all(v[6] == "" for v in items.values()), items)
check("full inventory has fingerprints", all(v[6] for v in U.inventory(top).values()))
try:
    U.inventory(top, fingerprint=False, limit=3)
    check("limit", False)
except U.TooLarge:
    check("limit", True)

# SSH from the internet: the PAM rule is added once, after saving sshd for rollback.sh
root = system(BASE)
write(root, "/etc/pam.d/sshd", "# PAM\n@include common-auth\naccount required pam_nologin.so\n@include common-account\n")
write(root, "/etc/pam.d/zeta-ssh-internet", "auth requisite pam_exec.so ...\n")


class FakeBackup:
    saved = []

    def save(self, path):
        self.saved.append(path)

    def flush(self):
        pass


bk = FakeBackup()
U._write_text(os.path.join(root, "etc/pam.d/sshd"), open(os.path.join(root, "etc/pam.d/sshd")).read())
U.ssh_internet_step(bk)
U.ssh_internet_step(bk)
text = open(os.path.join(root, "etc/pam.d/sshd")).read()
check("pam include added once", text.count("@include zeta-ssh-internet") == 1, text)
check("pam include before common-auth", text.index("zeta-ssh-internet") < text.index("common-auth"))
check("sshd saved for rollback", bk.saved == ["/etc/pam.d/sshd"], bk.saved)

# new home folders private (4.0): login.defs and adduser.conf, saved first
root = system(BASE)
write(root, "/etc/login.defs", "UMASK 022\n#HOME_MODE\t0700\nUSERGROUPS_ENAB yes\n")
write(root, "/etc/adduser.conf", "DSHELL=/bin/bash\nDIR_MODE=0750\n")
bk = FakeBackup()
bk.saved = []
U.home_mode_step(bk)
U.home_mode_step(bk)
defs = open(os.path.join(root, "etc/login.defs")).read()
addu = open(os.path.join(root, "etc/adduser.conf")).read()
check("HOME_MODE 0700 once", defs.count("HOME_MODE") == 1 and "HOME_MODE\t0700" in defs and "#HOME_MODE" not in defs, defs)
check("DIR_MODE 0700", "DIR_MODE=0700" in addu and "0750" not in addu, addu)
check("both saved once", bk.saved == ["/etc/login.defs", "/etc/adduser.conf"], bk.saved)
root = system(BASE)
write(root, "/etc/login.defs", "UMASK 022")
bk.saved = []
U.home_mode_step(bk)
check("HOME_MODE appended", open(os.path.join(root, "etc/login.defs")).read().endswith("HOME_MODE\t0700\n"))

print("%d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
