#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS in-place upgrade (runs on the installed system, as root).

Started by the .run file (tools/upgrade/stub.sh) after it has checked and
unpacked its payload into a temporary folder:

    python3 -I zeta_upgrade.py --bundle DIR [--dry-run] [--yes] [--gui] [--lang it]

Steps (each one stops before changing anything if something is wrong):
  1. checks: ZETA RAYS FROM (or TO, re-run), architecture, not the live
     session, free space, network, no other package manager running
  2. backup of every file that will be replaced or removed into
     /var/backups/zeta-rays-FROM-DATE/ (+ the list of new files and
     rollback.sh, which puts everything back)
  3. apt-get update, the packages new in TO, the pending Debian updates
  4. the ZETA RAYS files (/etc files changed by the user are kept: the new
     version goes next to them as FILE.dpkg-dist), the Ollama runtime, the
     new version number
  5. what the build hooks do for those files: services, translations,
     schemas, icon and menu caches, precompiled Python, legal documents
  6. summary, log in /var/log/zeta-rays-upgrade.log, restart

If step 4 fails, the ZETA RAYS files are put back at once (packages
installed by apt stay). Running it again is safe: unchanged files are
skipped and an interrupted run resumes with the same backup.

Test options (no root needed, nothing outside DIR is touched):
    --root DIR     treat DIR as the system root; apt, systemctl and the
                   other system commands are only printed
