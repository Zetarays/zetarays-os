#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for «Reinstall ZETA RAYS keeping my files» (6.0, W2-C):

  - the plan on fake trees: / and /home on one partition, /home on its own,
    an encrypted system (with and without what opens it at start), a
    system split over partitions, protected folders, odd paths, another
    operating system, a newer release, another architecture, hibernation,
    filesystem errors, an interrupted reinstall;
  - the rsync rules, read the way rsync reads them (first match, an
    excluded folder hides what is inside): what is kept, merged, replaced;
    the internal check that nothing kept would be touched;
  - the accounts carried over (people, passwords, groups, system accounts
    with another number, root's password), the services turned on by hand,
    the programs to install again, what the installer removes;
  - rsync's statistics, the disks of lsblk, hibernation, ext4 errors, the
    kernel words, the ELF architecture;
  - the downloaded image: SHA256SUMS, the lite or full choice, the download
    checked by size and SHA-256 (file:// addresses, no network), the GRUB
    entry text and its refusals, the boot entry of the image, the staged
    image; the GRUB script, the boot menus of the USB stick, the console unit;
  - the CLI's own file work on a fake target (links, missing folders).

No root, no disks, no network, no rsync: everything runs on temporary trees.

    python3 tools/tests/test_reinstall.py
"""
import hashlib
import importlib.machinery
import importlib.util
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.realpath(os.path.join(HERE, "..", ".."))
CHROOT = os.path.join(ROOT, "live-build", "config", "includes.chroot")
sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))
for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES"):
    os.environ.pop(name, None)
os.environ["LANG"] = "C"

from system import protected, recovery_image, reinstall  # noqa: E402

passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
        print("OK  ", name)
    else:
        failed += 1
        print("FAIL", name, detail)


def write(root, rel, text="", mode=None):
    path = os.path.join(root, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb" if isinstance(text, bytes) else "w") as f:
        f.write(text)
    if mode:
        os.chmod(path, mode)
    return path


ELF_AMD64 = b"\x7fELF\x02\x01\x01" + b"\0" * 11 + (62).to_bytes(2, "little") + b"\0" * 40
ELF_ARM64 = b"\x7fELF\x02\x01\x01" + b"\0" * 11 + (183).to_bytes(2, "little") + b"\0" * 40

OLD_PASSWD = """root:x:0:0:root:/root:/bin/bash
daemon:x:1:1:daemon:/usr/sbin:/usr/sbin/nologin
ollama:x:998:998::/usr/share/ollama:/usr/sbin/nologin
jellyfin:x:995:995::/var/lib/jellyfin:/usr/sbin/nologin
anna:x:1000:1000:Anna:/home/anna:/bin/bash
nobody:x:65534:65534:nobody:/nonexistent:/usr/sbin/nologin
"""
NEW_PASSWD = """root:x:0:0:root:/root:/bin/bash
daemon:x:1:1:daemon:/usr/sbin:/usr/sbin/nologin
newsvc:x:995:995::/var/lib/newsvc:/usr/sbin/nologin
ollama:x:996:996::/usr/share/ollama:/usr/sbin/nologin
nobody:x:65534:65534:nobody:/nonexistent:/usr/sbin/nologin
"""
OLD_GROUP = """root:x:0:
sudo:x:27:anna
shadow:x:42:
ollama:x:998:
jellyfin:x:995:
docker:x:990:anna
anna:x:1000:
"""
NEW_GROUP = """root:x:0:
sudo:x:27:
shadow:x:42:
newsvc:x:995:
ollama:x:996:
render:x:105:
"""
OLD_SHADOW = """root:$y$ROOTSECRET:19000:0:99999:7:::
daemon:*:19000:0:99999:7:::
ollama:!:19000::::::
jellyfin:!:19000::::::
anna:$y$ANNASECRET:19000:0:99999:7:::
nobody:*:19000:0:99999:7:::
"""
NEW_SHADOW = """root:*:20000:0:99999:7:::
daemon:*:20000:0:99999:7:::
newsvc:!:20000::::::
ollama:!:20000::::::
nobody:*:20000:0:99999:7:::
"""
OLD_GSHADOW = "root:*::\nsudo:*::anna\nshadow:*::\nollama:!::\njellyfin:!::\ndocker:!::anna\nanna:!::\n"
NEW_GSHADOW = "root:*::\nsudo:*::\nshadow:*::\nnewsvc:!::\nollama:!::\nrender:!::\n"


def make_trees(base, fstab, crypttab="", source_hooks=("cryptroot", "lvm2"), old_version="5.1",
               new_version="6.0", old_elf=ELF_AMD64, new_elf=ELF_AMD64, old_zeta=True):
    target, source = os.path.join(base, "target"), os.path.join(base, "source")
    for root, version, elf, zeta in ((target, old_version, old_elf, old_zeta),
                                      (source, new_version, new_elf, True)):
        write(root, "etc/os-release", 'ID=%s\nVERSION_ID="%s"\nPRETTY_NAME="%s"\n'
              % ("zeta" if zeta else "debian", version, "ZETA RAYS OS %s" % version if zeta else "Debian 13"))
        write(root, "usr/bin/dpkg", elf)
        if zeta:
            os.makedirs(os.path.join(root, "usr/lib/zeta"), exist_ok=True)
    write(target, "etc/fstab", fstab)
    write(target, "etc/crypttab", crypttab)
    write(target, "etc/hostname", "studio\n")
    for kind, old, new in (("passwd", OLD_PASSWD, NEW_PASSWD), ("group", OLD_GROUP, NEW_GROUP),
                           ("shadow", OLD_SHADOW, NEW_SHADOW), ("gshadow", OLD_GSHADOW, NEW_GSHADOW)):
        write(target, "etc/" + kind, old)
        write(source, "etc/" + kind, new)
    for hook in source_hooks:
        write(source, "usr/share/initramfs-tools/hooks/" + hook, "#!/bin/sh\n")
    write(target, "var/lib/dpkg/status", STATUS_OLD)
    write(source, "var/lib/dpkg/status", STATUS_NEW)
    write(target, "var/lib/apt/extended_states", "Package: libfoo\nArchitecture: amd64\nAuto-Installed: 1\n")
    write(source, "etc/calamares/modules/packages.conf", PACKAGES_CONF)
    for top in ("home/anna", "root", "srv", "timeshift", "data"):
        os.makedirs(os.path.join(target, top), exist_ok=True)
    write(target, "swapfile", b"\0" * 64)
    os.makedirs(os.path.join(target, "etc/systemd/system/multi-user.target.wants"), exist_ok=True)
    os.symlink("/lib/systemd/system/ssh.service",
               os.path.join(target, "etc/systemd/system/multi-user.target.wants/ssh.service"))
    os.symlink("/etc/systemd/system/data.mount",
               os.path.join(target, "etc/systemd/system/multi-user.target.wants/data.mount"))
    return target, source


STATUS_OLD = """Package: bash
Status: install ok installed

Package: live-boot
Status: install ok installed

Package: gimp
Status: install ok installed

Package: libfoo
Status: install ok installed

Package: removed-one
Status: deinstall ok config-files
"""
STATUS_NEW = """Package: bash
Status: install ok installed

Package: live-boot
Status: install ok installed
"""
PACKAGES_CONF = """---
backend: apt

operations:
  - remove:
      - 'live-boot'
      - 'live-config'
      - "calamares"   # the installer itself
  - try_remove:
      - live-tools
"""
FSTAB_SHARED = """# /etc/fstab: static file system information.
UUID=aaaa-root  /          ext4  defaults,noatime  0 1
UUID=EEEE-1111  /boot/efi  vfat  umask=0077        0 2
/swapfile       swap       swap  defaults          0 0
UUID=nas-disk   /srv/nas   ext4  defaults,nofail   0 2
"""
FSTAB_SEPARATE = FSTAB_SHARED + "UUID=bbbb-home /home ext4 defaults 0 2\n"
LAYOUT = {"device": "/dev/sda2", "boot_device": None, "encrypted": False, "lvm": False,
          "hibernated": False, "fs_errors": False}


def plan_for(fstab=FSTAB_SHARED, layout=None, **kw):
    base = tempfile.mkdtemp(prefix="zeta-reinstall-test-")
    target, source = make_trees(base, fstab, **kw)
    return reinstall.make_plan(target, source, dict(LAYOUT, **(layout or {}))), target, source


# ------------------------------------------------------------ the plan
plan, target, source = plan_for()
check("shared /home: no refusal", plan["refusals"] == [], plan["refusals"])
check("shared /home: home is shared", plan["home"] == "shared")
check("shared /home: hostname and releases", plan["hostname"] == "studio"
      and plan["old"]["version"] == "5.1" and plan["new"]["version"] == "6.0")
check("data disk mount point kept", "/srv/nas" in plan["mounts"] and "/boot/efi" in plan["mounts"])
check("personal folders listed (also one made by hand)",
      all(p in plan["personal"] for p in ("/home", "/root", "/srv", "/timeshift", "/data", "/swapfile")),
      plan["personal"])
check("programs to install again: by hand, not auto, not live-only, not removed",
      plan["programs"] == ["gimp"], plan["programs"])
check("live-only packages from packages.conf", plan["live_only"] == ["live-boot", "live-config", "calamares",
                                                                      "live-tools"], plan["live_only"])
check("old unit links read, mount links left out",
      plan["links"] == {"multi-user.target.wants/ssh.service": "/lib/systemd/system/ssh.service"}, plan["links"])

plan, *_ = plan_for(FSTAB_SEPARATE)
check("separate /home: no refusal, home separate, /home kept", plan["refusals"] == [] and
      plan["home"] == "separate" and "/home" in plan["mounts"]
      and reinstall.fate(plan["rules"], "/home") == reinstall.KEEP)

plan, *_ = plan_for(crypttab="sda3_crypt UUID=cccc none luks\n", layout={"encrypted": True})
check("encrypted, the USB stick can open it: no refusal", plan["refusals"] == [], plan["refusals"])
check("encrypted: crypttab kept", plan["crypttab"] == ["sda3_crypt"]
      and reinstall.fate(plan["rules"], "/etc/crypttab", False) == reinstall.KEEP)
check("encrypted: key file at / kept", reinstall.fate(plan["rules"], "/crypto_keyfile.bin", False) == reinstall.KEEP)
check("encrypted: installer's initramfs settings merged",
      reinstall.fate(plan["rules"], "/etc/cryptsetup-initramfs/conf-hook", False) == reinstall.MERGE)
plan, *_ = plan_for(crypttab="sda3_crypt UUID=cccc none luks\n", layout={"encrypted": True}, source_hooks=())
check("encrypted, the USB stick cannot open it: refused", any("encrypted" in r for r in plan["refusals"]))
plan, *_ = plan_for(layout={"lvm": True}, source_hooks=("cryptroot",))
check("LVM without lvm2 on the USB stick: refused", any("LVM" in r for r in plan["refusals"]))

plan, *_ = plan_for(FSTAB_SHARED + "UUID=dddd /usr ext4 defaults 0 2\n")
check("separate /usr: refused", any("/usr has its own partition" in r for r in plan["refusals"]))
plan, *_ = plan_for(FSTAB_SHARED + "UUID=eeee /boot ext4 defaults 0 2\n")
check("separate /boot not found: refused", any("/boot" in r for r in plan["refusals"]))
plan, *_ = plan_for(FSTAB_SHARED + "UUID=eeee /boot ext4 defaults 0 2\n", layout={"boot_device": "/dev/sda1"})
check("separate /boot found: no refusal", plan["refusals"] == [], plan["refusals"])
plan, *_ = plan_for("UUID=x /boot/efi vfat defaults 0 2\n")
check("no / in fstab: refused", any("«/»" in r for r in plan["refusals"]))

plan, *_ = plan_for(old_zeta=False)
check("another operating system: refused", any("not ZETA RAYS" in r for r in plan["refusals"]))
plan, *_ = plan_for(old_version="6.1")
check("a newer system than the USB stick: refused", any("newer" in r for r in plan["refusals"]))
plan, *_ = plan_for(new_elf=ELF_ARM64)
check("another architecture: refused", any("arm64" in r for r in plan["refusals"]))
plan, *_ = plan_for(layout={"hibernated": True})
check("hibernated: refused", any("hibernated" in r for r in plan["refusals"]))
plan, *_ = plan_for(layout={"fs_errors": True})
check("filesystem errors: refused", any("fsck" in r for r in plan["refusals"]))

base = tempfile.mkdtemp(prefix="zeta-reinstall-test-")
target, source = make_trees(base, FSTAB_SHARED, old_version="7.0", old_zeta=False)
write(target, reinstall.STATE_REL, reinstall.state_text("copying", "6.0", 0))
plan = reinstall.make_plan(target, source, LAYOUT)
check("interrupted reinstall: allowed to finish (even half-copied)", plan["refusals"] == [] and plan["interrupted"],
      plan["refusals"])

base = tempfile.mkdtemp(prefix="zeta-reinstall-test-")
target, source = make_trees(base, FSTAB_SHARED)
write(target, "etc/zeta/protected-paths", "# media\n/srv/nas/films\n/usr/local/share/films [HD]\n/etc/zeta-media\n")
write(target, "etc/zeta/upgrade-keep", "/etc/default/zramswap\n/usr/not-etc\n")
plan = reinstall.make_plan(target, source, LAYOUT)
check("protected folders and settings to keep: no refusal", plan["refusals"] == [], plan["refusals"])
check("protected folder inside /usr kept, with brackets escaped",
      reinstall.fate(plan["rules"], "/usr/local/share/films [HD]/a.mkv", False) == reinstall.KEEP
      and r"- /usr/local/share/films \[HD\]" in plan["rules"], plan["rules"][:3])
check("upgrade-keep: /etc line kept, other lines ignored", "/etc/default/zramswap" in plan["kept"]
      and "/usr/not-etc" not in plan["kept"]
      and reinstall.fate(plan["rules"], "/etc/default/zramswap", False) == reinstall.KEEP)
for listed, label in (("/usr\n", "/usr"), ("/\n", "/"), ("/var\n", "/var"), ("/var/lib/dpkg/x\n", "dpkg"),
                      ("/etc/zeta/../../usr\n", "..")):
    write(target, "etc/zeta/protected-paths", listed)
    plan = reinstall.make_plan(target, source, LAYOUT)
    check("protected %s: refused" % label, plan["refusals"] != [], plan["refusals"])
write(target, "etc/zeta/protected-paths", "/opt\n")
check("protected /opt: allowed (kept)", reinstall.make_plan(target, source, LAYOUT)["refusals"] == [])
write(target, "etc/zeta/protected-paths", "")
write(target, "etc/zeta/upgrade-keep", "/etc\n")
check("upgrade-keep of all /etc: refused", reinstall.make_plan(target, source, LAYOUT)["refusals"] != [])
write(target, "etc/zeta/upgrade-keep", "")
write(target, "etc/fstab", FSTAB_SHARED + "UUID=f /srv/a\\040b ext4 defaults 0 2\n")
plan = reinstall.make_plan(target, source, LAYOUT)
check("fstab mount point with a space: unescaped and kept", "/srv/a b" in plan["mounts"] and plan["refusals"] == [])

# ------------------------------------------------------------ the rules
rules = reinstall.rules(sorted(set(reinstall.KEEP_ETC) | set(reinstall.PROTECTED_SYSTEM) | {"/boot/efi"}))
fates = {
    "/usr/bin/ls": reinstall.REPLACE, "/etc/apt/sources.list": reinstall.REPLACE,
    "/boot/vmlinuz-6.12": reinstall.REPLACE, "/lib": reinstall.REPLACE, "/vmlinuz": reinstall.REPLACE,
    "/var/lib/dpkg/status": reinstall.REPLACE, "/var/lib/apt/extended_states": reinstall.REPLACE,
    "/etc/passwd": reinstall.KEEP, "/etc/shadow": reinstall.KEEP, "/etc/machine-id": reinstall.KEEP,
    "/etc/NetworkManager/system-connections/home.nmconnection": reinstall.KEEP,
    "/etc/ssh/sshd_config": reinstall.KEEP, "/etc/zeta/ai.conf": reinstall.KEEP,
    "/etc/default/grub": reinstall.KEEP, "/boot/efi/EFI/zetarays/grubx64.efi": reinstall.KEEP,
    "/etc/systemd/system/data.mount": reinstall.KEEP,
    "/etc/systemd/system/local-fs.target.wants/data.mount": reinstall.KEEP,
    "/etc/systemd/system/multi-user.target.wants/ssh.service": reinstall.REPLACE,
    "/etc/jellyfin/system.xml": reinstall.KEEP, "/usr/lib/jellyfin/bin/jellyfin": reinstall.KEEP,
    "/opt/emby-server/bin": reinstall.KEEP, "/var/lib/jellyfin/data": reinstall.KEEP,
    "/usr/local/bin/my-script": reinstall.MERGE, "/opt/someapp/run": reinstall.MERGE,
    "/usr/share/ollama/.ollama/models/blob": reinstall.MERGE,
    "/etc/initramfs-tools/conf.d/resume": reinstall.MERGE,
    "/home/anna/Documents": reinstall.KEEP, "/root/.bashrc": reinstall.KEEP, "/srv/nas/x": reinstall.KEEP,
    "/timeshift/snapshots": reinstall.KEEP, "/swapfile": reinstall.KEEP, "/data/films": reinstall.KEEP,
    "/var/log/syslog": reinstall.KEEP, "/var/lib/flatpak/app": reinstall.KEEP,
    "/var/lib/zeta/recovery/zetarays-6.0-amd64-lite.iso": reinstall.KEEP,
}
for path, expected in fates.items():
    got = reinstall.fate(rules, path, is_dir=not os.path.splitext(path)[1] and "/" in path[1:])
    check("fate %s: %s" % (path, expected), got == expected, got)
check("dir-only rule does not match a file named var", reinstall.fate(["+ /var/", "- /*"], "/var", False)
      == reinstall.KEEP)
check("internal check: nothing kept is touched", reinstall.unsafe(rules, list(reinstall.KEEP_ETC)) == [])
check("internal check catches a rule order mistake",
      reinstall.unsafe(["+ /etc/***", "- /etc/passwd", "- /*"], ["/etc/passwd"]) == ["/etc/passwd"]
      and reinstall.unsafe(["+ /etc", "- /etc/passwd", "- /*"], ["/etc/passwd"]) == [])
check("last rule hides everything else", rules[-1] == "- /*")
check("var rules: package database left to the system pass, kept places out",
      reinstall.var_rules(["/var/lib/jellyfin", "/etc/zeta"]) == ["- /lib/dpkg", "- /lib/apt", "- /lib/jellyfin"])
check("odd paths", reinstall.odd_path(" /x") and reinstall.odd_path("/a\nb") and reinstall.odd_path("/a/../b")
      and reinstall.odd_path("/a\\b") and not reinstall.odd_path("/srv/Films [HD]"))
check("holds_system", all(reinstall.holds_system(p) for p in ("/", "/usr", "/etc", "/var", "/var/lib",
                                                               "/var/lib/dpkg", "/var/lib/apt/lists", "/boot"))
      and not any(reinstall.holds_system(p) for p in ("/opt", "/usr/local/x", "/etc/zeta", "/var/lib/jellyfin",
                                                       "/srv/nas")))

# ------------------------------------------------------------ accounts
texts, id_map, moved = reinstall.merge_accounts(
    {"passwd": OLD_PASSWD, "group": OLD_GROUP, "shadow": OLD_SHADOW, "gshadow": OLD_GSHADOW},
    {"passwd": NEW_PASSWD, "group": NEW_GROUP, "shadow": NEW_SHADOW, "gshadow": NEW_GSHADOW})
passwd = {line.split(":")[0]: line.split(":") for line in texts["passwd"].splitlines()}
group = {line.split(":")[0]: line.split(":") for line in texts["group"].splitlines()}
shadow = {line.split(":")[0]: line for line in texts["shadow"].splitlines()}
gshadow = {line.split(":")[0]: line.split(":") for line in texts["gshadow"].splitlines()}
check("person carried with number, home and password", passwd["anna"][2:4] == ["1000", "1000"]
      and "ANNASECRET" in shadow["anna"])
check("person's groups: kept and added to the release's", "anna" in group["sudo"][3].split(",")
      and group["anna"][2] == "1000" and "anna" in gshadow["sudo"][3].split(","))
check("release's system account with the release's number", passwd["ollama"][2] == "996"
      and passwd["newsvc"][2] == "995")
check("same name, other number: mapped", id_map["uid"].get(998) == 996 and id_map["gid"].get(998) == 996)
check("old-only system account colliding: moved to a free number",
      passwd["jellyfin"][2] not in ("995", "996") and id_map["uid"].get(995) == int(passwd["jellyfin"][2])
      and passwd["jellyfin"][3] == group["jellyfin"][2] and "jellyfin" in moved, (passwd["jellyfin"], id_map))
check("old-only group carried with members (docker)", group["docker"][2] == "990"
      and group["docker"][3] == "anna" and "docker" in gshadow)
check("new group of the release kept (render)", "render" in group and group["render"][2] == "105")
check("root's password kept", "ROOTSECRET" in shadow["root"])
check("system shadow lines from the release", shadow["daemon"].split(":")[2] == "20000")
check("every passwd name has a shadow line", set(passwd) <= set(shadow), set(passwd) - set(shadow))
check("unique numbers", len({p[2] for p in passwd.values()}) == len(passwd)
      and len({g[2] for g in group.values()}) == len(group))
check("map_owner", reinstall.map_owner(998, 995, id_map) == (996, id_map["gid"][995])
      and reinstall.map_owner(1000, 1000, id_map) == (1000, 1000))
try:
    reinstall.merge_accounts({"passwd": "bob:x:1000:1000::/home/bob:/bin/sh\n", "group": ""},
                             {"passwd": "zeta:x:1000:1000::/home/zeta:/bin/sh\n", "group": ""})
    check("a person's number taken by the release: error", False)
except ValueError:
    check("a person's number taken by the release: error", True)
again, again_map, _m = reinstall.merge_accounts(texts, {"passwd": NEW_PASSWD, "group": NEW_GROUP,
                                                        "shadow": NEW_SHADOW, "gshadow": NEW_GSHADOW})
check("merging again (an interrupted run) changes nothing", again == texts and not again_map["uid"]
      and not again_map["gid"], again_map)

# ------------------------------------------------------------ services, packages
old_links = {"multi-user.target.wants/ssh.service": "/lib/systemd/system/ssh.service",
             "multi-user.target.wants/gone.service": "/lib/systemd/system/gone.service",
             "cups.service": "/dev/null",
             "timers.target.wants/zeta-health.timer": "../zeta-health.timer",
             "multi-user.target.wants/zeta-alarm-wake.service": "/etc/systemd/system/zeta-alarm-wake.service"}
new_links = {"multi-user.target.wants/zeta-alarm-wake.service": "/etc/systemd/system/zeta-alarm-wake.service"}
present = {"/usr/lib/systemd/system/ssh.service", "/etc/systemd/system/zeta-health.timer"}
check("links: turned on by hand and masked come back, gone units do not",
      reinstall.links_to_restore(old_links, new_links, present.__contains__) == [
          ("cups.service", "/dev/null"),
          ("multi-user.target.wants/ssh.service", "/lib/systemd/system/ssh.service"),
          ("timers.target.wants/zeta-health.timer", "../zeta-health.timer")])
check("programs_lost", reinstall.programs_lost(STATUS_OLD, STATUS_NEW, "") == ["gimp", "libfoo"])
check("installed", reinstall.installed(STATUS_OLD) == {"bash", "live-boot", "gimp", "libfoo"})
check("live-only fallback", reinstall.live_only_packages("backend: apt\n") == list(reinstall.LIVE_ONLY))
check("apt_removals", reinstall.apt_removals(
    "NOTE: simulation\nPurg live-boot [1:20250225]\nRemv zeta-x [6.0]\nConf foo\nInst bar\n")
    == {"live-boot", "zeta-x"})

# ------------------------------------------------------------ disks and boot
STATS = """
Number of files: 345,678 (reg: 300,000, dir: 40,000, link: 5,678)
Number of created files: 1,234 (reg: 1,000, dir: 234)
Number of deleted files: 56 (reg: 50, dir: 6)
Number of regular files transferred: 12,345
Total file size: 9,876,543,210 bytes
Total transferred file size: 1,234,567,890 bytes
"""
check("rsync stats", reinstall.rsync_stats(STATS) == {"files": 12345, "deleted": 56,
                                                      "transferred_bytes": 1234567890})
check("rsync stats missing", reinstall.rsync_stats("")["deleted"] is None)
GB = 1024 ** 3
check("space", reinstall.space_ok(10 * GB, 7 * GB) and not reinstall.space_ok(8 * GB, 7 * GB)
      and not reinstall.space_ok(None, 1) and not reinstall.space_ok(10 * GB, None))
page = b"\0" * 4086 + b"S1SUSPEND\0"
check("hibernation signature", reinstall.hibernated(page) and not reinstall.hibernated(b"\0" * 4086 + b"SWAPSPACE2"))
check("ext4 state", reinstall.ext_has_errors("Filesystem state:         clean with errors\n")
      and not reinstall.ext_has_errors("Filesystem state:         clean\n"))
check("kernel words", reinstall.cmdline_flags("boot=live zeta-repair quiet") ==
      {"repair": True, "reinstall": False, "findiso": None}
      and reinstall.cmdline_flags("boot=live findiso=/var/lib/zeta/recovery/x.iso zeta-reinstall")
      == {"repair": False, "reinstall": True, "findiso": "/var/lib/zeta/recovery/x.iso"}
      and not reinstall.cmdline_flags("zeta-install")["reinstall"])
LSBLK = {"blockdevices": [
    {"name": "/dev/sda", "type": "disk", "fstype": None, "size": "500G", "mountpoints": [None], "children": [
        {"name": "/dev/sda1", "type": "part", "fstype": "vfat", "size": "512M", "mountpoints": [None]},
        {"name": "/dev/sda2", "type": "part", "fstype": "ext4", "size": "100G", "mountpoints": [None]},
        {"name": "/dev/sda3", "type": "part", "fstype": "crypto_LUKS", "size": "300G", "mountpoints": [None],
         "children": [{"name": "/dev/mapper/home", "type": "crypt", "fstype": "LVM2_member", "size": "300G",
                       "mountpoints": [None], "children": [
                           {"name": "/dev/mapper/vg-root", "type": "lvm", "fstype": "btrfs", "size": "300G",
                            "mountpoints": ["/media/x"]}]}]},
        {"name": "/dev/sda4", "type": "part", "fstype": "crypto_LUKS", "size": "50G", "mountpoints": [None]}]},
    {"name": "/dev/sdb", "type": "disk", "fstype": "iso9660", "size": "8G", "mountpoints": ["/run/live/medium"]}]}
found, locked = reinstall.filesystems(LSBLK)
check("lsblk: filesystems", [f["device"] for f in found] == ["/dev/sda2", "/dev/mapper/vg-root"])
check("lsblk: chain through encryption and LVM", found[1]["chain"] == ["lvm", "crypt", "part", "disk"]
      and found[1]["mounts"] == ["/media/x"] and found[0]["mounts"] == [])
check("lsblk: locked encrypted partition", locked == ["/dev/sda4"])
with tempfile.TemporaryDirectory() as d:
    write(d, "usr/bin/dpkg", ELF_ARM64)
    check("ELF arch", reinstall.elf_arch(d) == "arm64")
    write(d, "usr/bin/dpkg", b"#!/bin/sh\n")
    check("ELF arch unknown", reinstall.elf_arch(d) is None)
    os.unlink(os.path.join(d, "usr/bin/dpkg"))
    os.symlink("/etc/shadow", os.path.join(d, "usr/bin/dpkg"))
    check("read_text never follows a link out of the tree", reinstall.read_text(d, "usr/bin/dpkg") == "")
check("versions", reinstall.version_tuple("6.0") > reinstall.version_tuple("5.1")
      and reinstall.version_tuple("6.0.1") > reinstall.version_tuple("6.0"))
with tempfile.NamedTemporaryFile("w", delete=False) as f:
    f.write("# NAS\n/srv/nas/ # films\n//data//x\nrelative\n")
check("protected.entries: as written, normalized", protected.entries(f.name) == ["/srv/nas", "/data/x"])

# ------------------------------------------------------------ the downloaded image
SHA = "ab" * 32
SUMS = ("%s  zetarays-6.0-amd64.iso\n%s *zetarays-6.0-amd64-lite.iso\n%s  out/zetarays-6.0-arm64.iso\n"
        "garbage line\n" % (SHA, "cd" * 32, "ef" * 32))
sums = recovery_image.parse_sums(SUMS)
check("SHA256SUMS parsed", sums == {"zetarays-6.0-amd64.iso": SHA, "zetarays-6.0-amd64-lite.iso": "cd" * 32,
                                    "zetarays-6.0-arm64.iso": "ef" * 32}, sums)
check("lite by default", recovery_image.choose(sums, "6.0", "amd64") == ("zetarays-6.0-amd64-lite.iso", "cd" * 32))
check("full when asked", recovery_image.choose(sums, "6.0", "amd64", lite=False) == ("zetarays-6.0-amd64.iso", SHA))
check("full when lite is not published", recovery_image.choose(sums, "6.0", "arm64")
      == ("zetarays-6.0-arm64.iso", "ef" * 32))
check("nothing published", recovery_image.choose(sums, "6.1", "amd64") is None)
check("addresses", recovery_image.iso_url("6.0", "amd64", "zetarays-6.0-amd64-lite.iso")
      == "https://download.zetarays.org/releases/6.0/amd64/iso/zetarays-6.0-amd64-lite.iso"
      and recovery_image.sums_url("6.0") == "https://download.zetarays.org/releases/6.0/SHA256SUMS")
check("arch names", recovery_image.arch("x86_64") == "amd64" and recovery_image.arch("aarch64") == "arm64"
      and recovery_image.arch("riscv64") == "")
saved = recovery_image.fetch_sums, recovery_image.remote_size
recovery_image.fetch_sums = lambda version: sums
recovery_image.remote_size = lambda url: 3 * GB if url.endswith("lite.iso") else None
check("check: what Settings shows", recovery_image.check("6.0", "amd64") == {
    "name": "zetarays-6.0-amd64-lite.iso", "sha256": "cd" * 32, "size": 3 * GB,
    "url": "https://download.zetarays.org/releases/6.0/amd64/iso/zetarays-6.0-amd64-lite.iso"})
for args, label in ((("6.0", "amd64", False), "size unknown"), (("6.1", "amd64", True), "nothing published")):
    try:
        recovery_image.check(*args)
        check("check refuses: " + label, False)
    except ValueError:
        check("check refuses: " + label, True)
recovery_image.fetch_sums, recovery_image.remote_size = saved

# ------------------------------------------------------------ SHA256SUMS signed (SEC-1, AUD-1 M2)
import base64  # noqa: E402
import email.message  # noqa: E402
import io  # noqa: E402
import json  # noqa: E402
import urllib.error  # noqa: E402
import urllib.request  # noqa: E402
import urllib.response  # noqa: E402
from system import https_only  # noqa: E402

FAKE_GPGV = r"""#!/usr/bin/env python3
# a stand-in for gpgv: a "signature" is "SIG " + the SHA-256 of the data
import hashlib, os, sys
a = sys.argv[1:]
open(os.environ["GPGV_LOG"], "w").write("\n".join(a))
sig, data = open(a[-2], "rb").read(), open(a[-1], "rb").read()
if a[:1] == ["--homedir"] and "--keyring" in a and sig == b"SIG " + hashlib.sha256(data).hexdigest().encode():
    print("[GNUPG:] NEWSIG\n[GNUPG:] GOODSIG 38F830AA8B59DF76 ZETA RAYS\n[GNUPG:] VALIDSIG 2DC70A1B49D5281382FA83A138F830AA8B59DF76")
    sys.exit(0)
print("[GNUPG:] BADSIG 38F830AA8B59DF76 ZETA RAYS")
sys.exit(1)
"""


def fake_sig(data):
    return b"SIG " + hashlib.sha256(data).hexdigest().encode()


SERVED = {}


class FakeHttps(urllib.request.BaseHandler):
    """download.zetarays.org over "https": SERVED[url] is bytes, ("redirect", to) or missing (404)."""
    handler_order = 100

    def https_open(self, req):
        found, headers = SERVED.get(req.full_url), email.message.Message()
        if found is None:
            raise urllib.error.HTTPError(req.full_url, 404, "Not Found", headers, io.BytesIO())
        if isinstance(found, tuple):
            headers["Location"] = found[1]
            resp = urllib.response.addinfourl(io.BytesIO(b""), headers, req.full_url, 302)
            resp.msg = "Found"
            return resp
        headers["Content-Length"] = str(len(found))
        resp = urllib.response.addinfourl(io.BytesIO(found), headers, req.full_url, 200)
        resp.msg = "OK"
        return resp


with tempfile.TemporaryDirectory() as d:
    gpgv = write(d, "gpgv", FAKE_GPGV, 0o755)
    keyring = write(d, "zeta-rays-archive-keyring.gpg", "key")
    os.environ["GPGV_LOG"] = os.path.join(d, "gpgv.log")
    saved = recovery_image.GPGV, recovery_image.KEYRING, https_only._OPENER, recovery_image._user_agent
    recovery_image.GPGV, recovery_image.KEYRING = gpgv, keyring
    recovery_image._user_agent = lambda: "ZETA-RAYS-test"
    data = SUMS.encode()
    check("signature: a good one is accepted", recovery_image.signed(data, fake_sig(data), keyring, gpgv))
    args = open(os.environ["GPGV_LOG"]).read().split("\n")
    check("signature: gpgv trusts only the ZETA RAYS keyring, from an empty home",
          args[0] == "--homedir" and args[args.index("--keyring") + 1] == keyring
          and args[-2].endswith("SHA256SUMS.gpg") and args[-1].endswith("SHA256SUMS")
          and not os.path.exists(args[1]), args)
    check("signature: another text with that signature is refused",
          not recovery_image.signed(data + b"x", fake_sig(data), keyring, gpgv))
    check("signature: an empty one is refused", not recovery_image.signed(data, b"", keyring, gpgv))
    check("signature: no keyring (no zeta-rays-release package), refused",
          not recovery_image.signed(data, fake_sig(data), os.path.join(d, "none.gpg"), gpgv))
    check("signature: no gpgv, refused", not recovery_image.signed(data, fake_sig(data), keyring,
                                                                      os.path.join(d, "no-gpgv")))
    check("the default keyring is the one of the APT source (hook 9993)",
          saved[1] == "/usr/share/keyrings/zeta-rays-archive-keyring.gpg"
          and saved[1] in open(os.path.join(ROOT, "live-build", "config", "hooks", "normal",
                                            "9993-zeta-apt-repo.hook.chroot")).read())
    check("gpgv is in the image", "\ngpgv\n" in open(os.path.join(ROOT, "live-build", "config", "package-lists",
                                                                   "zeta.list.chroot")).read())

    https_only._OPENER = urllib.request.build_opener(https_only.HttpsRedirects, FakeHttps)
    url, sig_url = recovery_image.sums_url("6.0"), recovery_image.signature_url("6.0")
    SERVED.update({url: data, sig_url: fake_sig(data)})
    check("fetch_sums: a signed list is read", recovery_image.fetch_sums("6.0") == sums)
    for label, served in (("no signature published", {sig_url: None}),
                          ("a wrong signature", {sig_url: fake_sig(b"other")}),
                          ("a list changed after signing", {url: data.replace(b"cd", b"00")})):
        before = dict(SERVED)
        for k, v in served.items():
            if v is None:
                SERVED.pop(k)
            else:
                SERVED[k] = v
        try:
            recovery_image.fetch_sums("6.0")
            check("fetch_sums refuses " + label, False)
        except recovery_image.Unsigned:
            check("fetch_sums refuses " + label, True)
        SERVED.clear()
        SERVED.update(before)
    SERVED[url] = ("redirect", "http://evil.example/SHA256SUMS")
    try:
        recovery_image.fetch_sums("6.0")
        check("fetch_sums: a redirect to plain http is refused", False)
    except OSError as e:
        check("fetch_sums: a redirect to plain http is refused", "https only" in str(e))
    SERVED[url] = ("redirect", "https://mirror.zetarays.org/SHA256SUMS")
    SERVED["https://mirror.zetarays.org/SHA256SUMS"] = data
    check("fetch_sums: a redirect that stays on https is followed", recovery_image.fetch_sums("6.0") == sums)
    iso = recovery_image.iso_url("6.0", "amd64", "zetarays-6.0-amd64-lite.iso")
    SERVED[iso] = ("redirect", "http://evil.example/zetarays-6.0-amd64-lite.iso")
    dest = os.path.join(d, "zetarays-6.0-amd64-lite.iso")
    reason = recovery_image.download(iso, dest, "00" * 32, 10)
    check("download: the image is never taken over plain http", "https only" in (reason or "")
          and not os.path.exists(dest) and not os.path.exists(dest + ".partial"), reason)
    recovery_image.GPGV, recovery_image.KEYRING, https_only._OPENER, recovery_image._user_agent = saved
helper = open(os.path.join(CHROOT, "usr", "libexec", "zeta-reinstall-image"), encoding="utf-8").read()
check("the root helper says when the list is not signed", "except image.Unsigned:" in helper
      and "info = image.check(lite=not full)" in helper)

# the release step that signs it (tools/apt/sign-sums.py, run by tools/sync-site.sh)
sync = open(os.path.join(ROOT, "tools", "sync-site.sh"), encoding="utf-8").read()
check("release: sync-site signs the SHA256SUMS it publishes", 'python3 "$ROOT/tools/apt/sign-sums.py" SHA256SUMS'
      in sync and sync.index("sign-sums.py") > sync.index('cp -f "$SITE/SHA256SUMS" SHA256SUMS'))
spec = importlib.util.spec_from_file_location("sign_sums", os.path.join(ROOT, "tools", "apt", "sign-sums.py"))
try:
    signer = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(signer)
except ImportError as e:                        # no "cryptography" here
    signer = None
    print("SKIP  the signing tool needs the cryptography package:", e)
if signer is not None:
    from cryptography.exceptions import InvalidSignature
    shipped = open(os.path.join(ROOT, "tools", "apt", "zeta-rays-archive-keyring.gpg"), "rb").read()
    check("release: the shipped keyring's key is the repository key",
          signer.keyring_fingerprint(shipped).hex().upper() == "2DC70A1B49D5281382FA83A138F830AA8B59DF76")

    def verify(data, armored, key):
        """A detached Ed25519 OpenPGP signature checked by hand (RFC 4880 5.2.4)."""
        lines = armored.strip().splitlines()
        packet = base64.b64decode("".join(l for l in lines[2:] if not l.startswith(("=", "-----"))))
        body = packet[2:] if packet[1] < 192 else packet[3:]
        hashed = int.from_bytes(body[4:6], "big")
        head = body[:6 + hashed]
        rest = body[6 + hashed:]
        unhashed = int.from_bytes(rest[:2], "big")
        left, rest = rest[2 + unhashed:2 + unhashed + 2], rest[4 + unhashed:]
        r_len = (int.from_bytes(rest[:2], "big") + 7) // 8
        r, rest = rest[2:2 + r_len], rest[2 + r_len:]
        s_ = rest[2:2 + (int.from_bytes(rest[:2], "big") + 7) // 8]
        digest = hashlib.sha512(data + head + b"\x04\xff" + len(head).to_bytes(4, "big")).digest()
        if body[0] != 4 or body[1] != 0x00 or digest[:2] != left:
            return False
        try:
            key.sk.public_key().verify(r.rjust(32, b"\0") + s_.rjust(32, b"\0"), digest)
            return True
        except InvalidSignature:
            return False

    with tempfile.TemporaryDirectory() as d:
        key = signer.Key(signer.Key.generate(), 1795177513)
        sums_path = write(d, "SHA256SUMS", SUMS)
        out = signer.sign(sums_path, key, now=1800000000)
        armored = open(out).read()
        check("release: SHA256SUMS.gpg written next to it, nothing else", out == sums_path + ".gpg"
              and sorted(os.listdir(d)) == ["SHA256SUMS", "SHA256SUMS.gpg"]
              and armored.startswith("-----BEGIN PGP SIGNATURE-----"))
        check("release: a valid signature of exactly those bytes", verify(SUMS.encode(), armored, key)
              and not verify(SUMS.encode() + b"\n", armored, key))
        key_dir = os.path.join(d, "repo-key")
        os.makedirs(key_dir)
        write(key_dir, "private-ed25519.pem", signer.Key.generate().decode())
        write(key_dir, "key.json", json.dumps({"created": 1795177513}))
        try:
            signer.load_key(key_dir)
            check("release: a key that is not the shipped one is refused", False)
        except ValueError:
            check("release: a key that is not the shipped one is refused", True)
check("space for the image", recovery_image.space_ok(6 * GB, 3 * GB) and not recovery_image.space_ok(4 * GB, 3 * GB))

with tempfile.TemporaryDirectory() as d:
    payload = os.urandom(300000)
    src = write(d, "src.iso", payload)
    url = "file://" + src
    good_sha = hashlib.sha256(payload).hexdigest()
    seen = []
    dest = os.path.join(d, "zetarays-6.0-amd64-lite.iso")
    check("download: size and SHA-256 right", recovery_image.download(url, dest, good_sha, len(payload),
                                                                      seen.append) is None
          and open(dest, "rb").read() == payload and seen and seen[-1] == 1.0)
    os.unlink(dest)
    check("download: wrong SHA-256 refused, nothing left",
          "SHA-256" in (recovery_image.download(url, dest, "00" * 32, len(payload)) or "")
          and os.listdir(d) == ["src.iso"], os.listdir(d))
    check("download: shorter than announced refused",
          "incomplete" in (recovery_image.download(url, dest, good_sha, len(payload) + 10) or "")
          and not os.path.exists(dest))
    check("download: longer than announced refused",
          "larger" in (recovery_image.download(url, dest, good_sha, len(payload) - 10) or "")
          and os.listdir(d) == ["src.iso"])

    stage = os.path.join(d, "recovery")
    os.makedirs(stage)
    saved = recovery_image.STAGE_DIR, recovery_image.ENTRY_FILE
    recovery_image.STAGE_DIR, recovery_image.ENTRY_FILE = stage, os.path.join(stage, "grub-entry.cfg")
    write(stage, "zetarays-6.0-amd64-lite.iso", b"x" * 10)
    check("staged: not without the entry", recovery_image.staged() is None)
    write(stage, "grub-entry.cfg", "menuentry\n")
    write(stage, "reinstall-state.json", "{}")
    check("staged: name and size", recovery_image.staged() == {"name": "zetarays-6.0-amd64-lite.iso", "size": 10})
    recovery_image.STAGE_DIR, recovery_image.ENTRY_FILE = saved

LIVE_GRUB = """source /boot/grub/config.cfg

menuentry "Try ZETA RAYS OS" --hotkey=t --class zeta-try {
	linux	/live/vmlinuz boot=live components quiet splash locales=en_US.UTF-8 keyboard-layouts=us hostname=zetarays username=zeta
	initrd	/live/initrd.img
}

menuentry "Install ZETA RAYS OS" --hotkey=i --class zeta-install {
	linux	/live/vmlinuz boot=live components quiet splash zeta-install
	initrd	/live/initrd.img
}
"""
boot = recovery_image.live_boot(LIVE_GRUB)
check("image boot entry: the first one", boot == ("/live/vmlinuz", "/live/initrd.img",
      "boot=live components quiet splash locales=en_US.UTF-8 keyboard-layouts=us hostname=zetarays username=zeta"),
      boot)
check("image boot entry: not a live image", recovery_image.live_boot("menuentry 'x' {\n\tlinux /vmlinuz root=/dev/sda\n"
                                                                   "\tinitrd /initrd.img\n}\n") is None
      and recovery_image.live_boot("") is None)
ISO = "/@/var/lib/zeta/recovery/zetarays-6.0-amd64-lite.iso"
entry = recovery_image.grub_entry("1234-abcd", ["btrfs"], ISO, *boot)
EXPECTED = """menuentry 'Reinstall ZETA RAYS keeping my files' --id zeta-reinstall --class zeta-reinstall {
	insmod part_gpt
	insmod part_msdos
	insmod btrfs
	insmod loopback
	insmod iso9660
	search --no-floppy --fs-uuid --set=root 1234-abcd
	loopback loop /@/var/lib/zeta/recovery/zetarays-6.0-amd64-lite.iso
	linux (loop)/live/vmlinuz boot=live components quiet splash locales=en_US.UTF-8 keyboard-layouts=us \
hostname=zetarays username=zeta findiso=/@/var/lib/zeta/recovery/zetarays-6.0-amd64-lite.iso zeta-reinstall
	initrd (loop)/live/initrd.img
}
"""
check("GRUB entry text", entry == EXPECTED, entry)
check("GRUB entry: its kernel words start the reinstall",
      reinstall.cmdline_flags(entry.split("linux (loop)", 1)[1].split("\n")[0])["reinstall"])
for bad_value, label in ((("1234; reboot", ["ext2"], ISO), "uuid"), (("u", ["ext2"], ISO + "'"), "quote"),
                         (("u", ["ext2 x"], ISO), "module"), (("u", ["ext2"], "/a b.iso"), "space")):
    try:
        recovery_image.grub_entry(*bad_value, *boot)
        check("GRUB entry refuses %s" % label, False)
    except ValueError:
        check("GRUB entry refuses %s" % label, True)
check("image names", recovery_image.NAME_RE.match("zetarays-6.0-amd64-lite.iso")
      and recovery_image.NAME_RE.match("zetarays-6.0.1-arm64.iso")
      and not recovery_image.NAME_RE.match("zetarays-6.0-amd64.iso.partial")
      and not recovery_image.NAME_RE.match("../zetarays-6.0-amd64.iso"))

# ------------------------------------------------------------ files of the image
script = os.path.join(CHROOT, "etc/grub.d/42_zeta_reinstall")
r = subprocess.run(["sh", script], capture_output=True, text=True)
check("GRUB script: executable, silent without the entry", os.access(script, os.X_OK)
      and r.returncode == 0 and r.stdout == "")
with tempfile.TemporaryDirectory() as d:
    text = open(script).read().replace("/var/lib/zeta/recovery/grub-entry.cfg", os.path.join(d, "e.cfg"))
    write(d, "s.sh", text)
    write(d, "e.cfg", EXPECTED)
    r = subprocess.run(["sh", os.path.join(d, "s.sh")], capture_output=True, text=True)
    check("GRUB script prints the entry", r.stdout == EXPECTED)
    os.unlink(os.path.join(d, "e.cfg"))
    os.symlink("/etc/passwd", os.path.join(d, "e.cfg"))
    r = subprocess.run(["sh", os.path.join(d, "s.sh")], capture_output=True, text=True)
    check("GRUB script ignores a link", r.stdout == "")
grub_cfg = open(os.path.join(ROOT, "live-build/config/bootloaders/grub-pc/grub.cfg")).read()
check("USB menu (UEFI): Repair entry with zeta-repair",
      'menuentry "Repair an installed ZETA RAYS"' in grub_cfg and "@APPEND_LIVE@ zeta-repair\n" in grub_cfg)
live_cfg = open(os.path.join(ROOT, "live-build/config/bootloaders/syslinux_common/live.cfg.in"), "rb").read()
check("USB menu (BIOS): Repair entry, same label bytes as the others",
      b"menu label \xff\xff^Repair an installed ZETA RAYS\n" in live_cfg and live_cfg.count(b"\xff\xff") == 4
      and b"append @APPEND_LIVE@ zeta-repair\n" in live_cfg)
unit = open(os.path.join(CHROOT, "etc/systemd/system/zeta-repair-console.service")).read()
check("console unit: only on the live system and only with the kernel words",
      "ConditionPathExists=/run/live/medium" in unit and "ConditionKernelCommandLine=|zeta-repair" in unit
      and "ConditionKernelCommandLine=|zeta-reinstall" in unit and "Before=display-manager.service" in unit)
wants = os.path.join(CHROOT, "etc/systemd/system/multi-user.target.wants/zeta-repair-console.service")
check("console unit enabled", os.readlink(wants) == "/etc/systemd/system/zeta-repair-console.service")
policy = open(os.path.join(CHROOT, "usr/share/polkit-1/actions/org.zetarays.reinstall-image.policy")).read()
check("PolicyKit: the helper, a password every time", "/usr/libexec/zeta-reinstall-image" in policy
      and "<allow_active>auth_admin</allow_active>" in policy)

# ------------------------------------------------------------ the CLI's file work
loader = importlib.machinery.SourceFileLoader("zeta_reinstall_cli", os.path.join(CHROOT, "usr/local/bin/zeta-reinstall"))
spec = importlib.util.spec_from_loader("zeta_reinstall_cli", loader)
cli = importlib.util.module_from_spec(spec)
loader.exec_module(cli)
with tempfile.TemporaryDirectory() as d:
    cli.TARGET = os.path.join(d, "t")
    src = os.path.join(d, "s")
    for top in ("proc", "tmp", "usr", "home"):
        os.makedirs(os.path.join(src, top))
    os.chmod(os.path.join(src, "tmp"), 0o1777)
    os.symlink("usr/lib", os.path.join(src, "lib"))
    os.makedirs(os.path.join(cli.TARGET, "usr"))
    os.makedirs(os.path.join(cli.TARGET, "home/anna"))
    cli.make_missing_folders(src)
    check("missing top folders made, links and existing ones untouched",
          sorted(os.listdir(cli.TARGET)) == ["home", "proc", "tmp", "usr"]
          and oct(os.stat(os.path.join(cli.TARGET, "tmp")).st_mode & 0o7777) == "0o1777"
          and os.listdir(os.path.join(cli.TARGET, "home")) == ["anna"])
    write(cli.TARGET, "usr/lib/systemd/system/ssh.service", "[Unit]\n")
    os.makedirs(os.path.join(cli.TARGET, "etc/systemd/system/multi-user.target.wants"))
    cli.restore_links({"multi-user.target.wants/ssh.service": "/lib/systemd/system/ssh.service",
                       "multi-user.target.wants/gone.service": "/lib/systemd/system/gone.service",
                       "sockets.target.wants/x.socket": "/lib/systemd/system/x.socket",
                       "cups.service": "/dev/null"})
    base = os.path.join(cli.TARGET, "etc/systemd/system")
    check("CLI restores the services turned on by hand",
          os.readlink(os.path.join(base, "multi-user.target.wants/ssh.service")) == "/lib/systemd/system/ssh.service"
          and os.readlink(os.path.join(base, "cups.service")) == "/dev/null"
          and not os.path.lexists(os.path.join(base, "multi-user.target.wants/gone.service"))
          and not os.path.lexists(os.path.join(base, "sockets.target.wants")))
    check("CLI id map: saved numbers come back as numbers",
          cli.id_map_of({"id_map": {"uid": {"998": 996}, "gid": {}}},
                        {"accounts": ({}, {"uid": {998: 1}, "gid": {5: 6}}, [])})
          == {"uid": {998: 996}, "gid": {5: 6}})

print("\n%d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
