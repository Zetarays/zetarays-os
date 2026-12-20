# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS: reinstall the system files of an installed ZETA RAYS, keeping
the person's files (6.0).

The rules live here, pure or reading the two trees they are given;
/usr/local/bin/zeta-reinstall (the repair tool of the live USB, root) finds
the system, mounts it, shows the plan, asks and runs it.

  source  the system as it comes on the USB stick or in the downloaded
          image: the squashfs live-boot mounted, never the running overlay
          with the live session's own changes
  target  the installed system's root partition, mounted by the tool

Replaced, with rsync --delete, so a broken or missing system file comes
back as the release ships it (SYSTEM_TOPS): /usr, /etc, /boot, /opt, the
top-level links (/bin, /lib, /vmlinuz...) and the package database
(/var/lib/dpkg, /var/lib/apt).

Kept, never written:
  - every other top-level folder: /home, /root, /srv, /mnt, /media,
    /timeshift, a swap file, an encryption key file, folders made by hand;
  - /var: the release's new files are added, existing ones are never
    overwritten (databases, Flatpak apps, AI models, logs);
  - the folders of /etc/zeta/protected-paths and the settings named in
    /etc/zeta/upgrade-keep, wherever they are;
  - the data disks and media servers (PROTECTED_SYSTEM, the same list as the
    upgrade file) and every mount point of /etc/fstab;
  - in /etc, who the computer is and how it starts (KEEP_ETC);
  - in MERGED folders the release's files are written and the others stay
    (programs and models added later, the installer's encryption settings).

Users: the release's system accounts, plus the people's accounts with
their passwords and groups, plus the system accounts the installed system
added (merge_accounts). When a system account has another number in the
release, its files in the kept places follow it (id_map).
"""
import json
import os
import re

from system.release import os_release

STATE_REL = "var/lib/zeta/recovery/reinstall-state.json"
RECOVERY_REL = "var/lib/zeta/recovery"
OS_RELEASE_RELS = ("etc/os-release", "usr/lib/os-release")
ZETA_CODE_REL = "usr/lib/zeta"

# top-level entries of the release that replace the installed ones
SYSTEM_TOPS = ("usr", "etc", "boot", "opt", "bin", "sbin", "lib", "lib32", "lib64", "libx32",
               "vmlinuz", "vmlinuz.old", "initrd.img", "initrd.img.old")
VAR_REPLACED = ("/var/lib/dpkg", "/var/lib/apt")
# the release's files are written, the others stay
MERGED = ("/usr/local", "/opt", "/usr/share/ollama", "/etc/initramfs-tools",
          "/etc/cryptsetup-initramfs")
# who the computer is and how it starts: never replaced
KEEP_ETC = (
    "/etc/passwd", "/etc/shadow", "/etc/group", "/etc/gshadow",
    "/etc/passwd-", "/etc/shadow-", "/etc/group-", "/etc/gshadow-", "/etc/subuid", "/etc/subgid",
    "/etc/machine-id", "/etc/hostname", "/etc/hosts", "/etc/mailname",
    "/etc/fstab", "/etc/crypttab", "/etc/default/grub", "/etc/sddm.conf",
    "/etc/default/locale", "/etc/locale.gen", "/etc/locale.conf", "/etc/default/keyboard",
    "/etc/vconsole.conf", "/etc/X11/xorg.conf.d/00-keyboard.conf",
    "/etc/timezone", "/etc/localtime", "/etc/adjtime",
    "/etc/NetworkManager/system-connections",
    "/etc/ssh", "/etc/nftables.d", "/etc/ufw/user.rules", "/etc/ufw/user6.rules", "/etc/ufw/ufw.conf",
    "/etc/cups/printers.conf", "/etc/cups/classes.conf", "/etc/cups/ppd",
    "/etc/timeshift/timeshift.json", "/etc/zeta",
)
# the data disks and the media servers: the same list as the upgrade file
# (tools/upgrade/zeta_upgrade.py PROTECTED_SYSTEM)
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
# systemd's other way of mounting a data disk, with the links that start it
KEEP_PATTERNS = ("/etc/systemd/system/*.mount", "/etc/systemd/system/*.automount",
                 "/etc/systemd/system/*.wants/*.mount", "/etc/systemd/system/*.wants/*.automount")
# folders shown as kept in the plan (they are outside SYSTEM_TOPS anyway)
PERSONAL = ("/home", "/root", "/srv", "/mnt", "/media")
# a system split over these partitions is not supported
SPLIT = ("/usr", "/etc", "/var", "/var/lib", "/var/lib/dpkg", "/var/lib/apt", "/bin", "/sbin",
         "/lib", "/lib64", "/opt")
# what the installer removes from the installed system when Calamares'
# packages.conf cannot be read
LIVE_ONLY = ("live-boot", "live-boot-initramfs-tools", "live-config", "live-config-systemd",
             "live-tools", "calamares-settings-debian", "calamares")
PACKAGES_CONF = ("etc/calamares/modules/packages.conf", "usr/share/calamares/modules/packages.conf")
# initramfs pieces an encrypted or LVM system cannot start without
CRYPT_HOOK = "usr/share/initramfs-tools/hooks/cryptroot"
LVM_HOOK = "usr/share/initramfs-tools/hooks/lvm2"
FIRST_UID, LAST_UID = 1000, 59999          # people's accounts (Debian's adduser.conf)
KEEP_SECRET = ("root",)                    # its password is the person's, if they set one
SYSTEM_IDS = range(100, 1000)              # where a moved system account gets its new number
ELF_MACHINES = {62: "amd64", 183: "arm64"}
DPKG_REL = "usr/bin/dpkg"
ACCOUNT_KINDS = ("passwd", "group", "shadow", "gshadow")
DPKG_STATUS_REL = "var/lib/dpkg/status"
EXTENDED_REL = "var/lib/apt/extended_states"
BIG = 64 * 1024 * 1024

KEEP, MERGE, REPLACE = "keep", "merge", "replace"


# ------------------------------------------------------------ reading a tree
def read_text(root, rel, limit=4 * 1024 * 1024):
    """The text of root/rel ("" when missing), never following a link out of
    the tree (the file of another system may point anywhere)."""
    path = os.path.join(root, rel)
    try:
        if os.path.islink(path):
            return ""
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read(limit)
    except OSError:
        return ""


def release_of(root):
    """{"zeta": bool, "version": str, "name": str} of the system in `root`."""
    info = {}
    for rel in OS_RELEASE_RELS:
        path = os.path.join(root, rel)
        if os.path.isfile(path) and not os.path.islink(path):
            info = os_release(path)
            if info:
                break
    zeta = info.get("ID") == "zeta" or os.path.isdir(os.path.join(root, ZETA_CODE_REL))
    return {"zeta": zeta, "version": info.get("VERSION_ID", ""),
            "name": info.get("PRETTY_NAME", "") or info.get("NAME", "")}


def hostname_of(root):
    return (read_text(root, "etc/hostname", 256).split() or [""])[0]


def elf_arch(root, rel=DPKG_REL):
    """"amd64" / "arm64" from the ELF header of a program of the tree, None
    when it cannot be read."""
    try:
        with open(os.path.join(root, rel), "rb") as f:
            head = f.read(20)
    except OSError:
        return None
    if len(head) < 20 or head[:4] != b"\x7fELF":
        return None
    order = "little" if head[5] == 1 else "big"
    return ELF_MACHINES.get(int.from_bytes(head[18:20], order))


def version_tuple(text):
    return tuple(int(n) for n in re.findall(r"\d+", text or "")[:4])


def read_state(root):
    try:
        data = json.loads(read_text(root, STATE_REL, 65536) or "{}")
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def state_text(phase, version, now):
    return json.dumps({"phase": phase, "version": version, "time": int(now)}) + "\n"


# ------------------------------------------------------------ fstab, crypttab
def _unescape(field):
    """fstab writes a space as \\040 (and a tab as \\011)."""
    return re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), field)


def fstab_entries(text):
    """[(source, mount point, type, options)] of an fstab text; swap lines
    keep their "none"/"swap" mount point."""
    out = []
    for line in (text or "").splitlines():
        f = line.split("#", 1)[0].split()
        if len(f) < 3:
            continue
        target = _unescape(f[1])
        if target.startswith("/"):
            target = "/" + os.path.normpath(target).lstrip("/")
        out.append((_unescape(f[0]), target, f[2], f[3] if len(f) > 3 else "defaults"))
    return out


def crypttab_names(text):
    return [line.split()[0] for line in (text or "").splitlines()
            if line.split("#", 1)[0].strip()]


# ------------------------------------------------------------ what is kept
def _inside(path, tree):
    return path == tree or path.startswith(tree.rstrip("/") + "/")


def keep_list(text):
    """The /etc lines of /etc/zeta/upgrade-keep (the upgrade's rule: only
    settings under /etc)."""
    out = []
    for line in (text or "").splitlines():
        line = line.split("#", 1)[0].strip()
        if line.startswith("/etc"):
            out.append("/" + os.path.normpath(line).lstrip("/"))
    return out


def odd_path(path):
    """A path the rules cannot name safely (shown, then refused)."""
    return (path != path.strip() or any(c in path for c in "\n\r\\")
            or any(part in ("..", ".") for part in path.split("/")))


def holds_system(path):
    """True when keeping `path` would keep system files the reinstall must
    replace: "/", a replaced tree or a folder above one, or a place inside
    the package database. /opt may be kept: the system starts without it."""
    trees = ["/" + t for t in SYSTEM_TOPS if t != "opt"] + list(VAR_REPLACED)
    return any(_inside(tree, path) for tree in trees) or any(_inside(path, v) for v in VAR_REPLACED)


# ------------------------------------------------------------ rsync rules
_WILD = re.compile(r"([*?\[\]])")


def _escape(path):
    """A literal path for an rsync pattern: rsync honors a backslash only in
    a pattern that has wildcards, which an escaped one always has."""
    return _WILD.sub(r"\\\1", path)


def rules(kept, replaced_tops=SYSTEM_TOPS):
    """The rsync filter of the system pass (source root to target root),
    first match wins: what is kept, what is merged, what is replaced, then
    nothing else."""
    out = ["- " + _escape(p) for p in kept if not _inside(p, "/var")]
    out += ["- " + p for p in KEEP_PATTERNS]
    out += ["P " + _escape(m) + "/***" for m in MERGED]
    out += ["+ /" + t for t in replaced_tops]
    out += ["+ /var/", "+ /var/lib/"] + ["+ " + v + "/***" for v in VAR_REPLACED]
    return out + ["- /var/lib/*", "- /var/*", "- /*"]


def var_rules(kept):
    """The filter of the /var pass (source /var to target /var, only files
    the installed system does not have): the package database is the
    system pass's, the kept places under /var are never written."""
    out = ["- " + v[len("/var"):] for v in VAR_REPLACED]
    return out + ["- " + _escape(p[len("/var"):]) for p in kept if _inside(p, "/var") and p != "/var"]


def _regex(pattern):
    """rsync's wildmatch for the patterns rules() writes, as a regex."""
    out, i = "", 0
    while i < len(pattern):
        c = pattern[i]
        if c == "\\" and i + 1 < len(pattern):
            out += re.escape(pattern[i + 1])
            i += 2
            continue
        if pattern.startswith("***", i):
            out += ".*"
            i += 3
        elif pattern.startswith("**", i):
            out += ".*"
            i += 2
        elif c == "*":
            out += "[^/]*"
            i += 1
        elif c == "?":
            out += "[^/]"
            i += 1
        else:
            out += re.escape(c)
            i += 1
    return re.compile(out + r"\Z")


def _matches(pattern, path, is_dir):
    if pattern.endswith("/***"):
        base = pattern[:-4]
        return bool(_regex(base).match(path)) or bool(_regex(base + "/**").match(path))
    if pattern.endswith("/"):
        return is_dir and bool(_regex(pattern[:-1]).match(path))
    return bool(_regex(pattern).match(path))


def fate(filter_rules, path, is_dir=True):
    """What the system pass does to `path` of the target: KEEP (excluded,
    never sent nor deleted), MERGE (the release's files written, the others
    kept) or REPLACE. rsync's way: a folder that is excluded hides all that
    is inside it, the first matching rule wins."""
    parts = path.strip("/").split("/")
    sending = [(r[0], r[2:]) for r in filter_rules if r[0] in "+-"]
    for n in range(1, len(parts) + 1):
        sub = "/" + "/".join(parts[:n])
        sub_dir = is_dir if n == len(parts) else True
        for action, pattern in sending:
            if _matches(pattern, sub, sub_dir):
                if action == "-":
                    return KEEP
                break
    protect = [r[2:] for r in filter_rules if r[0] == "P"]
    return MERGE if any(_matches(p, path, is_dir) for p in protect) else REPLACE


def unsafe(filter_rules, must_keep):
    """The paths of `must_keep` the system pass would write or delete: must
    be empty before anything runs. (The /var pass never overwrites, and
    var_rules leaves the kept places of /var out of it too.)"""
    return [p for p in must_keep if fate(filter_rules, p) != KEEP]


# ------------------------------------------------------------ the plan
def make_plan(target, source, layout):
    """Everything the reinstall will do and every reason not to, read from
    the two trees and the facts of `layout` (the tool reads them from the
    disks): device, boot_device (None: /boot on the root partition or not
    found when fstab_boot), encrypted, lvm, hibernated, fs_errors.

    The plan is a dict: refusals and notes (texts for the person), kept /
    data / mounts (paths), rules / var_rules (rsync filters), home
    ("shared" or "separate"), the two releases, hostname, and what the
    tool needs later (old accounts, unit links, programs)."""
    from i18n import tr
    refusals, notes = [], []
    old, new = release_of(target), release_of(source)
    state = read_state(target)
    interrupted = state.get("phase") == "copying"
    if not old["zeta"] and not interrupted:
        refusals.append(tr("This is not ZETA RAYS: other systems are never changed."))
    if not new["zeta"]:
        refusals.append(tr("The system on this USB stick is not ZETA RAYS."))
    old_arch, new_arch = elf_arch(target), elf_arch(source)
    if old_arch and new_arch and old_arch != new_arch:
        refusals.append(tr("The installed system is {old}, this USB stick is {new}: use a {old} USB stick.")
                        .format(old=old_arch, new=new_arch))
    elif not new_arch:
        refusals.append(tr("The system files on this USB stick cannot be read."))
    if not interrupted and version_tuple(old["version"]) > version_tuple(new["version"]):
        refusals.append(tr("The installed system ({old}) is newer than this USB stick ({new}): "
                           "use a USB stick with ZETA RAYS {old} or newer.")
                        .format(old=old["version"], new=new["version"]))
    if interrupted:
        notes.append(tr("A reinstall of this system was interrupted: this one finishes it."))
    if layout.get("hibernated"):
        refusals.append(tr("This system is hibernated: start it, save your work and shut it down "
                           "normally, then try again."))
    if layout.get("fs_errors"):
        refusals.append(tr("The system partition has errors: check it first with "
                           "«sudo fsck -f {device}».").format(device=layout.get("device", "")))

    fstab = fstab_entries(read_text(target, "etc/fstab"))
    mounts = [e[1] for e in fstab if e[1].startswith("/") and e[2] != "swap"]
    if "/" not in mounts:
        refusals.append(tr("The system's /etc/fstab has no line for «/»: it cannot be checked."))
    for split in SPLIT:
        if split in mounts:
            refusals.append(tr("{path} has its own partition on this system: reinstalling it is "
                               "not supported.").format(path=split))
    if "/boot" in mounts and not layout.get("boot_device"):
        refusals.append(tr("The /boot partition of this system was not found."))
    home = "separate" if "/home" in mounts else "shared"

    crypttab = crypttab_names(read_text(target, "etc/crypttab"))
    if (crypttab or layout.get("encrypted")) and not os.path.exists(os.path.join(source, CRYPT_HOOK)):
        refusals.append(tr("The system is encrypted and the USB stick lacks what opens it at "
                           "start: it would not start any more."))
    if layout.get("lvm") and not os.path.exists(os.path.join(source, LVM_HOOK)):
        refusals.append(tr("The system is on LVM and the USB stick lacks what opens it at "
                           "start: it would not start any more."))

    from system import protected
    data = protected.entries(os.path.join(target, "etc/zeta/protected-paths"))
    keep = keep_list(read_text(target, "etc/zeta/upgrade-keep"))
    for path in data + keep:
        if odd_path(path):
            refusals.append(tr("This path cannot be kept safely: {path}").format(path=repr(path)))
        elif holds_system(path):
            refusals.append(tr("{path} holds system files and is listed to be kept: the reinstall "
                               "cannot replace the system without it.").format(path=path))
    for path in mounts:
        if odd_path(path):
            refusals.append(tr("This path cannot be kept safely: {path}").format(path=repr(path)))

    other_mounts = [m for m in mounts if m not in ("/", "/boot")]
    kept = sorted(set(KEEP_ETC) | set(PROTECTED_SYSTEM) | set(data) | set(keep) | set(other_mounts))
    filter_rules = rules(kept)
    must_keep = [p for p in kept if not odd_path(p)]
    wrong = unsafe(filter_rules, must_keep)
    if wrong:
        refusals.append(tr("Internal check failed, nothing was changed: {paths}")
                        .format(paths=", ".join(wrong)))
    accounts = {kind: read_text(target, "etc/" + kind) for kind in ACCOUNT_KINDS}
    try:
        merged = merge_accounts(accounts, {kind: read_text(source, "etc/" + kind) for kind in ACCOUNT_KINDS})
    except ValueError as e:
        merged = None
        refusals.append(tr("The accounts of this system cannot be carried over: {detail}").format(detail=e))
    live_only = live_only_packages(next((t for t in (read_text(source, r) for r in PACKAGES_CONF) if t), ""))
    programs = programs_lost(read_text(target, DPKG_STATUS_REL, BIG), read_text(source, DPKG_STATUS_REL, BIG),
                             read_text(target, EXTENDED_REL, BIG), live_only)
    tops = _top_entries(target)
    personal = sorted({"/" + t for t in tops if t not in SYSTEM_TOPS and t != "var"} | set(PERSONAL))
    return {
        "refusals": refusals, "notes": notes, "interrupted": interrupted,
        "old": old, "new": new, "hostname": hostname_of(target), "home": home,
        "data": data, "keep": keep, "mounts": other_mounts, "personal": personal,
        "kept": kept, "rules": filter_rules, "var_rules": var_rules(kept),
        "crypttab": crypttab, "accounts": merged, "links": unit_links(target),
        "programs": programs, "live_only": live_only,
    }


def _top_entries(root):
    try:
        return sorted(os.listdir(root))
    except OSError:
        return []


# ------------------------------------------------------------ accounts
def _table(text):
    """[(name, fields)] of a passwd/group/shadow/gshadow text, in order."""
    out = []
    for line in (text or "").splitlines():
        if line and not line.startswith("#") and ":" in line:
            fields = line.split(":")
            out.append((fields[0], fields))
    return out


def _number(fields, index):
    try:
        return int(fields[index])
    except (IndexError, ValueError):
        return None


def _human(uid):
    return uid is not None and FIRST_UID <= uid <= LAST_UID


def _free_id(used):
    for n in reversed(SYSTEM_IDS):
        if n not in used:
            return n
    raise ValueError("no free system id")


def merge_accounts(old, new):
    """The accounts of the reinstalled system (pure).

    old, new: {"passwd", "group", "shadow", "gshadow"} texts of the
    installed system and of the release. Result: (texts, id_map, moved)
      texts   the four files to write
      id_map  {"uid": {old: new}, "gid": {old: new}}: the numbers that
              changed, for the files in the kept places
      moved   names of system accounts that got another number

    The release's accounts come first, with the release's numbers (its
    files carry them). Then the people (uid 1000-59999), with their own
    numbers, passwords and groups, and the system accounts the installed
    system added (a program installed later): theirs too, or a free one
    when the release uses it. A group the people belonged to keeps them as
    members. ValueError when a person's number is taken in the release."""
    op, np_ = _table(old.get("passwd")), _table(new.get("passwd"))
    og, ng = _table(old.get("group")), _table(new.get("group"))
    new_users = {n for n, _f in np_}
    new_groups = {n for n, _f in ng}
    used_uid = {_number(f, 2) for _n, f in np_}
    used_gid = {_number(f, 2) for _n, f in ng}
    # a moved account never takes a number another old account still has
    old_uids = {_number(f, 2) for _n, f in op}
    old_gids = {_number(f, 2) for _n, f in og}
    id_map = {"uid": {}, "gid": {}}
    moved = []

    # groups first: a carried user's primary group must have its number
    groups = [list(f) for _n, f in ng]
    by_name = {f[0]: f for f in groups}
    for name, fields in og:
        gid = _number(fields, 2)
        if name in new_groups:
            target = _number(by_name[name], 2)
            if gid is not None and target is not None and gid != target:
                id_map["gid"][gid] = target
                moved.append(name)
            continue
        fields = list(fields)
        if gid in used_gid:
            if _human(gid):
                raise ValueError("group id %s of %s is taken" % (gid, name))
            fields[2] = str(_free_id(used_gid | old_gids))
            id_map["gid"][gid] = int(fields[2])
            moved.append(name)
        used_gid.add(_number(fields, 2))
        groups.append(fields)
        by_name[name] = fields

    users = [list(f) for _n, f in np_]
    carried = set()
    for name, fields in op:
        uid = _number(fields, 2)
        if name in new_users:
            target = next(_number(f, 2) for n, f in np_ if n == name)
            if uid is not None and target is not None and uid != target:
                id_map["uid"][uid] = target
                moved.append(name)
            continue
        fields = list(fields)
        if uid in used_uid:
            if _human(uid):
                raise ValueError("user id %s of %s is taken" % (uid, name))
            fields[2] = str(_free_id(used_uid | old_uids))
            id_map["uid"][uid] = int(fields[2])
            moved.append(name)
        gid = _number(fields, 3)
        if gid is not None and gid in id_map["gid"]:
            fields[3] = str(id_map["gid"][gid])
        used_uid.add(_number(fields, 2))
        users.append(fields)
        carried.add(name)

    # members: the release's, plus the old ones who still exist
    everyone = {f[0] for f in users}
    for name, fields in og:
        if name not in by_name or len(fields) < 4:
            continue
        group = by_name[name]
        while len(group) < 4:
            group.append("")
        members = [m for m in group[3].split(",") if m]
        for m in fields[3].split(","):
            if m and m in everyone and m not in members:
                members.append(m)
        group[3] = ",".join(members)

    def secrets(kind, names, all_names):
        old_lines = dict(_table(old.get(kind)))
        out = [list(old_lines[n] if n in KEEP_SECRET and n in old_lines else f)
               for n, f in _table(new.get(kind)) if n in all_names]
        have = {f[0] for f in out}
        for n in names:
            if n in old_lines and n not in have:
                out.append(list(old_lines[n]))
        return out

    carried_groups = [f[0] for f in groups if f[0] not in new_groups]
    gshadow = secrets("gshadow", carried_groups, {f[0] for f in groups})
    for line in gshadow:                    # gshadow repeats the members
        group = by_name.get(line[0])
        if group is not None and len(line) >= 4:
            line[3] = group[3]
    texts = {
        "passwd": "".join(":".join(f) + "\n" for f in users),
        "group": "".join(":".join(f) + "\n" for f in groups),
        "shadow": "".join(":".join(f) + "\n" for f in secrets("shadow", sorted(carried), everyone)),
        "gshadow": "".join(":".join(f) + "\n" for f in gshadow),
    }
    return texts, id_map, sorted(set(moved))


def map_owner(uid, gid, id_map):
    """The (uid, gid) a kept file gets after merge_accounts."""
    return id_map["uid"].get(uid, uid), id_map["gid"].get(gid, gid)


# ------------------------------------------------------------ enabled services
UNITS_REL = "etc/systemd/system"
USR_ALIASES = (("/lib/", "/usr/lib/"), ("/bin/", "/usr/bin/"), ("/sbin/", "/usr/sbin/"))


def unit_links(root):
    """{relative path: link target} of the links under /etc/systemd/system
    (enabled and masked services), without the mount units kept as they are."""
    base = os.path.join(root, UNITS_REL)
    out = {}
    for folder, dirs, files in os.walk(base):
        for name in dirs + files:
            path = os.path.join(folder, name)
            if os.path.islink(path):
                rel = os.path.relpath(path, base)
                if not rel.endswith((".mount", ".automount")):
                    out[rel] = os.readlink(path)
    return out


def links_to_restore(old, new, exists):
    """The links the installed system had and the release has not (a service
    the person turned on, a program they masked): [(rel, target)] whose
    target exists in the new system (exists(path) is asked with the path
    inside it). Services the release turns on stay on."""
    out = []
    for rel, target in sorted(old.items()):
        if rel in new:
            continue
        if target == "/dev/null":
            out.append((rel, target))
            continue
        if not target.startswith("/"):
            target_path = os.path.normpath(os.path.join("/" + UNITS_REL, os.path.dirname(rel), target))
        else:
            target_path = target
        for prefix, usr in USR_ALIASES:
            if target_path.startswith(prefix):
                target_path = usr + target_path[len(prefix):]
        if exists(target_path):
            out.append((rel, target))
    return out


# ------------------------------------------------------------ packages
def _stanzas(text):
    for para in (text or "").split("\n\n"):
        fields = {}
        for line in para.splitlines():
            if line[:1] not in (" ", "\t") and ":" in line:
                key, value = line.split(":", 1)
                fields[key] = value.strip()
        if fields.get("Package"):
            yield fields


def installed(status_text):
    """Names of the installed packages in a dpkg status text."""
    return {f["Package"] for f in _stanzas(status_text)
            if f.get("Status", "").split()[-1:] == ["installed"]}


def auto_installed(extended_text):
    return {f["Package"].split(":")[0] for f in _stanzas(extended_text) if f.get("Auto-Installed") == "1"}


def programs_lost(old_status, new_status, old_extended, live_only=LIVE_ONLY):
    """The programs installed by hand on the old system that the release
    does not have (they must be installed again; their settings in /var and
    the kept places stay): sorted names."""
    gone = installed(old_status) - installed(new_status) - auto_installed(old_extended)
    return sorted(gone - set(live_only))


def apt_removals(simulation):
    """The packages `apt-get -s purge ...` would remove (pure)."""
    return {m.group(1) for m in re.finditer(r"^(?:Purg|Remv) (\S+)", simulation or "", re.M)}


def live_only_packages(conf_text):
    """The packages Calamares' packages.conf removes from the installed system
    ("remove" and "try_remove"), LIVE_ONLY when the file says nothing."""
    out, inside = [], False
    for line in (conf_text or "").splitlines():
        stripped = line.split("#", 1)[0].strip()
        if re.match(r"^-?\s*(try_)?remove\s*:", stripped):
            inside = True
            continue
        if inside:
            m = re.match(r"^-\s*['\"]?([a-z0-9][a-z0-9+.-]*)['\"]?\s*$", stripped)
            if m:
                out.append(m.group(1))
            elif stripped:
                inside = False
    return list(dict.fromkeys(out)) or list(LIVE_ONLY)


# ------------------------------------------------------------ disks and boot
def rsync_stats(text):
    """{"files", "deleted", "transferred_bytes"} from rsync --stats (None
    for what is not there)."""
    def number(label):
        m = re.search(r"^%s:\s*([\d,.]+)" % re.escape(label), text or "", re.M)
        return int(re.sub(r"[,.]", "", m.group(1))) if m else None
    return {"files": number("Number of regular files transferred"),
            "deleted": number("Number of deleted files"),
            "transferred_bytes": number("Total transferred file size")}


SPACE_MARGIN = 2 * 1024 ** 3


def space_ok(free_bytes, transferred_bytes, margin=SPACE_MARGIN):
    """The system pass writes each new file before it deletes the old one:
    room for all of them plus a margin, without counting what is freed."""
    return free_bytes is not None and transferred_bytes is not None \
        and free_bytes >= transferred_bytes + margin


def hibernated(swap_header):
    """True when the first page of a swap area holds a hibernation image."""
    return b"S1SUSPEND" in (swap_header or b"") or b"ULSUSPEND" in (swap_header or b"")


def ext_has_errors(dumpe2fs_header):
    m = re.search(r"^Filesystem state:\s*(.+)$", dumpe2fs_header or "", re.M)
    return bool(m) and "error" in m.group(1)


def cmdline_flags(text):
    """{"repair", "reinstall", "findiso"} from the kernel command line."""
    words = (text or "").split()
    findiso = next((w.split("=", 1)[1] for w in words if w.startswith("findiso=")), None)
    return {"repair": "zeta-repair" in words, "reinstall": "zeta-reinstall" in words,
            "findiso": findiso}


def filesystems(lsblk):
    """The filesystems a system can live on, from `lsblk -J -p -o
    NAME,TYPE,FSTYPE,SIZE,MOUNTPOINTS` (parsed JSON), and the encrypted
    partitions still locked: ([{"device", "fstype", "size", "mounts",
    "chain"}], [locked devices]). chain: the types from the device down to
    its disk ("crypt", "lvm", "part", "disk")."""
    found, locked = [], []

    def walk(node, chain):
        kind = node.get("type") or ""
        here = [kind] + chain
        children = node.get("children") or []
        fstype = node.get("fstype") or ""
        if fstype in ("ext4", "ext3", "ext2", "btrfs", "xfs"):
            found.append({"device": node.get("name"), "fstype": fstype, "size": node.get("size") or "",
                          "mounts": [m for m in node.get("mountpoints") or [] if m],
                          "chain": here})
        if fstype == "crypto_LUKS" and not children:
            locked.append(node.get("name"))
        for child in children:
            walk(child, here)

    for disk in (lsblk or {}).get("blockdevices") or []:
        walk(disk, [])
    return found, locked