"""
import argparse
import fcntl
import hashlib
import json
import os
import re
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tarfile
import time

# ------------------------------------------------------------ texts

IT = {}
LANG = "en"


def _(text):
    """The user's language (English or Italian, from the bundle's table)."""
    if LANG == "it":
        return IT.get(text, text)
    return text


# ------------------------------------------------------------ helpers

class Failure(Exception):
    """A step failed: the message is already translated."""


class Ctx:
    root = "/"
    test = False
    dry = False
    log = None
    bundle = ""
    m = {}
    system = ""          # the release this computer had before the upgrade


C = Ctx()


def R(path):
    """A system path inside the root (the real one, or the test folder)."""
    if C.root == "/":
        return path
    return os.path.join(C.root, path.lstrip("/"))


def say(text="", detail=""):
    line = text + (" " + detail if detail else "")
    try:
        print(line, flush=True)
    except OSError:          # the terminal window was closed: the log goes on
        pass
    log_line(line)


def log_line(line):
    if C.log:
        C.log.write(time.strftime("%Y-%m-%d %H:%M:%S ") + line + "\n")
        C.log.flush()


def head(n, text):
    say()
    say("== %s. %s" % (n, text))


def file_sha(path):
    try:
        st = os.lstat(path)
    except OSError:
        return None
    if stat.S_ISLNK(st.st_mode):
        return hashlib.sha256(("link:" + os.readlink(path)).encode()).hexdigest()
    if not stat.S_ISREG(st.st_mode):
        return "not-a-file"
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def run(cmd, check=False, quiet=False, env=None, stdin=None):
    """Run a system command, its output shown and logged. In test mode
    (--root) it is only printed. Returns the exit code."""
    shown = " ".join(cmd)
    if C.test:
        log_line("[test mode, not run] " + shown)
        if not quiet:
            print("   [test mode, not run] " + shown)
        return 0
    log_line("$ " + shown)
    e = dict(os.environ, LC_ALL="C.UTF-8") if env is None else env
    try:
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=e,
                             stdin=stdin if stdin is not None else subprocess.DEVNULL,
                             text=True, errors="replace")
    except OSError as err:
        log_line("  %s" % err)
        if check:
            raise Failure(_("Command failed: {cmd}").format(cmd=shown))
        return 127
    for line in p.stdout:
        line = line.rstrip("\n")
        log_line("  " + line)
        if not quiet:
            print("   " + line, flush=True)
    rc = p.wait()
    if rc != 0:
        log_line("  exit code %d" % rc)
        if check:
            raise Failure(_("Command failed: {cmd}").format(cmd=shown))
    return rc


def capture(cmd):
    """Output of a read-only query ("" in test mode or when it fails)."""
    if C.test:
        return ""
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=600,
                              env=dict(os.environ, LC_ALL="C.UTF-8")).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def os_release():
    data = {}
    try:
        with open(R("/etc/os-release"), encoding="utf-8") as f:
            for line in f:
                if "=" in line and not line.startswith("#"):
                    k, v = line.strip().split("=", 1)
                    data[k] = v.strip().strip('"')
    except OSError:
        pass
    return data


def accepted():
    """The releases whose computers this file upgrades (FROM first)."""
    return C.m.get("accepts") or [C.m["from"]]


def system_version():
    """The release the computer had before this upgrade: os-release, or,
    once the upgrade wrote the new number (a resumed or repeated run), the
    one the first run recorded."""
    have = os_release().get("VERSION_ID", "")
    if have == C.m["to"]:
        have = load_state().get("system_from", have)
    return have


def version_key(v):
    try:
        return tuple(int(x) for x in v.split("."))
    except ValueError:
        return ()


def human(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return ("%d %s" % (n, unit)) if unit == "B" else ("%.1f %s" % (n, unit))
        n /= 1024.0
    return str(n)


# ------------------------------------------------------------ protected data
#
# The upgrade only ever writes the system files listed in its manifest (under
# /usr, /etc and /var/lib/zeta), never anything in the users' folders. These
# rules make that a checked guarantee instead of a property of the code:
#   - no planned write, removal or backup may fall under a protected root;
#     if one does, the upgrade stops before changing anything;
#   - the data folders named in the manifest ("protected_data") and in
#     /etc/zeta/protected-paths (one absolute path per line, for the
#     computer's own) are recorded before the upgrade (names, sizes, dates,
#     permissions, owners, and a fingerprint of the start and end of each
#     file) and compared afterwards: any difference is reported loudly;
#   - a folder that is not there (a NAS that is switched off or unmounted)
#     is noted and the upgrade goes on: it never touches it either way;
#   - a folder that is there but cannot be read completely stops the
#     upgrade: without the "before" record, nothing could prove it intact.

PROTECTED_ROOTS = ("/home", "/root", "/srv", "/mnt", "/media", "/run/media")
PROTECTED_LIST = "/etc/zeta/protected-paths"
KEEP_LIST = "/etc/zeta/upgrade-keep"
# Settings that belong to the person who runs the computer, whatever the
# bundle carries: the firewall rules they added (ufw, /etc/nftables.d), the
# SSH server (its port stays 22 or whatever they chose) and the two lists of
# this computer. Treated as if /etc/zeta/upgrade-keep named them: never
# replaced or removed, a new version only goes next to them (.dpkg-dist,
# which neither sshd_config.d/*.conf nor nftables.d/*.nft picks up).
ALWAYS_KEEP = ("/etc/ufw/user.rules", "/etc/ufw/user6.rules", "/etc/nftables.d", "/etc/ssh",
               PROTECTED_LIST, KEEP_LIST)
# Files compared before and after the upgrade: the ones above plus how the
# data disks are mounted and shared and the media servers' settings
# (PROTECTED_SYSTEM). Any difference is reported loudly.
WATCHED_SETTINGS = ALWAYS_KEEP + ("/etc/ufw/before.rules", "/etc/ufw/after.rules", "/etc/default/ufw",
                                  "/etc/ufw/ufw.conf")
NETWORK_FS = ("nfs", "nfs4", "cifs", "smb3", "smbfs", "fuse.sshfs", "sshfs", "9p",
              "glusterfs", "ceph", "davfs", "fuse.rclone", "virtiofs", "fuse.gvfsd-fuse")
FINGERPRINT = 64 * 1024        # bytes read from the start and the end of each file


# What the disks and the media servers depend on: how data disks are mounted
# and shared, and the settings, databases and libraries of the media
# servers. The upgrade never writes there either, whatever its manifest
# says (their packages are also held during apt, see media_hold).
PROTECTED_SYSTEM = (
    "/etc/fstab", "/etc/crypttab", "/etc/exports", "/etc/exports.d", "/etc/samba",
    "/etc/auto.master", "/etc/auto.master.d", "/etc/nfs.conf", "/etc/nfs.conf.d",
    "/var/lib/plexmediaserver", "/usr/lib/plexmediaserver", "/etc/default/plexmediaserver",
    "/etc/systemd/system/plexmediaserver.service", "/etc/systemd/system/plexmediaserver.service.d",
    "/var/lib/jellyfin", "/var/cache/jellyfin", "/var/log/jellyfin", "/etc/jellyfin",
    "/usr/lib/jellyfin", "/usr/share/jellyfin", "/etc/default/jellyfin",
    "/etc/systemd/system/jellyfin.service", "/etc/systemd/system/jellyfin.service.d",
    "/var/lib/emby", "/opt/emby-server", "/etc/emby-server.conf",
)
MEDIA_PACKAGES = ("plexmediaserver*", "jellyfin*", "emby-server*")
# Mount points that belong to the system itself: any other line of
# /etc/fstab is a data disk (a NAS, a second disk for films or backups)
SYSTEM_MOUNTS = ("/", "/boot", "/boot/efi", "/efi", "/home", "/var", "/var/log", "/var/tmp",
                 "/tmp", "/usr", "/opt", "/root", "/srv", "/mnt", "/media", "/swap")
NOT_DISKS = ("swap", "tmpfs", "proc", "sysfs", "devpts", "devtmpfs", "efivarfs", "securityfs",
             "cgroup", "cgroup2", "debugfs", "tracefs", "mqueue", "hugetlbfs", "configfs", "fusectl",
             "pstore", "bpf", "autofs", "ramfs", "overlay", "squashfs", "binfmt_misc")
AUTO_LIMIT = 300000            # items recorded for a data disk found in /etc/fstab


def under_protected(path):
    p = os.path.normpath("/" + path.lstrip("/"))
    if any(p == r or p.startswith(r + "/") for r in PROTECTED_ROOTS + PROTECTED_SYSTEM):
        return True
    # mount units: systemd's other way of mounting a data disk
    return p.startswith("/etc/systemd/system/") and p.endswith((".mount", ".automount"))


def _unescape(field):
    """fstab writes a space as \\040 (and a tab as \\011)."""
    return re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), field)


def fstab_entries():
    """[(source, mount point, filesystem type, options)] of /etc/fstab."""
    out = []
    for line in _read(R("/etc/fstab")).splitlines():
        f = line.split("#", 1)[0].split()
        if len(f) < 3:
            continue
        target = _unescape(f[1])
        if not target.startswith("/"):
            continue                    # swap, none
        out.append((_unescape(f[0]), os.path.normpath(target), f[2], f[3] if len(f) > 3 else "defaults"))
    return out


def data_mounts():
    """The data disks of /etc/fstab (not the system's own mount points),
    without the ones mounted only by hand (noauto)."""
    return [e for e in fstab_entries()
            if e[1] not in SYSTEM_MOUNTS and e[2] not in NOT_DISKS
            and "noauto" not in e[3].split(",") and not e[1].startswith(("/proc", "/sys", "/dev", "/run"))]


def source_present(source):
    """True/False for a local disk (by UUID, LABEL, device...), None when it
    cannot be known (a network share, a special filesystem)."""
    kinds = {"UUID": "by-uuid", "LABEL": "by-label", "PARTUUID": "by-partuuid", "PARTLABEL": "by-partlabel"}
    key, sep, value = source.partition("=")
    if sep and key in kinds:
        value = value.strip('"')
        if key == "LABEL":
            value = value.replace(" ", "\\x20")
        return os.path.exists(R("/dev/disk/%s/%s" % (kinds[key], value)))
    if source.startswith("/dev/"):
        return os.path.exists(R(source))
    return None


def is_mounted(path):
    """From /proc/self/mounts of the system being upgraded (in test mode,
    the copy under the test root)."""
    for line in _read(R("/proc/self/mounts")).splitlines():
        f = line.split()
        if len(f) >= 2 and os.path.normpath(_unescape(f[1])) == path:
            return True
    return False


def fstab_problems():
    """A data disk that is connected but not mounted makes every file saved
    in its folder land on the system disk (and fill it); two lines for the
    same folder make systemd ignore one of them. Both stop the upgrade
    with the exact reason; a disk that is simply not connected is only noted."""
    problems = []
    seen = {}
    for source, target, fstype, _opts in fstab_entries():
        if fstype in ("swap",) or target in ("none",):
            continue
        if target in seen and source != seen[target]:
            problems.append(_("/etc/fstab lists {path} twice ({first} and {second}): the system uses only one line, so the disk may never be mounted there. Keep only the right line (make a copy of the file first) and run the upgrade again.").format(
                path=target, first=seen[target], second=source))
        seen.setdefault(target, source)
    for source, target, fstype, _opts in data_mounts():
        if is_mounted(target):
            continue
        present = source_present(source)
        if present:
            problems.append(_("The disk for {path} ({source}) is connected but not mounted: whatever is saved in {path} goes to the system disk. Mount it (sudo mount {path}) and run the upgrade again.").format(
                path=target, source=source))
        else:
            say("   " + _("Data disk {path} ({source}) is not connected now: it is not touched either way").format(
                path=target, source=source))
    return problems


def keep_paths():
    """System settings files this computer keeps as they are
    (/etc/zeta/upgrade-keep, one path or folder per line, # for comments):
    the new version is only saved next to them (.dpkg-dist). Only /etc:
    the system's own programs must match the release."""
    paths = list(ALWAYS_KEEP)
    for line in _read(R(KEEP_LIST)).splitlines():
        line = line.split("#", 1)[0].strip()
        if line.startswith("/etc/"):
            paths.append(os.path.normpath(line))
    return paths


def settings_record():
    """{path: sha256} of the person's own settings (WATCHED_SETTINGS and the
    /etc entries of PROTECTED_SYSTEM): files, and the files inside those
    folders. Only names and checksums, read before and after the upgrade."""
    out = {}
    for top in WATCHED_SETTINGS + tuple(p for p in PROTECTED_SYSTEM if p.startswith("/etc/")):
        real = R(top)
        if os.path.isdir(real) and not os.path.islink(real):
            for base, dirs, files in os.walk(real):
                dirs.sort()
                for fn in sorted(files):
                    full = os.path.join(base, fn)
                    out["/" + os.path.relpath(full, R("/"))] = file_sha(full)
        elif os.path.lexists(real):
            out[top] = file_sha(real)
    return out


def settings_compare(before):
    """The person's settings files that differ from the record (changed,
    gone or new); each one is reported."""
    now = settings_record()
    diff = sorted(p for p in set(before) | set(now) if before.get(p) != now.get(p))
    if diff:
        for p in diff:
            say("   !!! " + _("Changed during the upgrade, check it: {path}").format(path=p))
    else:
        say("   " + _("Firewall, SSH, disks and media server settings: unchanged ({n} files)").format(n=len(before)))
    return diff


def is_kept(path, kept):
    return any(path == k or path.startswith(k + "/") for k in kept)


def protected_paths():
    paths = list(C.m.get("protected_data", []))
    for line in _read(R(PROTECTED_LIST)).splitlines():
        line = line.split("#", 1)[0].strip()
        if line.startswith("/") and line not in paths:
            paths.append(os.path.normpath(line))
    return paths


def auto_protected_paths(explicit):
    """The mounted data disks of /etc/fstab not already listed: recorded too,
    by names, sizes, dates and owners (no fingerprint: a disk can hold
    millions of files)."""
    return [target for _s, target, _t, _o in data_mounts()
            if target not in explicit and is_mounted(target)]


def _real_system_path(path):
    """Where a system path really leads on this computer (a parent folder
    such as /usr/local or /opt may be a link into /home)."""
    real = os.path.realpath(R(path))
    if C.root != "/":
        root = os.path.realpath(C.root)
        real = "/" + os.path.relpath(real, root) if real.startswith(root) else real
    return real


def guard_plan(actions, removals):
    """Stops the upgrade if anything it would write, remove or copy falls
    under a protected root, by its name or by where it really leads."""
    bad = sorted(p for p in list(actions) + list(removals) + list(VERSION_FILES)
                 if under_protected(p) or under_protected(_real_system_path(p)))
    if bad:
        raise Failure(_("Safety stop: the upgrade would touch a protected folder ({paths}). Nothing was changed.").format(
            paths=", ".join(bad[:5])))


def mount_of(path):
    """(mount point, source, filesystem type) of the filesystem holding path."""
    out = capture(["findmnt", "-n", "-o", "TARGET,SOURCE,FSTYPE", "-T", path]).split()
    return tuple(out[:3]) if len(out) >= 3 else ("?", "?", "?")


def _fingerprint(path, size):
    """First and last 64 KB. Opened without following a link and without
    waiting (a file swapped for a link to a pipe must not hang the upgrade)."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    fd = os.open(path, flags)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return "not-a-file"
        h = hashlib.sha256()
        with os.fdopen(fd, "rb", closefd=False) as f:
            h.update(f.read(FINGERPRINT))
            if size > 2 * FINGERPRINT:
                f.seek(size - FINGERPRINT)
                h.update(f.read(FINGERPRINT))
        return h.hexdigest()[:32]
    finally:
        os.close(fd)


class TooLarge(Exception):
    pass


def inventory(top, fingerprint=True, limit=None):
    """Everything under top, without following symbolic links and without
    leaving its filesystem: {relative path: [type, size, mtime_ns, mode, uid,
    gid, fingerprint]}. Raises OSError if anything cannot be read, TooLarge
    past limit items. Without fingerprint the file contents are not read."""
    items = {}
    dev = os.lstat(top).st_dev
    stack = [top]
    while stack:
        d = stack.pop()
        with os.scandir(d) as it:
            for e in it:
                try:
                    st = e.stat(follow_symlinks=False)
                except FileNotFoundError:
                    continue            # gone while being read (a temporary file)
                rel = os.path.relpath(e.path, top)
                if stat.S_ISDIR(st.st_mode):
                    items[rel] = ["d", 0, 0, st.st_mode, st.st_uid, st.st_gid, ""]
                    if st.st_dev == dev:
                        stack.append(e.path)
                elif stat.S_ISREG(st.st_mode):
                    try:
                        fp = _fingerprint(e.path, st.st_size) if fingerprint else ""
                    except FileNotFoundError:
                        continue
                    items[rel] = ["f", st.st_size, st.st_mtime_ns, st.st_mode, st.st_uid, st.st_gid, fp]
                elif stat.S_ISLNK(st.st_mode):
                    items[rel] = ["l", 0, 0, st.st_mode, st.st_uid, st.st_gid, os.readlink(e.path)]
                else:
                    items[rel] = ["o", 0, 0, st.st_mode, st.st_uid, st.st_gid, ""]
                if limit and len(items) > limit:
                    raise TooLarge(top)
    return items


def protect_before():
    """Records the protected folders. Returns {path: record}; raises Failure
    when a folder that is present cannot be read completely."""
    records = {}
    explicit = protected_paths()
    for top in explicit + auto_protected_paths(explicit):
        light = top not in explicit
        real = os.path.realpath(R(top))        # a listed link is checked where it leads
        if not os.path.isdir(real):
            records[top] = {"present": False}
            say("   " + _("Protected data: {path} is not present now (for example a NAS that is off): it is not touched either way").format(path=top))
            continue
        target, source, fstype = mount_of(real)
        try:
            items = inventory(real, fingerprint=not light, limit=AUTO_LIMIT if light else None)
        except TooLarge:
            records[top] = {"present": True, "real": real, "mount": target, "source": source,
                            "fstype": fstype, "too_large": True}
            say("   " + _("Data disk {path}: more than {n} items, only checked to stay mounted (it is never written)").format(
                path=top, n=AUTO_LIMIT))
            continue
        except OSError as e:
            raise Failure(_("Safety stop: {path} cannot be read completely ({error}), so its integrity could not be checked after the upgrade. Nothing was changed: check the disk or the NAS connection and try again.").format(
                path=top, error=e))
        files = [v for v in items.values() if v[0] == "f"]
        records[top] = {"present": True, "real": real, "mount": target, "source": source, "fstype": fstype,
                        "network": fstype in NETWORK_FS, "light": light, "items": items}
        say("   " + _("Protected data: {path}, {files} files, {size} ({kind} {fstype} mounted on {mount})").format(
            path=top, files=len(files), size=human(sum(v[1] for v in files)),
            kind=_("network filesystem") if fstype in NETWORK_FS else _("local filesystem"),
            fstype=fstype, mount=target))
    return records


def protect_after(records, where):
    """Compares the protected folders with the record. Returns the problems
    (also written to the log and next to the backup)."""
    problems = []
    for top, rec in records.items():
        if not rec.get("present"):
            continue
        real = rec.get("real") or os.path.realpath(R(top))
        now_mount = mount_of(real if os.path.isdir(real) else os.path.dirname(real))[0]
        if rec.get("mount") not in (None, "?") and now_mount != rec["mount"]:
            # the filesystem it was on is not mounted any more (a NAS switched
            # off, leaving its empty mount point): unreachable, not damaged
            say("   " + _("Protected data: {path} is no longer reachable (disconnected?): check it again with zeta-upgrade-verify").format(path=top))
            continue
        if not os.path.isdir(real):
            # same filesystem, folder gone: that is a loss
            problems.append(_("{path}: the folder is gone").format(path=top))
            continue
        if rec.get("too_large"):
            say("   " + _("Data disk still mounted: {path}").format(path=top))
            continue
        try:
            now = inventory(real, fingerprint=not rec.get("light"))
        except OSError as e:
            problems.append("%s: %s" % (top, e))
            continue
        before = rec["items"]
        gone = sorted(set(before) - set(now))
        changed = sorted(p for p in set(before) & set(now) if before[p] != now[p])
        if gone or changed:
            problems.append(_("{path}: {gone} missing, {changed} changed (first: {first})").format(
                path=top, gone=len(gone), changed=len(changed), first=(gone + changed)[0]))
        else:
            say("   " + _("Protected data intact: {path} ({n} items unchanged)").format(path=top, n=len(before)))
    for p in problems:
        say("   !!! " + _("PROTECTED DATA CHANGED ({where}): {problem}").format(where=where, problem=p))
    return problems


def resumed_records():
    """The record of the first, interrupted run, when this run resumes it:
    recording again now would take whatever the first run did as the
    "before" and could call damaged data intact."""
    st = load_state()
    if st.get("status") not in ("in-progress", "failed") or not st.get("backup"):
        return None
    path = os.path.join(R(st["backup"]), "protected-before.json")
    try:
        with open(path, encoding="utf-8") as f:
            records = json.load(f)
    except (OSError, ValueError):
        return None
    say("   " + _("Protected data: using the record made before the interrupted run"))
    return records


def save_records(bk, records):
    """The record next to the backup, read by zeta-upgrade-verify to check
    the folders again later (for example once the NAS is back)."""
    path = os.path.join(bk.real, "protected-before.json")
    if os.path.exists(path):
        return                      # the first run's record is the one that counts
    with open(path, "w", encoding="utf-8") as f:
        json.dump(records, f)
    os.chmod(path, 0o600)


# ------------------------------------------------------------ 1. checks

def checks(args):
    m = C.m
    problems = []
    rel = os_release()
    have = rel.get("VERSION_ID", "")
    if rel.get("ID") != "zeta":
        problems.append(_("This is not ZETA RAYS OS (/etc/os-release)."))
    elif have not in accepted() + [m["to"]]:
        problems.append(_("This upgrade is for ZETA RAYS {old}: this system is {have}.").format(
            old=", ".join(accepted()), have=have or "?"))
    say("   " + _("System: ZETA RAYS {version}").format(version=have or "?"))

    arch = capture(["dpkg", "--print-architecture"]).strip() or args.arch or m["arch"]
    if arch != m["arch"]:
        problems.append(_("This file is for {want} computers, this one is {have}: use the {have} file.").format(
            want=m["arch"], have=arch))
    say("   " + _("Architecture: {arch}").format(arch=arch))

    if os.path.isdir(R("/run/live/medium")) or "boot=live" in _read(R("/proc/cmdline")):
        problems.append(_("This is the live session (USB stick): install ZETA RAYS first, or upgrade the installed system."))

    problems += fstab_problems()

    need = m["space_needed"]
    free = shutil.disk_usage(R("/") if os.path.exists(R("/")) else "/").free
    var_free = shutil.disk_usage(R("/var")).free if os.path.isdir(R("/var")) else free
    say("   " + _("Free space: {free} (needed about {need})").format(free=human(min(free, var_free)), need=human(need)))
    if min(free, var_free) < need:
        problems.append(_("Not enough free space: {need} needed, {free} free.").format(
            need=human(need), free=human(min(free, var_free))))

    if not C.test and not args.no_apt:
        if network_ok():
            say("   " + _("Network: the package servers answer"))
        else:
            problems.append(_("No connection to the package servers (deb.debian.org): connect to the internet and try again."))
        busy = package_manager_busy()
        if busy:
            problems.append(_("Another program is installing software ({what}): wait until it finishes.").format(what=busy))
        audit = capture(["dpkg", "--audit"]).strip()
        if audit:
            say("   " + _("Note: some packages are not fully configured; the upgrade completes them first."))
            log_line(audit)
    elif C.test:
        say("   " + _("Test mode: network and package checks skipped"))
    return problems


def _read(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def network_ok():
    hosts = set()
    for path in ("/etc/apt/sources.list.d/debian.sources", "/etc/apt/sources.list"):
        for m in re.finditer(r"https?://([A-Za-z0-9.-]+)", _read(R(path))):
            hosts.add(m.group(1))
    hosts = sorted(hosts) or ["deb.debian.org"]
    for host in hosts[:3]:
        try:
            with socket.create_connection((host, 80), timeout=8):
                return True
        except OSError:
            continue
    return False


def package_manager_busy():
    for lock in ("/var/lib/dpkg/lock-frontend", "/var/lib/dpkg/lock", "/var/lib/apt/lists/lock"):
        try:
            fd = os.open(lock, os.O_RDWR)
        except OSError:
            continue
        try:
            fcntl.lockf(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            fcntl.lockf(fd, fcntl.LOCK_UN)
        except OSError:
            return lock
        finally:
            os.close(fd)
    return ""


# ------------------------------------------------------------ plan

def plan_files():
    """What happens to each file: same, new, replace, conflict, kept-deleted,
    invalid, held (listed in /etc/zeta/upgrade-keep); and to each file
    ZETA RAYS no longer ships: remove, keep."""
    actions = {}
    kept = keep_paths()
    for path, e in sorted(C.m["files"].items()):
        cur = file_sha(R(path))
        if cur == e["sha256"]:
            act = "same"
        elif cur == "not-a-file" or (os.path.isdir(R(path)) and not os.path.islink(R(path))):
            act = "invalid"
        elif e["policy"] in ("zeta", "skel"):
            act = "new" if cur is None else "replace"
        else:
            # /etc: like dpkg with a conffile. When the release did not
            # change the file, whatever this computer has stays as it is.
            shipped_before, unchanged = conffile_history(e)
            if cur is None:
                act = "new" if not shipped_before else ("keep" if unchanged else "kept-deleted")
            elif cur in e.get("old", []):
                act = "replace"
            else:
                act = "keep" if unchanged else "conflict"
        if act in ("new", "replace") and path.startswith("/etc/") and is_kept(path, kept):
            act = "held"
        actions[path] = act
    removals = {}
    for path, e in sorted(C.m.get("remove", {}).items()):
        cur = file_sha(R(path))
        if cur is None:
            continue
        owned = e["policy"] == "zeta" and ("shipped" not in e or C.system not in accepted()
                                           or C.system in e["shipped"])
        if (owned or cur in e.get("old", [])) and not is_kept(path, kept):
            removals[path] = "remove"
        else:
            removals[path] = "keep"
    return actions, removals


def conffile_history(e):
    """(shipped before, unchanged by this release) for an /etc file, judged
    by the release of this computer when the manifest records each
    release's copy ("shipped"), else by FROM. A computer of this very
    release (a repair, a reinstalled package) shipped it as it is."""
    if C.system and C.system == C.m.get("to"):
        return True, True
    shipped = e.get("shipped")
    if shipped is not None and C.system in accepted():
        was = shipped.get(C.system)
        return was is not None, was == e["sha256"]
    return bool(e.get("shipped_before")), e["sha256"] in e.get("old", [])


def plan_retired():
    """Packages the lists of this computer's release had and this release
    no longer has, that are installed and not held: removed after the
    update when nothing else needs them (packages_step)."""
    names = C.m["packages"].get("retired", {}).get(C.system, [])
    if C.test or not names:
        return list(names)
    out = capture(["dpkg-query", "-W", "-f=${Package} ${db:Status-Abbrev}\n"] + names)
    return [l.split()[0] for l in out.splitlines() if len(l.split()) > 1 and l.split()[1].startswith("ii")]


def plan_packages():
    """New packages of the release not installed yet."""
    want = C.m["packages"]["new"]
    if C.test or not want:
        return list(want), []
    out = capture(["dpkg-query", "-W", "-f=${Package} ${db:Status-Status}\n"] + want)
    installed = {l.split()[0] for l in out.splitlines() if l.endswith(" installed")}
    missing = [p for p in want if p not in installed]
    return missing, sorted(installed)


def plan_ollama():
    o = C.m.get("ollama")
    if not o:
        return None
    cur = file_sha(R("/usr/bin/ollama"))
    return None if cur == o["binary_sha256"] else o


def plan_hyprland():
    h = C.m.get("hyprland")
    if not h:
        return None
    cur = capture(["dpkg-query", "-W", "-f=${Version}", "hyprland"]).strip()
    return None if cur == h["version"] else h


# ------------------------------------------------------------ output of the plan

def show_plan(actions, removals, missing, already, ollama, hypr, upgradable, retired):
    m = C.m
    count = {}
    for a in actions.values():
        count[a] = count.get(a, 0) + 1
    say("   " + _("ZETA RAYS files: {new} new, {changed} changed, {same} already up to date").format(
        new=count.get("new", 0), changed=count.get("replace", 0), same=count.get("same", 0)))
    for path, a in actions.items():
        if a == "new":
            log_line("   new      " + path)
        elif a == "replace":
            log_line("   replace  " + path)
    if C.dry:
        for path, a in actions.items():
            if a in ("new", "replace"):
                print("     %-8s %s" % ("+" if a == "new" else "~", path))
    conflicts = [p for p, a in actions.items() if a == "conflict"]
    if conflicts:
        say("   " + _("Settings files changed on this computer: kept as they are, the new version is saved next to them (.dpkg-dist):"))
        for p in conflicts:
            say("     " + p)
    held = [p for p, a in actions.items() if a == "held"]
    if held:
        say("   " + _("Kept as they are, as /etc/zeta/upgrade-keep asks (the new version is saved next to them, .dpkg-dist):"))
        for p in held:
            say("     " + p)
    if actions.get(FIREWALL_FILE) in ("conflict", "held") and m.get("firewall_note"):
        # the firewall file stays the person's; the features that need the
        # new rules must know they are not there (5.0: phone link, hotspot)
        say("   " + _("Your firewall file {path} stays as it is. The phone link and the hotspot need the rules of the new version ({path}.dpkg-dist): until you add them, leave those two off.").format(
            path=FIREWALL_FILE))
    for p, a in actions.items():
        if a == "kept-deleted":
            say("   " + _("Not restored (deleted on this computer): {path}").format(path=p))
        elif a == "invalid":
            say("   " + _("Skipped (a folder or special file is in the way): {path}").format(path=p))
    for p, a in removals.items():
        if a == "remove":
            say("   " + _("No longer part of ZETA RAYS, removed (a copy is kept): {path}").format(path=p))
        else:
            say("   " + _("No longer part of ZETA RAYS, kept because it was changed: {path}").format(path=p))
    if missing:
        say("   " + _("New packages: {names}").format(names=" ".join(missing)))
    else:
        say("   " + _("New packages: none missing"))
    if retired:
        say("   " + _("Packages no longer part of ZETA RAYS (removed if nothing else needs them): {names}").format(
            names=" ".join(retired)))
    if upgradable is not None:
        say("   " + _("Pending Debian updates: {n}").format(n=upgradable))
    if hypr:
        say("   " + _("Hyprland: {version} with title bars rebuilt").format(version=hypr["version"]))
    if ollama:
        say("   " + _("AI engine (Ollama): updated to the version of ZETA RAYS {version}").format(version=m["to"]))
    else:
        say("   " + _("AI engine (Ollama): already up to date"))
    units = m.get("units", {})
    if any(units.get(k) for k in units):
        say("   " + _("Services: {list}").format(list=", ".join(
            "%s %s" % (k, u) for k in sorted(units) for u in units[k])))
    say("   " + _("Version: {old} -> {new}").format(old=os_release().get("VERSION_ID", "?"), new=m["to"]))


FIREWALL_FILE = "/etc/nftables.conf"


def count_upgradable():
    if C.test:
        return None
    out = capture(["apt-get", "-s", "-o", "Debug::NoLocking=1", "dist-upgrade"])
    return sum(1 for l in out.splitlines() if l.startswith("Inst "))


# ------------------------------------------------------------ state and backup

STATE_DIR = "/var/lib/zeta/upgrade-%s"


def state_path():
    return R(STATE_DIR % C.m["to"] + "/state.json")


def load_state():
    try:
        with open(state_path(), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_state(**kw):
    s = load_state()
    s.update(kw)
    os.makedirs(os.path.dirname(state_path()), exist_ok=True)
    tmp = state_path() + ".new"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(s, f, indent=1)
    os.replace(tmp, state_path())


class Backup:
    def __init__(self, path):
        self.dir = path            # system path (without the test root)
        self.real = R(path)
        os.makedirs(os.path.join(self.real, "files"), exist_ok=True)
        os.chmod(self.real, 0o700)
        self.replaced = self._list("replaced.txt")
        self.created = self._list("created.txt")

    def _list(self, name):
        try:
            with open(os.path.join(self.real, name), encoding="utf-8") as f:
                return [l.rstrip("\n") for l in f if l.strip()]
        except OSError:
            return []

    def _write(self, name, items):
        with open(os.path.join(self.real, name), "w", encoding="utf-8") as f:
            f.write("".join(p + "\n" for p in items))

    def save(self, path):
        """Keep a copy of a system file before it changes (only once: a
        resumed run never overwrites the copy of the original)."""
        if path in self.replaced or path in self.created:
            return
        src = R(path)
        if os.path.lexists(src):
            dest = os.path.join(self.real, "files", path.lstrip("/"))
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            # a run interrupted before flush() left a copy but no list entry:
            # never symlink onto it (FileExistsError) or copy through it
            if os.path.lexists(dest):
                os.unlink(dest)
            if os.path.islink(src):
                os.symlink(os.readlink(src), dest)
            else:
                shutil.copy2(src, dest)
            self.replaced.append(path)
        else:
            self.created.append(path)

    def flush(self):
        self._write("replaced.txt", self.replaced)
        self._write("created.txt", self.created)


def new_backup():
    s = load_state()
    if s.get("status") in ("in-progress", "failed") and s.get("backup") and os.path.isdir(R(s["backup"])):
        say("   " + _("Resuming the interrupted upgrade, backup: {dir}").format(dir=s["backup"]))
        return Backup(s["backup"])
    ver = os_release().get("VERSION_ID", C.m["from"])
    base = "/var/backups/zeta-rays-%s-%s" % (ver, time.strftime("%Y%m%d-%H%M%S"))
    return Backup(base)


ROLLBACK_SH = r'''#!/bin/bash
# ZETA RAYS: puts back the files that the upgrade to @TO@ replaced, from this
# folder (made by the upgrade on @DATE@). Packages that apt installed or
# updated stay installed: they are Debian packages and work with both.
#
#   sudo bash @DIR@/rollback.sh
#
# After it: log out (or restart) so that the desktop uses the old files.
set -u
B="$(cd "$(dirname "$0")" && pwd)"
ROOT="${ZETA_ROOT:-@ROOT@}"
ROOT="${ROOT%/}"
if [ -z "$ROOT" ] && [ "$(id -u)" != 0 ]; then
    echo "Administrator rights needed: sudo bash $0"
    exit 1
fi
sys() { if [ -z "$ROOT" ]; then "$@"; else echo "[test mode, not run] $*"; fi; }
echo "ZETA RAYS: restoring the files saved in $B"
# by its name and by where it really leads (a parent folder may be a link)
protected() {
    real="$(realpath -m -- "$ROOT$1" 2>/dev/null)"; real="${real#"$ROOT"}"
    for x in "$1" "$real"; do
        case "$x" in /home|/home/*|/root|/root/*|/srv|/srv/*|/mnt|/mnt/*|/media|/media/*|/run/media/*) return 0 ;; esac
    done
    return 1
}
while IFS= read -r p; do
    [ -n "$p" ] || continue
    if protected "$p"; then echo "   skipped (protected folder): $p"; continue; fi
    rm -f -- "$ROOT$p"
done < "$B/created.txt"
while IFS= read -r p; do
    [ -n "$p" ] || continue
    if protected "$p"; then echo "   skipped (protected folder): $p"; continue; fi
    mkdir -p -- "$(dirname -- "$ROOT$p")"
    rm -f -- "$ROOT$p"
    cp -a -- "$B/files$p" "$ROOT$p" || echo "   could not restore $p"
done < "$B/replaced.txt"
if [ -d "$B/ollama/lib" ] || [ -e "$B/ollama/bin/ollama" ]; then
    sys systemctl stop ollama.service
    if [ -d "$B/ollama/lib" ]; then rm -rf -- "$ROOT/usr/lib/ollama"; cp -a -- "$B/ollama/lib" "$ROOT/usr/lib/ollama"; fi
    [ -e "$B/ollama/bin/ollama" ] && cp -a -- "$B/ollama/bin/ollama" "$ROOT/usr/bin/ollama"
fi
if [ -s "$B/units.txt" ]; then
    while read -r verb unit; do
        case "$verb" in
            enable) sys systemctl disable "$unit" ;;
            disable) sys systemctl enable "$unit" ;;
            global-enable) sys systemctl --global disable "$unit" ;;
            global-disable) sys systemctl --global enable "$unit" ;;
        esac
    done < "$B/units.txt"
fi
sys systemctl daemon-reload
sys glib-compile-schemas /usr/share/glib-2.0/schemas
sys gtk-update-icon-cache -q -f /usr/share/icons/zeta
sys update-desktop-database -q /usr/share/applications
sys python3 -m compileall -q -j0 /usr/lib/zeta
if [ -d "$B/ollama" ]; then sys systemctl try-restart ollama.service; sys systemctl start ollama.service; fi
S="$ROOT@STATEDIR@/state.json"
if [ -f "$S" ]; then
    python3 - "$S" <<'PY'
import json, sys
p = sys.argv[1]
s = json.load(open(p))
s["status"] = "rolled-back"
json.dump(s, open(p, "w"), indent=1)
PY
fi
echo "ZETA RAYS: files restored. Version now: $(. "$ROOT/etc/os-release" 2>/dev/null; echo "${VERSION_ID:-?}")"
echo "Log out or restart the computer to finish."
'''


def write_rollback(bk):
    text = (ROLLBACK_SH.replace("@TO@", C.m["to"]).replace("@DATE@", time.strftime("%Y-%m-%d %H:%M"))
            .replace("@DIR@", bk.dir).replace("@ROOT@", "" if C.root == "/" else C.root.rstrip("/"))
            .replace("@STATEDIR@", STATE_DIR % C.m["to"]))
    p = os.path.join(bk.real, "rollback.sh")
    with open(p, "w", encoding="utf-8") as f:
        f.write(text)
    os.chmod(p, 0o700)
    with open(os.path.join(bk.real, "info.txt"), "w", encoding="utf-8") as f:
        f.write("ZETA RAYS upgrade %s -> %s (%s), %s\n" % (
            os_release().get("VERSION_ID", "?"), C.m["to"], C.m["arch"], time.strftime("%Y-%m-%d %H:%M:%S")))
        f.write("replaced.txt: files changed or removed (originals in files/)\n")
        f.write("created.txt: files that did not exist before\n")
        f.write("rollback.sh: puts everything back (packages stay)\n")


VERSION_FILES = ("/usr/lib/os-release", "/etc/os-release", "/etc/issue", "/etc/issue.net", "/etc/motd",
                 "/usr/share/zeta/version")


def make_backup(bk, actions, removals, ollama):
    for path, a in actions.items():
        if a in ("new", "replace"):
            bk.save(path)
        elif a in ("conflict", "held"):
            bk.save(path + ".dpkg-dist")
    for path, a in removals.items():
        if a == "remove":
            bk.save(path)
    for path in VERSION_FILES:
        if os.path.lexists(R(path)) and not os.path.islink(R(path)):
            bk.save(path)
    bk.flush()
    write_rollback(bk)
    if not C.test:
        with open(os.path.join(bk.real, "packages-before.txt"), "w") as f:
            f.write(capture(["dpkg-query", "-W", "-f=${Package}\t${Version}\t${db:Status-Status}\n"]))
        with open(os.path.join(bk.real, "apt-manual-before.txt"), "w") as f:
            f.write(capture(["apt-mark", "showmanual"]))


# ------------------------------------------------------------ 3. packages

APT_ENV = None


def apt(*args):
    env = dict(os.environ, DEBIAN_FRONTEND="noninteractive", APT_LISTCHANGES_FRONTEND="none",
               NEEDRESTART_MODE="l", LC_ALL="C.UTF-8")
    base = ["apt-get", "-y", "-q", "-o", "Dpkg::Options::=--force-confdef",
            "-o", "Dpkg::Options::=--force-confold", "-o", "Dpkg::Use-Pty=0"]
    return run(base + list(args), env=env)


def raspi_firmware_step():
    """2.5 arm64 images carry raspi-firmware (live-build installs every
    firmware package). On a computer that is not a Raspberry Pi /boot/firmware
    is not a mounted partition, its initramfs hook exits with an error and
    every kernel update fails. Nothing depends on it: remove it."""
    if C.test:
        return
    state = capture(["dpkg-query", "-W", "-f=${db:Status-Abbrev}", "raspi-firmware"]).strip()
    if state[:1] in ("i", "h") and not os.path.ismount("/boot/firmware"):
        say(_("Removing the Raspberry Pi firmware (not used here, it blocked kernel updates)"))
        run(["dpkg", "--purge", "raspi-firmware"], env=dict(os.environ, DEBIAN_FRONTEND="noninteractive"))


def media_hold():
    """Holds the installed media server packages (Plex, Jellyfin, Emby) for
    the time of the upgrade: an update from their own repository would
    restart them and could change their settings. Returns the packages it
    held, to release afterwards; ones the owner already held stay held."""
    if C.test:
        return []
    out = capture(["dpkg-query", "-W", "-f=${Package} ${db:Status-Abbrev}\n"] + list(MEDIA_PACKAGES))
    installed = [l.split()[0] for l in out.splitlines() if len(l.split()) > 1 and l.split()[1][:2] in ("ii", "hi")]
    held = set(capture(["apt-mark", "showhold"]).split())
    todo = [p for p in installed if p not in held]
    if todo and run(["apt-mark", "hold"] + todo) == 0:
        say("   " + _("Media server left exactly as it is during the upgrade: {names}").format(names=" ".join(todo)))
        return todo
    return []


def media_release(held):
    if held:
        run(["apt-mark", "unhold"] + held)


def media_services():
    """{unit: state} of the media servers present, to show they keep running."""
    if C.test:
        return {}
    states = {}
    for unit in ("plexmediaserver.service", "jellyfin.service", "emby-server.service"):
        if capture(["systemctl", "show", "-p", "LoadState", "--value", unit]).strip() == "loaded":
            states[unit] = capture(["systemctl", "is-active", unit]).strip()
    return states


def packages_step(missing, hypr, retired):
    held = media_hold()
    try:
        _packages_step(missing, hypr)
        retire_packages(retired)
    finally:
        media_release(held)


def retire_packages(names):
    """Removes (not purges) each retired package whose removal takes
    nothing else with it; the others stay, as before. Never stops the
    upgrade."""
    alone = [n for n in names if removed_by(["remove", n]) == [n]]
    if alone and apt("remove", *alone) == 0:
        say("   " + _("No longer part of ZETA RAYS and needed by nothing else, removed: {names}").format(
            names=" ".join(alone)))
    for n in sorted(set(names) - set(alone)):
        log_line("kept %s: other packages need it" % n)


def _packages_step(missing, hypr):
    raspi_firmware_step()
    if not C.test and capture(["dpkg", "--audit"]).strip():
        run(["dpkg", "--configure", "-a"], env=dict(os.environ, DEBIAN_FRONTEND="noninteractive"))
    if apt("update") != 0:
        raise Failure(_("The package lists could not be updated (network or package servers): nothing was changed."))
    for what in (["install", "--no-install-recommends"] + missing if missing else None, ["dist-upgrade"]):
        gone = removed_by(what) if what else []
        if gone:
            raise Failure(_("Installing the packages would remove {names}: stopping, the ZETA RAYS files were not changed.").format(
                names=" ".join(gone)))
    if missing:
        if apt("install", "--no-install-recommends", *missing) != 0:
            raise Failure(_("The new packages could not be installed: the ZETA RAYS files were not changed."))
    if apt("dist-upgrade") != 0:
        raise Failure(_("The Debian updates could not be installed: the ZETA RAYS files were not changed."))
    if hypr:
        hyprland_step(hypr)
    if not C.test:
        v = capture(["dpkg-query", "-W", "-f=${Version}", "hyprland"]).strip()
        if v and "+zeta" not in v:
            raise Failure(_("Hyprland {version} was installed without the ZETA RAYS fixes: stopping.").format(version=v))


def removed_by(args):
    """Packages apt would remove for this command (simulated, nothing done)."""
    out = capture(["apt-get", "-s", "-o", "Debug::NoLocking=1"] + args)
    return sorted({l.split()[1] for l in out.splitlines() if l.startswith("Remv ")})


def hyprland_step(h):
    """Replays hooks 0350 (patched Hyprland) and 0400 (title bars)."""
    dest = R("/usr/share/zeta/hyprland-patched")
    os.makedirs(dest, exist_ok=True)
    for deb in h["debs"]:
        shutil.copy2(os.path.join(C.bundle, "hyprland", deb), dest)
    run(["apt-mark", "unhold", "hyprland"])
    for hook in ("0350-zeta-hyprland-patched.hook.chroot", "0400-zeta-hyprbars.hook.chroot"):
        if run(["sh", os.path.join(C.bundle, "hooks", hook)]) != 0:
            raise Failure(_("Hyprland could not be updated ({step}): the ZETA RAYS files were not changed.").format(step=hook))
    shutil.rmtree(dest, ignore_errors=True)
    if not C.test and not os.path.exists("/usr/lib/zeta/hypr/hyprbars.so"):
        raise Failure(_("The window title bars could not be rebuilt for the new Hyprland."))


# ------------------------------------------------------------ 4. files

def validate(path, data):
    """Checks a new system file before it is installed ("" when fine)."""
    if C.test:
        return ""
    tmp = "/run/zeta-upgrade-check"
    checker = None
    if path.startswith("/etc/sudoers.d/"):
        checker = ["visudo", "-c", "-q", "-f", tmp]
    elif path == "/etc/nftables.conf" and shutil.which("nft"):
        checker = ["nft", "-c", "-f", tmp]
    if not checker:
        return ""
    with open(tmp, "wb") as f:
        f.write(data)
    try:
        r = subprocess.run(checker, capture_output=True, text=True)
        return "" if r.returncode == 0 else (r.stderr or r.stdout).strip()[:300]
    finally:
        os.unlink(tmp)


def install_entry(path, e, data, dest_path=None):
    dest = R(dest_path or path)
    parent = os.path.dirname(dest)
    os.makedirs(parent, exist_ok=True)
    tmp = dest + ".zeta-new"
    if os.path.lexists(tmp):
        os.unlink(tmp)
    if e["type"] == "link":
        os.symlink(e["target"], tmp)
    else:
        with open(tmp, "wb") as f:
            f.write(data)
        os.chmod(tmp, e["mode"] if not dest_path else 0o644)
        if not C.test:
            os.chown(tmp, 0, 0)
    os.replace(tmp, dest)


# Folders only ZETA RAYS puts files in: a folder there left empty by a removed
# file goes too (5.0: /usr/share/zeta/docs). rollback.sh recreates the
# folders it needs (mkdir -p) when it puts the files back.
ZETA_TREES = ("/usr/share/zeta/", "/usr/lib/zeta/")


def prune_empty_dirs(path):
    d = os.path.dirname(path)
    while any(d.startswith(t) for t in ZETA_TREES):
        try:
            os.rmdir(R(d))              # only an empty folder
        except OSError:
            return
        d = os.path.dirname(d)


def files_step(bk, actions, removals, fail_at):
    done = 0
    conflicts, skipped = [], []
    with tarfile.open(os.path.join(C.bundle, "files.tar.gz")) as tar:
        members = {"/" + m.name: m for m in tar.getmembers()}
        for path, a in actions.items():
            if a not in ("new", "replace", "conflict", "held"):
                continue
            e = C.m["files"][path]
            data = b""
            if e["type"] == "file":
                data = tar.extractfile(members[path]).read()
                if hashlib.sha256(data).hexdigest() != e["sha256"]:
                    raise Failure(_("The upgrade file is damaged ({path}): download it again.").format(path=path))
                problem = validate(path, data)
                if problem:
                    say("   " + _("Not installed, it does not pass the check: {path}").format(path=path))
                    log_line(problem)
                    skipped.append(path)
                    continue
            if a in ("conflict", "held"):
                install_entry(path, e, data, dest_path=path + ".dpkg-dist")
                conflicts.append(path)
            else:
                install_entry(path, e, data)
            done += 1
            if fail_at and done >= fail_at:
                raise Failure("test failure after %d files (ZETA_UPGRADE_FAIL_AT)" % done)
    repair_modes(actions)
    for path, a in removals.items():
        if a == "remove" and os.path.lexists(R(path)):
            os.unlink(R(path))
            prune_empty_dirs(path)
    say("   " + _("{n} files installed").format(n=done))
    return conflicts, skipped


def repair_modes(actions=None):
    """ZETA's sudo rules with the wrong mode get the image's (0440). The 5.1
    and 6.0 OVAs had /etc/sudoers.d/zeta-* at 0644 (make-ova.sh copied the
    source tree over the image after hook 0100): sudo reads them, but
    `visudo -c` fails, and unchanged content is never rewritten (19 Dec).
    Every zeta-* file there, not only the manifest's: the Software Update
    package lists only the files changed since 5.1, and zeta-monitor is not
    one of them. 0440 is the only mode visudo accepts."""
    folder = R("/etc/sudoers.d")
    try:
        names = sorted(os.listdir(folder))
    except OSError:
        return
    for name in names:
        if not name.startswith("zeta-"):
            continue
        path = os.path.join(folder, name)
        try:
            st = os.lstat(path)
        except OSError:
            continue
        if stat.S_ISREG(st.st_mode) and stat.S_IMODE(st.st_mode) != 0o440:
            os.chmod(path, 0o440)
            log_line("mode %o -> 440 /etc/sudoers.d/%s" % (stat.S_IMODE(st.st_mode), name))


def ollama_step(bk, o):
    was_active = not C.test and capture(["systemctl", "is-active", "ollama.service"]).strip() == "active"
    run(["systemctl", "stop", "ollama.service"], quiet=True)
    keep = os.path.join(bk.real, "ollama")
    os.makedirs(os.path.join(keep, "bin"), exist_ok=True)
    if os.path.isdir(R("/usr/lib/ollama")) and not os.path.exists(os.path.join(keep, "lib")):
        shutil.move(R("/usr/lib/ollama"), os.path.join(keep, "lib"))
    else:
        shutil.rmtree(R("/usr/lib/ollama"), ignore_errors=True)
    if os.path.exists(R("/usr/bin/ollama")) and not os.path.exists(os.path.join(keep, "bin", "ollama")):
        shutil.copy2(R("/usr/bin/ollama"), os.path.join(keep, "bin", "ollama"))
    with tarfile.open(os.path.join(C.bundle, o["archive"])) as tar:
        for member in tar.getmembers():
            if not (member.name.startswith(("bin/", "lib/ollama/")) or member.name in ("bin", "lib", "lib/ollama")):
                raise Failure(_("The upgrade file is damaged ({path}): download it again.").format(path=member.name))
        os.makedirs(R("/usr"), exist_ok=True)
        if os.path.exists(R("/usr/bin/ollama")):
            os.unlink(R("/usr/bin/ollama"))
        tar.extractall(R("/usr"), filter="tar")
    if file_sha(R("/usr/bin/ollama")) != o["binary_sha256"]:
        raise Failure(_("The AI engine was not installed correctly."))
    if not C.test:
        os.chown(R("/usr/bin/ollama"), 0, 0)
        version = ollama_version(capture(["/usr/bin/ollama", "--version"]))
        say("   " + _("AI engine: {version}").format(version=version))
    return was_active


def ollama_version(text):
    """The version number in `ollama --version`. With the service stopped (as
    here) the client prints "Warning: could not connect to a running Ollama
    instance" and "Warning: client version is X": the last line alone showed
    the owner a warning (seen 19 Dec in a 5.1 -> 6.0 run)."""
    found = re.findall(r"\b(\d+\.\d+\.\d+\S*)", text or "")
    return found[-1] if found else "?"


def write_version():
    m = C.m
    old = os_release().get("VERSION_ID", m["from"])
    for path in ("/usr/lib/os-release", "/etc/os-release"):
        p = R(path)
        if not os.path.exists(p) or os.path.islink(p):
            continue
        text = _read(p)
        text = re.sub(r'^PRETTY_NAME=.*$', 'PRETTY_NAME="ZETA RAYS OS %s"' % m["to"], text, flags=re.M)
        text = re.sub(r'^VERSION_ID=.*$', 'VERSION_ID="%s"' % m["to"], text, flags=re.M)
        text = re.sub(r'^VERSION=.*$', 'VERSION="%s"' % m["to"], text, flags=re.M)
        _write_text(p, text)
    for path in ("/etc/issue", "/etc/issue.net", "/etc/motd"):
        p = R(path)
        text = _read(p)
        if text and ("ZETA RAYS OS " + old) in text:
            _write_text(p, text.replace("ZETA RAYS OS " + old, "ZETA RAYS OS " + m["to"]))
    # Left behind by the image build (the hooks read it); keep it in step so
    # nothing ever finds the old number there.
    p = R("/usr/share/zeta/version")
    if os.path.isfile(p) and not os.path.islink(p):
        _write_text(p, m["to"] + "\n")


def _write_text(p, text):
    st = os.stat(p)
    tmp = p + ".zeta-new"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.chmod(tmp, stat.S_IMODE(st.st_mode))
    os.replace(tmp, p)


def units_step(bk):
    """The systemctl lines of the hooks new since FROM; recorded in the
    backup for rollback.sh (no backup: the Software Update package)."""
    done = []
    for verb in ("enable", "disable", "global-enable", "global-disable"):
        for unit in C.m.get("units", {}).get(verb, []):
            cmd = ["systemctl"] + (["--global"] if verb.startswith("global") else []) + [verb.split("-")[-1], unit]
            if run(cmd, quiet=True) == 0:
                done.append("%s %s" % (verb, unit))
    if bk:
        with open(os.path.join(bk.real, "units.txt"), "a", encoding="utf-8") as f:
            f.write("".join(x + "\n" for x in done))


def rollback(bk):
    """Puts back the files saved before the change (same as rollback.sh)."""
    say(_("Restoring the previous ZETA RAYS files..."))
    for path in bk.created:
        try:
            if os.path.lexists(R(path)) and not os.path.isdir(R(path)):
                os.unlink(R(path))
        except OSError as e:
            log_line("rollback: %s: %s" % (path, e))
    for path in bk.replaced:
        src = os.path.join(bk.real, "files", path.lstrip("/"))
        try:
            if os.path.lexists(R(path)) and not os.path.isdir(R(path)):
                os.unlink(R(path))
            os.makedirs(os.path.dirname(R(path)), exist_ok=True)
            if os.path.islink(src):
                os.symlink(os.readlink(src), R(path))
            else:
                shutil.copy2(src, R(path))
        except OSError as e:
            log_line("rollback: %s: %s" % (path, e))
    keep = os.path.join(bk.real, "ollama")
    if os.path.isdir(os.path.join(keep, "lib")):
        shutil.rmtree(R("/usr/lib/ollama"), ignore_errors=True)
        shutil.copytree(os.path.join(keep, "lib"), R("/usr/lib/ollama"), symlinks=True)
    if os.path.exists(os.path.join(keep, "bin", "ollama")):
        shutil.copy2(os.path.join(keep, "bin", "ollama"), R("/usr/bin/ollama"))
    run(["systemctl", "daemon-reload"], quiet=True)
    run(["systemctl", "try-restart", "ollama.service"], quiet=True)
    caches(changed=set(), quiet=True)
    save_state(status="rolled-back")


# ------------------------------------------------------------ 5. what the hooks do

def caches(changed, quiet=False):
    """Schemas, icon caches, menus, precompiled Python (hooks 0100, 0500, 9996)."""
    run(["glib-compile-schemas", "/usr/share/glib-2.0/schemas"], quiet=quiet)
    themes = {"/usr/share/icons/zeta"}
    for p in changed:
        mm = re.match(r"(/usr/share/icons/[^/]+)/", p)
        if mm:
            themes.add(mm.group(1))
    for t in sorted(themes):
        if os.path.exists(R(t + "/index.theme")):
            run(["gtk-update-icon-cache", "-q", "-f", t], quiet=quiet)
    run(["update-desktop-database", "-q", "/usr/share/applications"], quiet=quiet)
    if os.path.isdir(R("/usr/local/share/applications")):
        run(["update-desktop-database", "-q", "/usr/local/share/applications"], quiet=quiet)
    run(["python3", "-m", "compileall", "-q", "-j0", "/usr/lib/zeta"], quiet=True)


def post_steps(bk, changed, ollama_was_active, ollama_new):
    warnings = []

    def step(cmd, what):
        if run(cmd) != 0:
            warnings.append(what)

    step(["systemctl", "daemon-reload"], "systemctl daemon-reload")
    if any(p.startswith("/etc/udev/") for p in changed):
        step(["udevadm", "control", "--reload"], "udev")
    if any(p.startswith("/etc/sysctl.d/") for p in changed):
        step(["sysctl", "--system"], "sysctl")
    for p in sorted(changed):
        if p.startswith("/etc/tmpfiles.d/") and p.endswith(".conf"):
            step(["systemd-tmpfiles", "--create", p], p)
    caches(changed)
    if any(p.startswith(("/usr/share/fonts/", "/etc/fonts/")) for p in changed):
        step(["fc-cache", "-f"], "fc-cache")
    if "/usr/share/zeta/languages.json" in changed:
        if not C.test:
            enable_locales()
        step(["locale-gen"], "locale-gen")
    before = hook_outputs_save(bk) if C.m.get("replay") else set()
    for hook in C.m.get("replay", []):
        say("   " + _("Running: {step}").format(step=hook))
        step(["sh", os.path.join(C.bundle, "hooks", hook)], hook)
    if C.m.get("replay"):
        hook_outputs_created(bk, before)
    boot_theme = any(p.startswith(("/usr/share/plymouth/themes/zeta/", "/etc/initramfs-tools/"))
                     or p == "/usr/share/zeta/brand/zeta-logo.svg.in" for p in changed)
    if boot_theme:
        say("   " + _("Boot screen changed: rebuilding the boot image (about a minute)"))
        if not C.test:
            boot_images()
        step(["update-initramfs", "-u", "-k", "all"], "update-initramfs")
    if any(p.startswith(("/etc/default/grub.d/", "/etc/grub.d/")) for p in changed) and \
            (C.test or shutil.which("update-grub")):
        step(["update-grub"], "update-grub")
    security_steps(changed, step)
    if ollama_new and (ollama_was_active or C.test):
        step(["systemctl", "start", "ollama.service"], "ollama")
    elif "/etc/systemd/system/ollama.service" in changed:
        step(["systemctl", "try-restart", "ollama.service"], "ollama")
    deb = C.m.get("release_deb")
    if deb:
        say("   " + _("Package source for ZETA RAYS updates"))
        step(["dpkg", "-i", os.path.join(C.bundle, deb)], deb)
        keep_desktop_package()
    return warnings


def keep_desktop_package():
    """zeta-rays-desktop stays until Software Update replaces it. On 5.0 and
    5.1, apt pulls it in as a dependency of the repository's zeta-rays-release
    (Software Update, or step 4 here). The release package of this file does
    not depend on it, so apt then lists it as "no longer required", and
    "apt autoremove" would delete every file it owns: by now the files of this
    release (seen 19 Dec, 5.1 -> 6.0 in QEMU). Marked as installed by hand."""
    status = capture(["dpkg-query", "-W", "-f=${db:Status-Abbrev}", "zeta-rays-desktop"])
    if status.startswith("ii"):
        run(["apt-mark", "manual", "zeta-rays-desktop"], quiet=True)


# What the replayed hooks write outside the bundle's files (hook 0600: the
# legal documents, generated for the packages and voices of the computer)
HOOK_OUTPUTS = ("/usr/share/zeta/legal",)


def _files_under(top):
    out = set()
    for base, _dirs, files in os.walk(R(top)):
        for fn in files:
            out.add("/" + os.path.relpath(os.path.join(base, fn), R("/")))
    return out


def hook_outputs_save(bk):
    """Copies of the files the replayed hooks rewrite, so rollback.sh puts
    back the documents of the earlier release too. Returns what was there."""
    before = set()
    for top in HOOK_OUTPUTS:
        before |= _files_under(top)
    for path in sorted(before):
        bk.save(path)
    bk.flush()
    return before


def hook_outputs_created(bk, before):
    """Files the hooks added (rollback.sh removes them)."""
    new = set()
    for top in HOOK_OUTPUTS:
        new |= _files_under(top)
    for path in sorted(new - before):
        if path not in bk.created and path not in bk.replaced:
            bk.created.append(path)
    bk.flush()


def security_steps(changed, step):
    """What hook 0100 does for the security monitoring (ZETA WATCH, 3.5):
    the new audit rules loaded, the new firewall file checked, rkhunter told
    to follow package updates and given the reference of this system's
    files. The units themselves are enabled by the systemctl lines of the
    hooks.
    The firewall is NOT reloaded while the computer runs: its file starts
    with "flush ruleset", which would also wipe the rules other programs
    added (Docker, a media server, a VPN), and a reload or restart would turn
    on a firewall the user turned off. The new rules apply at the restart the
    upgrade asks for, the same way they always do at boot."""
    if any(p.startswith("/etc/audit/rules.d/") for p in changed) and (C.test or shutil.which("augenrules")):
        step(["augenrules", "--load"], "augenrules")
    if "/etc/nftables.conf" in changed and (C.test or shutil.which("nft")):
        if run(["nft", "-c", "-f", "/etc/nftables.conf"]) == 0:
            say("   " + _("Firewall: the new rules apply at the next restart (the running firewall is left as it is)"))
        else:
            say("   " + _("The firewall file did not pass the check: the running firewall was left as it was"))
    if C.test or os.path.isfile("/etc/default/rkhunter"):
        if not C.test:
            text = _read("/etc/default/rkhunter")
            new = re.sub(r"(?m)^APT_AUTOGEN=.*$", 'APT_AUTOGEN="true"', text)
            new = re.sub(r"(?m)^CRON_DAILY_RUN=.*$", 'CRON_DAILY_RUN="false"', new)
            if "APT_AUTOGEN=" not in new:
                new += '\nAPT_AUTOGEN="true"\n'
            if new != text:
                _write_text("/etc/default/rkhunter", new)
        step(["rkhunter", "--propupd", "--nolog"], "rkhunter --propupd")


def ssh_internet_step(bk):
    """4.0, hook 0100: from the internet an SSH password login needs at least
    8 characters (/etc/pam.d/zeta-ssh-internet, included by /etc/pam.d/sshd
    before Debian's password check). The computer's SSH choice (on, off,
    internet too) is not changed."""
    path = "/etc/pam.d/sshd"
    text = _read(R(path))
    if not text or not os.path.exists(R("/etc/pam.d/zeta-ssh-internet")):
        return
    if not re.search(r"(?m)^@include zeta-ssh-internet", text):
        new, n = re.subn(r"(?m)^@include common-auth", "@include zeta-ssh-internet\n@include common-auth", text, count=1)
        if n:
            # in the backup first: rollback.sh removes zeta-ssh-internet, so
            # it must also put back the sshd file that includes it
            bk.save(path)
            bk.flush()
            _write_text(R(path), new)
    if "remote_access" in _read(R("/etc/nftables.d/zeta-ssh.nft")):
        say("   " + _("SSH stays open from the internet as before; from there a password login now needs at least 8 characters (or a key)."))


def home_mode_step(bk):
    """4.0, hook 0100: home folders created from now on are private (0700).
    useradd (installer, Settings > Users) reads HOME_MODE in /etc/login.defs,
    adduser reads DIR_MODE in /etc/adduser.conf. Existing home folders are
    not touched. Both files are saved for rollback.sh first."""
    edits = (("/etc/login.defs", r"(?m)^#?[ \t]*HOME_MODE[ \t]+[0-7]+[ \t]*$", "HOME_MODE\t0700",
              "\n# ZETA RAYS: new home folders are private\nHOME_MODE\t0700\n"),
             ("/etc/adduser.conf", r"(?m)^#?[ \t]*DIR_MODE=[0-7]+.*$", "DIR_MODE=0700", "DIR_MODE=0700\n"))
    for path, pattern, line, append in edits:
        text = _read(R(path))
        if not text:
            continue
        new, n = re.subn(pattern, line, text, count=1)
        if not n:
            new = text + ("" if text.endswith("\n") else "\n") + append
        if new != text:
            bk.save(path)
            bk.flush()
            _write_text(R(path), new)


RESTORE_POINTS_CONF = "/etc/zeta/restore-points.conf"
OLD_SNAPSHOT_SWITCH = ".config/zeta/snapshot-before-update"


def passwd_homes(text):
    """The home folders of the people with an account (uid 1000-59999) in
    the text of /etc/passwd. Pure."""
    homes = []
    for line in (text or "").splitlines():
        f = line.split(":")
        if len(f) >= 7 and f[2].isdigit() and 1000 <= int(f[2]) < 60000 and f[5].startswith("/"):
            homes.append(f[5])
    return homes


def restore_points_on(old_switches):
    """5.0: automatic restore points stay on after the upgrade only when
    someone had 4.5's «Snapshot before each system update» on (its file
    holds "1"); otherwise off. Pure."""
    return any((v or "").strip() == "1" for v in old_switches)


def restore_points_conf(on):
    return ("# ZETA RAYS: automatic restore points before system updates\n"
            "# (Settings > Backup; written by the upgrade from 4.5)\n"
            "enabled=%d\norigin=upgrade\n" % (1 if on else 0))


def restore_points_step(bk):
    """5.0: the APT hook makes restore points by itself, on by default on a
    new installation. An upgraded computer keeps what its user chose in 4.5:
    on only when the old switch was on. Written once (a re-run keeps it);
    only one small file per home is read, never inside a protected path.
    A computer of 5.0 or later already has the switch of Settings > Backup
    (no file there means on): left as it is."""
    path = RESTORE_POINTS_CONF
    if os.path.lexists(R(path)) or version_key(C.system) >= (5, 0):
        return
    protected = protected_paths()
    values = []
    for home in passwd_homes(_read(R("/etc/passwd"))):
        f = os.path.join(home, OLD_SNAPSHOT_SWITCH)
        if any(f == p or f.startswith(p.rstrip("/") + "/") for p in protected):
            continue
        values.append(_read(R(f)))
    on = restore_points_on(values)
    bk.save(path)
    bk.flush()
    os.makedirs(os.path.dirname(R(path)), exist_ok=True)
    with open(R(path), "w", encoding="utf-8") as f:
        f.write(restore_points_conf(on))
    os.chmod(R(path), 0o644)
    say("   " + (_("Automatic restore points: on, as you had chosen (Settings > Backup)") if on else
                 _("Automatic restore points: off, as before; you can turn them on in Settings > Backup")))


RESTORE_POINT_HELPER = "/usr/libexec/zeta-restore-point"


def restore_point_step(actions):
    """5.0 and later: a restore point of the whole system (Settings >
    Backup) before anything changes, as the APT hook makes before packages:
    the same helper, so the same rules (the switch on, at most one every 6
    hours, room on the disk, battery). It never stops the upgrade; the
    upgrade's own backup of the files it changes is made in any case."""
    if not os.path.isfile(R(RESTORE_POINT_HELPER)):
        return
    say("   " + _("Restore point of the system (Settings > Backup): one is made now if it is on and due"))
    fix_snapshot_helper(actions)
    started = int(time.time()) - 1
    run([RESTORE_POINT_HELPER, "apt"])
    if C.test:
        return
    # The helper always exits 0 and only writes its decision to the journal:
    # read it back, so the user knows whether a restore point exists (seen
    # 20 Dec: a 5.1 OVA disk had no room for the first copy, and the upgrade
    # said nothing).
    try:
        p = subprocess.run(["journalctl", "-t", "zeta-restore-point", "--since", "@%d" % started,
                            "-o", "cat", "--no-pager", "-q"], capture_output=True, text=True, timeout=20)
        lines = p.stdout.splitlines()
    except (OSError, subprocess.SubprocessError):
        lines = []
    text = restore_point_text(restore_point_outcome(lines))
    if text:
        say("   " + text)


def restore_point_outcome(lines):
    """The helper's decision for this run, from its journal lines: "created",
    a reason of system/restore_points.decide() ("off", "disk-first", ...),
    "failed", or None when nothing was logged."""
    for line in reversed(lines):
        if "restore point created" in line:
            return "created"
        m = re.search(r"no restore point before this package change: ([a-z-]+)", line)
        if m:
            return m.group(1)
        if "restore point failed" in line or "restore point skipped after an error" in line:
            return "failed"
    return None


def restore_point_text(outcome):
    """One line for the user about the restore point, or "" (nothing logged)."""
    if outcome is None:
        return ""
    if outcome == "created":
        return _("Restore point created: you find it in Settings > Backup.")
    why = {
        "off": _("No restore point now: automatic restore points are off in Settings > Backup."),
        "recent": _("No restore point now: one was made in the last 6 hours."),
        "disk": _("No restore point now: there is not enough free space on the disk."),
        "disk-first": _("No restore point now: the first copy needs more free space than the disk has."),
        "battery": _("No restore point now: the battery is low and the charger is not connected."),
        "no-timeshift": _("No restore point now: Timeshift is not installed."),
    }.get(outcome, _("No restore point was made now (see journalctl -t zeta-restore-point)."))
    return why + " " + _("The upgrade keeps its own copy of every file it changes (rollback.sh).")


SNAPSHOT_HELPER = "/usr/libexec/zeta-snapshot"
REFUSED_TAGS = '"--tags", "O",'


def fix_snapshot_helper(actions):
    """The helper of 4.5 to 5.1 asks Timeshift for "--tags O", which Timeshift
    24.06 (Debian 13) refuses: none of their restore points was ever made
    (seen 19 Dec, 5.1 in QEMU). This computer's copy loses that argument
    before the restore point of the upgrade is asked for; it is in the
    backup already (this release changes the file: "replace"), and step 5
    puts this release's helper in its place."""
    if actions.get(SNAPSHOT_HELPER) != "replace":
        return
    text = _read(R(SNAPSHOT_HELPER))
    if REFUSED_TAGS in text:
        _write_text(R(SNAPSHOT_HELPER), text.replace(REFUSED_TAGS, ""))
        log_line("%s: without --tags O for this restore point" % SNAPSHOT_HELPER)


def enable_locales():
    """New languages of languages.json enabled in /etc/locale.gen (hook 0110,
    first half: the system language stays the one the user chose)."""
    try:
        wanted = {l["locale"] for l in json.load(open("/usr/share/zeta/languages.json", encoding="utf-8"))}
        lines = open("/etc/locale.gen", encoding="utf-8").read().splitlines()
    except (OSError, ValueError, KeyError):
        return
    out = []
    for line in lines:
        mm = re.match(r"^#\s*([A-Za-z_@.0-9-]+)\s+(UTF-8)\s*$", line)
        out.append("%s UTF-8" % mm.group(1) if mm and mm.group(1) in wanted else line)
    _write_text("/etc/locale.gen", "\n".join(out) + "\n")


def boot_images():
    """Boot splash pictures from the brand logo (hook 0100)."""
    p = "/usr/share/plymouth/themes/zeta"
    svg = _read("/usr/share/zeta/brand/zeta-logo.svg.in").replace("ACCENT", "#3A8DFF")
    if svg and shutil.which("rsvg-convert"):
        with open("/run/zeta-logo.svg", "w") as f:
            f.write(svg)
        run(["rsvg-convert", "-w", "200", "-o", p + "/logo.png", "/run/zeta-logo.svg"])
        os.unlink("/run/zeta-logo.svg")


# ------------------------------------------------------------ main

def ask(question):
    try:
        # "y"/"yes" and the same two answers in the user's language
        return input(question + " ").strip().lower() in {"y", "yes", _("y"), _("yes")}
    except EOFError:
        return False


def _interrupted(_sig, _frame):
    raise KeyboardInterrupt


def main(argv):
    global LANG
    ap = argparse.ArgumentParser(prog="zeta-upgrade")
    ap.add_argument("--bundle", required=True)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--yes", action="store_true")
    ap.add_argument("--gui", action="store_true")
    ap.add_argument("--lang", default="")
    ap.add_argument("--root", default="/")
    ap.add_argument("--arch", default="")
    ap.add_argument("--no-apt", action="store_true")
    args = ap.parse_args(argv)
    # a closed terminal window or a shutdown: the same as Ctrl+C (the files
    # step puts everything back; elsewhere a new run resumes)
    signal.signal(signal.SIGHUP, _interrupted)
    signal.signal(signal.SIGTERM, _interrupted)

    C.bundle = os.path.abspath(args.bundle)
    with open(os.path.join(C.bundle, "manifest.json"), encoding="utf-8") as f:
        C.m = json.load(f)
    IT.update(C.m.get("i18n", {}).get("it", {}))
    LANG = "it" if args.lang.startswith("it") else "en"
    C.root = os.path.abspath(args.root)
    C.test = C.root != "/"
    C.dry = args.dry_run
    m = C.m

    if not C.test and os.geteuid() != 0:
        print(_("Administrator rights needed: run it with sudo."))
        return 1
    lock_path = R("/run/zeta-rays-upgrade.lock")
    os.makedirs(os.path.dirname(lock_path), exist_ok=True)
    lock = open(lock_path, "w")
    try:
        fcntl.lockf(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        print(_("The upgrade is already running in another window."))
        return 1
    if not C.dry:
        os.makedirs(R("/var/log"), exist_ok=True)
        C.log = open(R("/var/log/zeta-rays-upgrade.log"), "a", encoding="utf-8")

    C.system = system_version()
    say()
    say(_("ZETA RAYS {old} -> {new} upgrade ({arch})").format(
        old=C.system if C.system in accepted() else m["from"], new=m["to"], arch=m["arch"]))
    if C.dry:
        say(_("Test run (--dry-run): nothing is changed."))
    if C.test:
        say(_("Test mode: system root {root}").format(root=C.root))

    head(1, _("Checks"))
    problems = checks(args)
    if problems:
        for p in problems:
            say("   ! " + p)
        say(_("Nothing was changed."))
        return 2

    actions, removals = plan_files()
    missing, already = (list(m["packages"]["new"]), []) if args.no_apt else plan_packages()
    retired = [] if args.no_apt else plan_retired()
    ollama = plan_ollama()
    hypr = None if args.no_apt else plan_hyprland()
    upgradable = None if args.no_apt else count_upgradable()
    head(2, _("What will change"))
    show_plan(actions, removals, missing, already, ollama, hypr, upgradable, retired)
    try:
        guard_plan(actions, removals)
        records = resumed_records()
        if records is None:
            records = protect_before()
    except Failure as e:
        say("   ! " + str(e))
        return 2
    prev = load_state()
    if prev.get("status") == "done":
        say("   " + _("This system was already upgraded on {date}: running again repairs missing or damaged files.").format(
            date=prev.get("finished", "?")))
    if C.dry:
        say()
        say(_("Backup folder: /var/backups/zeta-rays-{version}-DATE").format(version=os_release().get("VERSION_ID", "?")))
        say(_("Test run finished: nothing was changed."))
        return 0
    if not args.yes:
        if not sys.stdin.isatty():
            say(_("Add --yes to run without questions."))
            return 1
        if not ask(_("Continue? [y/N]")):
            say(_("Cancelled: nothing was changed."))
            return 1

    media_before = media_services()
    head(3, _("Backup"))
    bk = new_backup()
    save_state(status="in-progress", backup=bk.dir, started=time.strftime("%Y-%m-%d %H:%M:%S"),
               bundle=m.get("bundle_id", ""), stage="backup", system_from=C.system)
    make_backup(bk, actions, removals, ollama)
    save_records(bk, records)
    say("   " + _("Copies of the files that will change: {dir}").format(dir=bk.dir))

    settings_before = settings_record()
    head(4, _("Packages"))
    save_state(stage="packages")
    restore_point_step(actions)
    try:
        if args.no_apt:
            say("   " + _("Skipped (--no-apt)"))
        else:
            packages_step(missing, hypr, retired)
    except Failure as e:
        say("   ! " + str(e))
        save_state(status="failed", stage="packages")
        say(_("Log: /var/log/zeta-rays-upgrade.log"))
        return 1

    head(5, _("ZETA RAYS files"))
    save_state(stage="files")
    fail_at = int(os.environ.get("ZETA_UPGRADE_FAIL_AT", "0") or 0) if C.test else 0
    ollama_was_active = False
    try:
        conflicts, skipped = files_step(bk, actions, removals, fail_at)
        if ollama:
            say("   " + _("AI engine (Ollama)"))
            ollama_was_active = ollama_step(bk, ollama)
        write_version()
        units_step(bk)
        restore_points_step(bk)
    except (Failure, OSError, tarfile.TarError, KeyError, KeyboardInterrupt) as e:
        say("   ! " + (str(e) or _("Interrupted.")))
        rollback(bk)
        protect_after(records, _("after the rollback"))
        say(_("The upgrade did not complete: the ZETA RAYS files are as before (packages installed by apt stay)."))
        say(_("Log: /var/log/zeta-rays-upgrade.log"))
        return 1
    save_state(stage="post")

    head(6, _("Finishing"))
    changed = {p for p, a in actions.items() if a in ("new", "replace")} | set(removals)
    warnings = post_steps(bk, changed, ollama_was_active, bool(ollama))
    ssh_internet_step(bk)
    home_mode_step(bk)
    damaged = protect_after(records, _("after the upgrade"))
    settings_changed = settings_compare(settings_before)
    for unit, state in media_services().items():
        before = media_before.get(unit, "?")
        say("   " + _("Media server {unit}: {before} before, {now} now").format(unit=unit, before=before, now=state))
        if before == "active" and state != "active":
            say("   !!! " + _("{unit} was running before the upgrade and is not now: sudo systemctl start {unit}").format(unit=unit))
    save_state(status="done", stage="done", finished=time.strftime("%Y-%m-%d %H:%M:%S"),
               protected_data="changed" if damaged else "intact",
               settings="changed" if settings_changed else "unchanged")

    say()
    say(_("ZETA RAYS {version} is installed.").format(version=m["to"]))
    say("   " + _("Backup and rollback: sudo bash {dir}/rollback.sh").format(dir=bk.dir))
    say("   " + _("Log: /var/log/zeta-rays-upgrade.log"))
    if conflicts:
        say("   " + _("Compare these settings files with the new version (.dpkg-dist) when you have time:"))
        for p in conflicts:
            say("     " + p)
    if skipped:
        say("   " + _("Not installed (check failed): {list}").format(list=", ".join(skipped)))
    for w in warnings:
        say("   " + _("Warning: {step} did not complete (see the log)").format(step=w))
    if m.get("models"):
        say("   " + _("AI: your current model keeps working. Settings > AI recommends the model of this release ({models}) and downloads it with one click.").format(
            models=", ".join(m["models"])))
    if m.get("optional_models"):
        say("   " + _("Optional: ZETA can also look at the screen and at pictures with {models}; Settings > AI offers it, nothing is downloaded by itself.").format(
            models=", ".join(m["optional_models"])))
    say("   " + _("Your settings are brought up to date at your next login."))
    say(_("Restart the computer to finish."))
    if args.gui and not C.test:
        if ask(_("Restart now? [y/N]")):
            run(["systemctl", "reboot"])
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except KeyboardInterrupt:
        print()
        print(_("Interrupted. Run the upgrade again to complete it (it resumes safely)."))
        sys.exit(130)
